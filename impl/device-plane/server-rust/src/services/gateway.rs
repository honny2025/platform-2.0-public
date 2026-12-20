//! §7 网关：转发 + 计时 + 计数。计数器存内存，进程重启即清零。
//!
//! 契约 §2.4：`GET /gateway/{service_id}/stats` 在保留旧字段
//!（requests / errors / last_ms / avg_ms / last_status）的基础上新增
//! `inflight` / `max_ms` / `p50_ms` / `p95_ms` / `window_started_at`。
//! 旧字段之外同时给出契约命名的 `total` / `success` / `failed` 别名，
//! 免得调用方按契约字段名取不到值。

use std::collections::{HashMap, VecDeque};
use std::sync::Mutex;

/// 参与分位数计算的样本条数上限（环形窗口）。
const SAMPLE_CAP: usize = 2048;

/// 一个服务在网关上的累计统计。
struct GatewayStat {
    requests: i64,
    errors: i64,
    total_ms: f64,
    last_ms: f64,
    last_status: Option<i64>,
    max_ms: f64,
    /// 正在处理中的请求数（已发出、未结束）。
    inflight: i64,
    /// 统计窗口起点（epoch 秒）。有样本时取最老样本的时间，否则取首次请求时间。
    window_started_at: f64,
    /// 最近的耗时样本（epoch 秒, 毫秒），有界环形缓冲。
    samples: VecDeque<(f64, f64)>,
}

impl GatewayStat {
    fn new(now: f64) -> Self {
        Self {
            requests: 0,
            errors: 0,
            total_ms: 0.0,
            last_ms: 0.0,
            last_status: None,
            max_ms: 0.0,
            inflight: 0,
            window_started_at: now,
            samples: VecDeque::new(),
        }
    }

    fn avg_ms(&self) -> f64 {
        if self.requests == 0 {
            0.0
        } else {
            round2(self.total_ms / self.requests as f64)
        }
    }

    fn push_sample(&mut self, epoch: f64, ms: f64) {
        if self.samples.is_empty() {
            self.window_started_at = epoch;
        }
        self.samples.push_back((epoch, ms));
        while self.samples.len() > SAMPLE_CAP {
            self.samples.pop_front();
        }
        // 窗口起点 = 当前保留的最老样本时间
        self.window_started_at = self.samples.front().map(|(t, _)| *t).unwrap_or(epoch);
    }

    /// 窗口内耗时的分位数（线性插值法，与常见监控口径一致）。
    fn percentile(&self, p: f64) -> f64 {
        if self.samples.is_empty() {
            return 0.0;
        }
        let mut vals: Vec<f64> = self.samples.iter().map(|(_, ms)| *ms).collect();
        vals.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        if vals.len() == 1 {
            return round2(vals[0]);
        }
        let rank = p * (vals.len() - 1) as f64;
        let lo = rank.floor() as usize;
        let hi = rank.ceil() as usize;
        if lo == hi {
            return round2(vals[lo]);
        }
        let frac = rank - lo as f64;
        round2(vals[lo] + (vals[hi] - vals[lo]) * frac)
    }
}

fn round2(v: f64) -> f64 {
    (v * 100.0).round() / 100.0
}

/// epoch 秒 → ISO 字符串（与平台其它时间字段同一种形态）。
fn epoch_to_iso(epoch: f64) -> String {
    use chrono::TimeZone;
    let secs = epoch.floor() as i64;
    let nanos = ((epoch - epoch.floor()) * 1e9).round() as u32;
    match chrono::Utc.timestamp_opt(secs, nanos.min(999_999_999)) {
        chrono::LocalResult::Single(dt) => crate::time::format_iso(&dt.naive_utc()),
        _ => String::new(),
    }
}

pub struct GatewayStats {
    data: Mutex<HashMap<String, GatewayStat>>,
}

impl GatewayStats {
    pub fn new() -> Self {
        Self { data: Mutex::new(HashMap::new()) }
    }

    fn epoch_now() -> f64 {
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs_f64())
            .unwrap_or(0.0)
    }

    /// 请求开始：inflight +1。
    pub fn begin_request(&self, service_id: &str) {
        let mut data = self.data.lock().unwrap();
        let stat = data
            .entry(service_id.to_string())
            .or_insert_with(|| GatewayStat::new(Self::epoch_now()));
        stat.inflight += 1;
    }

    /// 请求结束：inflight -1。流式响应在流真正结束时调用。
    pub fn end_request(&self, service_id: &str) {
        let mut data = self.data.lock().unwrap();
        if let Some(stat) = data.get_mut(service_id) {
            stat.inflight = (stat.inflight - 1).max(0);
        }
    }

    /// 记一次请求结果（不改动 inflight —— 那是 begin/end_request 的职责）。
    pub fn record(&self, service_id: &str, ok: bool, ms: f64, status: Option<i64>) {
        let mut data = self.data.lock().unwrap();
        let stat = data
            .entry(service_id.to_string())
            .or_insert_with(|| GatewayStat::new(Self::epoch_now()));
        stat.requests += 1;
        if !ok {
            stat.errors += 1;
        }
        stat.total_ms += ms;
        stat.last_ms = ms;
        stat.last_status = status;
        if ms > stat.max_ms {
            stat.max_ms = ms;
        }
        stat.push_sample(Self::epoch_now(), ms);
    }

    pub fn get(&self, service_id: &str) -> serde_json::Value {
        let data = self.data.lock().unwrap();
        match data.get(service_id) {
            None => serde_json::json!({
                "service_id": service_id,
                // 旧字段（保持不变）
                "requests": 0,
                "errors": 0,
                "last_ms": 0.0,
                "avg_ms": 0.0,
                "last_status": serde_json::Value::Null,
                // 契约命名的别名
                "total": 0,
                "success": 0,
                "failed": 0,
                // 新增字段
                "inflight": 0,
                "max_ms": 0.0,
                "p50_ms": 0.0,
                "p95_ms": 0.0,
                "window_started_at": serde_json::Value::Null,
            }),
            Some(s) => {
                let success = s.requests - s.errors;
                serde_json::json!({
                    "service_id": service_id,
                    // 旧字段（保持不变）
                    "requests": s.requests,
                    "errors": s.errors,
                    "last_ms": round2(s.last_ms),
                    "avg_ms": s.avg_ms(),
                    "last_status": s.last_status,
                    // 契约命名的别名
                    "total": s.requests,
                    "success": success,
                    "failed": s.errors,
                    // 新增字段
                    "inflight": s.inflight,
                    "max_ms": round2(s.max_ms),
                    "p50_ms": s.percentile(0.50),
                    "p95_ms": s.percentile(0.95),
                    "window_started_at": epoch_to_iso(s.window_started_at),
                })
            }
        }
    }
}

impl Default for GatewayStats {
    fn default() -> Self {
        Self::new()
    }
}
