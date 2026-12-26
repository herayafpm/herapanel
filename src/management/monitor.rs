//! Read-only view of the collector's metrics database (`lab/monitor.py`). The panel never writes there.
use super::*;
use rusqlite::OpenFlags;
use std::collections::BTreeMap;
use std::path::Path;

/// Three missed 10 s samples, or three missed 60 s checks, mark a value as stale.
const LIVE_STALE: i64 = 30;
const CHECK_STALE: i64 = 180;
const SERIES_LIMIT: i64 = 60_000;

#[derive(Deserialize)]
pub struct Query {
    /// `server` or `site:<id>`. Without it only the summary is returned.
    scope: Option<String>,
    /// `day` (per minute) or `month` (per hour).
    range: Option<String>,
}

fn stale_after(metric: &str) -> i64 {
    if metric.starts_with("http_") {
        CHECK_STALE
    } else {
        LIVE_STALE
    }
}

fn open(path: &Path) -> Option<Connection> {
    let db = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY).ok()?;
    db.busy_timeout(std::time::Duration::from_secs(2)).ok()?;
    Some(db)
}

fn scope_site(scope: &str) -> Option<i64> {
    scope.strip_prefix("site:")?.parse().ok()
}

fn series(db: &Connection, scope: &str, range: &str, now: i64) -> Result<Value> {
    let (res, from) = match range {
        "day" => ("m", now - 86400),
        "month" => ("h", now - 30 * 86400),
        _ => return Err(INVALID),
    };
    let mut stmt = db
        .prepare(
            "SELECT metric,ts,avg,peak FROM series WHERE res=?1 AND scope=?2 AND ts>=?3 ORDER BY metric,ts LIMIT ?4",
        )
        .map_err(|_| ERR)?;
    let mut out: BTreeMap<String, Vec<Value>> = BTreeMap::new();
    let found = stmt
        .query_map(params![res, scope, from, SERIES_LIMIT], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, i64>(1)?,
                r.get::<_, f64>(2)?,
                r.get::<_, f64>(3)?,
            ))
        })
        .map_err(|_| ERR)?;
    for row in found {
        let (metric, ts, avg, peak) = row.map_err(|_| ERR)?;
        out.entry(metric).or_default().push(json!([ts, avg, peak]));
    }
    let since: Option<i64> = db
        .query_row(
            "SELECT min(ts) FROM series WHERE res=?1 AND scope=?2 AND ts>=?3",
            params![res, scope, from],
            |r| r.get(0),
        )
        .map_err(|_| ERR)?;
    Ok(json!({"range": range, "since": since, "metrics": out}))
}

fn backup_status_path() -> std::path::PathBuf {
    std::env::var_os("HERA_BACKUP_STATUS")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| Path::new("/var/lib/hera-panel/panel-backup-status.json").to_path_buf())
}

/// Sanitized view of the panel state backup status written by lab/panelstate.py.
pub(super) fn backup_view(raw: &str, now: i64) -> Option<Value> {
    let value: Value = serde_json::from_str(raw).ok()?;
    let obj = value.as_object()?;
    let ok = obj.get("ok")?.as_bool()?;
    let last_success = obj.get("last_success").and_then(Value::as_i64);
    let last_attempt = obj.get("last_attempt").and_then(Value::as_i64);
    let stale = match last_success {
        Some(ts) => now.saturating_sub(ts) > 26 * 3600,
        None => true,
    };
    let text = |key: &str, limit: usize| {
        obj.get(key)
            .and_then(Value::as_str)
            .map(|value| value.chars().take(limit).collect::<String>())
    };
    let snapshot = obj
        .get("snapshot")
        .and_then(Value::as_str)
        .filter(|value| value.len() == 64 && value.bytes().all(|b| b.is_ascii_hexdigit()))
        .map(str::to_owned);
    let offsite = obj.get("offsite").and_then(Value::as_object);
    let offsite = json!({
        "configured": offsite.and_then(|o| o.get("configured")).and_then(Value::as_bool).unwrap_or(false),
        "ok": offsite.and_then(|o| o.get("ok")).and_then(Value::as_bool),
        "last_success": offsite.and_then(|o| o.get("last_success")).and_then(Value::as_i64),
        "error": offsite.and_then(|o| o.get("error")).and_then(Value::as_str)
            .map(|value| value.chars().take(300).collect::<String>()),
    });
    Some(json!({
        "available": true,
        "ok": ok,
        "last_attempt": last_attempt,
        "last_success": last_success,
        "stale": stale,
        "error": text("error", 300),
        "snapshot": snapshot,
        "hostname": text("hostname", 120),
        "offsite": offsite,
    }))
}

/// Everything the Monitoring view needs. `now` and `metrics` are parameters so tests do not need a clock or a collector.
fn snapshot(
    panel: &Connection,
    a: &Actor,
    query: &Query,
    metrics: &Path,
    now: i64,
) -> Result<Value> {
    let sites = rows(
        panel,
        "SELECT json_object('id',s.id,'domain',s.domain,'state',d.state,'stopped',(p.site IS NOT NULL OR m.blocked OR dl.site IS NOT NULL),'cpu',d.cpu,'ram',d.ram,'tasks',d.tasks)
 FROM sites s JOIN members m ON s.owner=m.id JOIN deployments d ON d.site=s.id LEFT JOIN paused p ON p.site=s.id LEFT JOIN deletions dl ON dl.site=s.id
 WHERE ?1='admin' OR m.parent=?2 OR m.id=?2 ORDER BY s.id",
        a,
    )?;
    let admin = a.role == "admin";
    let backup = if admin {
        Some(
            std::fs::read_to_string(backup_status_path())
                .ok()
                .and_then(|raw| backup_view(&raw, now))
                .unwrap_or_else(|| json!({"available": false})),
        )
    } else {
        None
    };
    let backup_control = if admin {
        Some(super::backup::control_view(panel))
    } else {
        None
    };
    let visible = |scope: &str| {
        (scope == "server" && admin)
            || scope_site(scope).is_some_and(|id| sites.iter().any(|s| s["id"] == id))
    };
    if let Some(scope) = &query.scope {
        if !visible(scope) {
            return Err(DENY);
        }
    }
    let Some(db) = open(metrics) else {
        return Ok(
            json!({"now": now, "collector": {"state": "missing", "last": null},
            "server": null, "sites": [], "totals": null, "alerts": [], "backup": backup,
            "backup_control": backup_control}),
        );
    };
    let meta = |key: &str| -> Option<i64> {
        db.query_row("SELECT value FROM meta WHERE key=?", [key], |r| {
            r.get::<_, String>(0)
        })
        .ok()?
        .parse()
        .ok()
    };
    let last = meta("heartbeat");
    let collector = json!({
        "state": match last { Some(t) if now - t <= LIVE_STALE => "ok", Some(_) => "stale", None => "missing" },
        "last": last,
        "historyPaused": meta("history_paused") == Some(1),
    });
    let mut latest: BTreeMap<String, BTreeMap<String, Value>> = BTreeMap::new();
    {
        let mut stmt = db
            .prepare("SELECT scope,metric,ts,value FROM latest")
            .map_err(|_| ERR)?;
        let found = stmt
            .query_map([], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, i64>(2)?,
                    r.get::<_, f64>(3)?,
                ))
            })
            .map_err(|_| ERR)?;
        for row in found {
            let (scope, metric, ts, value) = row.map_err(|_| ERR)?;
            if visible(&scope) {
                let stale = now - ts > stale_after(&metric);
                latest
                    .entry(scope)
                    .or_default()
                    .insert(metric, json!({"v": value, "ts": ts, "stale": stale}));
            }
        }
    }
    let (mut cpu, mut mem) = (0.0, 0.0);
    let mut listed = Vec::new();
    for site in &sites {
        let scope = format!("site:{}", site["id"]);
        let values = latest.remove(&scope).unwrap_or_default();
        let fresh = |name: &str| {
            values
                .get(name)
                .filter(|m| m["stale"] == false)
                .and_then(|m| m["v"].as_f64())
        };
        cpu += fresh("cpu_pct").unwrap_or(0.0);
        mem += fresh("mem_mib").unwrap_or(0.0);
        let mut site = site.clone();
        site["metrics"] = json!(values);
        listed.push(site);
    }
    let domain = |scope: &str| {
        scope_site(scope).and_then(|id| {
            sites
                .iter()
                .find(|s| s["id"] == id)
                .map(|s| s["domain"].clone())
        })
    };
    let mut alerts = Vec::new();
    {
        let mut stmt = db
            .prepare(
                "SELECT scope,kind,opened,updated,resolved,detail FROM alerts
                 ORDER BY resolved IS NULL DESC,updated DESC LIMIT 300",
            )
            .map_err(|_| ERR)?;
        let found = stmt
            .query_map([], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, i64>(2)?,
                    r.get::<_, i64>(3)?,
                    r.get::<_, Option<i64>>(4)?,
                    r.get::<_, String>(5)?,
                ))
            })
            .map_err(|_| ERR)?;
        for row in found {
            let (scope, kind, opened, updated, resolved, detail) = row.map_err(|_| ERR)?;
            if visible(&scope) && alerts.len() < 50 {
                alerts.push(
                    json!({"scope": scope, "domain": domain(&scope), "kind": kind,
                    "opened": opened, "updated": updated, "resolved": resolved, "detail": detail}),
                );
            }
        }
    }
    let mut reply = json!({
        "now": now,
        "collector": collector,
        "server": if admin { json!(latest.remove("server").unwrap_or_default()) } else { Value::Null },
        "sites": listed,
        "totals": {"cpu_pct": cpu, "mem_mib": mem},
        "alerts": alerts,
        "backup": backup,
        "backup_control": backup_control,
    });
    if let Some(scope) = &query.scope {
        reply["series"] = series(&db, scope, query.range.as_deref().unwrap_or("day"), now)?;
    }
    Ok(reply)
}

pub async fn overview(
    State(state): State<Db>,
    h: HeaderMap,
    axum::extract::Query(query): axum::extract::Query<Query>,
) -> Result<Json<Value>> {
    let key = token(&h).map_err(|_| AUTH)?;
    tokio::task::spawn_blocking(move || {
        let guard = state.lock().map_err(|_| ERR)?;
        let who = actor(&guard.0, &key)?;
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0, |d| d.as_secs() as i64);
        snapshot(&guard.0, &who, &query, &crate::web::metrics_path(), now).map(Json)
    })
    .await
    .map_err(|_| ERR)?
}

#[cfg(test)]
pub(super) fn snapshot_for_test(
    panel: &Connection,
    user: i64,
    scope: Option<&str>,
    range: Option<&str>,
    metrics: &Path,
    now: i64,
) -> Result<Value> {
    let a = panel
        .query_row("SELECT id,name,role FROM users WHERE id=?", [user], |r| {
            Ok(Actor {
                id: r.get(0)?,
                name: r.get(1)?,
                role: r.get(2)?,
            })
        })
        .map_err(|_| AUTH)?;
    let query = Query {
        scope: scope.map(Into::into),
        range: range.map(Into::into),
    };
    snapshot(panel, &a, &query, metrics, now)
}
