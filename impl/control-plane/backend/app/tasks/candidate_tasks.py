"""Explicit user-selected ModelScope download on legacy. Never switches GPU service."""

import json
import shlex

import paramiko

from app.db.session import SessionLocal
from app.models.model import Model, ModelStatus, ModelType
from app.models.model_candidate import ModelCandidate
from app.remote.integration import load_remote_config
from app.tasks.celery_app import celery_app
from app.services.candidate_compatibility import compatibility_reason


class UnsupportedModelFormat(RuntimeError):
    pass


REMOTE_DOWNLOAD = r'''
import json, os, shutil, sys
from modelscope.hub.api import HubApi
from modelscope.hub.snapshot_download import snapshot_download
repo_id, required = sys.argv[1], int(sys.argv[2])
root = '/opt/benchmark/downloaded_models'
target = os.path.join(root, *repo_id.split('/'))
free = shutil.disk_usage(root if os.path.isdir(root) else '/').free
if free < required + 10_000_000_000:
    raise RuntimeError('legacy 磁盘剩余空间不足：需要模型大小外加 10 GB 安全余量')
remote_files = [str(item.get('Path', '')) for item in HubApi().get_model_files(repo_id)]
has_config = 'config.json' in remote_files
has_weights = any(name.endswith('.safetensors') or
                  name.endswith('.bin') and name.startswith(('pytorch_model', 'model-'))
                  for name in remote_files)
if not has_config or not has_weights:
    print('WQBENCH_UNSUPPORTED 仓库缺少根目录 config.json 或可用的 Safetensors/PyTorch 权重；当前评测器不支持 GGUF/MLX/LoRA 等格式', flush=True)
    sys.exit(2)
os.makedirs(os.path.dirname(target), exist_ok=True)
path = snapshot_download(model_id=repo_id, local_dir=target, max_workers=2)
files = os.listdir(path)
if 'config.json' not in files or not any(f.endswith(('.safetensors', '.bin')) for f in files):
    raise RuntimeError('下载完成但缺少 config.json 或权重文件')
print('WQBENCH_DOWNLOAD_RESULT ' + json.dumps({'path': path, 'weight_files': sum(f.endswith(('.safetensors', '.bin')) for f in files)}), flush=True)
'''


def run_remote_download(candidate: ModelCandidate) -> dict:
    cfg = load_remote_config()
    if not cfg.get('enabled') or cfg.get('driver_type') != 'ssh':
        raise RuntimeError('legacy SSH 尚未启用')
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(cfg['ssh_host'], port=cfg['ssh_port'], username=cfg['ssh_username'],
                       password=cfg['ssh_password'], timeout=12, auth_timeout=12)
        cmd = ('PYTHONIOENCODING=utf-8 ' + shlex.quote(cfg['ssh_python_path']) + ' -c ' + shlex.quote(REMOTE_DOWNLOAD)
               + ' ' + shlex.quote(candidate.repo_id) + ' ' + str(candidate.file_size))
        _, stdout, stderr = client.exec_command(cmd, timeout=14400, get_pty=True)
        lines = stdout.read().decode('utf-8', 'replace').splitlines()
        error = stderr.read().decode('utf-8', 'replace')
        exit_code = stdout.channel.recv_exit_status()
        if exit_code == 2:
            raise UnsupportedModelFormat('仓库缺少 config.json 或可用的 Safetensors/PyTorch 权重，当前评测器不支持该格式')
        if exit_code:
            raise RuntimeError(error[-1500:] or '\n'.join(lines[-12:])[-1500:] or 'legacy 下载命令失败')
        for line in reversed(lines):
            if line.startswith('WQBENCH_DOWNLOAD_RESULT '):
                return json.loads(line.split(' ', 1)[1])
        raise RuntimeError('下载命令未返回有效结果')
    finally:
        client.close()


@celery_app.task(name='app.tasks.candidate_tasks.download_candidate_task')
def download_candidate_task(candidate_id: int):
    db = SessionLocal()
    try:
        candidate = db.query(ModelCandidate).filter_by(id=candidate_id).first()
        if not candidate or candidate.status != 'queued':
            return
        reason = compatibility_reason(candidate.repo_id, candidate.task,
                                      (candidate.metadata_json or {}).get('tags', []))
        if reason:
            candidate.status = 'unsupported'
            candidate.error = reason
            db.commit()
            return
        candidate.status = 'downloading'
        db.commit()
        result = run_remote_download(candidate)
        path = result['path']
        model = db.query(Model).filter_by(path=path).first()
        if not model:
            kind = ('LLM' if candidate.task == 'text-generation' else
                    'VLM' if candidate.task == 'image-captioning' else
                    'OCR' if candidate.task == 'ocr' else 'Other')
            name = candidate.repo_id
            if db.query(Model.id).filter_by(name=name).first():
                name += ' (legacy)'
            model = Model(name=name, model_type=ModelType(kind), path=path,
                          vendor=candidate.repo_id.split('/')[0], params='', precision='unknown',
                          quantization='none', engine='vllm' if kind in ('LLM', 'VLM') else 'transformers',
                          license=candidate.license, priority='P2', status=ModelStatus.READY,
                          description='从 ModelScope 选择并下载到 legacy；评测前需加载对应服务。',
                          metadata_json={'source': 'modelscope', 'repo_id': candidate.repo_id,
                                         'on_309': True, 'currently_served': False})
            db.add(model)
        candidate.downloaded_path = path
        candidate.status = 'downloaded'
        candidate.error = ''
        db.commit()
        return result
    except UnsupportedModelFormat as exc:
        db.rollback()
        candidate = db.query(ModelCandidate).filter_by(id=candidate_id).first()
        if candidate:
            candidate.status = 'unsupported'
            candidate.error = str(exc)
            db.commit()
        return
    except Exception as exc:
        db.rollback()
        candidate = db.query(ModelCandidate).filter_by(id=candidate_id).first()
        if candidate:
            candidate.status = 'failed'
            candidate.error = str(exc)[-1500:]
            db.commit()
        raise
    finally:
        db.close()
