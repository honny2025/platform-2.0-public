from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from typing import List, Dict, Any
import psutil
import subprocess
import shutil

from app.db.session import get_db

router = APIRouter()


def get_gpu_status() -> Dict[str, Any]:
    """获取 GPU 状态"""
    result = {
        "gpu_count": 0,
        "gpus": [],
        "source": "unavailable"
    }
    
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return result
    
    try:
        cmd = [
            nvidia_smi,
            "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,power.draw,temperature.gpu",
            "--format=csv,noheader,nounits"
        ]
        output = subprocess.check_output(cmd, text=True, timeout=5)
        
        for line in output.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 7:
                result["gpus"].append({
                    "index": int(parts[0]),
                    "name": parts[1],
                    "util_pct": float(parts[2]),
                    "vram_used_gb": round(float(parts[3]) / 1024, 2),
                    "vram_total_gb": round(float(parts[4]) / 1024, 2),
                    "power_w": float(parts[5]),
                    "temp_c": float(parts[6])
                })
        
        result["gpu_count"] = len(result["gpus"])
        result["source"] = "nvidia-smi"
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    
    return result


@router.get("/status")
def get_hardware_status():
    """获取当前硬件状态"""
    gpu_status = get_gpu_status()
    
    return {
        "timestamp": psutil.boot_time(),
        "cpu": {
            "util_pct": psutil.cpu_percent(interval=0.1),
            "cores": psutil.cpu_count(),
            "freq_mhz": psutil.cpu_freq().current if psutil.cpu_freq() else None
        },
        "memory": {
            "total_gb": round(psutil.virtual_memory().total / 1024**3, 2),
            "used_gb": round(psutil.virtual_memory().used / 1024**3, 2),
            "util_pct": psutil.virtual_memory().percent
        },
        "gpu": gpu_status
    }


@router.get("/experiments/{experiment_id}/hardware-samples")
def get_experiment_hardware_samples(
    experiment_id: str,
    db: Session = Depends(get_db)
):
    """获取实验的硬件采样数据"""
    from app.models.hardware_sample import HardwareSample
    
    samples = db.query(HardwareSample)\
        .filter(HardwareSample.experiment_id == experiment_id)\
        .order_by(HardwareSample.sampled_at)\
        .all()
    
    return {
        "experiment_id": experiment_id,
        "sample_count": len(samples),
        "samples": [
            {
                "sampled_at": sample.sampled_at,
                "data": sample.payload_json
            }
            for sample in samples
        ]
    }
