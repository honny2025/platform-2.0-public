"""Candidate metadata pulled from the daily legacy collector."""

import json
import re
import threading
import time

import paramiko
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import case

from app.db.session import get_db
from app.models.model_candidate import ModelCandidate
from app.remote.integration import load_remote_config
from app.services.candidate_compatibility import compatibility_reason
from app.tasks.candidate_tasks import download_candidate_task

router = APIRouter()
MANIFEST = '/opt/benchmark/wqbench_model_candidates.json'
REPO_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,149}$')
_sync_lock = threading.Lock()
_last_sync = 0.0


def read_remote_manifest():
    cfg = load_remote_config()
    if not cfg.get('enabled') or cfg.get('driver_type') != 'ssh':
        raise RuntimeError('legacy SSH 尚未启用')
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(cfg['ssh_host'], port=cfg['ssh_port'], username=cfg['ssh_username'],
                       password=cfg['ssh_password'], timeout=12, auth_timeout=12)
        sftp = client.open_sftp()
        try:
            if sftp.stat(MANIFEST).st_size > 3_000_000:
                raise ValueError('候选清单超过 3 MB')
            with sftp.open(MANIFEST, 'r') as stream:
                return json.loads(stream.read().decode('utf-8'))
        finally:
            sftp.close()
    finally:
        client.close()


@router.post('/sync')
def sync_candidates(db: Session = Depends(get_db)):
    global _last_sync
    try:
        manifest = read_remote_manifest()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f'无法读取 legacy 每日清单: {exc}') from exc
    added = 0
    updated = 0
    for item in manifest.get('items', [])[:1000]:
        if item.get('source') != 'modelscope' or not REPO_ID.fullmatch(item.get('repo_id', '')):
            continue
        candidate = db.query(ModelCandidate).filter_by(source='modelscope', repo_id=item['repo_id']).first()
        if candidate is None:
            candidate = ModelCandidate(source='modelscope', repo_id=item['repo_id'], name=item['repo_id'])
            db.add(candidate)
            added += 1
        else:
            updated += 1
        candidate.name = str(item.get('name') or item['repo_id'])[:255]
        candidate.task = str(item.get('task') or '')[:100]
        candidate.license = str(item.get('license') or '')[:100]
        candidate.file_size = max(0, int(item.get('file_size') or 0))
        candidate.downloads = max(0, int(item.get('downloads') or 0))
        candidate.gated = bool(item.get('gated'))
        candidate.url = f"https://modelscope.cn/models/{item['repo_id']}"
        candidate.last_modified = str(item.get('last_modified') or '')[:60]
        tags = [str(tag) for tag in item.get('tags', [])][:80]
        candidate.metadata_json = {'tags': tags,
                                   'compatibility_reason': compatibility_reason(item['repo_id'], candidate.task, tags)}
    db.commit()
    _last_sync = time.monotonic()
    return {'added': added, 'updated': updated, 'generated_at': manifest.get('generated_at'),
            'collector_errors': manifest.get('errors', [])[:5]}


@router.get('')
def list_candidates(page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=100),
                    search: str = '', status: str = '', db: Session = Depends(get_db)):
    # legacy generates the manifest at 08:00 Beijing time. Pull it automatically
    # when this page is opened, then at most once per hour per API process.
    if time.monotonic() - _last_sync > 3600:
        with _sync_lock:
            if time.monotonic() - _last_sync > 3600:
                try:
                    sync_candidates(db)
                except Exception:
                    db.rollback()  # Keep the last successfully synced list visible.
    query = db.query(ModelCandidate)
    if search:
        query = query.filter(ModelCandidate.repo_id.ilike(f'%{search}%'))
    if status:
        query = query.filter(ModelCandidate.status == status)
    compatible = ModelCandidate.metadata_json['compatibility_reason'].as_string() == ''
    return {'items': query.order_by(case((compatible, 0), else_=1), ModelCandidate.last_modified.desc()).offset((page - 1) * page_size).limit(page_size).all(),
            'total': query.count(), 'page': page, 'page_size': page_size}


@router.post('/{candidate_id}/download')
def download_candidate(candidate_id: int, db: Session = Depends(get_db)):
    candidate = db.query(ModelCandidate).filter_by(id=candidate_id).first()
    if not candidate:
        raise HTTPException(status_code=404, detail='候选模型不存在')
    if candidate.gated:
        raise HTTPException(status_code=409, detail='该模型需要平台授权，不能匿名下载')
    if not REPO_ID.fullmatch(candidate.repo_id):
        raise HTTPException(status_code=422, detail='模型仓库 ID 无效')
    if candidate.file_size <= 0:
        raise HTTPException(status_code=409, detail='缺少权重大小信息，请先在来源站确认容量')
    reason = compatibility_reason(candidate.repo_id, candidate.task,
                                  (candidate.metadata_json or {}).get('tags', []))
    if reason:
        raise HTTPException(status_code=409, detail=reason)
    if candidate.status in ('queued', 'downloading', 'downloaded', 'unsupported'):
        raise HTTPException(status_code=409, detail='该模型已在队列中或已下载')
    candidate.status = 'queued'
    candidate.error = ''
    db.commit()
    try:
        task = download_candidate_task.delay(candidate.id)
    except Exception as exc:
        candidate.status = 'failed'
        candidate.error = '任务队列不可用'
        db.commit()
        raise HTTPException(status_code=503, detail='任务队列不可用') from exc
    return {'candidate_id': candidate.id, 'task_id': task.id, 'status': 'queued'}
