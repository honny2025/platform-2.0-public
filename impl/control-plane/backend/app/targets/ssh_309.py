"""旧 SSH legacy 驱动（deprecated）。

保留原有 SSH 行为：把 remote_reuse_runner.py 上传到 legacy 并在远端跑真实并发压测。
新接入请优先使用 edge_cluster / openai 目标。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from app.targets.base import Endpoint, ProgressCallback, TargetDriver
from app.targets.http_client import TargetRequestError

logger = logging.getLogger(__name__)


class Ssh309Driver(TargetDriver):
    kind = "ssh_309"
    deprecated = True

    def __init__(self, config: Optional[Dict[str, Any]] = None, secret: str = ""):
        self.config: Dict[str, Any] = dict(config or {})
        self.secret = secret or ""

    def _ssh_driver(self):
        from app.services.ssh_driver import RemoteBenchmarkDriver

        return RemoteBenchmarkDriver(
            host=self.config.get("host", ""),
            port=int(self.config.get("port", 22) or 22),
            username=self.config.get("username", "root"),
            password=self.secret or str(self.config.get("password") or ""),
            remote_workspace=self.config.get("workspace", "/opt/benchmark"),
            python_path=self.config.get("python_path", "/opt/benchmark/venv/bin/python"),
            script_path=self.config.get("script_path", "/opt/benchmark/run.py"),
            timeout=int(self.config.get("connect_timeout", 15) or 15),
        )

    # ------------------------------------------------------------------
    def health(self) -> Tuple[bool, str]:
        try:
            ok, message = self._ssh_driver().test_connection()
        except Exception as exc:  # noqa: BLE001
            return False, f"SSH legacy 连接失败: {exc}"
        return ok, f"(deprecated) {message}"

    def prepare(
        self,
        model: Any,
        task_config: Dict[str, Any],
        progress: Optional[ProgressCallback] = None,
    ) -> Endpoint:
        self._report(progress, 30, "准备 SSH legacy 目标（deprecated 链路）...")
        host = str(self.config.get("host") or "")
        if not host:
            raise TargetRequestError("未配置 legacy SSH host")
        port = int(self.config.get("port", 22) or 22)
        served_model_id = str(
            self.config.get("served_model_id")
            or task_config.get("served_model_id")
            or task_config.get("model_path")
            or ""
        )
        return Endpoint(
            base_url=f"http://{host}:{port}",
            headers={},
            served_model_id=served_model_id,
            tokenizer=dict(self.config.get("tokenizer") or {}),
            context={
                "result_source": "ssh_309",
                "target_kind": self.kind,
                "deprecated": True,
                "served_model_id": served_model_id,
                "ssh": {
                    "host": host,
                    "port": port,
                    "username": self.config.get("username", "root"),
                    "workspace": self.config.get("workspace", "/opt/benchmark"),
                    "python_path": self.config.get("python_path", "/opt/benchmark/venv/bin/python"),
                    "script_path": self.config.get("script_path", "/opt/benchmark/run.py"),
                    "reuse_existing_server": bool(self.config.get("reuse_existing_server", True)),
                },
            },
        )

    def collect_hardware(
        self,
        endpoint: Endpoint,
        since: Any = None,
        until: Any = None,
    ) -> List[Dict[str, Any]]:
        """SSH 链路没有指标接口，返回空列表（不伪造）。"""
        return []

    def teardown(self, endpoint: Endpoint, progress: Optional[ProgressCallback] = None) -> None:
        self._report(progress, 95, "SSH legacy 目标无需清理")

    # ------------------------------------------------------------------
    def run_benchmark(
        self,
        endpoint: Endpoint,
        task_config: Dict[str, Any],
        progress: Optional[ProgressCallback] = None,
    ) -> Dict[str, Any]:
        """沿用旧 SSH 执行链路（远端跑 remote_reuse_runner）。"""
        ssh_cfg = dict((endpoint.context or {}).get("ssh") or {})
        reuse = bool(ssh_cfg.get("reuse_existing_server", True))
        driver = self._ssh_driver()
        result = driver.run_remote_benchmark(
            frontend_task_config=task_config,
            progress_callback=progress,
            reuse_existing_server=reuse,
        )
        if result.get("status") != "success":
            raise TargetRequestError(result.get("error") or "legacy SSH 评测失败")
        data = dict(result.get("data") or {})
        data["result_source"] = "ssh_309"
        data.setdefault("served_model_id", endpoint.served_model_id)
        return data
