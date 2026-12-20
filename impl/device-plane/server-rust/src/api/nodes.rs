//! 节点接口。与 Python api/routes_nodes.py 对齐。
//!
//! 快照（NodeOut）统一由 `NodeRegistry` 产出，这里不再手写字段列表 ——
//! 参见 schemas/__init__.py NodeOut 与 node_registry::NodeRow::snapshot。

use std::sync::Arc;

use axum::extract::{Path, Query, State};
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use serde::Deserialize;
use serde_json::{json, Value};

use crate::api::auth::SharedAuth;
use crate::api::helpers;
use crate::error::{ApiError, ApiResult};
use crate::services::leases::{self, AcquireError};
use crate::services::metrics_query;
use crate::state::AppState;
use crate::time;

type SharedState = Arc<AppState>;

pub fn router() -> Router<SharedState> {
    Router::new()
        .route("/nodes", get(list_nodes))
        .route("/nodes/{node_id}", get(get_node).patch(update_node).delete(delete_node))
        .route("/nodes/{node_id}/metrics", get(node_metrics))
        .route("/nodes/{node_id}/metrics/latest", get(node_metrics_latest))
        .route("/nodes/{node_id}/metrics/collect", post(node_metrics_collect))
        .route("/nodes/{node_id}/lease", get(get_lease).post(acquire_lease))
        .route("/nodes/{node_id}/lease/{lease_id}", delete(release_lease))
        .route("/nodes/{node_id}/services", get(node_services))
}

#[derive(Deserialize)]
struct ListQuery {
    status: Option<String>,
}

async fn list_nodes(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Query(q): Query<ListQuery>,
) -> Json<Value> {
    let items = state.registry.list(q.status.as_deref());
    let total = items.len();
    Json(json!({ "items": items, "total": total }))
}

async fn get_node(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(node_id): Path<String>,
) -> ApiResult<Json<Value>> {
    match state.registry.get(&node_id) {
        Some(item) => Ok(Json(item)),
        None => Err(ApiError::not_found(format!("节点不存在: {node_id}"))),
    }
}

#[derive(Deserialize)]
struct UpdateIn {
    name: String,
    #[serde(default)]
    note: Option<String>,
}

async fn update_node(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(node_id): Path<String>,
    Json(body): Json<UpdateIn>,
) -> ApiResult<Json<Value>> {
    let name = body.name.trim();
    if name.is_empty() || name.chars().count() > 128 {
        return Err(ApiError::bad_request("name 长度需在 1..128 之间"));
    }
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    let affected = conn
        .execute(
            "UPDATE nodes SET name = ?2, note = COALESCE(?3, note), updated_at = ?4 WHERE node_id = ?1",
            rusqlite::params![node_id, name, body.note, time::now_db()],
        )
        .map_err(|e| ApiError::internal(format!("更新节点失败：{e}")))?;
    if affected == 0 {
        return Err(ApiError::not_found(format!("节点不存在: {node_id}")));
    }
    drop(conn);
    match state.registry.get(&node_id) {
        Some(item) => Ok(Json(item)),
        None => Err(ApiError::not_found(format!("节点不存在: {node_id}"))),
    }
}

async fn delete_node(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(node_id): Path<String>,
) -> ApiResult<Json<Value>> {
    if !state.registry.delete(&node_id) {
        return Err(ApiError::not_found(format!("节点不存在: {node_id}")));
    }
    Ok(Json(json!({ "ok": true, "node_id": node_id })))
}

#[derive(Deserialize)]
struct MetricsQuery {
    #[serde(default = "default_minutes")]
    minutes: i64,
    #[serde(default = "default_limit")]
    limit: i64,
    /// 契约 §2.2：ISO-8601 窗口起点（优先于 minutes）。
    #[serde(default)]
    from: Option<String>,
    /// 契约 §2.2：ISO-8601 窗口终点。
    #[serde(default)]
    until: Option<String>,
    /// 契约 §2.2：raw | minute | hour；缺省按 tier_plan 自动选层。
    #[serde(default)]
    tier: Option<String>,
    /// 契约 §2.2：降采样桶宽（秒），仅 raw 生效。
    #[serde(default)]
    interval: Option<i64>,
}
fn default_minutes() -> i64 {
    30
}
fn default_limit() -> i64 {
    500
}

async fn node_metrics(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(node_id): Path<String>,
    Query(q): Query<MetricsQuery>,
) -> ApiResult<Json<Value>> {
    let minutes = q.minutes.clamp(1, 60 * 24 * 365);
    let limit = q.limit.clamp(1, 5000) as usize;
    if state.registry.get(&node_id).is_none() {
        return Err(ApiError::not_found(format!("节点不存在: {node_id}")));
    }
    // 契约 §2.2：from / until（ISO-8601）优先，缺省退回 minutes 窗口。
    let now = time::now();
    let since = q
        .from
        .as_deref()
        .and_then(metrics_query::parse_iso)
        .unwrap_or(now - chrono::Duration::minutes(minutes));
    let until = q
        .until
        .as_deref()
        .and_then(metrics_query::parse_iso)
        .unwrap_or(now);
    if until <= since {
        return Err(ApiError::bad_request("until 必须晚于 from"));
    }
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    let tier = q.tier.as_deref().unwrap_or("").trim().to_ascii_lowercase();
    let (mut rows, tiers): (Vec<crate::services::metrics_query::MetricRow>, Vec<String>) =
        if matches!(tier.as_str(), "raw" | "minute" | "hour") {
            // 指定层：只取该层。
            let picked = metrics_query::fetch_tier(&conn, &node_id, &tier, since, until);
            (picked, vec![tier.clone()])
        } else {
            // 未指定层：按 tier_plan 自动选层（保留 minutes / limit 的既有行为）。
            let (history, plan) =
                metrics_query::fetch_history(&conn, &[node_id.clone()], since, until);
            (
                history.into_iter().map(|(row, _)| row).collect(),
                plan.iter().map(|(t, _, _)| t.clone()).collect(),
            )
        };
    // interval 仅对 raw 生效。
    if tier == "raw" {
        if let Some(interval) = q.interval {
            rows = metrics_query::downsample(rows, interval);
        }
    }
    if rows.len() > limit {
        rows = rows.split_off(rows.len() - limit);
    }
    let items: Vec<Value> = rows.iter().map(|r| r.api_json()).collect();
    Ok(Json(json!({
        "node_id": node_id,
        "count": items.len(),
        "items": items,
        "tiers": tiers,
    })))
}

async fn node_metrics_latest(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(node_id): Path<String>,
) -> ApiResult<Json<Value>> {
    if state.registry.get(&node_id).is_none() {
        return Err(ApiError::not_found(format!("节点不存在: {node_id}")));
    }
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    let samples = metrics_query::latest_samples(&conn, Some(&[node_id.clone()]));
    match samples.get(&node_id) {
        Some(row) => Ok(Json(row.api_json())),
        None => Ok(Json(Value::Null)),
    }
}

// ---------------------------------------------------------------- 压测租约（契约 §2.1）

#[derive(Deserialize)]
struct LeaseAcquireIn {
    #[serde(default)]
    holder: String,
    #[serde(default)]
    purpose: String,
    #[serde(default)]
    experiment_id: String,
    #[serde(default)]
    ttl_seconds: Option<i64>,
}

/// GET /nodes/{node_id}/lease → {"lease": null} 或租约对象（过期租约视为不存在）。
async fn get_lease(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(node_id): Path<String>,
) -> ApiResult<Json<Value>> {
    if state.registry.get(&node_id).is_none() {
        return Err(ApiError::not_found(format!("节点不存在: {node_id}")));
    }
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    let lease = leases::read_active_lease(&conn, &node_id, &time::now_db());
    Ok(Json(json!({ "lease": lease.map(|row| row.out()) })))
}

/// POST /nodes/{node_id}/lease → 200 带 acquired:true；409 附对方租约；404 不存在；503 离线。
async fn acquire_lease(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(node_id): Path<String>,
    Json(body): Json<LeaseAcquireIn>,
) -> ApiResult<Json<Value>> {
    if state.registry.get(&node_id).is_none() {
        return Err(ApiError::not_found(format!("节点不存在: {node_id}")));
    }
    let holder = body.holder.trim().to_string();
    if holder.is_empty() {
        return Err(ApiError::bad_request("holder 不能为空"));
    }
    if !state
        .manager
        .online_node_ids()
        .await
        .iter()
        .any(|id| id == &node_id)
    {
        return Err(ApiError::service_unavailable(format!("节点离线: {node_id}")));
    }
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    match leases::acquire(
        &conn,
        &node_id,
        &holder,
        body.purpose.trim(),
        body.experiment_id.trim(),
        body.ttl_seconds,
    ) {
        Ok(lease) => {
            let mut out = lease.out();
            if let Some(obj) = out.as_object_mut() {
                obj.insert("acquired".to_string(), json!(true));
            }
            Ok(Json(out))
        }
        Err(AcquireError::Conflict(existing)) => {
            Err(ApiError::conflict("节点已被占用").with_extra(json!({ "lease": existing.out() })))
        }
        Err(AcquireError::Db(e)) => Err(ApiError::internal(format!("申请租约失败：{e}"))),
    }
}

/// DELETE /nodes/{node_id}/lease/{lease_id} → 幂等：重复释放仍 200，released=false。
async fn release_lease(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path((node_id, lease_id)): Path<(String, String)>,
) -> ApiResult<Json<Value>> {
    if state.registry.get(&node_id).is_none() {
        return Err(ApiError::not_found(format!("节点不存在: {node_id}")));
    }
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    let released = leases::release(&conn, &node_id, &lease_id);
    Ok(Json(json!({ "ok": true, "released": released })))
}

// ---------------------------------------------------------------- 立即采集（契约 §2.2）

/// POST /nodes/{node_id}/metrics/collect → 立即下发一次 collect_metrics；503 节点离线。
async fn node_metrics_collect(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(node_id): Path<String>,
) -> ApiResult<Json<Value>> {
    if state.registry.get(&node_id).is_none() {
        return Err(ApiError::not_found(format!("节点不存在: {node_id}")));
    }
    let (delivered, _cmd_id) = state
        .manager
        .send_command(&node_id, "collect_metrics", json!({}), 0.0)
        .await;
    if !delivered {
        return Err(ApiError::service_unavailable(format!("节点离线: {node_id}")));
    }
    Ok(Json(json!({ "ok": true, "requested_at": time::format_iso(&time::now()) })))
}

async fn node_services(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    Path(node_id): Path<String>,
) -> ApiResult<Json<Value>> {
    if state.registry.get(&node_id).is_none() {
        return Err(ApiError::not_found(format!("节点不存在: {node_id}")));
    }
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    let items = helpers::list_service_summaries(&conn, &node_id);
    let total = items.len();
    Ok(Json(json!({ "items": items, "total": total })))
}
