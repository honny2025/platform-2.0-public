from sqlalchemy import Column, String, Integer, ForeignKey, DateTime, Text, JSON, Enum as SQLEnum
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.db.base import Base
import enum


class ExperimentStatus(str, enum.Enum):
    PENDING = "Pending"
    RUNNING = "Running"
    DONE = "Done"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


class Experiment(Base):
    __tablename__ = "experiments"
    
    id = Column(String(50), primary_key=True, index=True)  # EXP-20260912-123456-ABC123
    model_id = Column(Integer, ForeignKey("models.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    status = Column(SQLEnum(ExperimentStatus, name="experimentstatus"), default=ExperimentStatus.PENDING, nullable=False, index=True)
    
    # 任务配置快照
    task_json = Column(JSON, nullable=False)

    # 目标快照（契约 3.1 / 3.5）
    target_id = Column(Integer, ForeignKey("targets.id", ondelete="SET NULL"), nullable=True, index=True)
    target_snapshot_json = Column(JSON, nullable=True)
    
    # 结果数据
    result_json = Column(JSON, nullable=True)
    
    # 错误信息
    error = Column(Text, default="")
    
    # 运行日志
    log_text = Column(Text, default="")
    
    # Celery 任务 ID
    celery_task_id = Column(String(100), nullable=True, index=True)
    
    # 进度信息
    progress = Column(Integer, default=0)  # 0-100
    progress_message = Column(String(500), default="")
    
    # 时间戳
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    
    # 关系
    model = relationship("Model", lazy="joined")
    
    def __repr__(self):
        return f"<Experiment(id='{self.id}', status={self.status})>"
    
    @property
    def duration_seconds(self):
        """计算任务执行时长（秒）"""
        if self.started_at and self.finished_at:
            return (self.finished_at - self.started_at).total_seconds()
        return None
