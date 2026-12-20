from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import case, func
from typing import List, Optional
import socket
from app.db.session import get_db
from app.models.model import Model, ModelType, ModelStatus
from app.models.experiment import Experiment
from app.models.experiment import ExperimentStatus
from app.models.model_activation import ModelActivation
from app.services.model_inventory import scan_remote_models
from app.tasks.model_activation import activate_model_task
from app.remote.integration import load_remote_config
from app.schemas.model import (
    ModelCreate,
    ModelUpdate,
    ModelResponse,
    ModelListResponse
)

router = APIRouter()


def is_remote_309_weight(model: Model) -> bool:
    """Older legacy inventory records predate the on_309 metadata flag.

    They already contain absolute Linux paths, so they are eligible for the
    same guarded switch flow. The remote service validates the directory again
    before it stops the currently loaded model.
    """
    return bool((model.metadata_json or {}).get('on_309')) or model.path.startswith('/')


def activation_payload(activation: ModelActivation):
    return {'id': activation.id, 'model_id': activation.model_id,
            'status': activation.status, 'message': activation.message or '',
            'error': activation.error or '', 'created_at': activation.created_at,
            'finished_at': activation.finished_at}


@router.get('/activations/latest')
def latest_activation(db: Session = Depends(get_db)):
    activation = db.query(ModelActivation).order_by(ModelActivation.id.desc()).first()
    return activation_payload(activation) if activation else None


@router.post('/{model_id}/activate', status_code=202)
def activate_model(model_id: int, db: Session = Depends(get_db)):
    """Queue a user-confirmed switch of the managed legacy vLLM service."""
    model = db.query(Model).filter_by(id=model_id).first()
    if not model:
        raise HTTPException(status_code=404, detail='模型不存在')
    if model.model_type != ModelType.LLM or model.engine != 'vllm':
        raise HTTPException(status_code=422, detail='当前自动服务切换仅支持 vLLM 文本模型；该类型需专用评测器')
    if not is_remote_309_weight(model):
        raise HTTPException(status_code=409, detail='尚未确认该模型权重在 legacy 上，请先同步 legacy 权重')
    if db.query(Experiment.id).filter(Experiment.status.in_([ExperimentStatus.PENDING, ExperimentStatus.RUNNING])).first():
        raise HTTPException(status_code=409, detail='有评测任务正在运行或排队，请完成后再切换模型')
    if db.query(ModelActivation.id).filter(ModelActivation.status.in_(['queued', 'running'])).first():
        raise HTTPException(status_code=409, detail='已有模型切换任务正在进行')
    cfg = load_remote_config()
    if not cfg.get('enabled') or cfg.get('driver_type') != 'ssh':
        raise HTTPException(status_code=503, detail='legacy SSH 驱动未启用')
    try:
        with socket.create_connection((cfg['ssh_host'], int(cfg['ssh_port'])), timeout=3):
            pass
    except OSError as exc:
        raise HTTPException(status_code=503, detail='legacy SSH 当前不可达，请检查服务器 IP、网络和 SSH 服务') from exc
    activation = ModelActivation(model_id=model_id, status='queued', message='等待 Worker 切换 legacy 模型服务')
    # Keep the existing ledger entry as Loaded until legacy confirms the new
    # service. This avoids a false "no model loaded" state on SSH failures.
    old_loaded = db.query(Model).filter(Model.status == ModelStatus.LOADED).all()
    model.status = ModelStatus.PENDING
    db.add(activation)
    db.commit()
    db.refresh(activation)
    try:
        activate_model_task.delay(activation.id)
    except Exception as exc:
        activation.status = 'failed'
        activation.error = '任务队列不可用'
        model.status = ModelStatus.READY
        db.commit()
        raise HTTPException(status_code=503, detail='任务队列不可用') from exc
    return activation_payload(activation)


@router.get('/remote-inventory')
def remote_inventory():
    """Inspect model directories and current vLLM service without changing the GPU."""
    try:
        return scan_remote_models()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post('/sync-remote')
def sync_remote_models(db: Session = Depends(get_db)):
    """Idempotently register complete weights found on legacy."""
    if db.query(ModelActivation.id).filter(ModelActivation.status.in_(['queued', 'running'])).first():
        raise HTTPException(status_code=409, detail='模型服务正在切换，请稍后同步')
    try:
        inventory = scan_remote_models()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    served = set(inventory['served_ids'])
    created = 0
    updated = 0
    skipped = []
    used_names = {name for (name,) in db.query(Model.name).all()}
    for item in inventory['items']:
        if not item['complete']:
            skipped.append({'path': item['path'], 'reason': '权重分片不完整'})
            continue
        model = db.query(Model).filter(Model.path == item['path']).first()
        if model is None:
            base_name = item['name'][:230]
            name = base_name
            suffix = 2
            while name in used_names:
                name = f'{base_name} #{suffix}'
                suffix += 1
            used_names.add(name)
            model = Model(name=name, model_type=ModelType(item['model_type']),
                          path=item['path'], vendor='', params='', precision=item['precision'],
                          quantization=item['quantization'], engine='vllm' if item['model_type'] in ('LLM', 'VLM') else 'transformers',
                          priority='P2', description='legacy 实机扫描导入；仅已加载模型可直接使用当前 vLLM 服务评测。')
            db.add(model)
            created += 1
        else:
            updated += 1
        model.status = ModelStatus.LOADED if item['path'] in served else ModelStatus.READY
        model.metadata_json = {**(model.metadata_json or {}), 'source': 'legacy-scan',
                               'architecture': item['architecture'], 'weight_files': item['weight_files'],
                               'on_309': True, 'currently_served': item['path'] in served}
    db.commit()
    return {'created': created, 'updated': updated, 'skipped': skipped,
            'served_ids': inventory['served_ids'], 'free_bytes': inventory['free_bytes']}


@router.post("", response_model=ModelResponse, status_code=201)
def create_model(
    model_in: ModelCreate,
    db: Session = Depends(get_db)
):
    """创建新模型"""
    existing = db.query(Model).filter(Model.name == model_in.name).first()
    if existing:
        raise HTTPException(status_code=400, detail=f"Model with name '{model_in.name}' already exists")
    
    db_model = Model(**model_in.model_dump())
    db.add(db_model)
    db.commit()
    db.refresh(db_model)
    
    return db_model


@router.get("", response_model=ModelListResponse)
def list_models(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    model_type: Optional[str] = None,
    vendor: Optional[str] = None,
    priority: Optional[str] = None,
    status: Optional[str] = None,
    search: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """获取模型列表（支持分页和筛选）"""
    query = db.query(Model)
    
    if model_type:
        query = query.filter(Model.model_type == model_type)
    if vendor:
        query = query.filter(Model.vendor == vendor)
    if priority:
        query = query.filter(Model.priority == priority)
    if status:
        query = query.filter(Model.status == status)
    if search:
        query = query.filter(Model.name.ilike(f"%{search}%"))
    
    total = query.count()
    offset = (page - 1) * page_size
    items = query.order_by(case((Model.status == ModelStatus.LOADED, 0), else_=1),
                           Model.updated_at.desc()).offset(offset).limit(page_size).all()
    
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size
    }


@router.get("/stats/summary")
def get_models_stats(db: Session = Depends(get_db)):
    """获取模型统计信息"""
    total = db.query(Model).count()
    by_type = db.query(Model.model_type, func.count(Model.id)).group_by(Model.model_type).all()
    by_status = db.query(Model.status, func.count(Model.id)).group_by(Model.status).all()
    
    return {
        "total": total,
        "by_type": {str(t[0].value if hasattr(t[0], 'value') else t[0]): t[1] for t in by_type},
        "by_status": {str(s[0].value if hasattr(s[0], 'value') else s[0]): s[1] for s in by_status}
    }


@router.get("/{model_id}", response_model=ModelResponse)
def get_model(
    model_id: int,
    db: Session = Depends(get_db)
):
    """获取单个模型详情"""
    model = db.query(Model).filter(Model.id == model_id).first()
    if not model:
        raise HTTPException(status_code=404, detail="Model not found")
    return model


@router.patch("/{model_id}", response_model=ModelResponse)
def update_model(
    model_id: int,
    model_update: ModelUpdate,
    db: Session = Depends(get_db)
):
    """更新模型信息"""
    model = db.query(Model).filter(Model.id == model_id).first()
    if not model:
        raise HTTPException(status_code=404, detail="Model not found")
    
    update_data = model_update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(model, field, value)
    
    db.commit()
    db.refresh(model)
    return model


@router.delete("/{model_id}", status_code=204)
def delete_model(
    model_id: int,
    db: Session = Depends(get_db)
):
    """删除模型"""
    model = db.query(Model).filter(Model.id == model_id).first()
    if not model:
        raise HTTPException(status_code=404, detail="Model not found")
    if db.query(Experiment.id).filter(Experiment.model_id == model_id).first():
        raise HTTPException(status_code=409, detail="该模型已有实验记录，须保留模型资产以维护历史报告")
    
    db.delete(model)
    db.commit()
    return None
