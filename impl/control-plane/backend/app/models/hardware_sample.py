from sqlalchemy import Column, String, Integer, ForeignKey, DateTime, JSON
from sqlalchemy.sql import func
from app.db.base import Base


class HardwareSample(Base):
    """硬件监控采样数据（时序数据）"""
    __tablename__ = "hardware_samples"
    
    id = Column(Integer, primary_key=True, index=True)
    experiment_id = Column(String(50), ForeignKey("experiments.id", ondelete="CASCADE"), nullable=False, index=True)
    sampled_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    
    # 硬件状态快照（JSON 格式）
    payload_json = Column(JSON, nullable=False)
    # 结构示例：
    # {
    #   "gpu_count": 1,
    #   "gpus": [
    #     {
    #       "index": 0,
    #       "name": "NVIDIA RTX 4090",
    #       "util_pct": 95.2,
    #       "vram_used_gb": 22.5,
    #       "vram_total_gb": 24.0,
    #       "power_w": 350.5,
    #       "temp_c": 75.0
    #     }
    #   ],
    #   "cpu_util_pct": 45.2,
    #   "ram_used_gb": 32.5
    # }
    
    def __repr__(self):
        return f"<HardwareSample(experiment_id='{self.experiment_id}', sampled_at={self.sampled_at})>"
