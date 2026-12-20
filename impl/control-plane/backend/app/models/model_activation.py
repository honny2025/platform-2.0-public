from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.sql import func

from app.db.base import Base


class ModelActivation(Base):
    __tablename__ = 'model_activations'

    id = Column(Integer, primary_key=True)
    model_id = Column(Integer, ForeignKey('models.id'), nullable=False)
    status = Column(String(20), nullable=False, default='queued')
    message = Column(Text, default='')
    error = Column(Text, default='')
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    finished_at = Column(DateTime(timezone=True))
