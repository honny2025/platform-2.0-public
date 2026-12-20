"""OpenAI 兼容目标驱动。

覆盖：PC 本机 llama-server、legacy vLLM 直连、任意 OpenAI 兼容端点。
只依赖 base_url + headers + served_model_id。
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.targets.base import Endpoint, ProgressCallback, TargetDriver
from app.targets.http_client import TargetRequestError, request_json

logger = logging.getLogger(__name__)


class OpenAIDriver(TargetDriver):
    kind = "openai"

    def __init__(self, config: Optional[Dict[str, Any]] = None, secret: str = ""):
        self.config: Dict[str, Any] = dict(config or {})
        self.secret = secret or ""

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    @property
    def base_url(self) -> str:
        return str(self.config.get("base_url") or "").strip().rstrip("/")

    @property
    def served_model_id(self) -> str:
        return str(self.config.get("served_model_id") or "").strip()

    def request_headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {}
        api_key = self.secret or str(self.config.get("api_key") or "")
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        extra = self.config.get("headers") or {}
        if isinstance(extra, dict):
            for key, value in extra.items():
                if value not in (None, ""):
                    headers[str(key)] = str(value)
        return headers

    def _models_url(self) -> str:
        base = self.base_url
        if base.endswith("/v1"):
            return f"{base}/models"
        return f"{base}/v1/models"

    # ------------------------------------------------------------------
    # TargetDriver
    # ------------------------------------------------------------------
    def health(self) -> Tuple[bool, str]:
        if not self.base_url:
            return False, "未配置 base_url"
        try:
            _, payload = request_json("GET", self._models_url(), headers=self.request_headers(), timeout=10)
        except TargetRequestError as exc:
            return False, str(exc)
        models = payload.get("data") if isinstance(payload, dict) else None
        served_ids: List[str] = []
        if isinstance(models, list):
            for item in models:
                if isinstance(item, dict) and item.get("id"):
                    served_ids.append(str(item["id"]))
        wanted = self.served_model_id
        if wanted and served_ids and wanted not in served_ids:
            return False, f"目标未提供模型 {wanted}；当前可用: {served_ids}"
        return True, f"OpenAI 端点可达，已加载模型: {served_ids or '未知'}"

    def prepare(
        self,
        model: Any,
        task_config: Dict[str, Any],
        progress: Optional[ProgressCallback] = None,
    ) -> Endpoint:
        self._report(progress, 35, f"准备 OpenAI 目标 {self.base_url} ...")
        if not self.base_url:
            raise TargetRequestError("目标未配置 base_url")
        served_model_id = self.served_model_id or str(task_config.get("served_model_id") or "")
        tokenizer = dict(self.config.get("tokenizer") or {})
        return Endpoint(
            base_url=self.base_url,
            headers=self.request_headers(),
            served_model_id=served_model_id,
            tokenizer=tokenizer,
            context={
                "result_source": "openai",
                "target_kind": self.kind,
                "served_model_id": served_model_id,
            },
        )

    def collect_hardware(
        self,
        endpoint: Endpoint,
        since: Any = None,
        until: Any = None,
    ) -> List[Dict[str, Any]]:
        """本机 psutil 指标（openai 目标没有设备面指标接口）。"""
        try:
            import psutil
        except Exception:  # noqa: BLE001
            return []
        sample: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source": "local-psutil",
            "cpu_util_pct": psutil.cpu_percent(interval=None),
            "ram_used_gb": round(psutil.virtual_memory().used / 1024 ** 3, 3),
            "ram_total_gb": round(psutil.virtual_memory().total / 1024 ** 3, 3),
        }
        try:
            from app.api.v1.endpoints.hardware import get_gpu_status

            sample["gpu"] = get_gpu_status()
        except Exception:  # noqa: BLE001
            sample["gpu"] = {"gpu_count": 0, "gpus": [], "source": "unavailable"}
        return [sample]

    def teardown(self, endpoint: Endpoint, progress: Optional[ProgressCallback] = None) -> None:
        """OpenAI 目标不由本平台托管服务，无需释放资源。"""
        self._report(progress, 95, "OpenAI 目标无需清理")
