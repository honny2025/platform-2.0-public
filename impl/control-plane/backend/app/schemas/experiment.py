from pydantic import BaseModel, Field, field_validator
from typing import Optional, List, Dict, Any
from datetime import datetime
from enum import Enum


class ExperimentStatusEnum(str, Enum):
    PENDING = "Pending"
    RUNNING = "Running"
    DONE = "Done"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


class WorkloadScenario(BaseModel):
    scenario_name: str = Field(min_length=1)
    prompt: str = Field(min_length=1)
    image_url: Optional[str] = None
    input_length: int = Field(default=512, ge=1)
    max_tokens: int = Field(default=256, ge=1)


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    gpu_memory_utilization: float = Field(default=0.9, ge=0.1, le=0.95)
    max_model_len: int = Field(default=4096, ge=128)
    tensor_parallel_size: int = Field(default=1, ge=1, le=8)
    # 契约 4：edge_cluster 目标的部署方式。None = 不指定，完全按目标配置（既有行为）；
    # 只接受 reuse / redeploy，非法值直接 422，避免被 Pydantic 静默丢弃后前端选项空转。
    deployment_mode: Optional[str] = Field(default=None, pattern="^(reuse|redeploy)$")


class ExperimentCreate(BaseModel):
    model_id: int
    target_id: int
    name: Optional[str] = None
    task_type: str = Field(default="LLM", pattern="^(LLM|VLM|CV)$")
    engine: str = Field(default="vllm")
    quantization: str = Field(default="none")
    server: ServerConfig = Field(default_factory=ServerConfig)
    concurrency_gradients: List[int] = Field(default=[1, 2, 4, 8], min_length=1, max_length=6)
    workload_scenarios: List[WorkloadScenario] = Field(min_length=1)
    batch_size: int = Field(default=1, ge=1)
    image_resolution: str = Field(default="1024x1024")
    repeat_count: int = Field(default=3, ge=1)
    warmup_count: int = Field(default=1, ge=0)

    @field_validator("concurrency_gradients")
    @classmethod
    def validate_concurrency(cls, values: List[int]) -> List[int]:
        if any(value not in (1, 2, 4, 8, 16, 32) for value in values) or len(set(values)) != len(values):
            raise ValueError("并发梯度必须从 1、2、4、8、16、32 中选择且不可重复")
        return values


class ExperimentResponse(BaseModel):
    id: str
    model_id: int
    target_id: Optional[int] = None
    name: str
    status: ExperimentStatusEnum
    task_json: Dict[str, Any]
    result_json: Optional[Dict[str, Any]] = None
    error: str
    log_text: str
    celery_task_id: Optional[str] = None
    progress: int
    progress_message: str
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    duration_seconds: Optional[float] = None

    class Config:
        from_attributes = True


class ExperimentSummary(BaseModel):
    """列表瘦身（契约 3.6）：不含 result_json / log_text，详情接口才返回全量。"""
    id: str
    model_id: int
    target_id: Optional[int] = None
    name: str
    status: ExperimentStatusEnum
    task_json: Dict[str, Any]
    error: str
    celery_task_id: Optional[str] = None
    progress: int
    progress_message: str
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    duration_seconds: Optional[float] = None

    class Config:
        from_attributes = True


class ExperimentListResponse(BaseModel):
    items: List[ExperimentSummary]
    total: int
    page: int
    page_size: int


class ExperimentProgressUpdate(BaseModel):
    progress: int = Field(ge=0, le=100)
    progress_message: str = ""
