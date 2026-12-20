"""评测目标（targets）——契约 3.1 的目标登记表。

kind 允许值: edge_cluster | openai | ssh_309
config_json 只存非敏感配置；密钥一律走 secret_ref（backend/.secrets.json 的键名或环境变量名）。
"""

from sqlalchemy import Boolean, Column, DateTime, Integer, JSON, String
from sqlalchemy.sql import func

from app.db.base import Base

TARGET_KINDS = ("edge_cluster", "openai", "ssh_309")


class Target(Base):
    __tablename__ = "targets"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False, unique=True, index=True)
    kind = Column(String(32), nullable=False, index=True)
    enabled = Column(Boolean, default=True, nullable=False)
    config_json = Column(JSON, default=dict, nullable=False)
    secret_ref = Column(String(255), default="", nullable=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    def __repr__(self):
        return f"<Target(id={self.id}, name='{self.name}', kind={self.kind})>"
