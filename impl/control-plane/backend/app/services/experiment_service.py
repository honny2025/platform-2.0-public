from datetime import datetime
import uuid
import json
import subprocess
import time
import random
import platform
import os
from pathlib import Path
from typing import Dict, Any, Callable, Tuple

from app.core.config import settings

# 需要严格校验的结果来源（契约 3.4 / 3.6）
# 旧 SSH 路径写的 remote_gpu_legacy 按契约 3.6 归入严格来源：served_model_id 不匹配的结果
# 不再被放行；model_path 一致性仍只对 ssh_309 要求。
STRICT_SOURCES = {"remote_gpu", "edge_cluster", "openai", "ssh_309", "remote_gpu_legacy"}


class ExperimentService:
    """实验服务类"""
    
    @staticmethod
    def generate_experiment_id() -> str:
        """生成唯一的实验 ID"""
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        random_suffix = uuid.uuid4().hex[:6].upper()
        return f"EXP-{timestamp}-{random_suffix}"
    
    @staticmethod
    def build_task_config(
        model: Any,
        experiment_in: Any,
        experiment_id: str,
        target: Any = None,
    ) -> Dict[str, Any]:
        """构建标准的 task.json 配置（含目标快照与 served_model_id）"""
        served_model_id = ExperimentService.resolve_served_model_id(model, target)
        return {
            "task_type": experiment_in.task_type,
            "engine": experiment_in.engine,
            "model_name": model.name,
            "model_path": model.path,
            "quantization": experiment_in.quantization,
            "server": experiment_in.server.model_dump(),
            "concurrency_gradients": sorted(experiment_in.concurrency_gradients),
            "workload_scenarios": [s.model_dump() for s in experiment_in.workload_scenarios],
            "batch_size": experiment_in.batch_size,
            "image_resolution": experiment_in.image_resolution,
            "repeat_count": experiment_in.repeat_count,
            "warmup_count": experiment_in.warmup_count,
            "request_timeout_seconds": getattr(experiment_in, "request_timeout_seconds", 120),
            "target": ExperimentService.target_snapshot(target),
            "served_model_id": served_model_id,
            "output_json": str(Path(settings.EXPORT_DIR) / f"{experiment_id}_result_full_benchmark.json"),
            "platform_experiment_id": experiment_id,
            "created_at": datetime.utcnow().isoformat()
        }

    @staticmethod
    def target_snapshot(target: Any) -> Dict[str, Any] | None:
        """目标快照：只保留非敏感配置，禁止把凭据写进实验记录。"""
        if target is None:
            return None
        raw_config = dict(getattr(target, "config_json", None) or {})
        safe_config = {
            key: value
            for key, value in raw_config.items()
            if not any(marker in str(key).lower() for marker in ("token", "password", "secret", "api_key", "apikey"))
        }
        return {
            "id": getattr(target, "id", None),
            "name": getattr(target, "name", None),
            "kind": getattr(target, "kind", None),
            "enabled": bool(getattr(target, "enabled", True)),
            "config_json": safe_config,
        }

    @staticmethod
    def resolve_served_model_id(model: Any, target: Any = None) -> str:
        """served_model_id 优先取模型台账，其次取目标配置，最后退回 model_path。"""
        served = str(getattr(model, "served_model_id", "") or "")
        if served:
            return served
        if target is not None:
            config = dict(getattr(target, "config_json", None) or {})
            served = str(config.get("served_model_id") or "")
            if served:
                return served
        return str(getattr(model, "path", "") or "")
    
    @staticmethod
    def validate_result(result: Dict[str, Any], task_config: Dict[str, Any] | None = None) -> Tuple[bool, str]:
        """验证结果 JSON 是否符合标准协议（契约 3.4）。

        - result_source 在 STRICT_SOURCES 内才严格校验 served_model_id 与轮次数量；
        - model_path 一致性仅 ssh_309 仍要求；
        - hardware_metrics 允许为 null；
        - simulation 不做严格校验。
        """
        required_fields = [
            "timestamp", "platform", "hardware",
            "software_frameworks", "task_config_snapshot"
        ]

        missing = [f for f in required_fields if f not in result]
        if missing:
            return False, f"Missing required fields: {', '.join(missing)}"

        # 检查是否有有效的结果数据
        if not result.get("scenarios_results") and not result.get("cv_results"):
            return False, "No scenario or CV results found"

        result_source = str(result.get("result_source") or "")
        strict = result_source in STRICT_SOURCES

        # 验证 scenarios_results 结构
        scenarios = result.get("scenarios_results", [])
        if task_config and task_config.get("task_type") in ("LLM", "VLM"):
            snapshot = result.get("task_config_snapshot") or {}
            submitted_path = task_config.get("model_path")
            actual_path = snapshot.get("model_path")
            if result_source == "ssh_309" and submitted_path and actual_path and submitted_path != actual_path:
                return False, "Result model path does not match the submitted task"
            expected_served = task_config.get("served_model_id") or task_config.get("model_path")
            if strict and expected_served and result.get("served_model_id") != expected_served:
                return False, "Served model does not match the submitted model"
            expected_scenarios = task_config.get("workload_scenarios", [])
            if len(scenarios) != len(expected_scenarios):
                return False, "Scenario count does not match the submitted task"
        for index, scenario in enumerate(scenarios):
            if task_config and task_config.get("task_type") in ("LLM", "VLM"):
                expected = task_config["workload_scenarios"][index]
                if scenario.get("scenario_name") != expected.get("scenario_name"):
                    return False, "Scenario name does not match the submitted task"
                actual_concurrency = [item.get("concurrency") for item in scenario.get("benchmarks", [])]
                if actual_concurrency != task_config.get("concurrency_gradients"):
                    return False, "Concurrency results are incomplete or out of order"
            for benchmark in scenario.get("benchmarks", []):
                if benchmark.get("status") != "success" or benchmark.get("requests_failed", 0):
                    return False, "Benchmark contains failed requests"
                required_benchmark_fields = ["concurrency", "status", "latency_metrics", "hardware_metrics"]
                missing_b = [f for f in required_benchmark_fields if f not in benchmark]
                if missing_b:
                    return False, f"Benchmark missing fields: {', '.join(missing_b)}"
                if strict and task_config:
                    expected_repeats = int(task_config.get("repeat_count", 1) or 1)
                    if benchmark.get("repeat_count") != expected_repeats or len(benchmark.get("rounds", [])) != expected_repeats:
                        return False, "Measured repeat count does not match the submitted task"

        return True, "Validation passed"
    
    @staticmethod
    def run_real_engine(
        experiment_id: str,
        task_config: Dict[str, Any],
        task_file_path: str,
        progress_callback: Callable[[int, str], None]
    ) -> Dict[str, Any]:
        """运行真实的评测引擎"""
        command = settings.BENCHMARK_ENGINE_COMMAND
        
        # 替换占位符
        command = command.replace("{task}", task_file_path)
        command = command.replace("{output}", task_config["output_json"])
        
        progress_callback(40, "Executing benchmark engine...")
        
        # 执行命令
        process = subprocess.Popen(
            command,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True
        )
        
        # 等待完成（可以添加进度监控）
        stdout, stderr = process.communicate(timeout=86400)  # 24小时超时
        
        if process.returncode != 0:
            raise RuntimeError(f"Benchmark engine failed: {stderr}")
        
        progress_callback(80, "Reading results...")
        
        # 读取结果文件
        output_path = Path(task_config["output_json"])
        if not output_path.exists():
            raise FileNotFoundError(f"Result file not found: {output_path}")
        
        with open(output_path, 'r', encoding='utf-8') as f:
            result = json.load(f)
        
        return result
    
    @staticmethod
    def run_simulation_engine(
        experiment_id: str,
        task_config: Dict[str, Any],
        progress_callback: Callable[[int, str], None]
    ) -> Dict[str, Any]:
        """运行模拟引擎（开发模式）"""
        progress_callback(40, "Simulating benchmark...")
        
        # 模拟延迟
        time.sleep(2)
        
        progress_callback(60, "Generating synthetic results...")
        
        # 生成模拟结果
        scenarios_results = []
        
        for scenario in task_config["workload_scenarios"]:
            benchmarks = []
            
            for concurrency in task_config["concurrency_gradients"]:
                benchmark = ExperimentService._generate_mock_benchmark(
                    concurrency=concurrency,
                    max_tokens=scenario["max_tokens"],
                    seed=hash(f"{experiment_id}_{scenario['scenario_name']}_{concurrency}")
                )
                benchmarks.append(benchmark)
            
            scenarios_results.append({
                "scenario_name": scenario["scenario_name"],
                "max_tokens": scenario["max_tokens"],
                "benchmarks": benchmarks
            })
        
        progress_callback(70, "Assembling result document...")
        
        result = {
            "result_source": "simulation",
            "timestamp": datetime.utcnow().isoformat(),
            "platform": {
                "os": platform.platform(),
                "python_version": platform.python_version(),
                "cpu_model": platform.processor() or "Unknown",
                "cpu_cores_logical": os.cpu_count() or 1,
                "system_ram_total_gb": 0
            },
            "hardware": {
                "gpu_model": "Simulation GPU (Development Mode)",
                "gpu_count": 1,
                "total_vram_gb": 24.0,
                "nvidia_driver_version": "Not applicable"
            },
            "software_frameworks": {
                "torch_version": "Simulated",
                "vllm_version": "Simulated",
                "transformers_version": "Simulated",
                "cuda_runtime_version": "Simulated"
            },
            "task_config_snapshot": task_config,
            "scenarios_results": scenarios_results,
            "cv_results": None
        }
        
        return result
    
    @staticmethod
    def _generate_mock_benchmark(concurrency: int, max_tokens: int, seed: int) -> Dict[str, Any]:
        """生成模拟的 benchmark 数据"""
        random.seed(seed)
        
        # 基础延迟计算
        ttft = 22 + concurrency * 5.1 + random.uniform(-2, 2)
        tpot = 18.5 + concurrency * 1.15 + random.uniform(-1, 1)
        e2e = ttft + max_tokens * tpot
        throughput = max(1, concurrency * max_tokens / (e2e / 1000))
        
        return {
            "concurrency": concurrency,
            "status": "success",
            "requests_total": concurrency,
            "requests_success": concurrency,
            "requests_failed": 0,
            "wall_time_s": round(e2e / 1000, 3),
            "system_throughput_tokens_s": round(throughput, 2),
            "requests_per_second": round(throughput / max_tokens, 3),
            "token_statistics": {
                "total_prompt_tokens": concurrency * 80,
                "total_completion_tokens": concurrency * max_tokens,
                "avg_prompt_tokens": 80.0,
                "avg_completion_tokens": float(max_tokens)
            },
            "latency_metrics": {
                "prefill_ttft_mean_ms": round(ttft * 0.92, 2),
                "prefill_ttft_p50_ms": round(ttft * 0.9, 2),
                "prefill_ttft_p95_ms": round(ttft * 1.12, 2),
                "prefill_ttft_p99_ms": round(ttft * 1.2, 2),
                "prefill_speed_mean_tokens_s": round(80000 / ttft, 2),
                "decode_tpot_mean_ms": round(tpot, 2),
                "decode_tpot_p50_ms": round(tpot * 0.97, 2),
                "decode_tpot_p95_ms": round(tpot * 1.12, 2),
                "decode_tpot_p99_ms": round(tpot * 1.2, 2),
                "decode_speed_mean_tokens_s": round(1000 / tpot, 2),
                "e2e_latency_mean_ms": round(e2e, 2),
                "e2e_latency_p50_ms": round(e2e * 0.96, 2),
                "e2e_latency_p95_ms": round(e2e * 1.1, 2),
                "e2e_latency_p99_ms": round(e2e * 1.18, 2)
            },
            "hardware_metrics": {
                "peak_vram_gb": round(18.2 + concurrency * 0.18, 2),
                "avg_vram_gb": round(17.7 + concurrency * 0.16, 2),
                "avg_gpu_util_pct": round(min(99, 52 + concurrency * 3.2), 1),
                "peak_gpu_util_pct": round(min(100, 66 + concurrency * 3.8), 1),
                "avg_gpu_power_w": round(188 + concurrency * 2.8, 1),
                "peak_gpu_power_w": round(224 + concurrency * 3.4, 1),
                "max_gpu_temp_c": round(51 + concurrency * 0.4, 1),
                "avg_cpu_util_pct": round(10 + concurrency * 1.1, 1),
                "peak_ram_used_gb": round(12 + concurrency * 0.22, 2)
            }
        }
