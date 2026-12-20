"""SSH adapter for the explicitly requested legacy vLLM service switch."""

import json
import shlex
from pathlib import Path

import paramiko

from app.remote.integration import load_remote_config

REMOTE_SCRIPT = '/opt/benchmark/manage_vllm_service.py'
LOCAL_SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'manage_vllm_service.py'


def run_service_command(command: str, path: str = '', progress=None) -> dict:
    cfg = load_remote_config()
    if not cfg.get('enabled') or cfg.get('driver_type') != 'ssh':
        raise RuntimeError('legacy SSH 未启用')
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(cfg['ssh_host'], port=cfg['ssh_port'], username=cfg['ssh_username'],
                       password=cfg['ssh_password'], timeout=12, auth_timeout=12)
        sftp = client.open_sftp()
        try:
            sftp.put(str(LOCAL_SCRIPT), REMOTE_SCRIPT)
        finally:
            sftp.close()
        args = [shlex.quote(cfg['ssh_python_path']), shlex.quote(REMOTE_SCRIPT), shlex.quote(command)]
        if path:
            args.append(shlex.quote(path))
        _, stdout, stderr = client.exec_command(' '.join(args), timeout=900)
        last = {}
        for raw in stdout:
            line = raw.strip()
            if line.startswith('WQBENCH_SWITCH '):
                event = json.loads(line.split(' ', 1)[1])
                last = event
                if progress:
                    progress(event)
        exit_code = stdout.channel.recv_exit_status()
        if exit_code:
            detail = stderr.read().decode('utf-8', 'replace').splitlines()
            raise RuntimeError((detail[-1] if detail else last.get('message') or '模型服务切换失败')[:1000])
        return last
    finally:
        client.close()
