from pydantic import BaseModel, Field
from typing import Optional, List, Any, Dict
from datetime import datetime
from enum import Enum


class ModelTypeEnum(str, Enum):
    LLM = "LLM"
    VLM = "VLM"
    OCR = "OCR"
    OBJECT_DETECTION = "ObjectDetection"
    CLASSIFICATION = "Classification"
    OTHER = "Other"


class ModelStatusEnum(str, Enum):
    READY = "Ready"
    PENDING = "Pending"
    LOADED = "Loaded"
    ERROR = "Error"


class ModelBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    model_type: ModelTypeEnum
    vendor: str = Field(default="", max_length=100)
    params: str = Field(default="", max_length=50)
    precision: str = Field(default="FP16", max_length=50)
    quantization: str = Field(default="none", max_length=50)
    path: str = Field(..., min_length=1)
    engine: str = Field(default="vllm", max_length=50)
    license: str = Field(default="", max_length=100)
    revision: str = Field(default="main", max_length=100)
    priority: str = Field(default="P1", pattern="^(P0|P1|P2|Baseline)$")
    description: str = Field(default="")


class ModelCreate(ModelBase):
    pass


class ModelUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    model_type: Optional[ModelTypeEnum] = None
    vendor: Optional[str] = Field(None, max_length=100)
    params: Optional[str] = Field(None, max_length=50)
    precision: Optional[str] = Field(None, max_length=50)
    quantization: Optional[str] = Field(None, max_length=50)
    path: Optional[str] = Field(None, min_length=1)
    engine: Optional[str] = Field(None, max_length=50)
    license: Optional[str] = Field(None, max_length=100)
    revision: Optional[str] = Field(None, max_length=100)
    priority: Optional[str] = Field(None, pattern="^(P0|P1|P2|Baseline)$")
    status: Optional[ModelStatusEnum] = None
    loaded_vram_gb: Optional[float] = Field(None, ge=0)
    description: Optional[str] = None


class ModelResponse(ModelBase):
    id: int
    status: ModelStatusEnum
    loaded_vram_gb: float
    created_at: datetime
    updated_at: datetime
    metadata_json: Dict[str, Any] = Field(default_factory=dict)

    class Config:
        from_attributes = True


class ModelListResponse(BaseModel):
    items: List[ModelResponse]
    total: int
    page: int
    page_size: int
