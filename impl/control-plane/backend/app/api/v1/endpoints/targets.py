"""评测目标 CRUD + 连通性测试（契约 3.1 / 3.6）。

密钥走 secret_ref → backend/.secrets.json 或环境变量；响应里只给脱敏值。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.experiment import Experiment
from app.models.target import Target
from app.schemas.target import (
    TargetCreate,
    TargetListResponse,
    TargetResponse,
    TargetTestResponse,
    TargetUpdate,
)
from app.targets import get_driver
from app.targets.secrets import delete_secret, mask_secret, resolve_secret, set_secret

router = APIRouter()
logger = logging.getLogger(__name__)

REQUIRED_CONFIG: Dict[str, tuple] = {
    "edge_cluster": ("base_url",),
    "openai": ("base_url",),
    "ssh_309": ("host",),
}

SECRET_SUFFIX: Dict[str, str] = {
    "edge_cluster": "token",
    "openai": "api_key",
    "ssh_309": "ssh_password",
}


def _validate_config(kind: str, config: Dict[str, Any]) -> None:
    missing = [key for key in REQUIRED_CONFIG.get(kind, ()) if not str(config.get(key) or "").strip()]
    if missing:
        raise HTTPException(status_code=422, detail=f"{kind} 目标缺少必填配置: {', '.join(missing)}")


def _default_secret_ref(kind: str, name: str) -> str:
    return f"target.{name}.{SECRET_SUFFIX.get(kind, 'secret')}"


def _to_response(target: Target) -> TargetResponse:
    secret = resolve_secret(target.secret_ref) if target.secret_ref else ""
    return TargetResponse(
        id=target.id,
        name=target.name,
        kind=target.kind,
        enabled=bool(target.enabled),
        config_json=dict(target.config_json or {}),
        secret_ref=target.secret_ref or "",
        secret_set=bool(secret),
        secret_masked=mask_secret(secret),
        created_at=target.created_at,
        updated_at=target.updated_at,
    )


def _store_secret(secret_ref: str, secret_value: Optional[str]) -> None:
    if secret_value is None:
        return
    if not secret_ref:
        raise HTTPException(status_code=422, detail="写入密钥前必须提供 secret_ref")
    set_secret(secret_ref, secret_value)


@router.get("", response_model=TargetListResponse)
def list_targets(
    kind: Optional[str] = Query(None),
    enabled: Optional[bool] = Query(None),
    db: Session = Depends(get_db),
):
    """目标列表。"""
    query = db.query(Target)
    if kind:
        query = query.filter(Target.kind == kind)
    if enabled is not None:
        query = query.filter(Target.enabled == enabled)
    items = query.order_by(Target.id.desc()).all()
    return {"items": [_to_response(item) for item in items], "total": len(items)}


@router.post("", response_model=TargetResponse, status_code=201)
def create_target(payload: TargetCreate, db: Session = Depends(get_db)):
    """新建目标。secret_value 只写不读，落盘到 backend/.secrets.json。"""
    kind = payload.kind.value
    config = dict(payload.config_json or {})
    _validate_config(kind, config)

    if db.query(Target.id).filter(Target.name == payload.name).first():
        raise HTTPException(status_code=409, detail=f"目标名称已存在: {payload.name}")

    secret_ref = (payload.secret_ref or "").strip()
    if payload.secret_value is not None and not secret_ref:
        secret_ref = _default_secret_ref(kind, payload.name)

    target = Target(
        name=payload.name,
        kind=kind,
        enabled=bool(payload.enabled),
        config_json=config,
        secret_ref=secret_ref,
    )
    db.add(target)
    db.commit()
    db.refresh(target)

    try:
        _store_secret(secret_ref, payload.secret_value)
    except HTTPException:
        db.delete(target)
        db.commit()
        raise
    except Exception as exc:  # noqa: BLE001
        db.delete(target)
        db.commit()
        raise HTTPException(status_code=500, detail=f"保存密钥失败: {exc}") from exc

    return _to_response(target)


@router.get("/{target_id}", response_model=TargetResponse)
def get_target(target_id: int, db: Session = Depends(get_db)):
    target = db.get(Target, target_id)
    if not target:
        raise HTTPException(status_code=404, detail="目标不存在")
    return _to_response(target)


@router.patch("/{target_id}", response_model=TargetResponse)
def update_target(target_id: int, payload: TargetUpdate, db: Session = Depends(get_db)):
    """更新目标；secret_value 为空表示不改动已有密钥。"""
    target = db.get(Target, target_id)
    if not target:
        raise HTTPException(status_code=404, detail="目标不存在")

    data = payload.model_dump(exclude_unset=True, exclude={"secret_value"})

    if payload.name and payload.name != target.name:
        if db.query(Target.id).filter(Target.name == payload.name).first():
            raise HTTPException(status_code=409, detail=f"目标名称已存在: {payload.name}")
        target.name = payload.name

    if payload.enabled is not None:
        target.enabled = bool(payload.enabled)

    if payload.config_json is not None:
        config = dict(payload.config_json)
        _validate_config(target.kind, config)
        target.config_json = config

    if payload.secret_ref is not None:
        target.secret_ref = payload.secret_ref.strip()

    if payload.secret_value is not None:
        secret_ref = target.secret_ref or _default_secret_ref(target.kind, target.name)
        target.secret_ref = secret_ref
        try:
            _store_secret(secret_ref, payload.secret_value)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"保存密钥失败: {exc}") from exc

    db.commit()
    db.refresh(target)
    return _to_response(target)


@router.delete("/{target_id}", status_code=204)
def delete_target(target_id: int, db: Session = Depends(get_db)):
    target = db.get(Target, target_id)
    if not target:
        raise HTTPException(status_code=404, detail="目标不存在")
    if db.query(Experiment.id).filter(Experiment.target_id == target_id).first():
        raise HTTPException(status_code=409, detail="该目标已有实验记录，须保留目标以维护历史报告")
    db.delete(target)
    db.commit()
    return None


@router.post("/{target_id}/test", response_model=TargetTestResponse)
def test_target(target_id: int, db: Session = Depends(get_db)):
    """连通性测试：始终返回 200，ok 字段表示是否可达。"""
    target = db.get(Target, target_id)
    if not target:
        raise HTTPException(status_code=404, detail="目标不存在")
    secret = resolve_secret(target.secret_ref) if target.secret_ref else ""
    try:
        driver = get_driver(target, secret)
        ok, message = driver.health()
    except Exception as exc:  # noqa: BLE001
        logger.warning("target %s connectivity test failed: %s", target_id, exc)
        return TargetTestResponse(ok=False, message=str(exc), kind=target.kind)
    return TargetTestResponse(ok=bool(ok), message=message, kind=target.kind)
