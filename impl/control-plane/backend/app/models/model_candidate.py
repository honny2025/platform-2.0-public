from sqlalchemy import Boolean, Column, DateTime, Integer, BigInteger, String, Text, JSON, UniqueConstraint
from sqlalchemy.sql import func

from app.db.base import Base


class ModelCandidate(Base):
    __tablename__ = 'model_candidates'
    __table_args__ = (UniqueConstraint('source', 'repo_id', name='uq_candidate_source_repo'),)

    id = Column(Integer, primary_key=True)
    source = Column(String(40), nullable=False)
    repo_id = Column(String(255), nullable=False)
    name = Column(String(255), nullable=False)
    task = Column(String(100), default='')
    license = Column(String(100), default='')
    file_size = Column(BigInteger, default=0)
    downloads = Column(Integer, default=0)
    gated = Column(Boolean, default=False)
    url = Column(Text, default='')
    last_modified = Column(String(60), default='')
    status = Column(String(30), default='discovered')
    downloaded_path = Column(Text, default='')
    error = Column(Text, default='')
    metadata_json = Column(JSON, default={})
    discovered_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
