"""通用压测器包。"""

from app.bench.openai_runner import run_benchmark, run_benchmark_async

__all__ = ["run_benchmark", "run_benchmark_async"]
