import csv
import io

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import Any, Dict, List, Optional
from datetime import datetime
import json
import logging

from app.core.config import settings
from app.db.session import get_db
from app.models.experiment import Experiment, ExperimentStatus
from app.models.model import Model
from app.models.model_activation import ModelActivation
from app.schemas.experiment import (
    ExperimentCreate,
    ExperimentResponse,
    ExperimentListResponse,
    ExperimentProgressUpdate
)
from app.tasks.experiment_tasks import run_experiment_task
from app.services.experiment_service import ExperimentService

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("", response_model=ExperimentResponse, status_code=201)
def create_experiment(
    experiment_in: ExperimentCreate,
    db: Session = Depends(get_db)
):
    """创建新的评测实验"""
    model = db.query(Model).filter(Model.id == experiment_in.model_id).first()
    if not model:
        raise HTTPException(status_code=404, detail="Model not found")
    if db.query(ModelActivation.id).filter(ModelActivation.status.in_(['queued', 'running'])).first():
        raise HTTPException(status_code=409, detail='legacy 模型服务正在切换，请等待加载完成后再提交跑分')

    # 契约 3.5：target_id 必填，按 target.kind 分派；旧的 SSH+reuse+vLLM+LLM+localhost 硬编码准入已删除
    from app.models.target import Target
    from app.targets import get_driver
    from app.targets.secrets import resolve_secret

    target = db.query(Target).filter(Target.id == experiment_in.target_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Target not found")
    if not target.enabled:
        raise HTTPException(status_code=409, detail=f"目标已停用: {target.name}")
    if settings.TARGET_PREFLIGHT_ON_CREATE:
        secret = resolve_secret(target.secret_ref) if target.secret_ref else ""
        driver = get_driver(target, secret)
        try:
            reachable, message = driver.health()
        except Exception as exc:  # noqa: BLE001
            reachable, message = False, str(exc)
        if not reachable:
            raise HTTPException(status_code=409, detail=f"目标不可用: {message}")
        if str(target.kind) == "edge_cluster":
            # 节点租约被占也在创建时 409；这里只查可用性，不申请租约
            try:
                driver.pick_node()
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(status_code=409, detail=f"节点不可用: {exc}") from exc
    
    experiment_id = ExperimentService.generate_experiment_id()
    
    task_config = ExperimentService.build_task_config(
        model=model,
        experiment_in=experiment_in,
        experiment_id=experiment_id,
        target=target
    )
    
    if not experiment_in.name:
        name = f"{model.name} | {experiment_in.engine} | C{max(experiment_in.concurrency_gradients)}"
    else:
        name = experiment_in.name
    
    db_experiment = Experiment(
        id=experiment_id,
        model_id=model.id,
        target_id=target.id,
        target_snapshot_json=ExperimentService.target_snapshot(target),
        name=name,
        status=ExperimentStatus.PENDING,
        task_json=task_config,
        progress=0,
        progress_message="Experiment queued"
    )
    db.add(db_experiment)
    db.commit()
    db.refresh(db_experiment)
    
    try:
        task = run_experiment_task.delay(experiment_id)
        db_experiment.celery_task_id = task.id
    except Exception:
        logger.exception("Could not dispatch experiment %s to Celery", experiment_id)
        db.delete(db_experiment)
        db.commit()
        raise HTTPException(status_code=503, detail="任务队列不可用，请检查 Redis 和 Celery worker 后重试")
    db.commit()
    
    return db_experiment


@router.get("", response_model=ExperimentListResponse)
def list_experiments(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    status: Optional[str] = None,
    model_id: Optional[int] = None,
    search: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """获取实验列表"""
    query = db.query(Experiment)
    
    if status:
        query = query.filter(Experiment.status == status)
    if model_id:
        query = query.filter(Experiment.model_id == model_id)
    if search:
        query = query.filter(Experiment.name.ilike(f"%{search}%"))
    
    total = query.count()
    offset = (page - 1) * page_size
    items = query.order_by(Experiment.created_at.desc()).offset(offset).limit(page_size).all()
    
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size
    }


@router.get("/stats/summary")
def get_experiments_stats(db: Session = Depends(get_db)):
    """获取实验统计信息"""
    total = db.query(Experiment).count()
    by_status = db.query(Experiment.status, func.count(Experiment.id)).group_by(Experiment.status).all()
    
    return {
        "total": total,
        "by_status": {str(s[0].value if hasattr(s[0], 'value') else s[0]): s[1] for s in by_status}
    }


@router.get("/{experiment_id}", response_model=ExperimentResponse)
def get_experiment(
    experiment_id: str,
    db: Session = Depends(get_db)
):
    """获取实验详情"""
    experiment = db.query(Experiment).filter(Experiment.id == experiment_id).first()
    if not experiment:
        raise HTTPException(status_code=404, detail="Experiment not found")
    return experiment


def _result_csv_rows(result: Dict[str, Any]) -> List[List[Any]]:
    """把结果文档摊平成 CSV 行（每个 场景 × 并发 一行）。"""
    header = [
        "scenario_name", "max_tokens", "requested_input_tokens", "actual_prompt_text_tokens",
        "concurrency", "status", "requests_total", "requests_success", "requests_failed",
        "wall_time_s", "system_throughput_tokens_s", "requests_per_second",
        "prefill_ttft_mean_ms", "decode_tpot_mean_ms", "e2e_latency_mean_ms",
        "total_prompt_tokens", "total_completion_tokens",
    ]
    rows: List[List[Any]] = [header]
    for scenario in (result.get("scenarios_results") or []):
        if not isinstance(scenario, dict):
            continue
        for bench in (scenario.get("benchmarks") or []):
            if not isinstance(bench, dict):
                continue
            latency = bench.get("latency_metrics") or {}
            tokens = bench.get("token_statistics") or {}
            rows.append([
                scenario.get("scenario_name", ""), scenario.get("max_tokens", ""),
                scenario.get("requested_input_tokens", ""), scenario.get("actual_prompt_text_tokens", ""),
                bench.get("concurrency", ""), bench.get("status", ""),
                bench.get("requests_total", ""), bench.get("requests_success", ""), bench.get("requests_failed", ""),
                bench.get("wall_time_s", ""), bench.get("system_throughput_tokens_s", ""),
                bench.get("requests_per_second", ""),
                latency.get("prefill_ttft_mean_ms", ""), latency.get("decode_tpot_mean_ms", ""),
                latency.get("e2e_latency_mean_ms", ""),
                tokens.get("total_prompt_tokens", ""), tokens.get("total_completion_tokens", ""),
            ])
    return rows


def _release_target_resources(db: Session, experiment_id: str) -> None:
    """尽力回收目标侧资源（契约 3.6：取消 = Celery revoke + 驱动 teardown）。

    只处理 edge_cluster 目标，且只释放 lease.experiment_id 与本实验匹配的租约；
    任何失败只记日志，不影响取消结果。
    """
    try:
        experiment = db.query(Experiment).filter(Experiment.id == experiment_id).first()
        target_id = getattr(experiment, "target_id", None) if experiment else None
        if not target_id:
            return
        from app.models.target import Target
        from app.targets import get_driver
        from app.targets.secrets import resolve_secret

        target = db.query(Target).filter(Target.id == target_id).first()
        if not target or str(getattr(target, "kind", "") or "") != "edge_cluster":
            return
        secret = resolve_secret(target.secret_ref) if target.secret_ref else ""
        driver = get_driver(target, secret=secret)
        release = getattr(driver, "release_experiment", None)
        if callable(release):
            release(experiment_id)
    except Exception:  # noqa: BLE001
        logger.exception("取消实验 %s 时回收目标侧资源失败", experiment_id)


@router.get("/{experiment_id}/export")
def export_experiment(
    experiment_id: str,
    format: str = Query("json", pattern="^(json|csv)$"),
    db: Session = Depends(get_db)
):
    """导出实验结果（契约 3.6 / F8）：json 返回完整结果文档，csv 按 场景 × 并发 摊平。"""
    experiment = db.query(Experiment).filter(Experiment.id == experiment_id).first()
    if not experiment:
        raise HTTPException(status_code=404, detail="Experiment not found")
    result = experiment.result_json
    if not result:
        raise HTTPException(status_code=409, detail="实验还没有可导出的结果")

    if format == "csv":
        buffer = io.StringIO()
        csv.writer(buffer).writerows(_result_csv_rows(result))
        return Response(
            content=buffer.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename={experiment_id}_result.csv"},
        )
    return Response(
        content=json.dumps(result, ensure_ascii=False),
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename={experiment_id}_result_full_benchmark.json"},
    )


@router.post("/{experiment_id}/cancel")
def cancel_experiment(
    experiment_id: str,
    db: Session = Depends(get_db)
):
    """取消正在运行的实验"""
    experiment = db.query(Experiment).filter(Experiment.id == experiment_id).first()
    if not experiment:
        raise HTTPException(status_code=404, detail="Experiment not found")
    
    if experiment.status in (ExperimentStatus.DONE, ExperimentStatus.FAILED, ExperimentStatus.CANCELLED):
        raise HTTPException(status_code=409, detail="实验已结束，无需取消")
    task_id = experiment.celery_task_id
    cancelled = db.query(Experiment).filter(
        Experiment.id == experiment_id,
        Experiment.status.in_([ExperimentStatus.PENDING, ExperimentStatus.RUNNING]),
    ).update({
        Experiment.status: ExperimentStatus.CANCELLED,
        Experiment.finished_at: datetime.utcnow(),
        Experiment.progress: 0,
        Experiment.progress_message: "Experiment cancelled by user",
    }, synchronize_session=False)
    db.commit()
    if not cancelled:
        raise HTTPException(status_code=409, detail="实验状态已变化，无法取消")

    if task_id and task_id != "background-task":
        from app.tasks.celery_app import celery_app
        try:
            celery_app.control.revoke(task_id, terminate=False)
        except Exception:
            logger.exception("Could not revoke queued Celery task %s", task_id)
    
    # 租约与服务探活由 worker 的 teardown 负责：revoke(terminate=False) 不会中断正在跑的请求，
    # 这里立刻释放会让别的实验抢到仍在压测的节点（违反一机一压测）。排队中被撤销的任务还没申请租约。
    return {"message": "Experiment cancelled successfully", "status": ExperimentStatus.CANCELLED.value}


@router.delete("/{experiment_id}", status_code=204)
def delete_experiment(
    experiment_id: str,
    db: Session = Depends(get_db)
):
    """删除实验"""
    experiment = db.query(Experiment).filter(Experiment.id == experiment_id).first()
    if not experiment:
        raise HTTPException(status_code=404, detail="Experiment not found")
    
    if experiment.status not in [ExperimentStatus.DONE, ExperimentStatus.FAILED, ExperimentStatus.CANCELLED]:
        raise HTTPException(status_code=409, detail="请先取消排队任务；运行中的任务不能删除")
    
    db.delete(experiment)
    db.commit()
    return None
