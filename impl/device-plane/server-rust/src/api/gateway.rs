//! 网关转发路由（§7 最简网关）。与 Python api/routes_gateway.py 对齐。
//!
//! `/gateway/{service_id}/{path}` → `http://{node.ip}:{service.port}/{path}`，
//! 透传方法/头/体/查询参数；每转一次记耗时与计数（见 services::gateway）。
//!
//! 契约 §2.4 的三条硬要求：
//! 1. **流式透传**：上游 Content-Type 是 `text/event-stream` / `application/x-ndjson`
//!    时必须边收边发（否则 SSE 的 TTFT 完全失真 —— 整包读完才吐第一个字）。
//! 2. **超时读配置**：`config.server.gateway_timeout`（原为硬编码 10s），超时 504。
//! 3. **凭据剥离**：转发前移除 `x-auth-token` / `x-download-token` / `x-transfer-token`
//!    请求头与 `token` 查询参数 —— 平台自己的凭据绝不能落到手机上。

use std::future::Future;
use std::pin::Pin;
use std::sync::Arc;
use std::task::{Context, Poll};
use std::time::{Duration, Instant};

use axum::body::{Body, Bytes};
use axum::extract::{Path as AxPath, RawQuery, State};
use axum::http::{HeaderMap, Method, StatusCode};
use axum::response::Response;
use axum::routing::{get, MethodRouter};
use axum::{Json, Router};
use futures::{Stream, StreamExt};
use serde_json::Value;

use crate::api::auth::SharedAuth;
use crate::api::helpers;
use crate::error::{ApiError, ApiResult};
use crate::state::AppState;

type SharedState = Arc<AppState>;

/// 转发前必须剥离的凭据头（契约 §2.4）。
const CREDENTIAL_HEADERS: &[&str] = &["x-auth-token", "x-download-token", "x-transfer-token"];

/// axum 错误类型别名（与 Body::from_stream 的错误约束一致）。
type BoxError = Box<dyn std::error::Error + Send + Sync>;

pub fn router() -> Router<SharedState> {
    Router::new()
        .route("/gateway/{service_id}/stats", get(gateway_stats))
        .route("/gateway/{service_id}", forward_router(forward_root))
        .route("/gateway/{service_id}/{*path}", forward_router(forward_path))
}

/// 只透传 Python 版支持的方法（GET/POST/PUT/DELETE/PATCH/OPTIONS/HEAD）。
fn forward_router<H, T>(handler: H) -> MethodRouter<SharedState>
where
    H: axum::handler::Handler<T, SharedState> + Clone,
    T: Send + Sync + 'static,
{
    get(handler.clone())
        .post(handler.clone())
        .put(handler.clone())
        .delete(handler.clone())
        .patch(handler.clone())
        .options(handler.clone())
        .head(handler)
}

async fn gateway_stats(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    AxPath(service_id): AxPath<String>,
) -> ApiResult<Json<Value>> {
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    if helpers::read_service(&conn, &service_id).is_none() {
        return Err(ApiError::not_found("service not found"));
    }
    Ok(Json(state.gateway.get(&service_id)))
}

async fn forward_root(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    AxPath(service_id): AxPath<String>,
    method: Method,
    headers: HeaderMap,
    RawQuery(query): RawQuery,
    body: Bytes,
) -> ApiResult<Response> {
    do_forward(&state, &service_id, "", method, headers, body, query).await
}

async fn forward_path(
    _auth: SharedAuth,
    State(state): State<SharedState>,
    AxPath((service_id, path)): AxPath<(String, String)>,
    method: Method,
    headers: HeaderMap,
    RawQuery(query): RawQuery,
    body: Bytes,
) -> ApiResult<Response> {
    do_forward(&state, &service_id, &path, method, headers, body, query).await
}

fn is_hop_by_hop(name: &str) -> bool {
    matches!(
        name,
        "host" | "content-length" | "transfer-encoding"
    )
}

/// 上游是否需要流式透传。
///
/// SSE（text/event-stream）与 NDJSON（application/x-ndjson）都是"边生成边吐"的，
/// 整包缓冲会让首字延迟等于整个响应时长 —— TTFT 直接失真。
pub fn is_streaming_content_type(headers: &HeaderMap) -> bool {
    let ct = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .to_ascii_lowercase();
    ct.contains("text/event-stream") || ct.contains("application/x-ndjson")
}

/// 从查询串里剔除 `token` 参数（凭据不得转发到设备）。
///
/// 平台自己的 REST 鉴权允许 `?token=` 传参（见 api::auth），但那是**平台**的凭据；
/// 转发到手机时必须拿掉，否则手机日志 / 第三方组件会看到集群令牌。
pub fn strip_token_query(query: Option<&str>) -> Option<String> {
    let q = query?;
    if q.is_empty() {
        return None;
    }
    let kept: Vec<&str> = q
        .split('&')
        .filter(|pair| !pair.is_empty())
        .filter(|pair| {
            let key = pair.split('=').next().unwrap_or("");
            !key.eq_ignore_ascii_case("token")
        })
        .collect();
    if kept.is_empty() {
        None
    } else {
        Some(kept.join("&"))
    }
}

/// 流式响应体的包装：结束时把 inflight 减一，并在长时间无数据时中断。
struct TrackedStream {
    inner: Pin<Box<dyn Stream<Item = Result<Bytes, BoxError>> + Send>>,
    stats: Arc<crate::services::gateway::GatewayStats>,
    service_id: String,
    /// 空闲计时器：两次数据之间超过网关超时就中断（防止设备挂死后连接一直占着）。
    idle: Pin<Box<tokio::time::Sleep>>,
    idle_dur: Duration,
    done: bool,
}

impl TrackedStream {
    fn new(
        inner: impl Stream<Item = Result<Bytes, BoxError>> + Send + 'static,
        stats: Arc<crate::services::gateway::GatewayStats>,
        service_id: String,
        idle_dur: Duration,
    ) -> Self {
        Self {
            inner: Box::pin(inner),
            stats,
            service_id,
            idle: Box::pin(tokio::time::sleep(idle_dur)),
            idle_dur,
            done: false,
        }
    }

    fn finish(&mut self) {
        if !self.done {
            self.done = true;
            self.stats.end_request(&self.service_id);
        }
    }
}

impl Stream for TrackedStream {
    type Item = Result<Bytes, BoxError>;

    fn poll_next(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Option<Self::Item>> {
        let this = self.get_mut();
        match this.inner.as_mut().poll_next(cx) {
            Poll::Ready(Some(item)) => {
                this.idle
                    .as_mut()
                    .reset(tokio::time::Instant::now() + this.idle_dur);
                if item.is_err() {
                    this.finish();
                }
                Poll::Ready(Some(item))
            }
            Poll::Ready(None) => {
                this.finish();
                Poll::Ready(None)
            }
            Poll::Pending => {
                if this.idle.as_mut().poll(cx).is_ready() {
                    this.finish();
                    return Poll::Ready(Some(Err(Box::new(GatewayIdleTimeout) as BoxError)));
                }
                Poll::Pending
            }
        }
    }
}

impl Drop for TrackedStream {
    fn drop(&mut self) {
        self.finish();
    }
}

/// 流式转发期间的空闲超时。
#[derive(Debug)]
struct GatewayIdleTimeout;

impl std::fmt::Display for GatewayIdleTimeout {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "网关流式转发空闲超时")
    }
}

impl std::error::Error for GatewayIdleTimeout {}

async fn do_forward(
    state: &SharedState,
    service_id: &str,
    path: &str,
    method: Method,
    headers: HeaderMap,
    body: Bytes,
    query: Option<String>,
) -> ApiResult<Response> {
    let conn = state
        .pool
        .get()
        .map_err(|e| ApiError::internal(format!("数据库连接失败：{e}")))?;
    let svc = helpers::read_service(&conn, service_id)
        .ok_or_else(|| ApiError::not_found("service not found"))?;

    let node_ip = state
        .registry
        .get(&svc.node_id)
        .and_then(|v| v.get("ip").and_then(|i| i.as_str()).map(String::from))
        .filter(|s| !s.is_empty());
    if node_ip.is_none() || svc.port == 0 {
        return Err(ApiError::bad_request(
            "服务缺少可达地址（节点 IP 或端口为空），无法转发",
        ));
    }

    let mut url = format!("http://{}:{}/{}", node_ip.unwrap(), svc.port, path.trim_start_matches('/'));
    if let Some(q) = strip_token_query(query.as_deref()) {
        url = format!("{url}?{q}");
    }

    let req_method = reqwest::Method::from_bytes(method.as_str().as_bytes())
        .map_err(|e| ApiError::bad_request(format!("不支持的方法：{e}")))?;

    let mut rh = reqwest::header::HeaderMap::new();
    for (name, value) in headers.iter() {
        let lower = name.as_str().to_ascii_lowercase();
        if is_hop_by_hop(&lower) {
            continue;
        }
        // 凭据剥离：平台自己的令牌不转发到设备。
        if CREDENTIAL_HEADERS.contains(&lower.as_str()) {
            continue;
        }
        if let (Ok(n), Ok(v)) = (
            reqwest::header::HeaderName::from_bytes(name.as_str().as_bytes()),
            reqwest::header::HeaderValue::from_bytes(value.as_bytes()),
        ) {
            rh.insert(n, v);
        }
    }

    // 超时读配置（不再硬编码 10s）。
    let timeout = Duration::from_secs_f64(state.config.gateway_timeout_secs());
    let t0 = Instant::now();
    state.gateway.begin_request(service_id);

    // ---- 发请求 + 等响应头 ----
    let resp = match tokio::time::timeout(
        timeout,
        state
            .http
            .request(req_method, url.as_str())
            .headers(rh)
            .body(body)
            .send(),
    )
    .await
    {
        Ok(Ok(resp)) => resp,
        Ok(Err(e)) => {
            state.gateway.end_request(service_id);
            let ms = t0.elapsed().as_secs_f64() * 1000.0;
            state.gateway.record(service_id, false, ms, None);
            return Err(ApiError::bad_gateway(format!("网关转发失败：{e}")));
        }
        Err(_elapsed) => {
            state.gateway.end_request(service_id);
            let ms = t0.elapsed().as_secs_f64() * 1000.0;
            state.gateway.record(service_id, false, ms, None);
            return Err(ApiError::gateway_timeout(format!(
                "网关转发超时：{:.1}s 内未拿到上游响应",
                timeout.as_secs_f64()
            )));
        }
    };

    let status = resp.status().as_u16();
    let resp_headers = resp.headers().clone();
    let streaming = is_streaming_content_type(&resp_headers);

    let mut builder =
        Response::builder().status(StatusCode::from_u16(status).unwrap_or(StatusCode::BAD_GATEWAY));
    for (name, value) in resp_headers.iter() {
        let lower = name.as_str().to_ascii_lowercase();
        if is_hop_by_hop(&lower) {
            continue;
        }
        builder = builder.header(name.clone(), value.clone());
    }

    // ---- 流式透传 ----
    if streaming {
        // 计时口径：到**响应头**为止（= 首字延迟 TTFT）。整条流的总耗时无法在
        // 转发完成前知道，用它会把 TTFT 淹没在总时长里 —— 那正是要修的失真。
        let ms = t0.elapsed().as_secs_f64() * 1000.0;
        state.gateway.record(service_id, status < 400, ms, Some(status as i64));
        let stream = resp
            .bytes_stream()
            .map(|r| r.map_err(|e| -> BoxError { Box::new(e) }));
        let tracked = TrackedStream::new(
            stream,
            state.gateway.clone(),
            service_id.to_string(),
            timeout,
        );
        let response = builder
            .body(Body::from_stream(tracked))
            .map_err(|e| ApiError::internal(format!("构造转发响应失败：{e}")))?;
        return Ok(response);
    }

    // ---- 缓冲型响应 ----
    let bytes = match tokio::time::timeout(timeout, resp.bytes()).await {
        Ok(Ok(b)) => b,
        Ok(Err(e)) => {
            state.gateway.end_request(service_id);
            let ms = t0.elapsed().as_secs_f64() * 1000.0;
            state.gateway.record(service_id, false, ms, Some(status as i64));
            return Err(ApiError::bad_gateway(format!("读取转发响应失败：{e}")));
        }
        Err(_elapsed) => {
            state.gateway.end_request(service_id);
            let ms = t0.elapsed().as_secs_f64() * 1000.0;
            state.gateway.record(service_id, false, ms, Some(status as i64));
            return Err(ApiError::gateway_timeout(format!(
                "网关转发超时：{:.1}s 内未读完上游响应",
                timeout.as_secs_f64()
            )));
        }
    };
    let ms = t0.elapsed().as_secs_f64() * 1000.0;
    state.gateway.record(service_id, status < 400, ms, Some(status as i64));
    state.gateway.end_request(service_id);

    let response = builder
        .body(Body::from(bytes))
        .map_err(|e| ApiError::internal(format!("构造转发响应失败：{e}")))?;
    Ok(response)
}
