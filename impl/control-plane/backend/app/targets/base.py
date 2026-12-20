"""目标驱动协议（契约 3.2）。

三个实现：
- EdgeClusterDriver：手机集群（租约 → 预检 → 部署 → 服务 → probe-pause → check → 网关 URL）
- OpenAIDriver：任意 OpenAI 兼容端点（base_url + headers + served_model_id）
- Ssh309Driver：旧 SSH legacy 链路（deprecated，保留旧行为）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

ProgressCallback = Callable[[int, str], None]

TOKENIZER_STRATEGIES = ("hf_local", "llama_tokenize", "heuristic")


@dataclass
class Endpoint:
    """一次可压测的服务端点。

    headers 内含凭据，禁止写入日志、禁止出现在 API 响应里。
    """

    base_url: str
    headers: Dict[str, str] = field(default_factory=dict)
    served_model_id: str = ""
    tokenizer: Dict[str, Any] = field(default_factory=dict)
    context: Dict[str, Any] = field(default_factory=dict)

    def public_dict(self) -> Dict[str, Any]:
        """可安全落库/回传的快照（不含 headers）。"""
        return {
            "base_url": self.base_url,
            "served_model_id": self.served_model_id,
            "tokenizer": dict(self.tokenizer or {}),
            "context": dict(self.context or {}),
        }


class TargetDriver:
    """目标驱动基类；子类实现具体行为。"""

    kind: str = ""
    deprecated: bool = False

    def health(self) -> Tuple[bool, str]:
        """连通性检查，返回 (是否可用, 说明)。"""
        raise NotImplementedError

    def prepare(self, model: Any, task_config: Dict[str, Any], progress: Optional[ProgressCallback] = None) -> Endpoint:
        """准备服务并返回可压测端点。"""
        raise NotImplementedError

    def collect_hardware(self, endpoint: Endpoint, since: Any = None, until: Any = None) -> List[Dict[str, Any]]:
        """采集硬件指标；拿不到时返回空列表（不允许伪造）。"""
        raise NotImplementedError

    def teardown(self, endpoint: Endpoint, progress: Optional[ProgressCallback] = None) -> None:
        """释放资源；必须幂等。"""
        raise NotImplementedError

    # ------------------------------------------------------------------
    # 默认压测执行：通用 OpenAI 兼容压测器
    # ------------------------------------------------------------------
    def run_benchmark(
        self,
        endpoint: Endpoint,
        task_config: Dict[str, Any],
        progress: Optional[ProgressCallback] = None,
    ) -> Dict[str, Any]:
        from app.bench.openai_runner import run_benchmark

        return run_benchmark(endpoint, task_config, progress)

    # ------------------------------------------------------------------
    # 辅助
    # ------------------------------------------------------------------
    @staticmethod
    def _report(progress: Optional[ProgressCallback], value: int, message: str) -> None:
        if progress:
            progress(int(value), str(message))
