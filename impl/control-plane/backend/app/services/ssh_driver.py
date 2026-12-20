# ssh_driver.py (运行在组员 A 的私人电脑后端)
import paramiko
import json
import os
import logging
import shlex
from pathlib import Path

logger = logging.getLogger(__name__)


def parse_progress_line(raw_line):
    line = (raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else str(raw_line)).strip()
    if not line.startswith("WQBENCH_PROGRESS "):
        return None
    try:
        event = json.loads(line.removeprefix("WQBENCH_PROGRESS "))
        return max(50, min(84, int(event["progress"]))), str(event["message"])[:450]
    except (ValueError, KeyError, TypeError):
        return None

class RemoteBenchmarkDriver:
    def __init__(self, host, port=22, username="root", password="", remote_workspace="/opt/benchmark", python_path="/opt/benchmark/venv/bin/python", script_path="/opt/benchmark/run.py", timeout=15):
        """
        初始化连接信息
        :param host: legacy 服务器的内网 IP 地址 (例如 "example.invalid")
        :param port: SSH 端口，默认 22
        :param username: 登录用户名 (如 "root")
        :param password: 登录密码
        """
        self.host = str(host).strip()
        self.port = int(port)
        self.username = str(username).strip()
        self.password = str(password)
        self.remote_workspace = remote_workspace.strip().rstrip("/")
        self.python_path = python_path.strip()
        self.script_path = script_path.strip()
        self.timeout = int(timeout)

    def test_connection(self):
        """测试与 legacy 服务器的 SSH 连接与环境可用性。"""
        if not paramiko:
            return False, "未安装 paramiko 依赖，请在后端执行 `pip install paramiko`"
        if not self.host:
            return False, "未配置 legacy 服务器 IP 地址 (host)"

        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            ssh.connect(
                hostname=self.host,
                port=self.port,
                username=self.username,
                password=self.password,
                timeout=self.timeout,
            )
            cmd = f"test -f {self.python_path} && echo 'PY_OK' ; test -d {self.remote_workspace} && echo 'DIR_OK'"
            _, stdout, _ = ssh.exec_command(cmd)
            out = stdout.read().decode("utf-8")
            
            py_ok = "PY_OK" in out
            dir_ok = "DIR_OK" in out

            msg_details = []
            if py_ok:
                msg_details.append(f"Python 环境在线 ({self.python_path})")
            else:
                msg_details.append(f"警告: 远程 Python 路径未检测到 ({self.python_path})")

            if dir_ok:
                msg_details.append(f"工作区存在 ({self.remote_workspace})")
            else:
                msg_details.append(f"提示: 远程工作区路径未检测到 ({self.remote_workspace})")

            return True, f"SSH 通道连接成功! " + "; ".join(msg_details)

        except Exception as e:
            logger.error("legacy SSH 连接测试失败: %s", e)
            return False, f"SSH 连接失败: {e}"
        finally:
            try:
                ssh.close()
            except Exception:
                pass

    def run_remote_benchmark(self, frontend_task_config: dict, progress_callback=None, reuse_existing_server=False):
        """
        全自动流水线：连接 -> 上传 task.json -> 远程执行 -> 直接下载固定的 result.json -> 断开连接
        """
        if reuse_existing_server:
            return self.run_existing_server_benchmark(frontend_task_config, progress_callback)

        log_records = []
        msg1 = f"🔌 [1/4] 正在通过 SSH 连接 legacy 服务器 ({self.host})..."
        print(msg1)
        log_records.append(msg1)
        if progress_callback:
            progress_callback(25, msg1)

        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        
        sftp = None
        try:
            # 1. 建立连接
            ssh.connect(
                hostname=self.host,
                port=self.port,
                username=self.username,
                password=self.password,
                timeout=self.timeout
            )
            sftp = ssh.open_sftp()
            msg2 = "✅ [2/4] SSH 安全通道建立成功！"
            print(msg2)
            log_records.append(msg2)

            # 2. 将前端任务配置写入远程的 task.json
            remote_task_path = f"{self.remote_workspace}/task.json"
            msg3 = f"📤 [3/4] 正在下发评测任务参数至: {remote_task_path}"
            print(msg3)
            log_records.append(msg3)
            if progress_callback:
                progress_callback(35, msg3)

            # 确保远程工作目录存在
            try:
                sftp.mkdir(self.remote_workspace)
            except Exception:
                pass

            with sftp.file(remote_task_path, "w") as f:
                f.write(json.dumps(frontend_task_config, indent=4, ensure_ascii=False))

            # 3. 远程执行评测脚本；runner 使用相对路径读取 task.json。
            remote_latest_result = f"{self.remote_workspace}/result.json"
            try:
                previous_mtime = sftp.stat(remote_latest_result).st_mtime
            except OSError:
                previous_mtime = None
            cmd = (
                f"cd {shlex.quote(self.remote_workspace)} && "
                f"{shlex.quote(self.python_path)} {shlex.quote(self.script_path)}"
            )
            msg4 = f"🚀 正在 legacy GPU 上执行评测引擎，请稍候..."
            print(msg4)
            log_records.append(msg4)
            log_records.append(f"执行命令: {cmd}")
            if progress_callback:
                progress_callback(50, msg4)
            
            _, stdout, stderr = ssh.exec_command(cmd)
            exit_code = stdout.channel.recv_exit_status()
            out_text = stdout.read().decode("utf-8", errors="replace")
            err_text = stderr.read().decode("utf-8", errors="replace")

            if out_text:
                log_records.append(f"--- legacy 跑分输出 ---\n{out_text[:4000]}")

            if exit_code != 0:
                print(f"❌ 评测异常退出，错误信息:\n{err_text}")
                log_records.append(f"❌ 评测异常退出: {err_text}")
                return {"status": "failed", "error": err_text, "logs": "\n".join(log_records)}

            if progress_callback:
                progress_callback(85, "📥 [4/4] 评测成功！正在拉取最新结果文件...")

            # 4. 直接抓取覆盖写入的固定最新文件 result.json
            new_mtime = sftp.stat(remote_latest_result).st_mtime
            if previous_mtime is not None and new_mtime <= previous_mtime:
                raise RuntimeError("Runner did not update result.json; refusing to import an old result")
            msg5 = f"📥 [4/4] 评测成功！正在拉取最新结果文件: {remote_latest_result} ..."
            print(msg5)
            log_records.append(msg5)
            
            with sftp.file(remote_latest_result, "r") as f:
                benchmark_result_data = json.load(f)
            benchmark_result_data["result_source"] = "remote_gpu_legacy"

            if progress_callback:
                progress_callback(95, "🔒 安全关闭 SSH，准备入库...")

            return {
                "status": "success",
                "logs": "\n".join(log_records),
                "data": benchmark_result_data
            }

        except Exception as e:
            msg_err = f"❌ 通信或读取异常: {e}"
            print(msg_err)
            log_records.append(msg_err)
            return {"status": "failed", "error": str(e), "logs": "\n".join(log_records)}

        finally:
            # 5. 必定安全关闭 SSH
            try:
                if sftp:
                    sftp.close()
            except Exception:
                pass
            try:
                ssh.close()
            except Exception:
                pass
            msg_end = "🔒 SSH 连接已安全断开，legacy 服务器无残留。\n"
            print(msg_end)

    def run_existing_server_benchmark(self, frontend_task_config: dict, progress_callback=None):
        """Benchmark the vLLM process already running on the remote GPU host."""
        log_records = []
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        sftp = None
        try:
            message = f"🔌 [1/4] 连接 legacy 并复用已运行的 vLLM 服务 ({self.host})..."
            log_records.append(message)
            if progress_callback:
                progress_callback(25, message)
            ssh.connect(hostname=self.host, port=self.port, username=self.username,
                        password=self.password, timeout=self.timeout)
            sftp = ssh.open_sftp()

            experiment_id = str(frontend_task_config.get("platform_experiment_id", "benchmark"))
            safe_id = "".join(c for c in experiment_id if c.isalnum() or c in "-_")
            remote_task = f"{self.remote_workspace}/.wqbench_task_{safe_id}.json"
            remote_script = f"{self.remote_workspace}/.wqbench_reuse_{safe_id}.py"
            remote_result = f"{self.remote_workspace}/.wqbench_reuse_{safe_id}.json"

            message = "📤 [2/4] 下发本次前端跑分配置（复用模式）..."
            log_records.append(message)
            if progress_callback:
                progress_callback(35, message)
            with sftp.file(remote_task, "w") as f:
                f.write(json.dumps(frontend_task_config, ensure_ascii=False, indent=2))

            helper = Path(__file__).with_name("remote_reuse_runner.py").read_text(encoding="utf-8")
            with sftp.file(remote_script, "w") as f:
                f.write(helper)

            message = "🚀 [3/4] 正在复用已加载模型执行真实并发跑分..."
            log_records.append(message)
            if progress_callback:
                progress_callback(50, message)
            command = " ".join(shlex.quote(part) for part in (
                self.python_path, remote_script, self.remote_workspace, remote_task, remote_result,
            ))
            _, stdout, stderr = ssh.exec_command(command)
            output_lines = []
            for raw_line in stdout:
                event = parse_progress_line(raw_line)
                if event:
                    progress, message = event
                    output_lines.append(message + "\n")
                    if progress_callback:
                        progress_callback(progress, message)
                    continue
                line = (raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else str(raw_line)).strip()
                output_lines.append(line + "\n")
            exit_code = stdout.channel.recv_exit_status()
            out_text = "".join(output_lines)
            err_text = stderr.read().decode("utf-8", errors="replace")
            if out_text:
                log_records.append(f"--- legacy 跑分输出 ---\n{out_text[:4000]}")
            if exit_code != 0:
                log_records.append(f"❌ 评测异常退出: {err_text}")
                summary = next((line.strip() for line in reversed(err_text.splitlines()) if line.strip()), "legacy 评测进程异常退出")
                return {"status": "failed", "error": summary[:500], "logs": "\n".join(log_records)}

            if progress_callback:
                progress_callback(85, "📥 [4/4] 正在拉取真实跑分结果...")
            with sftp.file(remote_result, "r") as f:
                data = json.load(f)
            log_records.append("✅ 已复用现有 vLLM 服务完成真实跑分。")
            return {"status": "success", "data": data, "logs": "\n".join(log_records)}
        except Exception as e:
            log_records.append(f"❌ 通信或读取异常: {e}")
            return {"status": "failed", "error": str(e), "logs": "\n".join(log_records)}
        finally:
            try:
                if sftp:
                    for path in (locals().get("remote_task"), locals().get("remote_script"), locals().get("remote_result")):
                        if path:
                            try:
                                sftp.remove(path)
                            except OSError:
                                pass
                    sftp.close()
            finally:
                ssh.close()
