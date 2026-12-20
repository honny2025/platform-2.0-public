"""手机集群（edge_cluster）目标驱动（契约 3.2）。

流程：租约 → 兼容性预检 → 必要时部署 → 创建或复用服务 → probe-pause → check → 网关 URL。
collect_hardware 拉 /nodes/{id}/metrics?from&until&tier=raw；
teardown 释放租约 + probe-resume + 按策略停服务。

device-plane 的响应字段在不同实现间略有差异，这里做兼容解析，不写死形状。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from app.targets.base import Endpoint, ProgressCallback, TargetDriver
from app.targets.http_client import TargetRequestError, build_url, request_json

logger = logging.getLogger(__name__)

STOP_POLICIES = ("always", "never", "if_created")
# 部署任务终态（契约 3.2.2：create 回含 task_id 的任务字典，随后轮询 GET /deployments/{task_id}）
DEPLOY_OK = ("succeeded", "success", "completed", "done", "finished")
DEPLOY_FAIL = ("failed", "error", "cancelled", "canceled", "partial", "timeout")
API_PREFIX = "/api/v1"   # 契约 3.2.1：目标 base_url 是设备面根地址，管理请求由驱动拼 /api/v1


def _items(payload: Any, *keys: str) -> List[Dict[str, Any]]:
    """从响应里取列表字段（兼容 items/nodes/services/data 多种形状）。"""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    for key in keys + ("items", "data", "list"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def _first(payload: Any, *keys: str, default: Any = "") -> Any:
    if isinstance(payload, dict):
        for key in keys:
            value = payload.get(key)
            if value not in (None, ""):
                return value
    return default


class EdgeClusterDriver(TargetDriver):
    kind = "edge_cluster"

    def __init__(self, config: Optional[Dict[str, Any]] = None, secret: str = ""):
        self.config: Dict[str, Any] = dict(config or {})
        self.secret = secret or ""
        self._pending: Dict[str, Any] = {}

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    @property
    def base_url(self) -> str:
        url = str(self.config.get("base_url") or "").strip().rstrip("/")
        if url.endswith(API_PREFIX):
            url = url[: -len(API_PREFIX)].rstrip("/")
        return url

    @property
    def token(self) -> str:
        return self.secret or str(self.config.get("token") or "")

    def request_headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {}
        if self.token:
            headers["X-Auth-Token"] = self.token
        return headers

    @property
    def lease_ttl_seconds(self) -> int:
        return max(30, min(7200, int(self.config.get("lease_ttl_seconds", 1800) or 1800)))

    @property
    def stop_policy(self) -> str:
        policy = str(self.config.get("stop_policy") or "if_created").strip().lower()
        return policy if policy in STOP_POLICIES else "if_created"

    def _api_path(self, path: str) -> str:
        """管理请求统一挂 /api/v1（契约 2）；已带前缀的路径不重复拼。"""
        clean = "/" + (path or "").lstrip("/")
        if clean == API_PREFIX or clean.startswith(API_PREFIX + "/"):
            return clean
        return API_PREFIX + clean

    def _url(self, path: str) -> str:
        return f"{self.base_url}{self._api_path(path)}"

    def _call(
        self,
        method: str,
        path: str,
        body: Any = None,
        timeout: int = 20,
        params: Optional[Dict[str, Any]] = None,
    ) -> Any:
        _, payload = request_json(
            method,
            build_url(self.base_url, self._api_path(path), params),
            headers=self.request_headers(),
            body=body,
            timeout=timeout,
        )
        return payload

    # ------------------------------------------------------------------
    # 节点
    # ------------------------------------------------------------------
    def list_nodes(self) -> List[Dict[str, Any]]:
        payload = self._call("GET", "/nodes")
        return _items(payload, "nodes")

    @staticmethod
    def _node_id(node: Dict[str, Any]) -> str:
        return str(_first(node, "node_id", "id", default=""))

    @staticmethod
    def _node_online(node: Dict[str, Any]) -> bool:
        online = node.get("online")
        if isinstance(online, bool):
            return online
        status = str(node.get("status") or "").lower()
        if status:
            return status in ("online", "ready", "running", "idle", "active")
        return True

    def _lease_of(self, node_id: str) -> Dict[str, Any]:
        """读节点当前租约；无租约返回 {}。

        设备面 GET /nodes/{id}/lease 已过滤过期租约（契约 2.1），所以「读到了租约」即视为被占。
        读取失败按空闲处理并记日志，最终由 POST 租约时的 409 兜底。
        """
        try:
            payload = self._call("GET", f"/nodes/{node_id}/lease", timeout=10)
        except TargetRequestError as exc:
            logger.warning("读取节点 %s 租约失败: %s", node_id, exc)
            return {}
        if not isinstance(payload, dict):
            return {}
        lease = payload.get("lease")
        if isinstance(lease, dict):
            return lease
        if lease is None:
            # 兼容把租约对象直接放在顶层的实现；{"lease": null} 仍然是「空闲」
            if str(payload.get("lease_id") or "").strip():
                return payload
            if str(payload.get("holder") or "").strip() and str(payload.get("expires_at") or "").strip():
                return payload
        return {}

    @staticmethod
    def _lease_blocks(lease: Dict[str, Any], experiment_id: str = "") -> bool:
        """该租约是否让节点对本次实验不可用（契约 3.5「节点租约被占 → 409」）。

        任何未过期租约都算占用，**包括 holder=wqbench 的其它实验**；
        只有 experiment_id 与本次实验相同的租约算自己的（重试/复用），不算被占。
        """
        if not lease:
            return False
        own = str(experiment_id or "").strip()
        if own and str(lease.get("experiment_id") or "").strip() == own:
            return False
        return True

    @staticmethod
    def _lease_detail(lease: Dict[str, Any]) -> str:
        return (
            f"租约 {_first(lease, 'lease_id', 'id', default='?')}"
            f" holder={lease.get('holder') or '?'}"
            f" experiment_id={lease.get('experiment_id') or '-'}"
        )

    def _own_lease(self, node_id: str, experiment_id: str) -> Dict[str, Any]:
        """本实验自己在该节点上的租约（重试时复用，避免被自己的旧租约挡住）。"""
        own = str(experiment_id or "").strip()
        if not own:
            return {}
        lease = self._lease_of(node_id)
        if lease and str(lease.get("experiment_id") or "").strip() == own:
            return lease
        return {}

    def pick_node(self, experiment_id: str = "") -> str:
        """按配置挑选一个可用节点；节点被占用时抛 409 语义的错误。

        指定节点与自动选点两条路径都查租约（契约 3.5）：指定节点被占直接 409；
        自动选点跳过被占节点，全部被占时 409。创建实验时的预检不带 experiment_id，
        因此任何租约（含 holder=wqbench 的其它实验）都算占用。
        """
        configured = str(self.config.get("node_id") or "").strip()
        policy = dict(self.config.get("node_policy") or {})
        prefer = [str(item) for item in (policy.get("prefer") or [])]
        exclude = [str(item) for item in (policy.get("exclude") or [])]

        nodes = self.list_nodes()
        if configured:
            for node in nodes:
                if self._node_id(node) == configured:
                    if not self._node_online(node):
                        raise TargetRequestError(f"节点 {configured} 离线", status=503)
                    lease = self._lease_of(configured)
                    if self._lease_blocks(lease, experiment_id):
                        raise TargetRequestError(
                            f"节点 {configured} 已被占用（{self._lease_detail(lease)}）", status=409
                        )
                    return configured
            raise TargetRequestError(f"节点 {configured} 不存在", status=404)

        candidates = [
            node for node in nodes
            if self._node_online(node) and self._node_id(node) not in exclude
        ]
        if not candidates:
            raise TargetRequestError("集群没有在线节点", status=503)

        ordered = sorted(
            candidates,
            key=lambda node: 0 if self._node_id(node) in prefer else 1,
        )
        blocked: List[str] = []
        for node in ordered:
            node_id = self._node_id(node)
            lease = self._lease_of(node_id)
            if self._lease_blocks(lease, experiment_id):
                blocked.append(node_id)
                continue
            return node_id
        raise TargetRequestError(
            f"所有节点都已被其它任务占用（租约未释放：{', '.join(blocked) or '无可用节点'}）", status=409
        )

    # ------------------------------------------------------------------
    # TargetDriver
    # ------------------------------------------------------------------
    def health(self) -> Tuple[bool, str]:
        if not self.base_url:
            return False, "未配置 base_url"
        try:
            nodes = self.list_nodes()
        except TargetRequestError as exc:
            return False, str(exc)
        online = [self._node_id(node) for node in nodes if self._node_online(node)]
        if not nodes:
            return False, "集群未注册任何节点"
        if not online:
            return False, "集群没有在线节点"
        return True, f"集群可达，在线节点: {online}"

    def _prepare_inner(
        self,
        model: Any,
        task_config: Dict[str, Any],
        progress: Optional[ProgressCallback] = None,
    ) -> Endpoint:
        if not self.base_url:
            raise TargetRequestError("目标未配置 base_url")

        experiment_id = str(task_config.get("platform_experiment_id") or "")
        pinned_name = str(self.config.get("service_name") or "").strip()
        service_name = pinned_name or f"wqbench-{experiment_id or 'svc'}"
        service_config = dict(self.config.get("service") or {})
        deployment_config, reuse_service, mode = self._deployment_mode(task_config)
        if mode == "redeploy" and pinned_name and experiment_id:
            # 重新部署时新建独立命名的服务：不与目标上已有的同名服务并存，复用/恢复探活也不会认错对象
            service_name = f"{pinned_name}-{experiment_id}"[:64]

        self._report(progress, 30, "选择集群节点...")
        node_id = self.pick_node(experiment_id)

        own_lease = self._own_lease(node_id, experiment_id)
        if own_lease:
            # 重试同一次实验时复用自己未过期的旧租约：契约 2.1 的 409 只针对别人的租约。
            lease = own_lease
            lease_id = str(_first(lease, "lease_id", "id", default=""))
            self._report(progress, 35, f"复用本实验已有租约 {lease_id}")
        else:
            self._report(progress, 33, f"申请节点租约 ({node_id})...")
            try:
                lease_payload = self._call(
                    "POST",
                    f"/nodes/{node_id}/lease",
                    {
                        "holder": "wqbench",
                        "purpose": "benchmark",
                        "ttl_seconds": self.lease_ttl_seconds,
                        "experiment_id": experiment_id,
                    },
                )
            except TargetRequestError as exc:
                if exc.status == 409:
                    raise TargetRequestError(
                        f"节点 {node_id} 已被其它任务占用（申请租约被设备面拒绝）: {exc}", status=409
                    ) from exc
                raise
            lease = lease_payload.get("lease") if isinstance(lease_payload, dict) else None
            lease = lease if isinstance(lease, dict) else (lease_payload or {})
            lease_id = str(_first(lease, "lease_id", "id", default=""))
            if not lease_id:
                raise TargetRequestError(f"设备面未返回租约 ID: {lease_payload}")
            self._report(progress, 35, f"已取得租约 {lease_id}")
        self._pending = {"node_id": node_id, "lease_id": lease_id, "service_id": "", "service_created": False, "paused": False}

        device_model_id = self._device_model_id(model, task_config)
        note = str(deployment_config.get("note") or f"wqbench {experiment_id}".strip())

        self._report(progress, 38, "执行部署兼容性预检...")
        try:
            precheck = self._call(
                "POST",
                "/deployments/precheck",
                {"model_id": device_model_id, "node_ids": [node_id], "note": note},
            )
        except TargetRequestError as exc:
            raise TargetRequestError(f"部署预检失败: {exc}", status=exc.status) from exc
        results = precheck.get("results") if isinstance(precheck, dict) else None
        if not isinstance(results, list) or not results:
            raise TargetRequestError(f"部署预检未返回 results: {precheck}", status=502)
        failed = [item for item in results if not (isinstance(item, dict) and item.get("ok") is True)]
        if failed:
            reason = _first(failed[0], "reason", "message", "detail", default="模型与节点不兼容")
            raise TargetRequestError(f"部署预检未通过: {reason}", status=409)

        deployment_id = ""
        if self._needs_deployment(node_id, device_model_id, deployment_config):
            self._report(progress, 42, "下发部署任务...")
            deployment_id = self._deploy_model(node_id, device_model_id, note, progress)

        self._report(progress, 48, "创建或复用服务...")
        service_id, service_status, service_created = self._resolve_service(
            service_name, service_config, node_id, reuse=reuse_service
        )
        self._pending.update({"service_id": service_id, "service_created": service_created})

        self._report(progress, 55, "暂停服务探活...")
        try:
            self._call(
                "POST",
                f"/services/{service_id}/probe-pause",
                {"seconds": int(self.config.get("probe_pause_seconds", 600) or 600)},
            )
        except TargetRequestError as exc:
            # 压测窗口内探活必须静默（F5）；暂停不了就不能压测，直接终止并由 prepare 释放租约。
            raise TargetRequestError(f"暂停服务探活失败: {exc}", status=exc.status) from exc
        self._pending["paused"] = True

        if str(service_status).lower() not in ("running", "started"):
            self._report(progress, 60, "启动服务并等待 Agent 应答...")
            try:
                self._call("POST", f"/services/{service_id}/start", body=None, timeout=90)
            except TargetRequestError as exc:
                raise TargetRequestError(f"服务启动失败: {exc}") from exc

        self._report(progress, 68, "检查服务健康状态...")
        self._check_service(service_id)

        served_model_id = str(
            self.config.get("served_model_id")
            or getattr(model, "served_model_id", None)
            or task_config.get("served_model_id")
            or ""
        )
        gateway_url = f"{self.base_url}/api/v1/gateway/{service_id}"
        return Endpoint(
            base_url=gateway_url,
            headers=self.request_headers(),
            served_model_id=served_model_id,
            tokenizer=dict(self.config.get("tokenizer") or {}),
            context={
                "result_source": "edge_cluster",
                "target_kind": self.kind,
                "node_id": node_id,
                "lease_id": lease_id,
                "service_id": service_id,
                "service_created": service_created,
                "stop_policy": self.stop_policy,
                "deployment_id": deployment_id,
                "served_model_id": served_model_id,
                "cluster_base_url": self.base_url,
            },
        )

    def prepare(
        self,
        model: Any,
        task_config: Dict[str, Any],
        progress: Optional[ProgressCallback] = None,
    ) -> Endpoint:
        """对外入口：prepare 中途失败时释放已申请的租约并恢复探活，避免把节点锁死。"""
        try:
            endpoint = self._prepare_inner(model, task_config, progress)
        except Exception:
            self._release_pending(self._pending)
            self._pending = {}
            raise
        self._pending = {}
        return endpoint

    def _release_pending(self, pending: Dict[str, Any]) -> None:
        """失败后的尽力清理：probe-resume + 释放租约；不抛异常。"""
        if not pending:
            return
        node_id = str(pending.get("node_id") or "")
        lease_id = str(pending.get("lease_id") or "")
        service_id = str(pending.get("service_id") or "")
        if service_id and pending.get("paused"):
            try:
                self._call("POST", f"/services/{service_id}/probe-resume", body=None)
            except TargetRequestError as exc:
                logger.warning("probe-resume after failure failed for %s: %s", service_id, exc)
        if node_id and lease_id:
            try:
                self._call("DELETE", f"/nodes/{node_id}/lease/{lease_id}")
                logger.info("prepare 失败，已释放节点租约 %s", lease_id)
            except TargetRequestError as exc:
                logger.warning("release lease after failure failed: %s", exc)

    # ------------------------------------------------------------------
    # 部署（契约 3.2.2：CreateDeployment{model_id, node_ids, note}）
    # ------------------------------------------------------------------
    def _device_model_id(self, model: Any, task_config: Dict[str, Any]) -> str:
        """设备面模型 ID：优先目标配置，其次控制面模型记录的 external_id。"""
        deployment_config = dict(self.config.get("deployment") or {})
        for value in (
            self.config.get("model_id"),
            deployment_config.get("model_id"),
            getattr(model, "external_id", None),
            (task_config or {}).get("device_model_id"),
            getattr(model, "served_model_id", None),
            getattr(model, "name", None),
        ):
            text = str(value or "").strip()
            if text:
                return text
        raise TargetRequestError("未配置设备面 model_id（目标配置 model_id 或模型 external_id）", status=400)

    def _node_has_model(self, node_id: str, model_id: str) -> Optional[bool]:
        """节点是否已装好该模型；设备面未给出模型清单时返回 None（未知）。"""
        try:
            payload = self._call("GET", f"/nodes/{node_id}", timeout=10)
        except TargetRequestError as exc:
            logger.warning("读取节点 %s 详情失败: %s", node_id, exc)
            return None
        if not isinstance(payload, dict):
            return None
        node = payload.get("node") if isinstance(payload.get("node"), dict) else payload
        for key in ("models", "deployed_models", "installed_models", "model_ids"):
            value = node.get(key)
            if not isinstance(value, list):
                continue
            names = set()
            for item in value:
                if isinstance(item, dict):
                    names.update(str(item.get(field) or "") for field in ("model_id", "id", "name"))
                else:
                    names.add(str(item))
            return model_id in names
        return None

    def _deployment_mode(self, task_config: Dict[str, Any]) -> Tuple[Dict[str, Any], bool, str]:
        """按实验里的 server.deployment_mode 覆盖目标默认策略（契约 4 的前端选项）。

        reuse    → 复用本租约节点上的同名服务；是否下发仍由驱动判断（节点已有模型就不下发）。
        redeploy → 不复用已有服务，强制下发一次部署任务，并新建独立命名的服务。
        缺省     → 完全按目标配置（deployment.required / reuse_existing_service）。
        返回 (deployment 配置, 是否复用服务, 生效的模式)。
        """
        server = dict((task_config or {}).get("server") or {})
        mode = str(server.get("deployment_mode") or "").strip().lower()
        deployment_config = dict(self.config.get("deployment") or {})
        reuse = bool(self.config.get("reuse_existing_service", True))
        if mode == "redeploy":
            deployment_config["required"] = True
            reuse = False
        elif mode == "reuse":
            reuse = True
        else:
            mode = ""
        return deployment_config, reuse, mode

    def _needs_deployment(
        self,
        node_id: str,
        model_id: str,
        deployment_config: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """是否需要下发由驱动判断（契约 3.2.2），不从 precheck 响应推断。"""
        deployment_config = dict(
            deployment_config if deployment_config is not None else (self.config.get("deployment") or {})
        )
        if "required" in deployment_config:
            return bool(deployment_config.get("required"))
        present = self._node_has_model(node_id, model_id)
        if present is True:
            logger.info("节点 %s 已有模型 %s，跳过下发", node_id, model_id)
            return False
        return True  # 未知或缺失：下发一次，保证节点上确实有模型

    def _deploy_model(
        self,
        node_id: str,
        model_id: str,
        note: str,
        progress: Optional[ProgressCallback] = None,
    ) -> str:
        """POST /deployments 后轮询 GET /deployments/{task_id}，成功返回 task_id。"""
        try:
            created = self._call("POST", "/deployments", {"model_id": model_id, "node_ids": [node_id], "note": note})
        except TargetRequestError as exc:
            raise TargetRequestError(f"创建部署任务失败: {exc}", status=exc.status) from exc
        task_id = str(_first(created, "task_id", "id", default=""))
        if not task_id:
            raise TargetRequestError(f"设备面未返回 task_id: {created}")

        deployment_config = dict(self.config.get("deployment") or {})
        interval = max(1.0, float(deployment_config.get("poll_interval_seconds", 2) or 2))
        deadline = time.monotonic() + max(30, int(deployment_config.get("timeout_seconds", 900) or 900))
        while True:
            try:
                task = self._call("GET", f"/deployments/{task_id}", timeout=20)
            except TargetRequestError as exc:
                raise TargetRequestError(f"查询部署任务失败: {exc}", status=exc.status) from exc
            status = str(_first(task, "status", default="")).lower()
            node_reason = self._deploy_node_failure(task, node_id)
            if status in DEPLOY_OK and not node_reason:
                self._report(progress, 46, f"模型已下发到 {node_id}")
                return task_id
            if status in DEPLOY_FAIL or node_reason:
                reason = node_reason or _first(task, "error", "message", "detail", default="") or status
                raise TargetRequestError(f"模型下发失败: {reason}", status=409)
            if time.monotonic() >= deadline:
                raise TargetRequestError(f"模型下发超时（task_id={task_id}, status={status}）", status=504)
            self._report(progress, 44, f"等待模型下发（{status or 'pending'}）...")
            time.sleep(interval)

    @staticmethod
    def _deploy_node_failure(task: Any, node_id: str) -> str:
        """任务里该节点的失败原因；没有失败返回空串。"""
        if not isinstance(task, dict):
            return ""
        for key in ("nodes", "results", "items"):
            rows = task.get(key)
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict) or str(row.get("node_id") or "") != node_id:
                    continue
                if str(row.get("status") or "").lower() in DEPLOY_FAIL:
                    return str(_first(row, "error", "reason", "message", default="节点下发失败"))
        return ""

    def _resolve_service(
        self,
        service_name: str,
        service_config: Dict[str, Any],
        node_id: str,
        reuse: Optional[bool] = None,
    ) -> Tuple[str, str, bool]:
        """返回 (service_id, status, created)。只复用本租约节点上的同名服务。"""
        reuse = bool(self.config.get("reuse_existing_service", True)) if reuse is None else bool(reuse)
        if reuse:
            try:
                payload = self._call("GET", "/services")
            except TargetRequestError as exc:
                logger.warning("could not list services: %s", exc)
                payload = {}
            for service in _items(payload, "services"):
                if str(service.get("name") or "") != service_name:
                    continue
                if str(_first(service, "node_id", default="")) != node_id:
                    continue
                service_id = str(_first(service, "service_id", "id", default=""))
                if service_id:
                    return service_id, str(service.get("status") or ""), False
        body: Dict[str, Any] = {
            "name": service_name,
            "node_id": node_id,
            "port": int(service_config.get("port", 8000) or 8000),
            "mem_required_mb": int(service_config.get("mem_required_mb", 0) or 0),
            "auto_restart": bool(service_config.get("auto_restart", False)),
            "auto_start": bool(service_config.get("auto_start", True)),
        }
        # Rust ServiceCreate 的 command/args/mutex_group/health_url 是非 Option 字段：
        # 可以省略，但显式 null 会被反序列化拒绝，所以空值一律不带。
        for key in ("command", "args", "mutex_group", "health_url"):
            value = service_config.get(key)
            if value not in (None, "", [], {}):
                body[key] = value
        payload = self._call("POST", "/services", body)
        service_id = str(_first(payload, "service_id", "id", default=""))
        if not service_id:
            raise TargetRequestError(f"设备面未返回 service_id: {payload}")
        return service_id, str(_first(payload, "status", default="")), True

    def _check_service(self, service_id: str) -> Dict[str, Any]:
        """GET/POST 兼容地调用 /services/{id}/check。"""
        last_error: Optional[TargetRequestError] = None
        for method in ("GET", "POST"):
            try:
                payload = self._call(method, f"/services/{service_id}/check", body=None if method == "GET" else {})
            except TargetRequestError as exc:
                last_error = exc
                if exc.status in (404, 405):
                    continue
                raise TargetRequestError(f"服务健康检查失败: {exc}") from exc
            if isinstance(payload, dict):
                probe = payload.get("probe")
                probe = probe if isinstance(probe, dict) else {}
                if "ok" in probe:
                    ok = probe.get("ok")
                elif "ok" in payload:
                    ok = payload.get("ok")
                elif "healthy" in payload:
                    ok = payload.get("healthy")
                else:
                    ok = None
                if ok is not True:
                    reason = _first(probe, "detail", "reason", "message", "error", default="") or _first(payload, "reason", "message", "error", default="服务未就绪")
                    raise TargetRequestError(f"服务健康检查未通过: {reason}", status=409)
            return payload if isinstance(payload, dict) else {}
        raise TargetRequestError(f"服务健康检查接口不可用: {last_error}")

    def collect_hardware(
        self,
        endpoint: Endpoint,
        since: Any = None,
        until: Any = None,
    ) -> List[Dict[str, Any]]:
        context = endpoint.context or {}
        node_id = str(context.get("node_id") or "")
        if not node_id:
            return []
        try:
            payload = self._call(
                "GET",
                f"/nodes/{node_id}/metrics",
                body=None,
                timeout=20,
                params={"from": since, "until": until, "tier": "raw"},
            )
        except TargetRequestError as exc:
            logger.warning("metrics collect failed: %s", exc)
            return []
        return _items(payload, "metrics")

    def teardown(self, endpoint: Endpoint, progress: Optional[ProgressCallback] = None) -> None:
        context = endpoint.context or {}
        node_id = str(context.get("node_id") or "")
        lease_id = str(context.get("lease_id") or "")
        service_id = str(context.get("service_id") or "")
        service_created = bool(context.get("service_created"))
        policy = str(context.get("stop_policy") or self.stop_policy)

        if service_id:
            try:
                self._call("POST", f"/services/{service_id}/probe-resume", body=None)
            except TargetRequestError as exc:
                logger.warning("probe-resume failed for %s: %s", service_id, exc)

        should_stop = policy == "always" or (policy == "if_created" and service_created)
        if service_id and should_stop:
            stopped = False
            for method, path, body in (
                ("POST", f"/services/{service_id}/stop", {}),
                ("DELETE", f"/services/{service_id}", None),
            ):
                try:
                    self._call(method, path, body=body)
                    stopped = True
                    break
                except TargetRequestError as exc:
                    if exc.status in (404, 405):
                        continue
                    logger.warning("stop service %s failed: %s", service_id, exc)
                    break
            self._report(progress, 92, f"服务 {service_id} 停止={'成功' if stopped else '未执行'}")

        if node_id and lease_id:
            try:
                self._call("DELETE", f"/nodes/{node_id}/lease/{lease_id}")
                self._report(progress, 94, f"已释放节点租约 {lease_id}")
            except TargetRequestError as exc:
                logger.warning("release lease failed: %s", exc)

    def release_experiment(self, experiment_id: str) -> bool:
        """按实验 ID 尽力回收资源（取消实验时由控制面调用，契约 3.6）。

        只释放 lease.experiment_id 与该实验匹配的租约，不碰其它任务的租约；
        服务侧只恢复探活，不停止服务。返回是否释放过租约。
        """
        if not self.base_url or not experiment_id:
            return False
        released = False
        try:
            nodes = self.list_nodes()
        except TargetRequestError as exc:
            logger.warning("release_experiment 读取节点失败: %s", exc)
            nodes = []
        node_ids = [self._node_id(node) for node in nodes]
        configured = str(self.config.get("node_id") or "").strip()
        if configured and configured not in node_ids:
            node_ids.append(configured)
        for node_id in [item for item in node_ids if item]:
            lease = self._lease_of(node_id)
            if not lease or str(lease.get("experiment_id") or "") != str(experiment_id):
                continue
            lease_id = str(_first(lease, "lease_id", "id", default=""))
            if not lease_id:
                continue
            try:
                self._call("DELETE", f"/nodes/{node_id}/lease/{lease_id}")
                released = True
                logger.info("取消实验 %s：已释放节点租约 %s", experiment_id, lease_id)
            except TargetRequestError as exc:
                logger.warning("取消实验 %s：释放租约失败: %s", experiment_id, exc)
        try:
            payload = self._call("GET", "/services")
        except TargetRequestError as exc:
            logger.warning("release_experiment 读取服务失败: %s", exc)
            payload = {}
        pinned = str(self.config.get("service_name") or "").strip()
        wanted = {pinned, f"wqbench-{experiment_id}"}
        if pinned:
            wanted.add(f"{pinned}-{experiment_id}"[:64])   # 重新部署时用的独立服务名
        for service in _items(payload, "services"):
            if str(service.get("name") or "") not in wanted:
                continue
            # 只恢复确实处于暂停探活状态的服务；字段缺失时不动，避免误恢复别人的服务
            if not service.get("paused_until"):
                continue
            service_id = str(_first(service, "service_id", "id", default=""))
            if not service_id:
                continue
            try:
                self._call("POST", f"/services/{service_id}/probe-resume", body=None)
            except TargetRequestError as exc:
                logger.warning("取消实验 %s：恢复探活失败: %s", experiment_id, exc)
        return released

