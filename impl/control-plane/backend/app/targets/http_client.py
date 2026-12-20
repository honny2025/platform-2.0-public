"""目标驱动共用的极简 HTTP 客户端（标准库实现，无新增依赖）。

只用于访问局域网内的 device-plane / OpenAI 兼容端点；不打印任何密钥。
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)


class TargetRequestError(RuntimeError):
    """目标侧 HTTP 调用失败。"""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


def build_url(base_url: str, path: str, params: Optional[Dict[str, Any]] = None) -> str:
    url = (base_url or "").rstrip("/") + "/" + (path or "").lstrip("/")
    if params:
        clean = {k: v for k, v in params.items() if v is not None and v != ""}
        if clean:
            url = f"{url}?{urllib.parse.urlencode(clean)}"
    return url


def request_json(
    method: str,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    body: Any = None,
    timeout: int = 15,
) -> Tuple[int, Any]:
    """返回 (status_code, parsed_json)；失败抛 TargetRequestError。"""
    data = None
    request_headers = dict(headers or {})
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(url, data=data, method=method.upper(), headers=request_headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            status = int(getattr(response, "status", 200) or 200)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise TargetRequestError(f"HTTP {exc.code} {method.upper()} {url}: {detail}", status=exc.code) from exc
    except urllib.error.URLError as exc:
        raise TargetRequestError(f"无法连接 {url}: {exc.reason}") from exc
    except OSError as exc:
        raise TargetRequestError(f"无法连接 {url}: {exc}") from exc
    if not raw:
        return status, {}
    try:
        return status, json.loads(raw)
    except json.JSONDecodeError:
        return status, {"_raw": raw}
