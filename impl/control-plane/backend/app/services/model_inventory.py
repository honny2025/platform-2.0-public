"""Read-only inventory of actual model weights on the legacy host."""

import json
import shlex

import paramiko

from app.remote.integration import load_remote_config


REMOTE_SCAN = r'''
import json, os, re, shutil, urllib.request
roots = ['/root/.cache/modelscope/models', '/root/.cache/huggingface/hub',
         '/opt/benchmark/downloaded_models', '/home', '/opt',
         '/mnt/models']
skip = {'.git', 'node_modules', 'site-packages', 'datasets', 'training_data',
        'logs', '.venv', 'venv', '__pycache__'}
items = []
for root in roots:
    if not os.path.isdir(root):
        continue
    for path, dirs, files in os.walk(root):
        depth = path[len(root):].strip('/').count('/') + 1
        dirs[:] = [d for d in dirs if d not in skip]
        if depth > 11:
            dirs[:] = []
            continue
        if 'config.json' not in files:
            continue
        weights = [f for f in files if (f.endswith('.safetensors') or f.startswith('pytorch_model') and f.endswith('.bin'))
                   and not f.startswith(('training_args', 'optimizer', 'diffusion_'))]
        if not weights:
            continue
        try:
            config = json.load(open(os.path.join(path, 'config.json')))
        except (OSError, ValueError):
            continue
        index = next((f for f in files if f.endswith(('.safetensors.index.json', '.bin.index.json'))), None)
        missing = []
        if index:
            try:
                expected = set(json.load(open(os.path.join(path, index))).get('weight_map', {}).values())
                missing = sorted(expected - set(files))
            except (OSError, ValueError):
                missing = ['invalid weight index']
        else:
            for f in weights:
                m = re.search(r'-(\d+)-of-(\d+)\.safetensors$', f)
                if m and len([w for w in weights if re.search(r'-\d+-of-'+m.group(2)+r'\.safetensors$', w)]) < int(m.group(2)):
                    missing = ['incomplete shards']
                    break
        arch = (config.get('architectures') or [''])[0]
        model_type = str(config.get('model_type', ''))
        kind = ('ObjectDetection' if 'ObjectDetection' in arch else
                'OCR' if 'ocr' in model_type.lower() else
                'VLM' if any(x in (arch + model_type).lower() for x in ('conditionalgeneration', 'vl', 'vision', 'multi')) and model_type not in ('t5', 'whisper') else
                'LLM' if 'CausalLM' in arch else 'Other')
        name = path.rstrip('/').split('/')[-1]
        if name in ('master', 'main'):
            name = path.rstrip('/').split('/')[-3].replace('qwen--', '')
        items.append(dict(path=path, name=name, model_type=kind, architecture=arch,
                          precision=str(config.get('torch_dtype', 'unknown')).replace('torch.', '').upper(),
                          quantization=str((config.get('quantization_config') or {}).get('quant_method', 'none')).lower(),
                          complete=not missing, missing=missing[:5], weight_files=len(weights)))
        dirs[:] = []
try:
    body = json.load(urllib.request.urlopen('http://127.0.0.1:8000/v1/models', timeout=3))
    served = [m['id'] for m in body.get('data', [])]
except Exception:
    served = []
print(json.dumps({'items': items, 'served_ids': served,
                  'free_bytes': shutil.disk_usage('/').free}, ensure_ascii=False))
'''


def scan_remote_models() -> dict:
    cfg = load_remote_config()
    if not cfg.get('enabled') or cfg.get('driver_type') != 'ssh':
        raise RuntimeError('legacy SSH 尚未启用')
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(cfg['ssh_host'], port=cfg['ssh_port'], username=cfg['ssh_username'],
                       password=cfg['ssh_password'], timeout=12, auth_timeout=12)
        _, stdout, stderr = client.exec_command('python3 -c ' + shlex.quote(REMOTE_SCAN), timeout=120)
        raw = stdout.read().decode('utf-8', 'replace')
        exit_code = stdout.channel.recv_exit_status()
        if exit_code:
            raise RuntimeError('legacy 模型扫描失败: ' + stderr.read().decode('utf-8', 'replace')[-500:])
        return json.loads(raw)
    finally:
        client.close()
