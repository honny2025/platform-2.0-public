//! 压测租约（契约 §2.1）：保证「一机一压测」。
//!
//! 租约存 SQLite（`node_leases` 表），**进程重启后未过期的租约仍然有效** ——
//! 否则重启一次就能把别人正在用的节点抢走，"一机一压测"就成了摆设。
//!
//! 语义：
//! - 一台节点同时只能持有一条**未释放且未过期**的租约；
//! - 过期自动失效（写入新租约前把过期租约标记为已释放）；
//! - `ttl_seconds` 上限 7200、下限 30。

use rusqlite::Connection;
use serde_json::{json, Value};

use crate::time;

/// 租约 TTL 下限（秒）。
pub const MIN_TTL_SECONDS: i64 = 30;
/// 租约 TTL 上限（秒）。
pub const MAX_TTL_SECONDS: i64 = 7200;

/// 一条租约。
#[derive(Debug, Clone)]
pub struct LeaseRow {
    pub lease_id: String,
    pub node_id: String,
    pub holder: String,
    pub purpose: String,
    pub experiment_id: String,
    pub acquired_at: String,
    pub expires_at: String,
}

impl LeaseRow {
    /// 对外的租约对象（契约 §2.1 的字段集合）。
    pub fn out(&self) -> Value {
        json!({
            "lease_id": self.lease_id,
            "node_id": self.node_id,
            "holder": self.holder,
            "purpose": self.purpose,
            "experiment_id": self.experiment_id,
            "acquired_at": time::db_to_iso(&self.acquired_at),
            "expires_at": time::db_to_iso(&self.expires_at),
        })
    }

    /// 是否已经过期（`now` 为 DB 格式时间字符串）。
    pub fn is_expired(&self, now: &str) -> bool {
        self.expires_at.as_str() <= now
    }
}

/// 申请租约失败的原因。
#[derive(Debug)]
pub enum AcquireError {
    /// 节点上已有未过期租约。
    Conflict(LeaseRow),
    /// 数据库错误。
    Db(rusqlite::Error),
}

/// 把 TTL 夹到 [30, 7200] 秒。
pub fn clamp_ttl(ttl_seconds: Option<i64>) -> i64 {
    let ttl = ttl_seconds.unwrap_or(1800);
    ttl.clamp(MIN_TTL_SECONDS, MAX_TTL_SECONDS)
}

const LEASE_COLS: &str = "lease_id, node_id, holder, purpose, experiment_id, acquired_at, expires_at";

fn row_to_lease(r: &rusqlite::Row) -> rusqlite::Result<LeaseRow> {
    Ok(LeaseRow {
        lease_id: r.get(0)?,
        node_id: r.get(1)?,
        holder: r.get(2)?,
        purpose: r.get(3)?,
        experiment_id: r.get(4)?,
        acquired_at: r.get(5)?,
        expires_at: r.get(6)?,
    })
}

/// 读节点当前的**未过期**租约。过期租约视为不存在。
pub fn read_active_lease(conn: &Connection, node_id: &str, now: &str) -> Option<LeaseRow> {
    conn.query_row(
        &format!("SELECT {LEASE_COLS} FROM node_leases WHERE node_id = ?1 AND released = 0"),
        [node_id],
        row_to_lease,
    )
    .ok()
    .filter(|l| !l.is_expired(now))
}

/// 申请租约（同一事务内完成"清理过期 → 查冲突 → 写入"）。
///
/// 冲突时返回 `AcquireError::Conflict`，并带上**对方的租约对象**，
/// 便于 409 响应里原样回给调用方（契约 §2.1）。
pub fn acquire(
    conn: &Connection,
    node_id: &str,
    holder: &str,
    purpose: &str,
    experiment_id: &str,
    ttl_seconds: Option<i64>,
) -> Result<LeaseRow, AcquireError> {
    let ttl = clamp_ttl(ttl_seconds);
    let now_dt = time::now();
    let now = time::format_db(&now_dt);
    let expires_at = time::format_db(&(now_dt + chrono::Duration::seconds(ttl)));

    let tx = conn.unchecked_transaction().map_err(AcquireError::Db)?;
    // 1) 过期租约自动失效（标记为已释放，历史留痕但不占节点）。
    tx.execute(
        "UPDATE node_leases SET released = 1 WHERE node_id = ?1 AND released = 0 AND expires_at <= ?2",
        rusqlite::params![node_id, now],
    )
    .map_err(AcquireError::Db)?;

    // 2) 还有别人占着？
    if let Some(existing) = read_active_lease(&tx, node_id, &now) {
        let _ = tx.rollback();
        return Err(AcquireError::Conflict(existing));
    }

    // 3) 写入新租约。
    let lease = LeaseRow {
        lease_id: crate::util::new_uuid_hex(),
        node_id: node_id.to_string(),
        holder: holder.trim().to_string(),
        purpose: purpose.trim().to_string(),
        experiment_id: experiment_id.trim().to_string(),
        acquired_at: now.clone(),
        expires_at,
    };
    tx.execute(
        "INSERT INTO node_leases (lease_id, node_id, holder, purpose, experiment_id, acquired_at, expires_at, released, created_at) \
         VALUES (?1,?2,?3,?4,?5,?6,?7,0,?6)",
        rusqlite::params![
            lease.lease_id,
            lease.node_id,
            lease.holder,
            lease.purpose,
            lease.experiment_id,
            lease.acquired_at,
            lease.expires_at,
        ],
    )
    .map_err(AcquireError::Db)?;
    tx.commit().map_err(AcquireError::Db)?;
    Ok(lease)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn conn() -> Connection {
        let c = Connection::open_in_memory().unwrap();
        c.execute_batch(
            "CREATE TABLE node_leases (
                lease_id VARCHAR(64) PRIMARY KEY,
                node_id VARCHAR(64) NOT NULL,
                holder VARCHAR(128) NOT NULL DEFAULT '',
                purpose VARCHAR(64) NOT NULL DEFAULT '',
                experiment_id VARCHAR(128) NOT NULL DEFAULT '',
                acquired_at DATETIME NOT NULL,
                expires_at DATETIME NOT NULL,
                released INTEGER NOT NULL DEFAULT 0,
                created_at DATETIME NOT NULL
            );
            CREATE UNIQUE INDEX ux_node_leases_active ON node_leases(node_id) WHERE released = 0;",
        )
        .unwrap();
        c
    }

    #[test]
    fn conflict_release_and_reacquire() {
        let c = conn();
        let first = acquire(&c, "n1", "wqbench", "benchmark", "EXP-1", Some(60)).unwrap();
        assert!(first.out()["lease_id"].is_string());
        match acquire(&c, "n1", "other", "benchmark", "EXP-2", Some(60)) {
            Err(AcquireError::Conflict(existing)) => assert_eq!(existing.lease_id, first.lease_id),
            other => panic!("应当冲突，实际 {:?}", other.map(|l| l.lease_id)),
        }
        assert!(read_active_lease(&c, "n1", &time::now_db()).is_some());
        assert!(release(&c, "n1", &first.lease_id));
        assert!(!release(&c, "n1", &first.lease_id)); // 幂等：重复释放返回 false
        assert!(read_active_lease(&c, "n1", &time::now_db()).is_none());
        assert!(acquire(&c, "n1", "wqbench", "benchmark", "EXP-3", None).is_ok());
    }

    #[test]
    fn expired_lease_frees_the_node() {
        let c = conn();
        let first = acquire(&c, "n1", "wqbench", "benchmark", "EXP-1", Some(30)).unwrap();
        let past = time::format_db(&(time::now() - chrono::Duration::seconds(1)));
        c.execute(
            "UPDATE node_leases SET expires_at = ?2 WHERE lease_id = ?1",
            rusqlite::params![first.lease_id, past],
        )
        .unwrap();
        assert!(read_active_lease(&c, "n1", &time::now_db()).is_none());
        assert!(acquire(&c, "n1", "other", "benchmark", "EXP-2", Some(60)).is_ok());
    }

    #[test]
    fn ttl_is_clamped() {
        assert_eq!(clamp_ttl(Some(1)), MIN_TTL_SECONDS);
        assert_eq!(clamp_ttl(Some(999_999)), MAX_TTL_SECONDS);
        assert_eq!(clamp_ttl(None), 1800);
    }
}

/// 释放租约。返回是否确实释放了一条（重复释放返回 false，但接口仍返回 200）。
pub fn release(conn: &Connection, node_id: &str, lease_id: &str) -> bool {
    conn.execute(
        "UPDATE node_leases SET released = 1 WHERE node_id = ?1 AND lease_id = ?2 AND released = 0",
        rusqlite::params![node_id, lease_id],
    )
    .unwrap_or(0)
    > 0
}
