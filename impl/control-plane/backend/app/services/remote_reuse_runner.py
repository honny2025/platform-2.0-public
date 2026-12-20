"""Uploaded to the GPU host for a benchmark against its already-running vLLM API."""

import asyncio
import json
import statistics
import sys
from pathlib import Path

import aiohttp


def emit_progress(progress, message):
    print("WQBENCH_PROGRESS " + json.dumps({"progress": progress, "message": message}, ensure_ascii=False), flush=True)


def build_prompt(tokenizer, prompt, target_tokens):
    """Set the user message text to the requested tokenizer length."""
    ids = tokenizer.encode(prompt, add_special_tokens=False)
    if not ids:
        raise ValueError("Prompt must not be empty")
    if len(ids) < target_tokens:
        filler = tokenizer.encode(" benchmark", add_special_tokens=False)
        if not filler:
            raise ValueError("Tokenizer produced no padding tokens")
        ids = ids + (filler * ((target_tokens - len(ids)) // len(filler) + 1))
    result = tokenizer.decode(ids[:target_tokens], skip_special_tokens=True)
    actual = len(tokenizer.encode(result, add_special_tokens=False))
    if actual != target_tokens:
        raise ValueError(f"Cannot construct requested prompt length: wanted {target_tokens}, got {actual}")
    return result


def summarize_rounds(rounds):
    if any(item.get("status") != "success" or item.get("requests_failed") for item in rounds):
        raise RuntimeError("At least one measured request failed; no successful aggregate will be reported")
    summary = dict(rounds[0])
    for key in ("wall_time_s", "system_throughput_tokens_s", "requests_per_second"):
        summary[key] = round(statistics.median(item[key] for item in rounds), 2)
    for group in ("latency_metrics", "hardware_metrics", "token_statistics"):
        summary[group] = {
            key: round(statistics.median(item[group][key] for item in rounds), 2)
            for key in rounds[0][group]
        }
    summary["repeat_count"] = len(rounds)
    summary["aggregation"] = "median of complete rounds"
    summary["rounds"] = rounds
    return summary


async def main(workspace, task_path, result_path):
    sys.path.insert(0, workspace)
    from benchmark_runner import get_system_metadata, send_llm_request, run_llm_concurrency_benchmark
    from transformers import AutoTokenizer

    config = json.loads(Path(task_path).read_text(encoding="utf-8"))
    if config.get("task_type") != "LLM" or config.get("engine") != "vllm":
        raise ValueError("Existing-service mode currently supports vLLM LLM tasks only")
    server = config["server"]
    base_url = f"http://{server['host']}:{server['port']}"
    emit_progress(50, "正在核对 legacy 上的 vLLM 模型服务...")
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{base_url}/v1/models", timeout=15) as response:
            response.raise_for_status()
            models = (await response.json()).get("data", [])
    served_ids = [item.get("id") for item in models]
    if config["model_path"] not in served_ids:
        raise ValueError(f"Selected model is not served: {config['model_path']}; available: {served_ids}")

    tokenizer = AutoTokenizer.from_pretrained(config["model_path"], trust_remote_code=True)
    report = get_system_metadata(config["model_path"], config)
    report["result_source"] = "remote_gpu"
    report["served_model_id"] = config["model_path"]
    report["benchmark_method"] = "client-side streaming; median of complete repeats"
    report["task_config_snapshot"] = config
    report["scenarios_results"] = []
    endpoint = f"{base_url}/v1/chat/completions"
    total_rounds = sum(len(config["concurrency_gradients"]) * int(config["repeat_count"]) for _ in config["workload_scenarios"])
    completed_rounds = 0
    for scenario in config["workload_scenarios"]:
        emit_progress(52 + int(30 * completed_rounds / max(total_rounds, 1)), f"准备场景 {scenario['scenario_name']} 的 Prompt 与预热...")
        effective = dict(scenario)
        effective["prompt"] = build_prompt(tokenizer, scenario["prompt"], int(scenario["input_length"]))
        actual_tokens = len(tokenizer.encode(effective["prompt"], add_special_tokens=False))
        for _ in range(int(config.get("warmup_count", 0))):
            async with aiohttp.ClientSession() as session:
                ok, detail = await send_llm_request(session, endpoint, config["model_path"], effective)
                if not ok:
                    raise RuntimeError(f"Warmup failed: {detail}")
        item = {
            "scenario_name": scenario["scenario_name"], "max_tokens": scenario["max_tokens"],
            "requested_input_tokens": scenario["input_length"], "actual_prompt_text_tokens": actual_tokens,
            "benchmarks": [],
        }
        for concurrency in config["concurrency_gradients"]:
            rounds = []
            for repeat in range(int(config["repeat_count"])):
                emit_progress(52 + int(30 * completed_rounds / max(total_rounds, 1)),
                              f"legacy 真实跑分 · 并发 {concurrency} · 第 {repeat + 1}/{config['repeat_count']} 轮")
                rounds.append(await run_llm_concurrency_benchmark(config, concurrency, effective))
                completed_rounds += 1
                emit_progress(52 + int(30 * completed_rounds / max(total_rounds, 1)),
                              f"已完成 {completed_rounds}/{total_rounds} 轮测算")
            item["benchmarks"].append(summarize_rounds(rounds))
        report["scenarios_results"].append(item)
    Path(result_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:4]))
