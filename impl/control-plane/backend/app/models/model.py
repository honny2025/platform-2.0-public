from sqlalchemy import Column, String, Integer, Float, DateTime, Text, JSON, ForeignKey, Enum as SQLEnum
from sqlalchemy.sql import func
from app.db.base import Base
import enum


class ModelType(str, enum.Enum):
    LLM = "LLM"
    VLM = "VLM"
    OCR = "OCR"
    OBJECT_DETECTION = "ObjectDetection"
    CLASSIFICATION = "Classification"
    OTHER = "Other"


class ModelStatus(str, enum.Enum):
    READY = "Ready"
    PENDING = "Pending"
    LOADED = "Loaded"
    ERROR = "Error"


class Model(Base):
    __tablename__ = "models"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False, unique=True, index=True)
    model_type = Column(SQLEnum(ModelType), nullable=False, index=True)
    vendor = Column(String(100), default="")
    params = Column(String(50), default="")
    precision = Column(String(20), default="FP16")
    quantization = Column(String(20), default="none")
    path = Column(Text, nullable=True)  # 物理路径（远端磁盘路径；edge_cluster 目标下可为空）

    # 目标与资产溯源字段（契约 3.1）
    target_id = Column(Integer, ForeignKey("targets.id", ondelete="SET NULL"), nullable=True, index=True)
    external_id = Column(String(255), default="", nullable=True)
    served_model_id = Column(String(255), default="", nullable=True)
    format = Column(String(32), default="", nullable=True)
    sha256 = Column(String(64), default="", nullable=True)
    # source ∈ local | edge_cluster | ssh_309 | manual
    source = Column(String(32), default="manual", nullable=True, index=True)
    engine = Column(String(50), default="vllm")
    license = Column(String(100), default="")
    revision = Column(String(50), default="main")
    description = Column(Text, default="")
    
    # 扩展字段
    priority = Column(String(20), default="P1")
    status = Column(SQLEnum(ModelStatus), default=ModelStatus.READY, index=True)
    loaded_vram_gb = Column(Float, default=0.0)
    # Provenance and remote-availability flags used by the model switcher.
    metadata_json = Column(JSON, default=dict)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<Model(name='{self.name}', type='{self.model_type}', status='{self.status}')>"
