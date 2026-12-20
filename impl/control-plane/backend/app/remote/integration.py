"""远程评测集成层 (Server A <-> Server B / legacy GPU 服务器)。

本模块支持两种远程 GPU 评测调度机制：

机制 1：SSH 自动化驱动 (方案 B - 根据 pasted_text_1791632477315.txt 标准实现，推荐)
    Server A (本平台)                  legacy 服务器 (GPU 机房)
    ----------------                  -------------------
    用户创建评测实验
        │
        ├─ SSH/SFTP 连接 legacy ------------------------▶ 建立加密通道 (22)
        ├─ 下发 task.json --------------------------▶ 写入 /opt/benchmark/task.json
        ├─ 远程运行 benchmark_runner_full.py ------▶ 调起 vLLM, 压测 legacy GPU, 生成 Result/*.json
        ├─ 阻塞等待运行完成 ------------------------▶ 释放 GPU 显存
        ├─ SFTP 下载最新 Result/*.json ◀-------------▶ 回传跑分结果
        └─ 关闭 SSH 连接 (0 驻留)

机制 2：HTTP REST 接口 (Poll / Push 模式)
    通过 HTTP POST /tasks 提交远程服务器处理。

设计原则：
- 支持 legacy 零驻留 SSH 模式，按需连接、用完即释、安全不占显存。
- 支持探针 API 测试 legacy SSH 连通性。
- 数据契约严格复用接口对接.docx 定义的 task.json / result_full_benchmark.json。
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.request
import urllib.error
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from app.core.config import settings
from app.db.session import SessionLocal
from app.models import Experiment, ExperimentStatus, ExperimentResult
from app.services.experiment_service import ExperimentService
from app.services.ssh_driver import RemoteBenchmarkDriver

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 配置读写
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent  # .../backend
CONFIG_DIR = BASE_DIR / "config"
CONFIG_PATH = CONFIG_DIR / "remote_benchmark.json"

DEFAULT_REMOTE_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "driver_type": "ssh",                 # ssh | http
    # SSH legacy 服务器配置 (方案 B)
    "ssh_host": "",                       # legacy 服务器 IP (如 192.0.2.14)
    "ssh_port": 22,
    "ssh_username": "root",
    "ssh_password": "",
    "ssh_workspace": "/opt/benchmark",
    "ssh_python_path": "/opt/benchmark/venv/bin/python",
    "ssh_script_path": "/opt/benchmark/run.py",
    "reuse_existing_server": True,
    # HTTP 接口模式配置
    "base_url": "",
    "auth_token": "",
    "mode": "poll",                       # poll | push
    "callback_url": "",
    "submit_endpoint": "/tasks",
    "status_endpoint": "/tasks/{job_id}",
    "result_endpoint": "/tasks/{job_id}/result",
    "health_endpoint": "/health",
    "poll_interval_seconds": 5,
    "request_timeout_seconds": 30,
    "max_poll_minutes": 60,
    "fallback_to_simulation": False,      # 远程不可用时是否回退到本地模拟引擎
}


def load_remote_config() -> Dict[str, Any]:
    """读取远程评测配置；文件不存在或损坏时返回默认配置。"""
    cfg = dict(DEFAULT_REMOTE_CONFIG)
    try:
        if CONFIG_PATH.exists():
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                stored = json.load(f)
            cfg.update({k: v for k, v in stored.items() if k in DEFAULT_REMOTE_CONFIG})
    except Exception:
        pass
    cfg["ssh_password"] = os.getenv("WQBENCH_SSH_PASSWORD") or settings.WQBENCH_SSH_PASSWORD or cfg.get("ssh_password", "")
    return cfg


def save_remote_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """校验并持久化远程评测配置。"""
    existing_token = ""
    existing_ssh_pwd = ""
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                existing_token = data.get("auth_token", "")
                existing_ssh_pwd = data.get("ssh_password", "")
        except Exception:
            pass

    clean = {k: cfg.get(k, DEFAULT_REMOTE_CONFIG[k]) for k in DEFAULT_REMOTE_CONFIG}

    # 处理密码与 token 脱敏保护
    if clean.get("auth_token") == "******" and existing_token:
        clean["auth_token"] = existing_token
    # Never persist SSH credentials in the JSON configuration.
    clean["ssh_password"] = ""

    clean["enabled"] = bool(clean["enabled"])
    clean["driver_type"] = "http" if str(clean.get("driver_type")).lower() == "http" else "ssh"
    clean["mode"] = "push" if str(clean.get("mode")).lower() == "push" else "poll"

    try:
        clean["ssh_port"] = int(clean.get("ssh_port") or 22)
    except (TypeError, ValueError):
        clean["ssh_port"] = 22

    for k in ("poll_interval_seconds", "request_timeout_seconds", "max_poll_minutes"):
        try:
            clean[k] = max(1, int(clean[k]))
        except (TypeError, ValueError):
            clean[k] = DEFAULT_REMOTE_CONFIG[k]

    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=2)
    return clean


# ---------------------------------------------------------------------------
# HTTP REST 模式封装
# ---------------------------------------------------------------------------

_STATUS_MAP = {
    "pending": "PENDING", "queued": "PENDING", "created": "PENDING",
    "submitted": "PENDING", "scheduled": "PENDING",
    "running": "RUNNING", "in_progress": "RUNNING", "processing": "RUNNING",
    "started": "RUNNING", "active": "RUNNING",
    "done": "DONE", "completed": "DONE", "complete": "DONE",
    "success": "DONE", "succeeded": "DONE", "finished": "DONE",
    "failed": "FAILED", "error": "FAILED", "failure": "FAILED",
    "cancelled": "FAILED", "canceled": "FAILED",
}


def _normalize_status(raw: Any) -> str:
    if raw is None:
        return "UNKNOWN"
    return _STATUS_MAP.get(str(raw).strip().lower(), "UNKNOWN")


def _extract_job_id(body: Dict[str, Any]) -> str:
    for key in ("job_id", "id", "jobId", "task_id", "run_id"):
        if key in body and body[key] is not None:
            return str(body[key])
    raise RuntimeError(f"远程服务器响应缺少任务 ID 字段: {body}")


def _extract_result(body: Dict[str, Any]) -> Dict[str, Any]:
    if isinstance(body.get("result"), dict):
        return body["result"]
    if isinstance(body.get("data"), dict):
        return body["data"]
    if "task_config_snapshot" in body or "scenarios_results" in body or "cv_results" in body:
        return body
    if isinstance(body.get("benchmark_result"), dict):
        return body["benchmark_result"]
    raise RuntimeError(f"无法从远程响应中识别 result_full_benchmark.json: {list(body.keys())}")


class RemoteBenchmarkClient:
    def __init__(self, cfg: Dict[str, Any]):
        self.base_url = (cfg.get("base_url") or "").strip().rstrip("/")
        self.token = cfg.get("auth_token") or ""
        self.timeout = int(cfg.get("request_timeout_seconds") or 30)
        self.submit_endpoint = cfg.get("submit_endpoint") or "/tasks"
        self.status_endpoint = cfg.get("status_endpoint") or "/tasks/{job_id}"
        self.result_endpoint = cfg.get("result_endpoint") or "/tasks/{job_id}/result"
        self.health_endpoint = cfg.get("health_endpoint") or "/health"

    def _headers(self, as_json: bool = True) -> Dict[str, str]:
        h: Dict[str, str] = {}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        if as_json:
            h["Content-Type"] = "application/json"
        return h

    def _endpoint(self, endpoint: str, job_id: Optional[str] = None) -> str:
        if job_id is not None and "{job_id}" in endpoint:
            endpoint = endpoint.replace("{job_id}", job_id)
        return self.base_url + endpoint

    def _request(self, method: str, url: str, body: Any = None) -> Any:
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method, headers=self._headers(data is not None))
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"远程 HTTP 服务器返回 {e.code}: {detail}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"无法连接远程服务器 {url}: {e.reason}") from e
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"_raw": raw}

    def health_check(self) -> Tuple[bool, str]:
        if not self.base_url:
            return False, "未配置 HTTP base_url"
        try:
            body = self._request("GET", self._endpoint(self.health_endpoint))
            return True, f"远程 HTTP 服务器可达: {body if body else 'OK'}"
        except Exception as e:
            return False, str(e)

    def submit_task(self, task: Dict[str, Any]) -> str:
        if not self.base_url:
            raise RuntimeError("未配置 HTTP base_url，无法提交任务")
        body = self._request("POST", self._endpoint(self.submit_endpoint), task)
        if isinstance(body, dict):
            return _extract_job_id(body)
        raise RuntimeError(f"submit 响应格式异常: {body}")

    def get_status(self, job_id: str) -> str:
        body = self._request("GET", self._endpoint(self.status_endpoint, job_id))
        if isinstance(body, dict):
            for key in ("status", "state", "job_status"):
                if key in body:
                    return _normalize_status(body[key])
        return "UNKNOWN"

    def get_result(self, job_id: str) -> Dict[str, Any]:
        body = self._request("GET", self._endpoint(self.result_endpoint, job_id))
        if not isinstance(body, dict):
            raise RuntimeError(f"result 响应格式异常: {body}")
        return _extract_result(body)


# ---------------------------------------------------------------------------
# 远程任务执行入口（Celery worker 调用）
# ---------------------------------------------------------------------------

def run_remote_experiment(
    experiment_id: str,
    cfg: Dict[str, Any],
    update_progress: Optional[Callable[[str, int, str], None]] = None,
    db: Optional[Any] = None,
) -> Dict[str, Any]:
    """提交任务给 legacy 服务器（支持 SSH 方案 B 或 HTTP 模式）。"""
    own_db = db is None
    if own_db:
        db = SessionLocal()

    driver_type = str(cfg.get("driver_type", "ssh")).lower()

    try:
        exp = db.query(Experiment).filter(Experiment.id == experiment_id).first()
        if not exp:
            raise RuntimeError(f"Experiment {experiment_id} not found")

        # -------------------------------------------------------------------
        # 模式 1：SSH 自动化驱动 (legacy 服务器 零驻留 方案 B)
        # -------------------------------------------------------------------
        if driver_type == "ssh":
            driver = RemoteBenchmarkDriver(
                host=cfg.get("ssh_host", ""),
                port=cfg.get("ssh_port", 22),
                username=cfg.get("ssh_username", "root"),
                password=cfg.get("ssh_password", ""),
                remote_workspace=cfg.get("ssh_workspace", "/opt/benchmark"),
                python_path=cfg.get("ssh_python_path", "/opt/benchmark/venv/bin/python"),
                script_path=cfg.get("ssh_script_path", "/opt/benchmark/benchmark_runner_full.py"),
                timeout=cfg.get("request_timeout_seconds", 15),
            )

            res = driver.run_remote_benchmark(
                frontend_task_config=exp.task_json or {},
                progress_callback=lambda p, m: update_progress(experiment_id, p, m) if update_progress else None,
                reuse_existing_server=bool(cfg.get("reuse_existing_server", True)),
            )

            # 保存调试日志
            if res.get("logs"):
                exp.log_text = res["logs"]
                db.commit()

            if res.get("status") != "success":
                raise RuntimeError(res.get("error") or "legacy SSH benchmark failed")
            return res["data"]

        # -------------------------------------------------------------------
        # 模式 2：HTTP REST 模式
        # -------------------------------------------------------------------
        client = RemoteBenchmarkClient(cfg)
        mode = "push" if str(cfg.get("mode", "poll")).lower() == "push" else "poll"
        interval = max(1, int(cfg.get("poll_interval_seconds") or 5))
        max_poll_seconds = max(10, int(cfg.get("max_poll_minutes") or 60) * 60)

        if update_progress:
            update_progress(experiment_id, 20, f"提交任务至远程 HTTP 服务器 ({mode} 模式)...")
        submit_body = dict(exp.task_json or {})
        if mode == "push":
            cb = cfg.get("callback_url") or ""
            if cb:
                submit_body["callback_url"] = cb
                submit_body["experiment_id"] = experiment_id
        job_id = client.submit_task(submit_body)

        exp.task_json = {**exp.task_json, "_remote_job_id": job_id, "_remote_mode": mode}
        db.commit()
        if update_progress:
            update_progress(experiment_id, 35, f"远程任务已受理, job_id={job_id}")

        if mode == "push":
            deadline = time.time() + max_poll_seconds
            while time.time() < deadline:
                db.expire_all()
                cur = db.query(Experiment).filter(Experiment.id == experiment_id).first()
                if cur and cur.result_json:
                    if update_progress:
                        update_progress(experiment_id, 100, "远程评测完成 (回调已接收)")
                    return cur.result_json
                if update_progress:
                    update_progress(experiment_id, 60, "等待远程服务器回调结果...")
                time.sleep(interval)
            raise RuntimeError(f"等待远程回调超时 ({cfg.get('max_poll_minutes')} 分钟)")
        else:
            deadline = time.time() + max_poll_seconds
            while time.time() < deadline:
                st = client.get_status(job_id)
                if st == "DONE":
                    if update_progress:
                        update_progress(experiment_id, 90, "拉取远程评测结果...")
                    return client.get_result(job_id)
                if st == "FAILED":
                    raise RuntimeError("远程服务器报告任务执行失败")
                if update_progress:
                    update_progress(experiment_id, 60, f"远程任务进行中 (status={st})")
                time.sleep(interval)
            raise RuntimeError(f"轮询远程结果超时 ({cfg.get('max_poll_minutes')} 分钟)")

    finally:
        if own_db:
            db.close()


def _same_result(left: Any, right: Any) -> bool:
    """两份结果是否同一份（push 回调与 worker 重复 finalize 的幂等判断）。"""
    if left is None:
        return False
    try:
        return json.dumps(left, sort_keys=True, default=str) == json.dumps(right, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return left == right


def finalize_experiment(
    db: Any,
    experiment_id: str,
    result: Dict[str, Any],
    log: str = "",
) -> Experiment:
    """校验 + 落盘 result_full_benchmark.json + 写 experiment_results 行 + 置 DONE。"""
    exp = db.query(Experiment).filter(Experiment.id == experiment_id).first()
    if not exp:
        raise RuntimeError(f"Experiment {experiment_id} not found")
    db.refresh(exp)
    if exp.status == ExperimentStatus.DONE:
        # 幂等：push 回调已把同一份结果落库时，worker 的重复 finalize 直接返回，
        # 不再抛「终态」异常，也就不会被上层当成失败把 Done 改判成 Failed。
        if _same_result(exp.result_json, result):
            logging.getLogger(__name__).info(
                "实验 %s 已由回调写入 DONE，重复 finalize 幂等跳过", experiment_id
            )
            return exp
        raise RuntimeError("Experiment is already in a terminal state")
    if exp.status in (ExperimentStatus.CANCELLED, ExperimentStatus.FAILED):
        raise RuntimeError("Experiment is already in a terminal state")

    is_valid, msg = ExperimentService.validate_result(result, exp.task_json)
    if not is_valid:
        raise ValueError(f"远程结果未通过协议校验: {msg}")

    result_path = Path(settings.EXPORT_DIR) / f"{experiment_id}_result_full_benchmark.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    exp.status = ExperimentStatus.DONE
    exp.result_json = result
    exp.finished_at = __import__("datetime").datetime.utcnow()
    exp.progress = 100
    exp.progress_message = log or "legacy 远程评测完成"
    exp.error = ""
    if log:
        exp.log_text = (exp.log_text or "") + f"\n\n[{__import__('datetime').datetime.now()}] {log}"

    er = db.query(ExperimentResult).filter(ExperimentResult.experiment_id == experiment_id).first()
    if er:
        er.result_path = str(result_path)
        er.valid = True
        er.imported_at = __import__("datetime").datetime.utcnow()
    else:
        db.add(ExperimentResult(
            experiment_id=experiment_id,
            result_path=str(result_path),
            valid=True,
        ))
    db.commit()
    return exp


def health_check_remote(cfg: Optional[Dict[str, Any]] = None) -> Tuple[bool, str]:
    """供 API 探针使用：检查 legacy SSH 连接或 HTTP 远程可用性。"""
    if cfg is None:
        cfg = load_remote_config()
    if not cfg.get("enabled"):
        return False, "远程 legacy 评测未启用 (enabled=false)"

    driver_type = str(cfg.get("driver_type", "ssh")).lower()
    if driver_type == "ssh":
        driver = RemoteBenchmarkDriver(
            host=cfg.get("ssh_host", ""),
            port=cfg.get("ssh_port", 22),
            username=cfg.get("ssh_username", "root"),
            password=cfg.get("ssh_password", ""),
            remote_workspace=cfg.get("ssh_workspace", "/opt/benchmark"),
            python_path=cfg.get("ssh_python_path", "/opt/benchmark/venv/bin/python"),
            script_path=cfg.get("ssh_script_path", "/opt/benchmark/benchmark_runner_full.py"),
            timeout=cfg.get("request_timeout_seconds", 15),
        )
        return driver.test_connection()

    # HTTP 模式
    client = RemoteBenchmarkClient(cfg)
    return client.health_check()
