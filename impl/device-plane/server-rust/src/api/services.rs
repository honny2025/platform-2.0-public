//! 服务管理接口（§4 服务 Service）。与 Python api/routes_services.py 对齐。
//!
//! 生命周期（启动/停止/重启）先过资源准入，再经 WS 下发指令到节点 Agent；
//! 探活（check）由平台主动 GET health_url，把 RUNNING↔ERROR 收敛写回。

use std::sync::Arc;
use std::time::Duration;

use axum::extract::{ConnectInfo, Path, Query, State};
use axum::routing::{get, post};
use axum::{Json, Router};
use rusqlite::OptionalExtension;
use serde::Deserialize;
use serde_json::{json, Value};

use crate::api::auth::SharedAuth;
use crate::config;
use crate::api::helpers;
use crate::enums::{self, service_status};
use crate::error::{ApiError, ApiResult};
use crate::state::AppState;
use crate::time;

type SharedState = Arc<AppState>;

pub fn router() -> Router<SharedState> {
    Router::new()
        .route("/services", get(list_services).post(create_service))
        .route(
            "/services/{service_id}",
            get(get_service)
                .patch(patch_service)
                .delete(delete_service),
        )
        .route("/services/{service_id}/logs", get(service_logs))
        .route("/services/{service_id}/check", post(check_service))
        .route("/services/{service_id}/{action}", post(service_action))
}

#[derive(Deserialize)]
struct ServiceCreate {
    node_id: String,
    model_id: Option<String>,
    name: String,
    #[serde(default)]
    port: i64,
    #[serde(default = "default_api_type")]
    api_type: String,
    #[serde(default)]
    command: String,
    args: Option<Value>,
    #[serde(default)]
    health_url: String,
    #[serde(default = "default_true")]
    auto_restart: bool,
    #[serde(default)]
    auto_start: bool,
    #[serde(default)]
    mem_required_mb: i64,
    #[serde(default)]
    mutex_group: String,
}

fn default_api_type() -> String {
    "other".to_string()
}
fn default_true() -> bool {
    true
}

#[derive(Deserialize)]
struct ListQuery {
    node_id: Option<String>,
}

async fn list_services(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Query(q): Query<ListQuery>,
) -> ApiResult<Json<Value>> {
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    Ok(Json(Value::Array(helpers::list_services_out(
        &conn,
        q.node_id.as_deref(),
    ))))
}

async fn create_service(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Json(body): Json<ServiceCreate>,
) -> ApiResult<Json<Value>> {
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;

    if state.registry.get(&body.node_id).is_none() {
        return Err(ApiError::not_found("node not found"));
    }
    if let Some(mid) = &body.model_id {
        if helpers::read_model(&conn, mid).is_none() {
            return Err(ApiError::not_found("model not found"));
        }
    }

    let sid = crate::util::new_uuid_hex();
    let now = time::now_db();
    let args_json = body.args.as_ref().map(|v| v.to_string());
    let mem_required = if body.mem_required_mb > 0 { body.mem_required_mb } else { 0 };
    let mutex = body.mutex_group.trim().to_string();

    conn.execute(
        "INSERT INTO services (service_id, node_id, model_id, name, status, port, api_type, \
         command, args, health_url, auto_restart, auto_start, mem_required_mb, mutex_group, \
         created_at, updated_at) \
         VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14,?15,?15)",
        rusqlite::params![
            sid,
            body.node_id,
            body.model_id,
            body.name,
            service_status::STOPPED,
            body.port,
            body.api_type,
            body.command,
            args_json,
            body.health_url,
            if body.auto_restart { 1i64 } else { 0 },
            if body.auto_start { 1i64 } else { 0 },
            mem_required,
            mutex,
            now,
        ],
    )
    .map_err(|e| ApiError::internal(format!("创建服务失败：{e}")))?;

    let row = helpers::read_service(&conn, &sid)
        .ok_or_else(|| ApiError::internal("服务创建后读取失败"))?;
    Ok(Json(row.out()))
}

async fn get_service(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(service_id): Path<String>,
) -> ApiResult<Json<Value>> {
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    helpers::read_service(&conn, &service_id)
        .map(|r| Json(r.out()))
        .ok_or_else(|| ApiError::not_found("service not found"))
}

async fn delete_service(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(service_id): Path<String>,
    ci: ConnectInfo<std::net::SocketAddr>,
) -> ApiResult<Json<Value>> {
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    let row = helpers::read_service(&conn, &service_id)
        .ok_or_else(|| ApiError::not_found("service not found"))?;

    if enums::service_active_states().contains(&row.status.as_str()) {
        return Err(ApiError::conflict(format!(
            "服务仍在 {status} 状态，请先停止再删除（避免设备上留下看不见的孤儿进程）",
            status = row.status
        )));
    }
    let node_id = row.node_id.clone();
    let name = row.name.clone();

    conn.execute("DELETE FROM services WHERE service_id = ?1", [&service_id])
        .map_err(|e| ApiError::internal(format!("删除服务失败：{e}")))?;
    drop(conn);

    let (delivered, _cmd) = state
        .manager
        .send_command(
            &node_id,
            "remove_service",
            json!({"service_id": service_id}),
            0.0,
        )
        .await;

    crate::audit::record(
        &state.pool,
        "service.delete",
        "shared-token",
        "service",
        &service_id,
        &node_id,
        true,
        Some(&json!({"name": name, "agent_notified": delivered})),
        "删除服务",
        &helpers::client_ip(&ci),
    );

    Ok(Json(json!({"deleted": service_id, "agent_notified": delivered})))
}

/// 契约 §2.3 的局部更新：只带上的字段才改。
#[derive(Deserialize)]
struct ServicePatch {
    name: Option<String>,
    command: Option<String>,
    args: Option<Value>,
    health_url: Option<String>,
    port: Option<i64>,
    auto_restart: Option<bool>,
    auto_start: Option<bool>,
    mem_required_mb: Option<i64>,
    mutex_group: Option<String>,
}

async fn patch_service(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(service_id): Path<String>,
    Json(body): Json<ServicePatch>,
) -> ApiResult<Json<Value>> {
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    let row = helpers::read_service(&conn, &service_id)
        .ok_or_else(|| ApiError::not_found("service not found"))?;

    let name = body
        .name
        .as_deref()
        .map(str::trim)
        .unwrap_or(row.name.as_str())
        .to_string();
    if name.is_empty() || name.chars().count() > 128 {
        return Err(ApiError::bad_request("name 长度需在 1..128 之间"));
    }
    let port = body.port.unwrap_or(row.port);
    if !(1..=65535).contains(&port) {
        return Err(ApiError::bad_request("port 需在 1..65535 之间"));
    }
    // 409：同节点上与现有服务同名或同端口冲突。
    let rival: Option<String> = conn
        .query_row(
            "SELECT name FROM services WHERE node_id = ?1 AND service_id != ?2 \
             AND (name = ?3 OR port = ?4) LIMIT 1",
            rusqlite::params![row.node_id, service_id, name, port],
            |r| r.get(0),
        )
        .optional()
        .map_err(|e| ApiError::internal(format!("冲突检查失败：{e}")))?;
    if let Some(other) = rival {
        return Err(ApiError::conflict(format!("与现有服务冲突：{other}")));
    }

    let args_json = match &body.args {
        Some(value) => Some(value.to_string()),
        None => row.args.clone(),
    };
    conn.execute(
        "UPDATE services SET name = ?2, command = ?3, args = ?4, health_url = ?5, port = ?6, \
         auto_restart = ?7, auto_start = ?8, mem_required_mb = ?9, mutex_group = ?10, \
         updated_at = ?11 WHERE service_id = ?1",
        rusqlite::params![
            service_id,
            name,
            body.command.as_deref().unwrap_or(row.command.as_str()),
            args_json,
            body.health_url.as_deref().unwrap_or(row.health_url.as_str()),
            port,
            if body.auto_restart.unwrap_or(row.auto_restart != 0) { 1i64 } else { 0 },
            if body.auto_start.unwrap_or(row.auto_start != 0) { 1i64 } else { 0 },
            body.mem_required_mb.unwrap_or(row.mem_required_mb).max(0),
            body.mutex_group
                .as_deref()
                .map(str::trim)
                .unwrap_or(row.mutex_group.as_str()),
            time::now_db(),
        ],
    )
    .map_err(|e| ApiError::internal(format!("更新服务失败：{e}")))?;

    let fresh = helpers::read_service(&conn, &service_id)
        .ok_or_else(|| ApiError::not_found("service not found"))?;
    Ok(Json(fresh.out()))
}

/// 契约 §2.3：暂停 / 恢复看门狗对该服务的探活与自动重启判定。
/// 只改暂停窗口，不动服务状态、不下发 Agent 指令；到期自动恢复（看门狗按时间比较）。
fn probe_pause_action(
    conn: &rusqlite::Connection,
    service_id: &str,
    action: &str,
    body: Option<Value>,
) -> ApiResult<Json<Value>> {
    let now = time::now_db();
    if action == "probe-resume" {
        conn.execute(
            "UPDATE services SET probe_paused_until = NULL, updated_at = ?2 WHERE service_id = ?1",
            rusqlite::params![service_id, now],
        )
        .map_err(|e| ApiError::internal(format!("恢复探活失败：{e}")))?;
        return Ok(Json(json!({ "ok": true, "paused_until": Value::Null })));
    }
    let seconds = body
        .as_ref()
        .and_then(|v| v.get("seconds"))
        .and_then(|v| v.as_i64())
        .unwrap_or(600)
        .clamp(1, 86400);
    let until = time::now() + chrono::Duration::seconds(seconds);
    conn.execute(
        "UPDATE services SET probe_paused_until = ?2, updated_at = ?3 WHERE service_id = ?1",
        rusqlite::params![service_id, time::format_db(&until), now],
    )
    .map_err(|e| ApiError::internal(format!("暂停探活失败：{e}")))?;
    Ok(Json(json!({ "ok": true, "paused_until": time::format_iso(&until) })))
}

#[derive(Deserialize)]
struct LogsQuery {
    #[serde(default = "default_lines")]
    lines: i64,
}
fn default_lines() -> i64 {
    200
}

async fn service_logs(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(service_id): Path<String>,
    Query(q): Query<LogsQuery>,
) -> ApiResult<Json<Value>> {
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    let row = helpers::read_service(&conn, &service_id)
        .ok_or_else(|| ApiError::not_found("service not found"))?;
    let log_path = row.log_path.clone();

    let lines = q.lines.clamp(1, 5000);
    let (delivered, _cmd_id, result) = state
        .manager
        .send_command_result(
            &row.node_id,
            "service_logs",
            json!({"service_id": row.service_id, "lines": lines}),
            5.0,
        )
        .await;
    if !delivered {
        return Err(ApiError::service_unavailable("node is offline, 无法取回日志"));
    }
    match result {
        None => Ok(Json(json!({
            "service_id": service_id,
            "log_path": log_path,
            "lines": [],
            "note": "节点未返回日志（可能正在处理或已超时）",
        }))),
        Some(r) => Ok(Json(json!({
            "service_id": service_id,
            "log_path": log_path,
            "lines": r.get("lines").cloned().unwrap_or_else(|| json!([])),
            "total_bytes": r.get("total_bytes"),
            "status": r.get("status"),
        }))),
    }
}

async fn check_service(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(service_id): Path<String>,
) -> ApiResult<Json<Value>> {
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    let row = helpers::read_service(&conn, &service_id)
        .ok_or_else(|| ApiError::not_found("service not found"))?;

    let node_ip = node_ip(&state, &row.node_id);
    if node_ip.is_none() || row.port == 0 {
        return Err(ApiError::bad_request(
            "服务缺少可达地址（节点 IP 或端口为空），无法探活",
        ));
    }
    let path = row.health_url.trim_start_matches('/');
    let url = format!("http://{}:{}/{}", node_ip.unwrap(), row.port, path);

    let (ok, detail) = match probe_get(&state.http, &url).await {
        Ok(status) => (status < 400, format!("HTTP {status}")),
        Err(e) => (false, e),
    };

    let now = time::now_db();
    let new_status = if ok && row.status == service_status::ERROR {
        Some(service_status::RUNNING)
    } else if !ok && row.status == service_status::RUNNING {
        Some(service_status::ERROR)
    } else {
        None
    };

    conn.execute(
        "UPDATE services SET last_probe_at = ?2, probe_ok = ?3 WHERE service_id = ?1",
        rusqlite::params![service_id, now, if ok { 1i64 } else { 0 }],
    )
    .map_err(|e| ApiError::internal(format!("更新探活状态失败：{e}")))?;
    if let Some(st) = new_status {
        conn.execute(
            "UPDATE services SET status = ?2 WHERE service_id = ?1",
            rusqlite::params![service_id, st],
        )
        .map_err(|e| ApiError::internal(format!("更新服务状态失败：{e}")))?;
    }

    let fresh = helpers::read_service(&conn, &service_id)
        .ok_or_else(|| ApiError::not_found("service not found"))?;
    let mut out = fresh.out();
    if let Some(obj) = out.as_object_mut() {
        obj.insert(
            "probe".to_string(),
            json!({"url": url, "ok": ok, "detail": detail}),
        );
    }
    Ok(Json(out))
}

/// 探活 GET：复用全局 HTTP 客户端（契约 §2.4 禁止每请求新建），超时按请求设置。
async fn probe_get(client: &reqwest::Client, url: &str) -> Result<u16, String> {
    match client.get(url).timeout(Duration::from_secs(3)).send().await {
        Ok(resp) => Ok(resp.status().as_u16()),
        Err(e) => Err(e.to_string()),
    }
}

fn node_ip(state: &SharedState, node_id: &str) -> Option<String> {
    state
        .registry
        .get(node_id)
        .and_then(|v| v.get("ip").and_then(|i| i.as_str()).map(String::from))
        .filter(|s| !s.is_empty())
}

async fn service_action(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path((service_id, action)): Path<(String, String)>,
    body: axum::body::Bytes,
) -> ApiResult<Json<Value>> {
    if !matches!(
        action.as_str(),
        "start" | "stop" | "restart" | "probe-pause" | "probe-resume"
    ) {
        return Err(ApiError::bad_request(
            "action must be start, stop, restart, probe-pause or probe-resume",
        ));
    }
    let mut conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    let row = helpers::read_service(&conn, &service_id)
        .ok_or_else(|| ApiError::not_found("service not found"))?;
    if action == "probe-pause" || action == "probe-resume" {
        // start/stop/restart 不带 body；probe-pause 带 {"seconds": N}。没有 body 就当空。
        let payload: Option<Value> = if body.is_empty() {
            None
        } else {
            serde_json::from_slice(&body).ok()
        };
        return probe_pause_action(&conn, &service_id, &action, payload);
    }
    if state.registry.get(&row.node_id).is_none() {
        return Err(ApiError::not_found("node not found (service 指向的节点已不存在)"));
    }

    // ---- 停止段 ----
    if action == "stop" || action == "restart" {
        conn.execute(
            "UPDATE services SET status = ?2, pid = NULL, last_error = '' WHERE service_id = ?1",
            rusqlite::params![service_id, service_status::STOPPED],
        )
        .map_err(|e| ApiError::internal(format!("更新服务状态失败：{e}")))?;

        let (delivered, cmd_id) = state
            .manager
            .send_command(&row.node_id, "stop_service", json!({"service_id": service_id}), 0.0)
            .await;
        if !delivered {
            conn.execute(
                "UPDATE services SET status = 'error', last_error = 'node is offline or command delivery failed' WHERE service_id = ?1",
                [&service_id],
            )
            .map_err(|e| ApiError::internal(format!("更新服务状态失败：{e}")))?;
            return Ok(Json(action_out(&state, &service_id, &cmd_id, delivered)?));
        }
        if action == "stop" {
            return Ok(Json(action_out(&state, &service_id, &cmd_id, delivered)?));
        }
    }

    // ---- 启动段：准入检查与状态写入同一事务（契约 §2.3）----
    // BEGIN IMMEDIATE：并发启动时准入判定与 STARTING 写入不可被插队。
    // 超时回滚用：取事务里读到的状态（restart 已经先停过，恢复的是停止后的状态）。
    let require_metrics = config::get().server.admission_require_metrics;
    let prev_status = {
        let tx = conn
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
            .map_err(|e| ApiError::internal(format!("开启事务失败：{e}")))?;
        let fresh = helpers::read_service(&tx, &service_id)
            .ok_or_else(|| ApiError::not_found("service not found"))?;
        let prev = fresh.status.clone();

        if fresh.mem_required_mb > 0 {
            let occupied = occupied_mem_mb(&tx, &fresh.node_id, &service_id);
            let rejection = match latest_mem_free_mb(&tx, &fresh.node_id) {
                Some(free) => {
                    let available = free - occupied;
                    if available < fresh.mem_required_mb {
                        Some(format!(
                            "资源准入失败：节点可用内存约 {free}MB，同节点已占用 {occupied}MB，剩余 {available}MB < 需求 {}MB",
                            fresh.mem_required_mb
                        ))
                    } else {
                        None
                    }
                }
                // 契约 §2.3：拿不到内存指标时默认拒绝（可用配置改成放行）。
                None if require_metrics => Some(
                    "资源准入失败：拿不到节点内存指标，按配置默认拒绝启动".to_string(),
                ),
                None => None,
            };
            if let Some(message) = rejection {
                tx.execute(
                    "UPDATE services SET status = 'error', last_error = ?2 WHERE service_id = ?1",
                    rusqlite::params![service_id, message],
                )
                .map_err(|e| ApiError::internal(format!("更新服务状态失败：{e}")))?;
                tx.commit()
                    .map_err(|e| ApiError::internal(format!("提交事务失败：{e}")))?;
                return Err(ApiError::conflict(message));
            }
        }

        // 契约 §2.3：crashed 服务仍占用端口 —— 同节点同端口的其它占用服务一律拒绝启动。
        if fresh.port > 0 {
            if let Some(rival) = find_port_rival(&tx, &fresh.node_id, fresh.port, &service_id) {
                let message = format!(
                    "端口 {} 已被同节点的占用服务 {} 占用（含 crashed），不可同时启动",
                    fresh.port, rival
                );
                tx.execute(
                    "UPDATE services SET status = 'error', last_error = ?2 WHERE service_id = ?1",
                    rusqlite::params![service_id, message],
                )
                .map_err(|e| ApiError::internal(format!("更新服务状态失败：{e}")))?;
                tx.commit()
                    .map_err(|e| ApiError::internal(format!("提交事务失败：{e}")))?;
                return Err(ApiError::conflict(format!(
                    "端口 {} 已被同节点的占用服务（{}）占用，不可同时启动",
                    fresh.port, rival
                )));
            }
        }

        if !fresh.mutex_group.is_empty() {
            if let Some(rival) = find_mutex_rival(&tx, &fresh) {
                let message = format!("互斥组 '{}' 已有运行中的服务 {}", fresh.mutex_group, rival);
                tx.execute(
                    "UPDATE services SET status = 'error', last_error = ?2 WHERE service_id = ?1",
                    rusqlite::params![service_id, message],
                )
                .map_err(|e| ApiError::internal(format!("更新服务状态失败：{e}")))?;
                tx.commit()
                    .map_err(|e| ApiError::internal(format!("提交事务失败：{e}")))?;
                return Err(ApiError::conflict(format!(
                    "互斥组 '{}' 已有运行中的服务（{}），不可同时启动",
                    fresh.mutex_group, rival
                )));
            }
        }

        tx.execute(
            "UPDATE services SET status = ?2, last_error = '' WHERE service_id = ?1",
            rusqlite::params![service_id, service_status::STARTING],
        )
        .map_err(|e| ApiError::internal(format!("更新服务状态失败：{e}")))?;
        tx.commit()
            .map_err(|e| ApiError::internal(format!("提交事务失败：{e}")))?;
        prev
    };

    let args: Value = row
        .args
        .as_deref()
        .and_then(|s| serde_json::from_str(s).ok())
        .unwrap_or_else(|| json!([]));
    // 契约 §2.3：start 必须等 Agent 回执；超时回 504 并把状态恢复成启动前的样子。
    let ack_timeout = config::get().command_ack_timeout_secs();
    let (delivered, cmd_id, ack) = state
        .manager
        .send_command_result(
            &row.node_id,
            "start_service",
            json!({
                "service_id": service_id,
                "command": row.command,
                "args": args,
                "auto_restart": row.auto_restart != 0,
                "auto_start": row.auto_start != 0,
            }),
            ack_timeout,
        )
        .await;
    if !delivered {
        conn.execute(
            "UPDATE services SET status = 'error', last_error = 'node is offline or command delivery failed' WHERE service_id = ?1",
            [&service_id],
        )
        .map_err(|e| ApiError::internal(format!("更新服务状态失败：{e}")))?;
        return Ok(Json(action_out(&state, &service_id, &cmd_id, delivered)?));
    }
    if ack.is_none() {
        // 契约 §2.3：超时 504，状态保持原样（回到启动前），并把原因写进 last_error。
        let reason = format!("等待 Agent 回执超时（{ack_timeout} 秒），服务未启动");
        conn.execute(
            "UPDATE services SET status = ?2, last_error = ?3 WHERE service_id = ?1",
            rusqlite::params![service_id, prev_status, reason],
        )
        .map_err(|e| ApiError::internal(format!("更新服务状态失败：{e}")))?;
        return Err(ApiError::gateway_timeout(reason));
    }
    Ok(Json(action_out(&state, &service_id, &cmd_id, delivered)?))
}

fn action_out(state: &SharedState, service_id: &str, cmd_id: &str, delivered: bool) -> ApiResult<Value> {
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    let row = helpers::read_service(&conn, service_id)
        .ok_or_else(|| ApiError::not_found("service not found"))?;
    let mut out = row.out();
    if let Some(obj) = out.as_object_mut() {
        obj.insert("command_id".to_string(), json!(cmd_id));
        obj.insert("delivered".to_string(), json!(delivered));
    }
    Ok(out)
}

fn latest_mem_free_mb(conn: &rusqlite::Connection, node_id: &str) -> Option<i64> {
    let row: Option<(Option<i64>, Option<i64>)> = conn
        .query_row(
            "SELECT mem_total, mem_used FROM metric_samples WHERE node_id = ?1 ORDER BY ts DESC LIMIT 1",
            [node_id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .ok();
    let (total, used) = match row {
        Some((Some(t), Some(u))) => (t, u),
        _ => return None,
    };
    Some((total - used).max(0) / (1024 * 1024))
}

/// 同节点其它「占用中」服务声明的内存需求之和（MB）。
fn occupied_mem_mb(conn: &rusqlite::Connection, node_id: &str, service_id: &str) -> i64 {
    let states = enums::service_occupying_states();
    let placeholders = vec!["?"; states.len()].join(",");
    let sql = format!(
        "SELECT COALESCE(SUM(mem_required_mb), 0) FROM services WHERE node_id = ?1 \
         AND service_id != ?2 AND status IN ({placeholders})"
    );
    let mut params: Vec<Box<dyn rusqlite::ToSql>> = vec![
        Box::new(node_id.to_string()),
        Box::new(service_id.to_string()),
    ];
    for s in states {
        params.push(Box::new(s.to_string()));
    }
    conn.query_row(&sql, rusqlite::params_from_iter(params), |r| r.get::<_, i64>(0))
        .unwrap_or(0)
}

/// 同节点同端口的其它「占用中」服务（含 crashed）。契约 §2.3：crashed 仍占端口。
fn find_port_rival(
    conn: &rusqlite::Connection,
    node_id: &str,
    port: i64,
    service_id: &str,
) -> Option<String> {
    let states = enums::service_occupying_states();
    let placeholders = vec!["?"; states.len()].join(",");
    let sql = format!(
        "SELECT name FROM services WHERE node_id = ?1 AND port = ?2 \
         AND service_id != ?3 AND status IN ({placeholders}) LIMIT 1"
    );
    let mut params: Vec<Box<dyn rusqlite::ToSql>> = vec![
        Box::new(node_id.to_string()),
        Box::new(port),
        Box::new(service_id.to_string()),
    ];
    for s in states {
        params.push(Box::new(s.to_string()));
    }
    conn.query_row(&sql, rusqlite::params_from_iter(params), |r| r.get::<_, String>(0))
        .ok()
}

fn find_mutex_rival(conn: &rusqlite::Connection, row: &helpers::ServiceRow) -> Option<String> {
    let states = enums::service_occupying_states();
    let placeholders = vec!["?"; states.len()].join(",");
    let sql = format!(
        "SELECT name FROM services WHERE node_id = ?1 AND mutex_group = ?2 \
         AND service_id != ?3 AND status IN ({placeholders}) LIMIT 1"
    );
    let mut params: Vec<Box<dyn rusqlite::ToSql>> = vec![
        Box::new(row.node_id.clone()),
        Box::new(row.mutex_group.clone()),
        Box::new(row.service_id.clone()),
    ];
    for s in states {
        params.push(Box::new(s.to_string()));
    }
    conn.query_row(&sql, rusqlite::params_from_iter(params), |r| r.get::<_, String>(0))
        .ok()
}

#[cfg(test)]
mod tests {
    use super::{find_port_rival, latest_mem_free_mb, occupied_mem_mb};
    use crate::enums::service_status;
    use rusqlite::Connection;

    fn setup() -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(
            "CREATE TABLE services (service_id TEXT PRIMARY KEY, node_id TEXT NOT NULL, \
             name TEXT NOT NULL, status TEXT NOT NULL, port INTEGER NOT NULL DEFAULT 0, \
             mem_required_mb INTEGER NOT NULL DEFAULT 0, mutex_group TEXT NOT NULL DEFAULT '');\
             CREATE TABLE metric_samples (node_id TEXT NOT NULL, ts TEXT NOT NULL, \
             mem_total INTEGER, mem_used INTEGER);",
        )
        .unwrap();
        conn
    }

    fn add_service(conn: &Connection, id: &str, status: &str, mem_mb: i64) {
        conn.execute(
            "INSERT INTO services (service_id, node_id, name, status, mem_required_mb, mutex_group) \
             VALUES (?1, 'n1', ?1, ?2, ?3, '')",
            rusqlite::params![id, status, mem_mb],
        )
        .unwrap();
    }

    fn add_service_on_port(conn: &Connection, id: &str, status: &str, port: i64, mem_mb: i64) {
        conn.execute(
            "INSERT INTO services (service_id, node_id, name, status, port, mem_required_mb, mutex_group) \
             VALUES (?1, 'n1', ?1, ?2, ?3, ?4, '')",
            rusqlite::params![id, status, port, mem_mb],
        )
        .unwrap();
    }

    #[test]
    fn port_rival_includes_crashed_and_excludes_self() {
        let conn = setup();
        add_service_on_port(&conn, "s-crashed", service_status::CRASHED, 8000, 0);
        add_service_on_port(&conn, "s-stopped", service_status::STOPPED, 8000, 0);
        add_service_on_port(&conn, "s-other-port", service_status::RUNNING, 8001, 0);
        // 契约 §2.3：crashed 仍占端口 —— 同节点同端口的其它占用服务要挡住启动。
        assert_eq!(
            find_port_rival(&conn, "n1", 8000, "self").as_deref(),
            Some("s-crashed")
        );
        // 自己不算；stopped 不算。
        assert!(find_port_rival(&conn, "n1", 8000, "s-crashed").is_none());
        // 另一个端口上的 running 服务照样会被查到；没有服务的端口与别的节点查不到。
        assert_eq!(
            find_port_rival(&conn, "n1", 8001, "self").as_deref(),
            Some("s-other-port")
        );
        assert!(find_port_rival(&conn, "n1", 8002, "self").is_none());
        assert!(find_port_rival(&conn, "n2", 8000, "self").is_none());
    }

    #[test]
    fn occupied_mem_counts_occupying_states_including_crashed() {
        let conn = setup();
        add_service(&conn, "s-running", service_status::RUNNING, 1000);
        add_service(&conn, "s-starting", service_status::STARTING, 500);
        add_service(&conn, "s-restarting", service_status::RESTARTING, 200);
        add_service(&conn, "s-crashed", service_status::CRASHED, 300);
        add_service(&conn, "s-stopped", service_status::STOPPED, 999);
        add_service(&conn, "s-error", service_status::ERROR, 888);
        // 契约 §2.3：starting + running + restarting + crashed 都算占用；stopped / error 不占。
        assert_eq!(occupied_mem_mb(&conn, "n1", "self"), 2000);
        // 自己不计入。
        assert_eq!(occupied_mem_mb(&conn, "n1", "s-running"), 1000);
        // 别的节点不计入。
        assert_eq!(occupied_mem_mb(&conn, "n2", "self"), 0);
    }

    #[test]
    fn latest_mem_free_is_none_without_usable_samples() {
        let conn = setup();
        // 没有样本：准入按配置默认拒绝，所以这里必须是 None。
        assert!(latest_mem_free_mb(&conn, "n1").is_none());
        conn.execute(
            "INSERT INTO metric_samples (node_id, ts, mem_total, mem_used) \
             VALUES ('n1', '2026-01-01 00:00:00.000000', ?1, ?2)",
            rusqlite::params![8i64 * 1024 * 1024 * 1024, 6i64 * 1024 * 1024 * 1024],
        )
        .unwrap();
        assert_eq!(latest_mem_free_mb(&conn, "n1"), Some(2048));
        // 最新一条的指标列是 NULL：同样按「拿不到」处理。
        conn.execute(
            "INSERT INTO metric_samples (node_id, ts, mem_total, mem_used) \
             VALUES ('n1', '2026-01-02 00:00:00.000000', NULL, NULL)",
            [],
        )
        .unwrap();
        assert!(latest_mem_free_mb(&conn, "n1").is_none());
    }
}
