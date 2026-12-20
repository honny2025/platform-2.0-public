import os
from pydantic_settings import BaseSettings
from typing import List, Optional


# 数据库口令不再硬编码：由环境变量注入，缺省值仅用于本机开发。
_DB_USER = os.getenv("WQBENCH_DB_USER", "wqbench")
_DB_PASSWORD = os.getenv("WQBENCH_DB_PASSWORD", os.getenv("POSTGRES_PASSWORD", ""))
_DB_NAME = os.getenv("WQBENCH_DB_NAME", "wqbench")


class Settings(BaseSettings):
    # 应用配置
    APP_NAME: str = "WQ-Bench"
    APP_VERSION: str = "2.0.0"
    DEBUG: bool = False
    API_V1_STR: str = "/api/v1"
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8010

    # 数据库配置 (专用 5433 端口)
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL",
        f"postgresql://{_DB_USER}:{_DB_PASSWORD}@localhost:5433/{_DB_NAME}",
    )

    # Redis 配置
    REDIS_URL: str = "redis://localhost:6380/0"

    # Celery 配置
    CELERY_BROKER_URL: str = "redis://localhost:6380/0"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6380/1"
    CELERY_TASK_TIME_LIMIT: int = 21600       # 6 小时硬超时
    CELERY_TASK_SOFT_TIME_LIMIT: int = 19800  # 5.5 小时软超时
    CELERY_MAX_RETRIES: int = 3               # 有限重试 + 指数退避
    # GPU 锁等待（排队）策略：两条等待路径共享，等待按已重试次数指数增长并封顶
    GPU_LOCK_RETRY_BASE_SECONDS: int = 5      # 第一次重试前的等待秒数
    GPU_LOCK_RETRY_MAX_SECONDS: int = 300     # 单次等待上限秒数
    GPU_LOCK_MAX_RETRIES: int = 12            # 等待次数上限，用尽即结束排队状态

    # 安全配置
    SECRET_KEY: str = os.getenv("WQBENCH_SECRET_KEY", "")
    WQBENCH_SSH_PASSWORD: str = ""
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    # 全站 X-API-Key 鉴权；为空表示未启用（仅建议本机开发使用）
    WQBENCH_API_KEY: str = os.getenv("WQBENCH_API_KEY", "")
    # /api/v1/docs 是否对外公开，默认关闭
    WQBENCH_DOCS_PUBLIC: bool = False

    # CORS 配置
    CORS_ORIGINS: str = "http://localhost:3000,http://localhost:8080,http://localhost:5173"

    # 评测引擎配置
    BENCHMARK_ENGINE_COMMAND: Optional[str] = None
    GPU_MONITOR_INTERVAL: int = 1

    # 目标（targets）相关
    TARGET_PREFLIGHT_ON_CREATE: bool = True      # 创建实验前做目标可用性/租约预检
    TARGET_REQUEST_TIMEOUT_SECONDS: int = 20
    BENCH_REQUEST_TIMEOUT_SECONDS: int = 120
    HARDWARE_SAMPLE_INTERVAL_SECONDS: int = 10

    # 文件存储配置
    DATA_DIR: str = "./data"
    EXPORT_DIR: str = "./data/exports"
    LOG_DIR: str = "./data/logs"

    # 日志配置
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "json"

    class Config:
        env_file = ".env"
        case_sensitive = True


settings = Settings()
