from fastapi import APIRouter, Depends, Query, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from typing import List, Optional
import pandas as pd
import json
import io
from datetime import datetime

from app.db.session import get_db
from app.models.experiment import Experiment, ExperimentStatus

router = APIRouter()


def is_real_result(result):
    return bool(result) and result.get("result_source") != "simulation" and not str(
        result.get("hardware", {}).get("gpu_model", "")
    ).startswith("Simulation")


def ensure_comparable_workloads(experiments):
    """Prevent deployment recommendations from comparing different loads."""
    signatures = set()
    for exp in experiments:
        if not is_real_result(exp.result_json):
            continue
        task = exp.task_json or {}
        signature = {
            "scenarios": [
                {key: item.get(key) for key in ("scenario_name", "prompt", "input_length", "max_tokens")}
                for item in task.get("workload_scenarios", [])
            ],
            "concurrency_gradients": task.get("concurrency_gradients", []),
            "repeat_count": task.get("repeat_count"),
            "warmup_count": task.get("warmup_count"),
            "batch_size": task.get("batch_size"),
        }
        signatures.add(json.dumps(signature, sort_keys=True, ensure_ascii=False))
    if len(signatures) > 1:
        raise HTTPException(status_code=422, detail="所选实验的 Prompt、输入输出长度、并发或测算轮数不一致，不能同口径比较")


@router.get("/compare")
def compare_experiments(
    experiment_ids: str = Query(..., description="Comma-separated experiment IDs"),
    db: Session = Depends(get_db)
):
    """横向对比多个实验"""
    ids = [x.strip() for x in experiment_ids.split(",")]
    
    experiments = db.query(Experiment)\
        .filter(Experiment.id.in_(ids))\
        .filter(Experiment.status == ExperimentStatus.DONE)\
        .all()
    
    if not experiments:
        return {"error": "No completed experiments found"}
    ensure_comparable_workloads(experiments)
    
    # 提取数据进行对比
    comparison_data = []
    for exp in experiments:
        if not is_real_result(exp.result_json):
            continue
        
        result = exp.result_json
        for scenario in result.get("scenarios_results", []):
            for benchmark in scenario.get("benchmarks", []):
                lm = benchmark.get("latency_metrics", {})
                hm = benchmark.get("hardware_metrics", {})
                
                comparison_data.append({
                    "experiment_id": exp.id,
                    "experiment_name": exp.name,
                    "scenario": scenario.get("scenario_name"),
                    "concurrency": benchmark.get("concurrency"),
                    "throughput_tokens_s": benchmark.get("system_throughput_tokens_s", 0),
                    "qps": benchmark.get("requests_per_second", 0),
                    "ttft_p95_ms": lm.get("prefill_ttft_p95_ms", 0),
                    "tpot_p95_ms": lm.get("decode_tpot_p95_ms", 0),
                    "e2e_p95_ms": lm.get("e2e_latency_p95_ms", 0),
                    "vram_gb": hm.get("peak_vram_gb", 0),
                    "gpu_util_pct": hm.get("avg_gpu_util_pct", 0),
                    "power_w": hm.get("avg_gpu_power_w", 0)
                })
    
    return {
        "experiments": [{"id": e.id, "name": e.name} for e in experiments if is_real_result(e.result_json)],
        "comparison_data": comparison_data
    }


@router.get("/pareto")
def pareto_analysis(
    experiment_ids: str = Query(..., description="Comma-separated experiment IDs"),
    db: Session = Depends(get_db)
):
    """Pareto 前沿分析"""
    ids = [x.strip() for x in experiment_ids.split(",")]
    
    experiments = db.query(Experiment)\
        .filter(Experiment.id.in_(ids))\
        .filter(Experiment.status == ExperimentStatus.DONE)\
        .all()
    
    if not experiments:
        return {"error": "No completed experiments found"}
    ensure_comparable_workloads(experiments)
    
    # 提取最后一个并发点的数据
    points = []
    for exp in experiments:
        if not is_real_result(exp.result_json):
            continue
        
        result = exp.result_json
        for scenario in result.get("scenarios_results", []):
            benchmarks = scenario.get("benchmarks", [])
            if not benchmarks:
                continue
            
            # 取最高并发的数据点
            last_benchmark = benchmarks[-1]
            lm = last_benchmark.get("latency_metrics", {})
            hm = last_benchmark.get("hardware_metrics", {})
            
            points.append({
                "experiment_id": exp.id,
                "experiment_name": exp.name,
                "throughput_tokens_s": last_benchmark.get("system_throughput_tokens_s", 0),
                "ttft_p95_ms": lm.get("prefill_ttft_p95_ms", 0),
                "vram_gb": hm.get("peak_vram_gb", 0),
                "efficiency": last_benchmark.get("system_throughput_tokens_s", 0) / max(hm.get("peak_vram_gb", 1), 1)
            })
    
    # 简单的 Pareto 分析（可以优化算法）
    pareto_front = []
    for candidate in points:
        is_dominated = False
        for other in points:
            if candidate == other:
                continue
            
            # 检查是否被支配（其他点在所有维度不差且至少一个维度更好）
            throughput_better = other["throughput_tokens_s"] >= candidate["throughput_tokens_s"]
            latency_better = other["ttft_p95_ms"] <= candidate["ttft_p95_ms"]
            vram_better = other["vram_gb"] <= candidate["vram_gb"]
            
            strictly_better = (
                other["throughput_tokens_s"] > candidate["throughput_tokens_s"] or
                other["ttft_p95_ms"] < candidate["ttft_p95_ms"] or
                other["vram_gb"] < candidate["vram_gb"]
            )
            
            if throughput_better and latency_better and vram_better and strictly_better:
                is_dominated = True
                break
        
        if not is_dominated:
            pareto_front.append(candidate)
    
    return {
        "all_points": points,
        "pareto_front": pareto_front,
        "pareto_count": len(pareto_front),
        "total_count": len(points)
    }


@router.get("/recommendations")
def deployment_recommendations(
    experiment_ids: str = Query(..., description="Comma-separated experiment IDs"),
    db: Session = Depends(get_db)
):
    """部署建议"""
    ids = [x.strip() for x in experiment_ids.split(",")]
    
    experiments = db.query(Experiment)\
        .filter(Experiment.id.in_(ids))\
        .filter(Experiment.status == ExperimentStatus.DONE)\
        .all()
    
    if not experiments:
        return {"error": "No completed experiments found"}
    ensure_comparable_workloads(experiments)
    
    # 提取数据
    metrics = []
    for exp in experiments:
        if not is_real_result(exp.result_json):
            continue
        
        result = exp.result_json
        for scenario in result.get("scenarios_results", []):
            benchmarks = scenario.get("benchmarks", [])
            if benchmarks:
                last = benchmarks[-1]
                lm = last.get("latency_metrics", {})
                hm = last.get("hardware_metrics", {})
                
                metrics.append({
                    "experiment_id": exp.id,
                    "name": exp.name,
                    "throughput": last.get("system_throughput_tokens_s", 0),
                    "latency": lm.get("prefill_ttft_p95_ms", 0),
                    "vram": hm.get("peak_vram_gb", 0),
                    "efficiency": last.get("system_throughput_tokens_s", 0) / max(hm.get("peak_vram_gb", 1), 1)
                })
    
    if not metrics:
        return {"error": "No valid metrics found"}
    
    # 找出各个维度的最优
    best_throughput = max(metrics, key=lambda x: x["throughput"])
    best_latency = min(metrics, key=lambda x: x["latency"])
    best_vram = min(metrics, key=lambda x: x["vram"])
    best_efficiency = max(metrics, key=lambda x: x["efficiency"])
    
    return {
        "recommendations": {
            "max_throughput": {
                "scenario": "High-load production serving",
                "experiment": best_throughput["name"],
                "experiment_id": best_throughput["experiment_id"],
                "metric_value": best_throughput["throughput"],
                "metric_unit": "tokens/s"
            },
            "low_latency": {
                "scenario": "Real-time interactive applications",
                "experiment": best_latency["name"],
                "experiment_id": best_latency["experiment_id"],
                "metric_value": best_latency["latency"],
                "metric_unit": "ms"
            },
            "memory_efficient": {
                "scenario": "Limited VRAM budget",
                "experiment": best_vram["name"],
                "experiment_id": best_vram["experiment_id"],
                "metric_value": best_vram["vram"],
                "metric_unit": "GB"
            },
            "best_efficiency": {
                "scenario": "Balanced performance/cost",
                "experiment": best_efficiency["name"],
                "experiment_id": best_efficiency["experiment_id"],
                "metric_value": round(best_efficiency["efficiency"], 2),
                "metric_unit": "tokens/s/GB"
            }
        },
        "note": "Always validate recommendations on target hardware before production deployment"
    }


@router.get("/export/csv")
def export_comparison_csv(
    experiment_ids: str = Query(..., description="Comma-separated experiment IDs"),
    db: Session = Depends(get_db)
):
    """导出对比数据为 CSV"""
    ids = [x.strip() for x in experiment_ids.split(",")]
    
    experiments = db.query(Experiment)\
        .filter(Experiment.id.in_(ids))\
        .filter(Experiment.status == ExperimentStatus.DONE)\
        .all()
    
    if not experiments:
        return {"error": "No completed experiments found"}
    ensure_comparable_workloads(experiments)
    
    # 构建 CSV 数据
    rows = []
    for exp in experiments:
        if not is_real_result(exp.result_json):
            continue
        
        result = exp.result_json
        task_config = exp.task_json or {}
        
        for scenario in result.get("scenarios_results", []):
            for benchmark in scenario.get("benchmarks", []):
                if benchmark.get("status") != "success":
                    continue
                
                lm = benchmark.get("latency_metrics", {})
                hm = benchmark.get("hardware_metrics", {})
                
                row = {
                    "实验ID": exp.id,
                    "实验名称": exp.name,
                    "模型": exp.model.name if exp.model else "-",
                    "推理引擎": task_config.get("engine", "-"),
                    "任务类型": task_config.get("task_type", "-"),
                    "量化方式": task_config.get("quantization", "none"),
                    "测试场景": scenario.get("scenario_name", "-"),
                    "并发数": benchmark.get("concurrency", 0),
                    "系统吞吐量_tokens/s": benchmark.get("system_throughput_tokens_s", 0),
                    "QPS_requests/s": benchmark.get("requests_per_second", 0),
                    "TTFT_P50_ms": lm.get("prefill_ttft_p50_ms", 0),
                    "TTFT_P95_ms": lm.get("prefill_ttft_p95_ms", 0),
                    "TTFT_P99_ms": lm.get("prefill_ttft_p99_ms", 0),
                    "TPOT_P50_ms": lm.get("decode_tpot_p50_ms", 0),
                    "TPOT_P95_ms": lm.get("decode_tpot_p95_ms", 0),
                    "TPOT_P99_ms": lm.get("decode_tpot_p99_ms", 0),
                    "E2E_P50_ms": lm.get("e2e_latency_p50_ms", 0),
                    "E2E_P95_ms": lm.get("e2e_latency_p95_ms", 0),
                    "E2E_P99_ms": lm.get("e2e_latency_p99_ms", 0),
                    "峰值显存_GB": hm.get("peak_vram_gb", 0),
                    "平均显存_GB": hm.get("avg_vram_gb", 0),
                    "平均GPU利用率_%": hm.get("avg_gpu_util_pct", 0),
                    "峰值GPU利用率_%": hm.get("peak_gpu_util_pct", 0),
                    "平均功耗_W": hm.get("avg_gpu_power_w", 0),
                    "峰值功耗_W": hm.get("peak_gpu_power_w", 0),
                    "最高温度_C": hm.get("max_gpu_temp_c", 0),
                    "创建时间": exp.created_at.isoformat() if exp.created_at else "-",
                }
                rows.append(row)
    
    if not rows:
        return {"error": "No data to export"}
    
    # 转换为 DataFrame
    df = pd.DataFrame(rows)
    
    # 导出为 CSV
    output = io.StringIO()
    df.to_csv(output, index=False)
    output.seek(0)
    
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"comparison_report_{timestamp}.csv"
    
    return StreamingResponse(
        io.BytesIO(output.getvalue().encode('utf-8-sig')),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


@router.get("/export/json")
def export_comparison_json(
    experiment_ids: str = Query(..., description="Comma-separated experiment IDs"),
    db: Session = Depends(get_db)
):
    """导出完整对比数据为 JSON"""
    ids = [x.strip() for x in experiment_ids.split(",")]
    
    experiments = db.query(Experiment)\
        .filter(Experiment.id.in_(ids))\
        .filter(Experiment.status == ExperimentStatus.DONE)\
        .all()
    
    if not experiments:
        return {"error": "No completed experiments found"}
    ensure_comparable_workloads(experiments)
    
    # 构建完整数据
    export_data = {
        "export_time": datetime.now().isoformat(),
        "experiments": []
    }
    
    for exp in experiments:
        if not is_real_result(exp.result_json):
            continue
        exp_data = {
            "id": exp.id,
            "name": exp.name,
            "model": {
                "name": exp.model.name if exp.model else None,
                "type": exp.model.model_type if exp.model else None,
            },
            "task_config": exp.task_json,
            "results": exp.result_json,
            "status": exp.status.value,
            "created_at": exp.created_at.isoformat() if exp.created_at else None,
            "started_at": exp.started_at.isoformat() if exp.started_at else None,
            "finished_at": exp.finished_at.isoformat() if exp.finished_at else None,
        }
        export_data["experiments"].append(exp_data)
    
    # 添加分析结果
    export_data["comparison"] = compare_experiments(experiment_ids, db)
    export_data["pareto_analysis"] = pareto_analysis(experiment_ids, db)
    export_data["recommendations"] = deployment_recommendations(experiment_ids, db)
    
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"comparison_report_{timestamp}.json"
    
    json_str = json.dumps(export_data, ensure_ascii=False, indent=2)
    
    return StreamingResponse(
        io.BytesIO(json_str.encode('utf-8')),
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )
