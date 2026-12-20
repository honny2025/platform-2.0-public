from celery import Celery
from app.core.config import settings

# 创建 Celery 应用
celery_app = Celery(
    "wqbench",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=["app.tasks.experiment_tasks", "app.tasks.candidate_tasks", "app.tasks.model_activation"]
)

# Celery 配置
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=86400,  # 24小时超时
    worker_prefetch_multiplier=1,  # 一次只取一个任务
    worker_max_tasks_per_child=50,  # 每个worker最多执行50个任务后重启
)

# 定时任务配置
celery_app.conf.beat_schedule = {
    "cleanup-old-experiments": {
        "task": "app.tasks.experiment_tasks.cleanup_old_experiments",
        "schedule": 86400.0,  # 每天执行一次
    },
}
