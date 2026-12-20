"""Read-only operational status for the local platform."""

from fastapi import APIRouter
from sqlalchemy import text
from redis import Redis

from app.core.config import settings
from app.db.session import engine
from app.remote.integration import load_remote_config
from app.tasks.celery_app import celery_app

router = APIRouter()


@router.get("/health")
def system_health():
    """免鉴权健康检查（契约 3.6）：只确认进程与数据库可用，不触碰 Redis / Celery。"""
    database = False
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        database = True
    except Exception:
        pass
    return {
        "status": "ok" if database else "degraded",
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "database": database,
    }


@router.get("/status")
def system_status():
    checks = {"database": False, "redis": False, "worker": False}
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        checks["database"] = True
    except Exception:
        pass

    try:
        client = Redis.from_url(settings.REDIS_URL, socket_connect_timeout=1, socket_timeout=1)
        try:
            checks["redis"] = bool(client.ping())
        finally:
            client.close()
    except Exception:
        pass

    if checks["redis"]:
        try:
            checks["worker"] = bool(celery_app.control.inspect(timeout=2).ping())
        except Exception:
            pass

    remote = load_remote_config()
    return {
        "ready": checks["database"] and checks["redis"],
        "checks": checks,
        "worker_note": "solo worker 正在执行任务时也可能暂时不响应探针",
        "remote_enabled": bool(remote.get("enabled")),
        "remote_driver": remote.get("driver_type") if remote.get("enabled") else None,
        "remote_reachability": "未检测；请在远程服务器页手动测试",
    }
