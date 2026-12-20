"""远程 legacy 评测服务器配置与回调接口。

- GET  /remote/config   : 读取当前远程评测配置（token / SSH密码脱敏）
- PUT  /remote/config   : 保存远程评测配置（组员 A 输入 legacy 服务器真实 IP/密码）
- POST /remote/health   : 探测 legacy SSH 通道 / 远程服务器连通性
- POST /remote/callback : push 模式下 Server B 跑完后的入站回调接收端
"""

from datetime import datetime
import hmac
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, Field
from typing import Any, Dict, Optional
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.experiment import Experiment, ExperimentStatus
from app.remote import integration as integ

router = APIRouter()


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class RemoteConfigIn(BaseModel):
    enabled: bool = False
    driver_type: str = Field(default="ssh", pattern="^(ssh|http)$")
    
    # SSH legacy 服务器配置 (方案 B)
    ssh_host: str = ""
    ssh_port: int = Field(default=22, ge=1, le=65535)
    ssh_username: str = "root"
    ssh_password: str = ""
    ssh_workspace: str = "/opt/benchmark"
    ssh_python_path: str = "/opt/benchmark/venv/bin/python"
    ssh_script_path: str = "/opt/benchmark/run.py"
    reuse_existing_server: bool = True
    
    # HTTP REST 模式配置
    base_url: str = ""
    auth_token: str = ""
    mode: str = Field(default="poll", pattern="^(poll|push)$")
    callback_url: str = ""
    submit_endpoint: str = "/tasks"
    status_endpoint: str = "/tasks/{job_id}"
    result_endpoint: str = "/tasks/{job_id}/result"
    health_endpoint: str = "/health"
    poll_interval_seconds: int = Field(default=5, ge=1)
    request_timeout_seconds: int = Field(default=30, ge=1)
    max_poll_minutes: int = Field(default=60, ge=1)
    fallback_to_simulation: bool = False


class RemoteConfigOut(RemoteConfigIn):
    pass


class HealthOut(BaseModel):
    ok: bool
    message: str


# ---------------------------------------------------------------------------
# 配置读写与探测 API
# ---------------------------------------------------------------------------

def _mask(cfg: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(cfg)
    if out.get("auth_token"):
        out["auth_token"] = "******"
    if out.get("ssh_password"):
        out["ssh_password"] = "******"
    return out


@router.get("/config", response_model=RemoteConfigOut)
def get_remote_config():
    """读取远程 legacy 评测配置（auth_token 与 ssh_password 脱敏）。"""
    return _mask(integ.load_remote_config())


@router.put("/config", response_model=RemoteConfigOut)
def put_remote_config(payload: RemoteConfigIn):
    """保存远程 legacy 评测配置（组员 A 输入 IP/密码）。"""
    saved = integ.save_remote_config(payload.model_dump())
    return _mask(saved)


@router.post("/health", response_model=HealthOut)
def remote_health():
    """探测 legacy 服务器 SSH 通道或 HTTP 连通性。"""
    ok, msg = integ.health_check_remote()
    return HealthOut(ok=ok, message=msg)


# ---------------------------------------------------------------------------
# push 模式回调接收端
# ---------------------------------------------------------------------------

def _resolve_experiment_id(body: Dict[str, Any], query_exp_id: Optional[str]) -> Optional[str]:
    if query_exp_id:
        return query_exp_id
    if body.get("experiment_id"):
        return str(body["experiment_id"])
    snapshot = body.get("task_config_snapshot") or {}
    if snapshot.get("platform_experiment_id"):
        return str(snapshot["platform_experiment_id"])
    return None


@router.post("/callback")
async def remote_callback(request: Request):
    """Server B 跑完评测后回传 result_full_benchmark.json。"""
    cfg = integ.load_remote_config()
    if not (cfg.get("enabled") and cfg.get("driver_type") == "http" and cfg.get("mode") == "push"):
        raise HTTPException(status_code=409, detail="远程回调模式未启用")
    if not cfg.get("auth_token"):
        raise HTTPException(status_code=503, detail="远程回调缺少鉴权令牌配置")
    provided = request.headers.get("X-Callback-Token") or request.headers.get("Authorization", "").removeprefix("Bearer ")
    if not hmac.compare_digest(provided, cfg["auth_token"]):
        raise HTTPException(status_code=401, detail="Invalid callback token")

    try:
        body: Dict[str, Any] = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="回调 body 不是合法 JSON")

    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="回调 body 必须为 JSON 对象")

    exp_id = _resolve_experiment_id(body, request.query_params.get("experiment_id"))
    if not exp_id:
        raise HTTPException(
            status_code=400,
            detail="无法定位 experiment_id",
        )

    db: Session = SessionLocal()
    try:
        integ.finalize_experiment(db, exp_id, body, log="远程 legacy GPU 服务器评测完成 (callback)")
    except ValueError as e:
        exp = db.query(Experiment).filter_by(id=exp_id).first()
        if exp and exp.status in (ExperimentStatus.PENDING, ExperimentStatus.RUNNING):
            exp.status = ExperimentStatus.FAILED
            exp.error = str(e)
            exp.finished_at = datetime.utcnow()
            db.commit()
        raise HTTPException(status_code=422, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    finally:
        db.close()

    return {"ok": True, "experiment_id": exp_id, "message": "远程 legacy 结果已接收并成功入库"}
