"""目标驱动注册表。"""

from __future__ import annotations

from typing import Any, Dict

from app.targets.base import Endpoint, ProgressCallback, TargetDriver
from app.targets.edge_cluster import EdgeClusterDriver
from app.targets.openai import OpenAIDriver
from app.targets.ssh_309 import Ssh309Driver

DRIVERS = {
    EdgeClusterDriver.kind: EdgeClusterDriver,
    OpenAIDriver.kind: OpenAIDriver,
    Ssh309Driver.kind: Ssh309Driver,
}


def get_driver(target: Any, secret: str = "") -> TargetDriver:
    """按 target.kind 构造驱动实例。secret 为解密后的明文凭据。"""
    kind = str(getattr(target, "kind", "") or "").strip()
    config: Dict[str, Any] = dict(getattr(target, "config_json", None) or {})
    driver_cls = DRIVERS.get(kind)
    if driver_cls is None:
        raise ValueError(f"未知的评测目标类型: {kind}")
    return driver_cls(config=config, secret=secret)


__all__ = [
    "Endpoint",
    "ProgressCallback",
    "TargetDriver",
    "EdgeClusterDriver",
    "OpenAIDriver",
    "Ssh309Driver",
    "DRIVERS",
    "get_driver",
]
