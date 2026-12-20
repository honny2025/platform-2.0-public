"""Serialized model service switch; updates ledger only after legacy confirms readiness."""

from datetime import datetime

from app.db.session import SessionLocal
from app.models import Experiment, ExperimentStatus, Model, ModelActivation, ModelStatus
from app.services.model_inventory import scan_remote_models
from app.services.model_service import run_service_command
from app.tasks.celery_app import celery_app
from app.tasks.experiment_tasks import acquire_gpu_lock, release_gpu_lock


def reconcile_served_models(db):
    served = set(scan_remote_models()['served_ids'])
    for model in db.query(Model).filter(Model.status.in_([ModelStatus.LOADED, ModelStatus.PENDING])).all():
        model.status = ModelStatus.LOADED if model.path in served else ModelStatus.READY
    for path in served:
        model = db.query(Model).filter_by(path=path).first()
        if model:
            model.status = ModelStatus.LOADED
    db.commit()
    return served


@celery_app.task(bind=True, name='app.tasks.model_activation.activate_model_task')
def activate_model_task(self, activation_id: int):
    gpu_lock = acquire_gpu_lock()
    if gpu_lock is False:
        raise self.retry(countdown=5, max_retries=60)
    db = SessionLocal()
    try:
        activation = db.query(ModelActivation).filter_by(id=activation_id).first()
        if not activation or activation.status != 'queued':
            return
        if db.query(Experiment.id).filter(Experiment.status.in_([ExperimentStatus.PENDING, ExperimentStatus.RUNNING])).first():
            raise RuntimeError('仍有排队或运行中的评测任务，不能切换 legacy 服务')
        model = db.query(Model).filter_by(id=activation.model_id).one()
        activation.status = 'running'
        activation.message = '已取得 GPU 调度锁，准备核对目标模型'
        db.commit()

        def progress(event):
            activation.message = event.get('message', '')[:500]
            db.commit()

        result = run_service_command('switch', model.path, progress)
        if result.get('stage') != 'done' or result.get('path') != model.path:
            raise RuntimeError('legacy 没有确认目标模型加载完成')
        served = reconcile_served_models(db)
        if model.path not in served:
            raise RuntimeError('legacy 服务就绪后未返回目标模型 ID')
        activation.status = 'done'
        activation.message = 'legacy 已加载该模型，现在可提交跑分'
        activation.finished_at = datetime.utcnow()
        db.commit()
        return {'model_id': model.id, 'served_model': model.path}
    except Exception as exc:
        db.rollback()
        activation = db.query(ModelActivation).filter_by(id=activation_id).first()
        if activation:
            activation.status = 'failed'
            activation.error = str(exc)[-1200:]
            activation.message = '切换失败；正在核对 legacy 当前服务状态'
            activation.finished_at = datetime.utcnow()
            db.commit()
        target_id = activation.model_id if activation else None
        target = db.query(Model).filter_by(id=target_id).first() if target_id else None
        if target and target.status == ModelStatus.PENDING:
            target.status = ModelStatus.READY
            db.commit()
        try:
            reconcile_served_models(db)
        except Exception:
            db.rollback()
        raise
    finally:
        db.close()
        release_gpu_lock(gpu_lock)
