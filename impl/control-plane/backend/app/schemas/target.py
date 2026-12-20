from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class TargetKind(str, Enum):
    EDGE_CLUSTER = "edge_cluster"
    OPENAI = "openai"
    SSH_309 = "ssh_309"


class TargetCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    kind: TargetKind
    enabled: bool = True
    config_json: Dict[str, Any] = Field(default_factory=dict)
    # secret_ref：指向 backend/.secrets.json 的键名，或环境变量名
    secret_ref: str = ""
    # 写入用的明文密钥；只写字段，响应里绝不回显
    secret_value: Optional[str] = Field(default=None, exclude=True)


class TargetUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    enabled: Optional[bool] = None
    config_json: Optional[Dict[str, Any]] = None
    secret_ref: Optional[str] = None
    secret_value: Optional[str] = Field(default=None, exclude=True)


class TargetResponse(BaseModel):
    id: int
    name: str
    kind: str
    enabled: bool
    config_json: Dict[str, Any] = Field(default_factory=dict)
    secret_ref: str = ""
    secret_set: bool = False
    secret_masked: str = ""

    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class TargetListResponse(BaseModel):
    items: List[TargetResponse]
    total: int


class TargetTestResponse(BaseModel):
    ok: bool
    message: str
    kind: str = ""
