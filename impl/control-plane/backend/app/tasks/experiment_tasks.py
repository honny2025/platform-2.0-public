from celery import Task
from datetime import datetime, timezone
import json
import time
import subprocess
import os
from pathlib import Path
import logging
from sqlalchemy import text

from app.tasks.celery_app import celery_app
from app.db.session import SessionLocal, engine
# 统一从 app.models 导入，确保所有表都注册进 Base.metadata，
# 否则 worker 进程解析 experiments.model_id -> models.id 外键时会失败
from app.models import Experiment, ExperimentStatus, HardwareSample, Model  # noqa: F401
from app.services.experiment_service import ExperimentService
from app.remote import integration as remote_integ
from app.core.config import settings

logger = logging.getLogger(__name__)
GPU_LOCK_KEY = 874204309


def run_target_benchmark(experiment_id, task_config, model, target, progress_callback):
    """用通用压测器跑 openai / edge_cluster 目标（契约 3.2 / 3.3）。"""
    from app.bench import run_benchmark
    from app.targets import get_driver
    from app.targets.secrets import resolve_secret

    secret = resolve_secret(target.secret_ref) if target.secret_ref else ""
    driver = get_driver(target, secret)
    endpoint = driver.prepare(model, task_config, progress_callback)
    # 真实测量时间窗：从压测开始到结束，只取这个窗口里的设备样本（契约 3.2 / 3.3）。
    window_start = datetime.now(timezone.utc)
    try:
        own = getattr(driver, "run_benchmark", None)
        if callable(own):
            # ssh_309 等旧链路自带执行器，沿用它自己的实现
            result = own(endpoint, task_config, progress_callback)
        else:
            result = run_benchmark(endpoint, task_config, progress_callback)
        return result
    finally:
        window_end = datetime.now(timezone.utc)
        # 采样必须在 teardown 之前：此时租约还在、服务还没被停。
        try:
            collect_target_hardware(experiment_id, driver, endpoint, window_start, window_end)
        except Exception:  # noqa: BLE001
            logger.exception("按目标采集硬件样本失败 experiment=%s", experiment_id)
        try:
            driver.teardown(endpoint, progress_callback)
        except Exception:  # noqa: BLE001
            logger.exception("teardown failed for experiment %s", experiment_id)


SAMPLE_TIME_KEYS = ("ts", "ts_iso", "sampled_at", "collected_at", "timestamp", "time", "created_at")


def _parse_sample_time(value):
    """把设备样本自带的时间解析成 naive UTC datetime；解析不了返回 None（不伪造时间）。"""
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.utcfromtimestamp(float(value))
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        parsed = None
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        if parsed is None:
            return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def collect_target_hardware(experiment_id, driver, endpoint, window_start, window_end) -> int:
    """在真实测量时间窗内按目标采集设备硬件样本并关联到实验（契约 3.2 / 3.3）。

    只用目标驱动自己的 collect_hardware（设备面指标），**绝不用宿主 CPU/GPU 顶替**；
    样本保留设备原时间与缺测值（设备没给的字段原样保留为 null）。返回入库条数。
    """
    collect = getattr(driver, "collect_hardware", None)
    if not callable(collect):
        logger.info(
            "目标驱动 %s 不支持按目标采样，跳过（不用宿主指标代替）",
            getattr(driver, "kind", "?"),
        )
        return 0
    try:
        rows = collect(endpoint, window_start.isoformat(), window_end.isoformat())
    except Exception:  # noqa: BLE001
        logger.exception("按目标采集硬件样本失败 experiment=%s", experiment_id)
        return 0
    if not isinstance(rows, list) or not rows:
        logger.warning(
            "测量窗 %s ~ %s 内设备没有返回硬件样本 experiment=%s",
            window_start, window_end, experiment_id,
        )
        return 0
    db = SessionLocal()
    stored = 0
    try:
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_ts = None
            for key in SAMPLE_TIME_KEYS:
                if row.get(key) not in (None, ""):
                    raw_ts = row.get(key)
                    break
            sampled_at = _parse_sample_time(raw_ts)
            payload = dict(row)
            if sampled_at is None:
                # 设备没给可解析的时间：原样保留并标注来源，不拿「现在」冒充设备时间。
                sampled_at = window_end.astimezone(timezone.utc).replace(tzinfo=None)
                payload["sampled_at_source"] = "window_end"
            db.add(HardwareSample(
                experiment_id=experiment_id,
                sampled_at=sampled_at,
                payload_json=payload,
            ))
            stored += 1
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("写入实验硬件样本失败 experiment=%s", experiment_id)
        return 0
    finally:
        db.close()
    logger.info("实验 %s 按目标采集到 %d 条设备硬件样本", experiment_id, stored)
    return stored


def _experiment_not_pending(experiment_id: str) -> bool:
    """取消后的实验不再重试：排队状态之外一律跳过。"""
    db = SessionLocal()
    try:
        row = db.query(Experiment.status).filter(Experiment.id == experiment_id).first()
    except Exception:
        logger.exception("读取实验 %s 状态失败", experiment_id)
        return False
    finally:
        db.close()
    return row is None or row[0] != ExperimentStatus.PENDING


def record_experiment_failure(db, experiment_id: str, error: Exception) -> bool:
    """Persist the failed state even if an earlier write broke the transaction.

    只改仍在执行的记录（PENDING / RUNNING）：终态一律不动并返回 False，
    避免旧 worker 把回调已完成的实验改判成 FAILED。返回是否真的写了失败。
    """
    db.rollback()
    experiment = db.query(Experiment).filter(Experiment.id == experiment_id).first()
    if not experiment or experiment.status not in (ExperimentStatus.PENDING, ExperimentStatus.RUNNING):
        logger.info(
            "实验 %s 已不在执行中（status=%s），跳过失败写入",
            experiment_id, getattr(experiment, "status", None),
        )
        return False
    message = str(error)
    experiment.status = ExperimentStatus.FAILED
    experiment.error = message
    experiment.finished_at = datetime.utcnow()
    experiment.progress = 0
    experiment.progress_message = f"Experiment failed: {message}"[:500]
    db.commit()
    return True


def acquire_gpu_lock():
    """Hold one PostgreSQL session lock while a GPU benchmark is running."""
    if engine.dialect.name != "postgresql":
        return None
    connection = engine.connect()
    try:
        acquired = connection.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": GPU_LOCK_KEY}
        ).scalar()
        connection.commit()
        if acquired:
            return connection
    except Exception:
        connection.close()
        raise
    connection.close()
    return False


def release_gpu_lock(connection):
    if connection:
        try:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": GPU_LOCK_KEY})
            connection.commit()
        finally:
            connection.close()


def _int_setting(name: str, default: int) -> int:
    value = getattr(settings, name, None)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def gpu_lock_retry_policy():
    """两条 GPU 锁等待路径共享的重试策略（契约 3.6：有限次 + 指数退避）。"""
    base = max(1, _int_setting("GPU_LOCK_RETRY_BASE_SECONDS", 5))
    cap = max(base, _int_setting("GPU_LOCK_RETRY_MAX_SECONDS", 300))
    limit = max(0, _int_setting("GPU_LOCK_MAX_RETRIES", 12))
    return base, cap, limit


def gpu_lock_retry_options(task):
    """按已重试次数算等待时长；次数用尽返回 None，由调用方结束排队状态。"""
    base, cap, limit = gpu_lock_retry_policy()
    try:
        attempt = int(getattr(task.request, "retries", 0) or 0)
    except (AttributeError, TypeError, ValueError):
        attempt = 0
    if attempt >= limit:
        return None
    return {"countdown": min(cap, base * (2 ** attempt)), "max_retries": limit}


def end_gpu_wait(experiment_id: str, reason: str) -> bool:
    """GPU 锁等待次数用尽：把实验移出排队状态，不再无限重试（契约 3.6）。"""
    db = SessionLocal()
    try:
        return record_experiment_failure(db, experiment_id, RuntimeError(reason))
    except Exception:  # noqa: BLE001
        logger.exception("写入 GPU 等待耗尽状态失败 experiment=%s", experiment_id)
        return False
    finally:
        db.close()


class ExperimentTask(Task):
    """自定义任务基类，用于更新实验进度"""
    
    def update_progress(self, experiment_id: str, progress: int, message: str):
        """更新实验进度"""
        db = SessionLocal()
        try:
            experiment = db.query(Experiment).filter(Experiment.id == experiment_id).first()
            if experiment and experiment.status == ExperimentStatus.RUNNING:
                experiment.progress = progress
                experiment.progress_message = message
                db.commit()
        except Exception as e:
            logger.error(f"Failed to update progress: {e}")
        finally:
            db.close()


@celery_app.task(base=ExperimentTask, bind=True, name="app.tasks.experiment_tasks.run_experiment_task")
def run_experiment_task(self, experiment_id: str):
    """执行评测任务"""
    if _experiment_not_pending(experiment_id):
        logger.info("Experiment %s 已不在排队状态（可能已取消），跳过执行", experiment_id)
        return

    try:
        gpu_lock = acquire_gpu_lock()
    except Exception as exc:
        logger.exception("Could not acquire GPU lock for %s", experiment_id)
        options = gpu_lock_retry_options(self)
        if options is None:
            end_gpu_wait(experiment_id, f"GPU 锁不可用且等待次数用尽：{exc}")
            return
        raise self.retry(exc=exc, **options)
    if gpu_lock is False:
        logger.info("GPU slot busy; requeueing experiment %s", experiment_id)
        options = gpu_lock_retry_options(self)
        if options is None:
            end_gpu_wait(experiment_id, "GPU 槽位持续被占用，等待次数用尽")
            return
        raise self.retry(**options)
    db = SessionLocal()
    
    try:
        # 获取实验记录
        experiment = db.query(Experiment).filter(Experiment.id == experiment_id).first()
        if not experiment:
            logger.error(f"Experiment {experiment_id} not found")
            return
        
        # Celery 重投或旧版双派发也只能有一个执行者认领任务。
        claimed = db.query(Experiment).filter(
            Experiment.id == experiment_id,
            Experiment.status == ExperimentStatus.PENDING,
        ).update({
            Experiment.status: ExperimentStatus.RUNNING,
            Experiment.started_at: datetime.utcnow(),
            Experiment.progress: 0,
            Experiment.progress_message: "Starting experiment...",
        }, synchronize_session=False)
        db.commit()
        if not claimed:
            logger.info("Experiment %s already claimed or finished", experiment_id)
            return
        db.refresh(experiment)
        
        self.update_progress(experiment_id, 10, "Preparing task configuration...")
        
        # 获取任务配置
        task_config = experiment.task_json
        
        # 生成 task.json 文件
        task_file_path = Path(settings.EXPORT_DIR) / f"{experiment_id}_task.json"
        task_file_path.parent.mkdir(parents=True, exist_ok=True)
        
        with open(task_file_path, 'w', encoding='utf-8') as f:
            json.dump(task_config, f, ensure_ascii=False, indent=2)
        
        self.update_progress(experiment_id, 20, "Task configuration saved...")
        
        # 选了 openai / edge_cluster 目标就走通用压测器（契约 3.2 / 3.3）
        target = None
        if experiment.target_id:
            from app.models.target import Target
            target = db.query(Target).filter(Target.id == experiment.target_id).first()
        if target is not None and str(target.kind) in ("openai", "edge_cluster", "ssh_309"):
            self.update_progress(experiment_id, 25, f"使用评测目标 {target.name}（{target.kind}）...")
            model_row = db.query(Model).filter(Model.id == experiment.model_id).first()
            result = run_target_benchmark(
                experiment_id, task_config, model_row, target,
                lambda value, message: self.update_progress(experiment_id, value, message),
            )
            is_valid, error_message = ExperimentService.validate_result(result, task_config)
            if not is_valid:
                raise ValueError(error_message)
            result_file_path = Path(settings.EXPORT_DIR) / f"{experiment_id}_result_full_benchmark.json"
            result_file_path.parent.mkdir(parents=True, exist_ok=True)
            with open(result_file_path, 'w', encoding='utf-8') as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
            db.refresh(experiment)
            if experiment.status == ExperimentStatus.CANCELLED:
                logger.info("Experiment %s was cancelled before completion", experiment_id)
                return
            experiment.status = ExperimentStatus.DONE
            experiment.result_json = result
            experiment.finished_at = datetime.utcnow()
            experiment.progress = 100
            experiment.progress_message = "Experiment completed successfully"
            experiment.error = ""
            db.commit()
            logger.info("Experiment %s completed via target %s", experiment_id, target.kind)
            return

        # 远程评测模式优先：任务转发至另一台 GPU 服务器
        remote_cfg = remote_integ.load_remote_config()
        if remote_cfg.get("enabled"):
            self.update_progress(experiment_id, 15, "检测到远程评测模式，转发任务至 GPU 服务器...")
            try:
                result = remote_integ.run_remote_experiment(
                    experiment_id, remote_cfg,
                    update_progress=self.update_progress, db=db
                )
            except Exception as remote_err:  # noqa: BLE001
                if remote_cfg.get("fallback_to_simulation"):
                    self.update_progress(
                        experiment_id, 30,
                        f"远程不可用，回退本地模拟引擎: {remote_err}"
                    )
                    result = ExperimentService.run_simulation_engine(
                        experiment_id=experiment_id,
                        task_config=task_config,
                        progress_callback=lambda p, m: self.update_progress(experiment_id, p, m)
                    )
                else:
                    raise
            db.refresh(experiment)
            if experiment.status in (ExperimentStatus.DONE, ExperimentStatus.CANCELLED, ExperimentStatus.FAILED):
                # push 回调已经写入终态：worker 幂等跳过，不重复 finalize，也不改判失败。
                logger.info(
                    "Experiment %s 已由回调写入终态 %s，worker 幂等跳过",
                    experiment_id, experiment.status,
                )
                return
            is_valid, error_message = ExperimentService.validate_result(result, task_config)
            if not is_valid:
                raise ValueError(error_message)
            source = result.get("result_source", "remote_gpu")
            remote_integ.finalize_experiment(db, experiment_id, result,
                log="模拟评测完成（非真实 GPU 数据）" if source == "simulation" else "远程 GPU 服务器评测完成")
            logger.info(f"Experiment {experiment_id} completed via remote benchmark")
            return

        # 检查是否配置了评测引擎
        engine_command = settings.BENCHMARK_ENGINE_COMMAND
        
        if engine_command:
            # 使用真实评测引擎
            self.update_progress(experiment_id, 30, "Starting real benchmark engine...")
            result = ExperimentService.run_real_engine(
                experiment_id=experiment_id,
                task_config=task_config,
                task_file_path=str(task_file_path),
                progress_callback=lambda p, m: self.update_progress(experiment_id, p, m)
            )
        else:
            # 使用模拟引擎（开发模式）
            self.update_progress(experiment_id, 30, "Using simulation engine (dev mode)...")
            result = ExperimentService.run_simulation_engine(
                experiment_id=experiment_id,
                task_config=task_config,
                progress_callback=lambda p, m: self.update_progress(experiment_id, p, m)
            )
        
        self.update_progress(experiment_id, 90, "Validating results...")
        
        # 验证结果
        is_valid, error_message = ExperimentService.validate_result(result, task_config)
        
        if not is_valid:
            raise ValueError(error_message)
        
        # 保存结果
        result_file_path = Path(settings.EXPORT_DIR) / f"{experiment_id}_result_full_benchmark.json"
        with open(result_file_path, 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        
        # 更新数据库
        db.refresh(experiment)
        if experiment.status == ExperimentStatus.CANCELLED:
            logger.info("Experiment %s was cancelled before completion", experiment_id)
            return
        experiment.status = ExperimentStatus.DONE
        experiment.result_json = result
        experiment.finished_at = datetime.utcnow()
        experiment.progress = 100
        experiment.progress_message = "Experiment completed successfully"
        experiment.error = ""
        db.commit()
        
        logger.info(f"Experiment {experiment_id} completed successfully")
        
    except Exception as e:
        logger.error(f"Experiment {experiment_id} failed: {str(e)}", exc_info=True)
        if record_experiment_failure(db, experiment_id, e):
            raise
        # 记录已是终态（例如 push 回调已写入 DONE）：不再改判，也不再把任务标成失败。
        logger.info("Experiment %s 已处于终态，worker 不再改判失败", experiment_id)
    
    finally:
        db.close()
        release_gpu_lock(gpu_lock)


@celery_app.task
def cleanup_old_experiments():
    """清理旧的实验数据（可选的定时任务）"""
    db = SessionLocal()
    try:
        # 这里可以实现清理逻辑，比如删除30天前的失败实验
        logger.info("Running cleanup task...")
        # TODO: 实现清理逻辑
    except Exception as e:
        logger.error(f"Cleanup task failed: {e}")
    finally:
        db.close()


@celery_app.task
def sample_hardware_metrics(experiment_id: str):
    """采集硬件指标"""
    db = SessionLocal()
    try:
        from app.api.v1.endpoints.hardware import get_gpu_status
        import psutil
        
        hardware_data = {
            "gpu": get_gpu_status(),
            "cpu_util_pct": psutil.cpu_percent(interval=0.1),
            "ram_used_gb": round(psutil.virtual_memory().used / 1024**3, 2)
        }
        
        sample = HardwareSample(
            experiment_id=experiment_id,
            payload_json=hardware_data
        )
        db.add(sample)
        db.commit()
        
    except Exception as e:
        logger.error(f"Failed to sample hardware metrics: {e}")
    finally:
        db.close()
