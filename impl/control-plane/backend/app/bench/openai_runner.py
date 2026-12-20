"""通用 OpenAI 兼容压测器（契约 3.3）。

- aiohttp 异步并发压测；
- 严格产出 result_full_benchmark.json 结构；
- prompt 长度策略顺序：hf_local → llama_tokenize → heuristic；
- 禁止伪造成功：任一 measured request 失败 → benchmark status="failed"；
- 统计口径：TTFT = 首 token 到达时间；TPOT = (e2e - TTFT) / (completion_tokens - 1)；
  吞吐 = 总 completion tokens / wall_time。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import platform
import statistics
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import aiohttp

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, str], None]

DEFAULT_REQUEST_TIMEOUT = 120


# ----------------------------------------------------------------------
# URL 拼装
# ----------------------------------------------------------------------
def _api_root(base_url: str) -> str:
    return (base_url or "").rstrip("/")


def chat_completions_url(base_url: str) -> str:
    base = _api_root(base_url)
    if base.endswith("/v1"):
        return f"{base}/chat/completions"
    return f"{base}/v1/chat/completions"


def tokenize_url(base_url: str) -> str:
    base = _api_root(base_url)
    if base.endswith("/v1"):
        return f"{base}/tokenize"
    return f"{base}/tokenize"


# ----------------------------------------------------------------------
# 基础统计工具
# ----------------------------------------------------------------------
def _percentile(values: Sequence[float], pct: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    k = (len(ordered) - 1) * (pct / 100.0)
    low = math.floor(k)
    high = math.ceil(k)
    if low == high:
        return float(ordered[int(k)])
    return float(ordered[low] + (ordered[high] - ordered[low]) * (k - low))


def _mean(values: Sequence[float]) -> Optional[float]:
    if not values:
        return None
    return float(statistics.fmean(values))


def estimate_tokens(text: str) -> int:
    """粗略 token 估算：CJK 每字 1 token，其余每 4 字符 1 token。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return cjk + int(math.ceil(other / 4))


# ----------------------------------------------------------------------
# Prompt 长度策略
# ----------------------------------------------------------------------
class PromptStrategy:
    """prompt 长度策略接口。"""

    name = "heuristic"

    async def build(self, prompt: str, target_tokens: int) -> Tuple[str, int]:
        raise NotImplementedError


class HeuristicStrategy(PromptStrategy):
    """按字符估算 token 数；结果里会标记 prompt_length_method=heuristic。"""

    name = "heuristic"

    async def build(self, prompt: str, target_tokens: int) -> Tuple[str, int]:
        target = max(1, int(target_tokens or 1))
        text = prompt or ""
        current = estimate_tokens(text)
        filler = " benchmark"
        while current < target:
            text += filler
            current = estimate_tokens(text)
        while current > target and len(text) > 1:
            text = text[:-1]
            current = estimate_tokens(text)
        return text, current


class LlamaTokenizeStrategy(PromptStrategy):
    """用服务端 /tokenize 精确计数并凑长度（llama.cpp 风格）。"""

    name = "llama_tokenize"

    def __init__(self, session: Any, base_url: str, headers: Dict[str, str]):
        self.session = session
        self.base_url = base_url
        self.headers = headers

    async def _count(self, text: str) -> Optional[int]:
        url = tokenize_url(self.base_url)
        try:
            async with self.session.post(
                url,
                json={"content": text},
                headers=self.headers,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as response:
                if response.status >= 400:
                    return None
                payload = await response.json(content_type=None)
        except Exception as exc:  # noqa: BLE001
            logger.debug("tokenize probe failed: %s", exc)
            return None
        if not isinstance(payload, dict):
            return None
        tokens = payload.get("tokens")
        if isinstance(tokens, list):
            return len(tokens)
        if isinstance(tokens, int):
            return tokens
        count = payload.get("count")
        if isinstance(count, int):
            return count
        return None

    async def build(self, prompt: str, target_tokens: int) -> Tuple[str, int]:
        target = max(1, int(target_tokens or 1))
        text = prompt or ""
        count = await self._count(text)
        if count is None:
            raise RuntimeError("llama_tokenize 策略不可用")
        filler = " benchmark"
        for _ in range(200):
            if count == target:
                break
            if count < target:
                text += filler
            else:
                text = text[:-1]
            new_count = await self._count(text)
            if new_count is None:
                raise RuntimeError("llama_tokenize 策略中途失败")
            count = new_count
        return text, count


class HfLocalStrategy(PromptStrategy):
    """用本地 transformers tokenizer 精确构造长度。"""

    name = "hf_local"

    def __init__(self, tokenizer: Any):
        self.tokenizer = tokenizer

    async def build(self, prompt: str, target_tokens: int) -> Tuple[str, int]:
        target = max(1, int(target_tokens or 1))
        tokenizer = self.tokenizer
        ids = tokenizer.encode(prompt, add_special_tokens=False)
        if not ids:
            raise RuntimeError("prompt 不能为空")
        if len(ids) < target:
            filler = tokenizer.encode(" benchmark", add_special_tokens=False)
            if not filler:
                raise RuntimeError("tokenizer 未产生填充 token")
            ids = ids + (filler * ((target - len(ids)) // len(filler) + 1))
        text = tokenizer.decode(ids[:target], skip_special_tokens=True)
        actual = len(tokenizer.encode(text, add_special_tokens=False))
        if actual != target:
            raise RuntimeError(f"无法构造目标长度: 期望 {target}, 实际 {actual}")
        return text, actual


async def _build_hf_strategy(tokenizer_path: str) -> Optional[HfLocalStrategy]:
    if not tokenizer_path or not os.path.isdir(tokenizer_path):
        return None
    try:
        from transformers import AutoTokenizer  # type: ignore
    except Exception as exc:  # noqa: BLE001
        logger.info("transformers 不可用，跳过 hf_local 策略: %s", exc)
        return None
    try:
        tokenizer = AutoTokenizer.from_pretrained(tokenizer_path, trust_remote_code=True)
    except Exception as exc:  # noqa: BLE001
        logger.info("加载本地 tokenizer 失败，跳过 hf_local 策略: %s", exc)
        return None
    return HfLocalStrategy(tokenizer)


async def resolve_strategy(
    session: Any,
    endpoint: Any,
    task_config: Dict[str, Any],
) -> PromptStrategy:
    """按契约顺序选择策略：hf_local → llama_tokenize → heuristic。"""
    tokenizer_cfg = dict(endpoint.tokenizer or {})
    strategy_hint = str(tokenizer_cfg.get("strategy") or "").strip()

    if strategy_hint in ("", "hf_local"):
        hf = await _build_hf_strategy(str(tokenizer_cfg.get("path") or ""))
        if hf is not None:
            return hf

    if strategy_hint in ("", "llama_tokenize"):
        llama = LlamaTokenizeStrategy(session, endpoint.base_url, dict(endpoint.headers or {}))
        if await llama._count("hello") is not None:
            return llama

    return HeuristicStrategy()


# ----------------------------------------------------------------------
# 单次请求
# ----------------------------------------------------------------------
def _extract_delta(chunk: Dict[str, Any]) -> str:
    choices = chunk.get("choices") or []
    if not choices:
        return ""
    delta = choices[0].get("delta") or {}
    content = delta.get("content")
    if content:
        return str(content)
    message = choices[0].get("message") or {}
    if message.get("content"):
        return str(message["content"])
    text = choices[0].get("text")
    return str(text) if text else ""


def _usage_tokens(payload: Dict[str, Any], key: str) -> Optional[int]:
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if isinstance(usage, dict):
        value = usage.get(key)
        if isinstance(value, int):
            return value
    return None


def _explicit_error(payload: Any) -> Optional[str]:
    """上游在 HTTP 200 里显式返回的 error 对象（OpenAI 兼容错误形状）。"""
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if error in (None, "", {}, []):
        return None
    if isinstance(error, dict):
        message = error.get("message") or error.get("detail") or error.get("type") or "上游返回错误"
        code = error.get("code")
        return f"{message} (code={code})" if code else str(message)
    return str(error)


async def _one_request(
    session: Any,
    endpoint: Any,
    model_id: str,
    prompt: str,
    max_tokens: int,
    timeout: int,
) -> Dict[str, Any]:
    """发一次流式请求，返回 TTFT / E2E / token 数。"""
    url = chat_completions_url(endpoint.base_url)
    payload = {
        "model": model_id,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": int(max_tokens),
        "temperature": 0,
        "stream": True,
    }
    headers = dict(endpoint.headers or {})
    headers.setdefault("Content-Type", "application/json")
    started = time.perf_counter()
    ttft: Optional[float] = None
    completion_tokens = 0
    prompt_tokens = None
    usage_completion = None

    async with session.post(
        url,
        json=payload,
        headers=headers,
        timeout=aiohttp.ClientTimeout(total=timeout),
    ) as response:
        if response.status >= 400:
            body = await response.text()
            raise RuntimeError(f"HTTP {response.status}: {body[:300]}")
        content_type = response.headers.get("Content-Type", "")
        if "text/event-stream" in content_type:
            async for raw_line in response.content:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if not isinstance(chunk, dict):
                    continue
                explicit = _explicit_error(chunk)
                if explicit:
                    raise RuntimeError(f"上游流式响应返回错误: {explicit}")
                usage_completion = _usage_tokens(chunk, "completion_tokens") or usage_completion
                prompt_tokens = _usage_tokens(chunk, "prompt_tokens") or prompt_tokens
                if _extract_delta(chunk):
                    if ttft is None:
                        ttft = time.perf_counter() - started
                    completion_tokens += 1
        else:
            body = await response.json(content_type=None)
            if not isinstance(body, dict):
                raise RuntimeError("响应不是 JSON 对象")
            explicit = _explicit_error(body)
            if explicit:
                raise RuntimeError(f"上游响应返回错误: {explicit}")
            usage_completion = _usage_tokens(body, "completion_tokens")
            prompt_tokens = _usage_tokens(body, "prompt_tokens")
            choices = body.get("choices") or []
            content = ""
            if choices:
                message = choices[0].get("message") or {}
                content = str(message.get("content") or choices[0].get("text") or "")
            completion_tokens = usage_completion if usage_completion is not None else max(1, len(content.split()))
            ttft = time.perf_counter() - started

    e2e = time.perf_counter() - started
    if usage_completion is not None:
        completion_tokens = usage_completion
    if ttft is None:
        # 服务端没有回传内容：不能伪造 TTFT，用整段耗时并标记
        ttft = e2e
    tpot_ms = None
    if completion_tokens > 1:
        tpot_ms = ((e2e - ttft) / (completion_tokens - 1)) * 1000.0
    return {
        "ttft_ms": ttft * 1000.0,
        "e2e_ms": e2e * 1000.0,
        "tpot_ms": tpot_ms,
        "completion_tokens": int(completion_tokens),
        "prompt_tokens": int(prompt_tokens) if prompt_tokens is not None else None,
    }


# ----------------------------------------------------------------------
# 一轮（固定并发）
# ----------------------------------------------------------------------
async def _run_round(
    session: Any,
    endpoint: Any,
    model_id: str,
    prompt: str,
    max_tokens: int,
    concurrency: int,
    timeout: int,
) -> Dict[str, Any]:
    started = time.perf_counter()
    results = await asyncio.gather(
        *[
            _one_request(session, endpoint, model_id, prompt, max_tokens, timeout)
            for _ in range(concurrency)
        ],
        return_exceptions=True,
    )
    wall = time.perf_counter() - started

    successes: List[Dict[str, Any]] = []
    errors: List[str] = []
    for item in results:
        if isinstance(item, BaseException):
            errors.append(f"{type(item).__name__}: {item}")
        else:
            successes.append(item)

    ttft_values = [item["ttft_ms"] for item in successes]
    e2e_values = [item["e2e_ms"] for item in successes]
    tpot_values = [item["tpot_ms"] for item in successes if item.get("tpot_ms") is not None]
    completion_total = sum(item["completion_tokens"] for item in successes)
    prompt_total = sum(item["prompt_tokens"] or 0 for item in successes)

    latency_metrics = {
        "prefill_ttft_mean_ms": _round(_mean(ttft_values)),
        "prefill_ttft_p50_ms": _round(_percentile(ttft_values, 50)),
        "prefill_ttft_p95_ms": _round(_percentile(ttft_values, 95)),
        "prefill_ttft_p99_ms": _round(_percentile(ttft_values, 99)),
        "decode_tpot_mean_ms": _round(_mean(tpot_values)),
        "decode_tpot_p50_ms": _round(_percentile(tpot_values, 50)),
        "decode_tpot_p95_ms": _round(_percentile(tpot_values, 95)),
        "decode_tpot_p99_ms": _round(_percentile(tpot_values, 99)),
        "e2e_latency_mean_ms": _round(_mean(e2e_values)),
        "e2e_latency_p50_ms": _round(_percentile(e2e_values, 50)),
        "e2e_latency_p95_ms": _round(_percentile(e2e_values, 95)),
        "e2e_latency_p99_ms": _round(_percentile(e2e_values, 99)),
    }
    if tpot_values:
        latency_metrics["decode_speed_mean_tokens_s"] = _round(1000.0 / statistics.fmean(tpot_values))
    if ttft_values:
        latency_metrics["prefill_speed_mean_tokens_s"] = _round(1000.0 / statistics.fmean(ttft_values))

    return {
        "status": "success" if not errors else "failed",
        "concurrency": int(concurrency),
        "requests_total": concurrency,
        "requests_success": len(successes),
        "requests_failed": len(errors),
        "wall_time_s": _round(wall, 3),
        "system_throughput_tokens_s": _round(completion_total / wall) if wall > 0 else 0.0,
        "requests_per_second": _round(len(successes) / wall, 3) if wall > 0 else 0.0,
        "token_statistics": {
            "total_prompt_tokens": prompt_total,
            "total_completion_tokens": completion_total,
            "avg_prompt_tokens": _round(prompt_total / len(successes)) if successes else 0.0,
            "avg_completion_tokens": _round(completion_total / len(successes)) if successes else 0.0,
        },
        "latency_metrics": latency_metrics,
        "hardware_metrics": None,
        "errors": errors[:10],
    }


def _round(value: Any, digits: int = 2) -> Any:
    if value is None:
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------------
# 多轮聚合
# ----------------------------------------------------------------------
def aggregate_rounds(rounds: List[Dict[str, Any]], concurrency: Optional[int] = None) -> Dict[str, Any]:
    """把多轮结果聚合成一个 benchmark；任一轮失败即整体 failed。"""
    if concurrency is None:
        for item in rounds:
            value = item.get("concurrency")
            if value is not None:
                concurrency = int(value)
                break
    if not rounds:
        return {
            "status": "failed",
            "concurrency": concurrency,
            "requests_total": 0,
            "requests_success": 0,
            "requests_failed": 0,
            "wall_time_s": None,
            "system_throughput_tokens_s": None,
            "requests_per_second": None,
            "token_statistics": {},
            "latency_metrics": {},
            "hardware_metrics": None,
            "repeat_count": 0,
            "aggregation": "median of complete rounds",
            "rounds": [],
        }

    failed = any(round_item.get("status") != "success" or round_item.get("requests_failed") for round_item in rounds)
    summary: Dict[str, Any] = {
        "status": "failed" if failed else "success",
        "concurrency": concurrency,
        "requests_total": sum(int(item.get("requests_total", 0)) for item in rounds),
        "requests_success": sum(int(item.get("requests_success", 0)) for item in rounds),
        "requests_failed": sum(int(item.get("requests_failed", 0)) for item in rounds),
        "repeat_count": len(rounds),
        "aggregation": "median of complete rounds",
        "rounds": rounds,
        "hardware_metrics": None,
        "errors": [err for item in rounds for err in (item.get("errors") or [])][:10],
    }

    def median_of(key: str) -> Any:
        values = [item.get(key) for item in rounds if item.get(key) is not None]
        if not values:
            return None
        return _round(statistics.median(values))

    summary["wall_time_s"] = median_of("wall_time_s")
    summary["system_throughput_tokens_s"] = median_of("system_throughput_tokens_s")
    summary["requests_per_second"] = median_of("requests_per_second")

    groups = ("latency_metrics", "token_statistics")
    for group in groups:
        keys: List[str] = []
        for item in rounds:
            for key in (item.get(group) or {}):
                if key not in keys:
                    keys.append(key)
        merged: Dict[str, Any] = {}
        for key in keys:
            values = [
                (item.get(group) or {}).get(key)
                for item in rounds
                if (item.get(group) or {}).get(key) is not None
            ]
            merged[key] = _round(statistics.median(values)) if values else None
        summary[group] = merged
    return summary


# ----------------------------------------------------------------------
# 环境信息
# ----------------------------------------------------------------------
def local_platform_info() -> Dict[str, Any]:
    return {
        "os": platform.platform(),
        "python_version": platform.python_version(),
        "cpu_model": platform.processor() or "Unknown",
        "cpu_cores_logical": os.cpu_count() or 1,
        "system_ram_total_gb": _round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3, 2)
        if hasattr(os, "sysconf") else 0,
    }


def local_hardware_info() -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "gpu_model": "unknown",
        "gpu_count": 0,
        "total_vram_gb": 0.0,
        "nvidia_driver_version": "unknown",
    }
    try:
        from app.api.v1.endpoints.hardware import get_gpu_status

        gpu = get_gpu_status()
        gpus = gpu.get("gpus") or []
        info["gpu_count"] = int(gpu.get("gpu_count") or 0)
        if gpus:
            info["gpu_model"] = gpus[0].get("name") or "unknown"
            info["total_vram_gb"] = float(gpus[0].get("vram_total_gb") or 0.0)
    except Exception:  # noqa: BLE001
        pass
    return info


def software_frameworks_info() -> Dict[str, Any]:
    frameworks: Dict[str, Any] = {
        "aiohttp_version": None,
        "torch_version": None,
        "transformers_version": None,
        "vllm_version": None,
        "cuda_runtime_version": None,
    }
    try:
        import aiohttp

        frameworks["aiohttp_version"] = getattr(aiohttp, "__version__", None)
    except Exception:  # noqa: BLE001
        pass
    for name, module in (("torch_version", "torch"), ("transformers_version", "transformers")):
        try:
            imported = __import__(module)
            frameworks[name] = getattr(imported, "__version__", None)
        except Exception:  # noqa: BLE001
            pass
    return frameworks


# ----------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------
async def run_benchmark_async(
    endpoint: Any,
    task_config: Dict[str, Any],
    progress: Optional[ProgressCallback] = None,
) -> Dict[str, Any]:
    scenarios = list(task_config.get("workload_scenarios") or [])
    concurrencies = [int(item) for item in (task_config.get("concurrency_gradients") or [1])]
    repeat_count = max(1, int(task_config.get("repeat_count", 1) or 1))
    warmup_count = max(0, int(task_config.get("warmup_count", 0) or 0))
    timeout = int(task_config.get("request_timeout_seconds") or DEFAULT_REQUEST_TIMEOUT)
    model_id = str(endpoint.served_model_id or task_config.get("served_model_id") or "")
    result_source = str((endpoint.context or {}).get("result_source") or "openai")

    total_rounds = max(1, sum(len(concurrencies) * repeat_count for _ in scenarios))
    completed_rounds = 0

    def report(value: int, message: str) -> None:
        if progress:
            progress(int(value), str(message))

    report(30, f"开始压测: {len(scenarios)} 个场景 / {total_rounds} 轮")

    async with aiohttp.ClientSession() as session:
        strategy = await resolve_strategy(session, endpoint, task_config)
        report(32, f"prompt 长度策略: {strategy.name}")

        scenarios_results: List[Dict[str, Any]] = []
        for scenario in scenarios:
            scenario_name = str(scenario.get("scenario_name") or "scenario")
            max_tokens = int(scenario.get("max_tokens") or 256)
            requested_tokens = int(scenario.get("input_length") or 512)
            prompt_text = str(scenario.get("prompt") or "")
            try:
                effective_prompt, actual_tokens = await strategy.build(prompt_text, requested_tokens)
            except Exception as exc:  # noqa: BLE001
                logger.warning("prompt 构造失败，回退 heuristic: %s", exc)
                strategy = HeuristicStrategy()
                effective_prompt, actual_tokens = await strategy.build(prompt_text, requested_tokens)

            for _ in range(warmup_count):
                try:
                    await _one_request(session, endpoint, model_id, effective_prompt, max_tokens, timeout)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("warmup 失败: %s", exc)
                    break

            benchmarks: List[Dict[str, Any]] = []
            for concurrency in concurrencies:
                rounds: List[Dict[str, Any]] = []
                for repeat_index in range(repeat_count):
                    report(
                        35 + int(50 * completed_rounds / total_rounds),
                        f"{scenario_name} · 并发 {concurrency} · 第 {repeat_index + 1}/{repeat_count} 轮",
                    )
                    round_item = await _run_round(
                        session, endpoint, model_id, effective_prompt, max_tokens, concurrency, timeout
                    )
                    rounds.append(round_item)
                    completed_rounds += 1
                    report(
                        35 + int(50 * completed_rounds / total_rounds),
                        f"已完成 {completed_rounds}/{total_rounds} 轮",
                    )
                benchmarks.append(aggregate_rounds(rounds, concurrency))

            scenarios_results.append({
                "scenario_name": scenario_name,
                "max_tokens": max_tokens,
                "requested_input_tokens": requested_tokens,
                "actual_prompt_text_tokens": actual_tokens,
                "benchmarks": benchmarks,
            })

    report(90, "整理结果文档...")
    result = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "platform": local_platform_info(),
        "hardware": local_hardware_info(),
        "software_frameworks": software_frameworks_info(),
        "task_config_snapshot": task_config,
        "scenarios_results": scenarios_results,
        "cv_results": None,
        "result_source": result_source,
        "served_model_id": model_id,
        "prompt_length_method": strategy.name,
    }
    return result


def run_benchmark(
    endpoint: Any,
    task_config: Dict[str, Any],
    progress: Optional[ProgressCallback] = None,
) -> Dict[str, Any]:
    """同步入口（Celery worker 使用）。"""
    return asyncio.run(run_benchmark_async(endpoint, task_config, progress))
