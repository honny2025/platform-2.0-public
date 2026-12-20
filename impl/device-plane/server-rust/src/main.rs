//! edge-cluster 平台服务端入口（Rust 重写版）。
//!
//! 与 Python app/main.py 的生命周期逐项对齐：
//! 载入配置 → 建表 → 装配各服务单例 → 安全自检 → 归零残留在线态 →
//! 启动 UDP 发现 / 心跳巡检 / 部署队列 / 服务看门狗 → 挂载路由 → 监听 8000。

mod api;
mod audit;
mod config;
mod connection;
mod db;
mod enums;
mod error;
mod event_bus;
mod security;
mod services;
mod state;
mod time;
mod util;

use std::net::SocketAddr;
use std::sync::Arc;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    // 配置必须在任何后台任务之前就绪：discovery / heartbeat / watchdog 都会读 config::get()。
    let config = config::load_config(None);
    config.ensure_dirs()?;
    config::init_global(config.clone());

/// 把配置里的 host 解析成监听地址。
///
/// 支持三种写法：IP（"0.0.0.0" / "127.0.0.1" / "::1"）、"localhost"、以及可解析的主机名。
/// 空串按 "0.0.0.0"（全网卡）处理 —— 与历史行为一致。
fn resolve_bind_addr(host: &str, port: u16) -> Result<SocketAddr, String> {
    use std::net::{IpAddr, Ipv4Addr, ToSocketAddrs};
    let h = host.trim();
    let ip: IpAddr = if h.is_empty() {
        IpAddr::V4(Ipv4Addr::UNSPECIFIED)
    } else if let Ok(ip) = h.parse::<IpAddr>() {
        ip
    } else if h.eq_ignore_ascii_case("localhost") {
        IpAddr::V4(Ipv4Addr::LOCALHOST)
    } else {
        (h, port)
            .to_socket_addrs()
            .map_err(|e| format!("无法解析监听地址 {h:?}：{e}"))?
            .next()
            .ok_or_else(|| format!("监听地址 {h:?} 解析后为空"))?
            .ip()
    };
    Ok(SocketAddr::new(ip, port))
}

    // 安全自检：共享 token 仍是默认值且未显式放行 → **拒绝启动**。
    // 放在任何写库 / 起后台任务之前：连数据目录都不该被默认凭据的实例碰到。
    if let Err(reason) = security::check_default_token_policy() {
        return Err(reason.into());
    }

    let pool = db::open_pool(&config.db_file())?;
    {
        let conn = pool.get()?;
        db::init_db(&conn)?;
    }

    // ---- 服务单例（顺序对应 Python main.py 的 import）----
    let bus = event_bus::EventBus::new();
    let manager = connection::ConnectionManager::new();
    let registry = Arc::new(services::node_registry::NodeRegistry::new(
        pool.clone(),
        bus.clone(),
    ));
    let download_tokens = Arc::new(services::model_tokens::DownloadTokens::new());
    let deploy_queue = services::deploy_queue::DeployQueue::new(
        manager.clone(),
        pool.clone(),
        download_tokens.clone(),
    );
    let watchdog = services::service_watchdog::ServiceWatchdog::new(manager.clone(), pool.clone());
    let transfers = Arc::new(services::file_transfers::TransferService::new(pool.clone()));
    let gateway = Arc::new(services::gateway::GatewayStats::new());

    // 全局复用的 HTTP 客户端（契约 §2.4：网关禁止每请求新建）。
    // 连接池让压测时同一台手机的多次转发复用 TCP 连接，TTFT 不再全是握手开销。
    let http = reqwest::Client::builder()
        .pool_max_idle_per_host(64)
        .build()
        .map_err(|e| format!("构造全局 HTTP 客户端失败：{e}"))?;

    let state = state::AppState::new(
        config.clone(),
        pool.clone(),
        bus.clone(),
        manager.clone(),
        registry.clone(),
        deploy_queue.clone(),
        watchdog.clone(),
        download_tokens,
        transfers,
        gateway,
        http,
    );

    // 安全自检已在 init_global 之后立即做过（见上），此处不再重复告警。

    // 平台刚启动不可能持有 Agent 连接：把库里残留的 online 归零，避免"假在线"。
    let _ = registry.reset_online_on_boot();

    // ---- 启动后台任务 ----
    services::discovery::spawn_discovery(bus.clone());
    services::heartbeat_monitor::spawn_heartbeat_monitor(pool.clone(), bus.clone());
    deploy_queue.start(); // 部署下发队列（并发上限 2）
    watchdog.start(); // 服务看门狗：周期探活 + 崩溃收敛 + 重连恢复

    let app = api::build_router(state);

    let addr = resolve_bind_addr(&config.server.host, config.server.port)?;
    let listener = tokio::net::TcpListener::bind(addr).await?;
    println!(
        "edge-cluster-server v0.5.0-m5 listening on http://{addr} (db={}, discovery={})",
        config.db_file().display(),
        config.server.discovery_port
    );

    // 优雅退出：收到 Ctrl+C / 终止信号时先关闭全部 Agent 连接（与 Python 版
    // lifespan 的 `manager.close_all()` 对齐），再由 axum 正常收尾。
    let shutdown = async move {
        let _ = tokio::signal::ctrl_c().await;
        println!("收到退出信号，正在关闭所有 Agent 连接...");
        manager.close_all().await;
    };

    axum::serve(
        listener,
        app.into_make_service_with_connect_info::<SocketAddr>(),
    )
    .with_graceful_shutdown(shutdown)
    .await?;
    Ok(())
}
