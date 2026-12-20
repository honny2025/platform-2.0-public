"""幂等数据库升级（契约 3.1）。

约定：
- 不引入 alembic；只做「缺什么补什么」的 ALTER TABLE ADD COLUMN / CREATE INDEX；
- 可重复执行，重复执行不报错、不丢数据；
- 容器启动时由 app.main 的 startup 钩子自动调用。

PostgreSQL 与 SQLite 都能跑：SQLite 不支持 ALTER COLUMN，因此放宽 NOT NULL
只在支持方言上执行，失败只记日志不阻断启动。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from app.db.base import Base
from app.db import session as db_session

# 导入模型包，保证所有表都注册进 Base.metadata（targets 等新表由 create_all 建）
import app.models  # noqa: F401

logger = logging.getLogger(__name__)

# 表 -> {新增列名: 跨方言可用的 SQL 类型}
COLUMN_UPGRADES: Dict[str, Dict[str, str]] = {
    "models": {
        "target_id": "INTEGER",
        "external_id": "VARCHAR(255)",
        "served_model_id": "VARCHAR(255)",
        "format": "VARCHAR(32)",
        "sha256": "VARCHAR(64)",
        "source": "VARCHAR(32)",
    },
    "experiments": {
        "target_id": "INTEGER",
        "target_snapshot_json": "JSON",
    },
}

# 幂等索引（IF NOT EXISTS）
INDEX_STATEMENTS = [
    "CREATE INDEX IF NOT EXISTS ix_models_target_id ON models (target_id)",
    "CREATE INDEX IF NOT EXISTS ix_models_source ON models (source)",
    "CREATE INDEX IF NOT EXISTS ix_experiments_target_id ON experiments (target_id)",
]

# 需要放宽 NOT NULL 的列：(表, 列)
RELAXED_NULLABLE = [("models", "path")]


def _table_columns(inspector: Any, table: str) -> set:
    try:
        return {col["name"] for col in inspector.get_columns(table)}
    except Exception:  # noqa: BLE001
        return set()


def run_upgrades(engine: Optional[Engine] = None) -> List[str]:
    """执行全部幂等升级，返回实际发生的变更描述列表。"""
    engine = engine or db_session.engine
    applied: List[str] = []

    # 1) 新表：create_all 保持原有行为，同时建出 targets 等新表
    Base.metadata.create_all(bind=engine)

    # 2) 补列 + 补索引
    with engine.begin() as conn:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())

        for table, columns in COLUMN_UPGRADES.items():
            if table not in tables:
                continue
            existing = _table_columns(inspector, table)
            for column, sql_type in columns.items():
                if column in existing:
                    continue
                try:
                    conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {sql_type}'))
                    applied.append(f"ADD COLUMN {table}.{column}")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Upgrade failed for %s.%s: %s", table, column, exc)
            inspector = inspect(engine)

        for statement in INDEX_STATEMENTS:
            try:
                conn.execute(text(statement))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Index upgrade failed (%s): %s", statement, exc)

        # 3) 放宽 NOT NULL（path 改为可空）
        dialect = engine.dialect.name
        for table, column in RELAXED_NULLABLE:
            if table not in tables:
                continue
            if column not in _table_columns(inspector, table):
                continue
            if dialect == "postgresql":
                statement = f'ALTER TABLE "{table}" ALTER COLUMN "{column}" DROP NOT NULL'
            elif dialect == "mysql":
                statement = f"ALTER TABLE `{table}` MODIFY `{column}` TEXT NULL"
            else:
                logger.info("Dialect %s cannot relax NOT NULL on %s.%s; skipped", dialect, table, column)
                continue
            try:
                conn.execute(text(statement))
                applied.append(f"DROP NOT NULL {table}.{column}")
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not relax NOT NULL on %s.%s: %s", table, column, exc)

    if applied:
        logger.info("Database upgrade applied: %s", ", ".join(applied))
    else:
        logger.info("Database schema already up to date")
    return applied


if __name__ == "__main__":  # pragma: no cover - 手动执行入口
    logging.basicConfig(level=logging.INFO)
    run_upgrades()
