"""密钥存储：backend/.secrets.json（已 gitignore）或环境变量。

契约 3.1/3.6：targets.secret_ref 指向 .secrets.json 的键名或环境变量名；
API 响应一律脱敏，明文只在后端进程内使用。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[2]
SECRETS_PATH = BACKEND_DIR / ".secrets.json"
_lock = threading.Lock()


def load_secrets() -> Dict[str, Any]:
    """读取 .secrets.json；文件缺失或损坏时返回空字典。"""
    if not SECRETS_PATH.exists():
        return {}
    try:
        with open(SECRETS_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read %s: %s", SECRETS_PATH, exc)
        return {}


def save_secrets(data: Dict[str, Any]) -> None:
    SECRETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = SECRETS_PATH.with_name(SECRETS_PATH.name + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    tmp_path.replace(SECRETS_PATH)
    try:
        os.chmod(SECRETS_PATH, 0o600)
    except OSError:
        pass


def resolve_secret(secret_ref: str) -> str:
    """按 secret_ref 取明文：先看环境变量，再看 .secrets.json。"""
    ref = (secret_ref or "").strip()
    if not ref:
        return ""
    env_value = os.environ.get(ref)
    if env_value:
        return env_value
    value = load_secrets().get(ref, "")
    if isinstance(value, dict):
        value = value.get("value", "")
    return str(value or "")


def set_secret(key: str, value: str) -> None:
    key = (key or "").strip()
    if not key:
        raise ValueError("secret key 不能为空")
    with _lock:
        secrets = load_secrets()
        secrets[key] = value
        save_secrets(secrets)


def delete_secret(key: str) -> None:
    key = (key or "").strip()
    if not key:
        return
    with _lock:
        secrets = load_secrets()
        if key in secrets:
            del secrets[key]
            save_secrets(secrets)


def mask_secret(value: str) -> str:
    """脱敏：短值全遮盖，长值保留首尾各 2 位。"""
    if not value:
        return ""
    text = str(value)
    if len(text) <= 8:
        return "*" * len(text)
    return f"{text[:2]}{'*' * 6}{text[-2:]}"
