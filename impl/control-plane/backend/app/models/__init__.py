"""SQLAlchemy ORM 模型统一注册入口。

任何进程（FastAPI / Celery worker / Celery beat）只要导入本包，
所有表都会注册进 Base.metadata，避免跨表外键无法解析的问题
（例如 experiments.model_id -> models.id）。
"""

from app.models.model import Model, ModelType, ModelStatus
from app.models.target import Target
from app.models.experiment import Experiment, ExperimentStatus
from app.models.result import ExperimentResult
from app.models.hardware_sample import HardwareSample
from app.models.model_candidate import ModelCandidate
from app.models.model_activation import ModelActivation

__all__ = [
    "Model",
    "Target",
    "ModelType",
    "ModelStatus",
    "Experiment",
    "ExperimentStatus",
    "ExperimentResult",
    "HardwareSample",
    "ModelCandidate",
    "ModelActivation",
]
