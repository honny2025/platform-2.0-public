"""X-API-Key 鉴权中间件（契约 3.6）。

- 密钥来自 WQBENCH_API_KEY；为空时不做鉴权（仅本机开发）。
- GET /api/v1/system/health 免鉴权。
- /api/v1/docs 由 WQBENCH_DOCS_PUBLIC 控制（默认 false，在 main.py 里直接关闭路由）。
"""

from __future__ import annotations

import hmac
import logging
from typing import Set

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import settings

logger = logging.getLogger(__name__)

PUBLIC_PATHS: Set[str] = {
    "/health",
    f"{settings.API_V1_STR}/system/health",
}


class ApiKeyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        expected = (settings.WQBENCH_API_KEY or "").strip()
        if not expected:
            return await call_next(request)
        if request.method == "OPTIONS":
            return await call_next(request)

        path = request.url.path
        if path in PUBLIC_PATHS or path.rstrip("/") in PUBLIC_PATHS:
            return await call_next(request)

        provided = request.headers.get("X-API-Key") or ""
        if not provided:
            authorization = request.headers.get("Authorization") or ""
            if authorization.lower().startswith("bearer "):
                provided = authorization[7:].strip()
        if not provided or not hmac.compare_digest(provided, expected):
            return JSONResponse(status_code=401, content={"detail": "缺少或无效的 X-API-Key"})
        return await call_next(request)
