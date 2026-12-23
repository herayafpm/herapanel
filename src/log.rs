//! Minimal JSON-lines logging for the panel and agent-facing errors.
//! Events must never contain passwords, cookies, tokens or customer data.
use std::time::{SystemTime, UNIX_EPOCH};

pub(crate) fn event(level: &str, event: &str, fields: serde_json::Value) {
    let ts = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let mut record = match fields {
        serde_json::Value::Object(map) => map,
        _ => serde_json::Map::new(),
    };
    record.insert("ts".into(), ts.into());
    record.insert("level".into(), level.into());
    record.insert("event".into(), event.into());
    eprintln!("{}", serde_json::Value::Object(record));
}
