//! 鉴权：共享 token + 每设备 token（需求 §8）。
//!
//! 三层令牌与 Python 版 app/core/security.py 对齐：
//! 1. 共享 token（server.token）：REST + 首次 WS 接入。
//! 2. 设备 token（nodes.device_token）：WS 握手，register_ack 下发。
//! 3. 传输/下载 token：一次性，见 model_tokens / file_transfers。

use crate::config;
use crate::db::DbPool;
use crate::time;

/// 常数时间比较，避免时序侧信道。
pub fn constant_time_eq(a: &str, b: &str) -> bool {
    let a = a.as_bytes();
    let b = b.as_bytes();
    if a.len() != b.len() {
        return false;
    }
    let mut diff = 0u8;
    for i in 0..a.len() {
        diff |= a[i] ^ b[i];
    }
    diff == 0
}

/// 校验是否为平台共享 token。
pub fn verify_token(token: Option<&str>) -> bool {
    let cfg = config::get();
    let expected = cfg.server.token.as_str();
    match token {
        Some(t) if !t.is_empty() => constant_time_eq(t, expected),
        _ => false,
    }
}

/// 校验是否为某台已登记设备的设备 token。命中返回 node_id。
pub fn verify_device_token(token: Option<&str>, pool: &DbPool) -> Option<String> {
    let t = token?;
    if t.is_empty() {
        return None;
    }
    let conn = pool.get().ok()?;
    let mut stmt = conn
        .prepare("SELECT node_id, device_token FROM nodes WHERE device_token != ''")
        .ok()?;
    let rows = stmt
        .query_map([], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
        })
        .ok()?;
    for r in rows.flatten() {
        if constant_time_eq(t, &r.1) {
            return Some(r.0);
        }
    }
    None
}

/// 把一个令牌翻译成"它是谁"，用于审计。
/// 返回 "shared-token" / "device:<node_id>" / None。
pub fn identify(token: Option<&str>, pool: &DbPool) -> Option<String> {
    if verify_token(token) {
        return Some("shared-token".to_string());
    }
    if let Some(nid) = verify_device_token(token, pool) {
        return Some(format!("device:{nid}"));
    }
    None
}

/// 是否为某台已登记设备签发过 token（用于 enforce_device_token 判定）。
pub fn any_device_token_exists(pool: &DbPool) -> bool {
    let conn = match pool.get() {
        Ok(c) => c,
        Err(_) => return false,
    };
    conn.query_row(
        "SELECT 1 FROM nodes WHERE device_token != '' LIMIT 1",
        [],
        |_| Ok(()),
    )
    .is_ok()
}

/// 为某台设备签发（或复用）device token。
/// 已有 token 且未强制轮换时原样返回。
pub fn issue_device_token(node_id: &str, pool: &DbPool, force: bool) -> String {
    let conn = match pool.get() {
        Ok(c) => c,
        Err(_) => return String::new(),
    };
    let existing: Option<String> = conn
        .query_row(
            "SELECT device_token FROM nodes WHERE node_id = ?1",
            [node_id],
            |r| r.get(0),
        )
        .ok();
    match existing {
        Some(tok) if !tok.is_empty() && !force => tok,
        _ => {
            let token = crate::util::new_urlsafe_token();
            let now = time::now_db();
            let _ = conn.execute(
                "UPDATE nodes SET device_token = ?1, device_token_issued_at = ?2 WHERE node_id = ?3",
                rusqlite::params![token, now, node_id],
            );
            token
        }
    }
}

/// 吊销某台设备的 token。返回是否确实吊销了一个。
#[allow(dead_code)] // 与 Python 版对齐，设备重置场景预留
pub fn revoke_device_token(node_id: &str, pool: &DbPool) -> bool {
    let conn = match pool.get() {
        Ok(c) => c,
        Err(_) => return false,
    };
    let had: bool = conn
        .query_row(
            "SELECT device_token != '' FROM nodes WHERE node_id = ?1",
            [node_id],
            |r| r.get::<_, bool>(0),
        )
        .unwrap_or(false);
    if !had {
        return false;
    }
    let _ = conn.execute(
        "UPDATE nodes SET device_token = '', device_token_issued_at = NULL WHERE node_id = ?1",
        [node_id],
    );
    true
}

/// 平台默认共享 token。仍是这个值 = 凭据等于没设。
pub const DEFAULT_SHARED_TOKEN: &str = "local-demo-not-for-production";

/// 醒目告警横幅（默认 token 场景）。
fn print_default_token_banner(refuse: bool) {
    eprintln!("{}", "#".repeat(72));
    eprintln!("##  [[ 严重 ]] 共享 token 仍是默认值：{}", DEFAULT_SHARED_TOKEN);
    if refuse {
        eprintln!("##");
        eprintln!("##  平台**拒绝启动**。原因：同一局域网内任何人都能凭这个默认 token");
        eprintln!("##  接管你的手机（下发指令、读写文件、拉起服务）。");
        eprintln!("##");
        eprintln!("##  两种处理方式（任选其一）：");
        eprintln!("##    1) 正式使用：改 server-rust/config.toml 的 [server] token，");
        eprintln!("##       并同步修改每台手机 node-agent/config.toml 的 [agent] token；");
        eprintln!("##    2) 本地演示：把 [security] allow_default_token 置为 true。");
    } else {
        eprintln!("##");
        eprintln!("##  同一局域网内任何人都能凭它接管你的设备。");
        eprintln!("##  上线前请修改 server-rust/config.toml 的 [server] token，");
        eprintln!("##  并同步修改每台手机 node-agent/config.toml 的 [agent] token。");
    }
    eprintln!("{}", "#".repeat(72));
}

/// 启动自检：默认 token 策略。
///
/// 契约 §2.5：共享 token 仍是默认值且 `security.allow_default_token=false`（默认）时
/// **拒绝启动**；置 true 才放行（本地演示用）。
/// 返回 `Err(原因)` 表示拒绝启动，调用方必须据此终止进程。
pub fn check_default_token_policy() -> Result<(), String> {
    let cfg = config::get();
    if cfg.server.token != DEFAULT_SHARED_TOKEN {
        return Ok(());
    }
    if cfg.security.allow_default_token {
        if cfg.security.warn_on_default_token {
            print_default_token_banner(false);
        }
        return Ok(());
    }
    print_default_token_banner(true);
    Err(format!(
        "拒绝启动：共享 token 仍是默认值（{}）。请修改 [server] token，或把 [security] allow_default_token 置为 true。",
        DEFAULT_SHARED_TOKEN
    ))
}

/// 兼容旧调用点：只警告不阻断。
#[allow(dead_code)]
pub fn warn_if_default_token() {
    let cfg = config::get();
    if !cfg.security.warn_on_default_token {
        return;
    }
    if cfg.server.token == DEFAULT_SHARED_TOKEN {
        print_default_token_banner(false);
    }
}
