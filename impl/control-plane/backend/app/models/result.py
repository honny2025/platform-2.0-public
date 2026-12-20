from sqlalchemy import Column, String, Integer, ForeignKey, DateTime, Text, Boolean
from sqlalchemy.sql import func
from app.db.base import Base


class ExperimentResult(Base):
    __tablename__ = "experiment_results"
    
    id = Column(Integer, primary_key=True, index=True)
    experiment_id = Column(String(50), ForeignKey("experiments.id", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    result_path = Column(Text, nullable=False)  # 结果文件路径
    valid = Column(Boolean, default=True, nullable=False)  # 是否通过协议校验
    imported_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    
    def __repr__(self):
        return f"<ExperimentResult(experiment_id='{self.experiment_id}', valid={self.valid})>"
