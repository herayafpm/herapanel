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
    let notify = if admin {
        Some(super::notify::view(panel))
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
            "backup_control": backup_control, "notify": notify}),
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
        "notify": notify,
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

fn constant_eq(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len() && a.iter().zip(b).fold(0u8, |d, (x, y)| d | (x ^ y)) == 0
}

fn label_escape(value: &str) -> String {
    value
        .replace('\\', "\\\\")
        .replace('"', "\\\"")
        .replace('\n', "\\n")
}

fn metric_name(value: &str) -> String {
    value
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '_' {
                c
            } else {
                '_'
            }
        })
        .collect()
}

/// Per-site Prometheus series are opt-in to keep cardinality bounded. Without
/// `HERA_PROMETHEUS_SITES` only server and alert series are exported. `all` (or `1`/`true`)
/// exports every site up to `HERA_PROMETHEUS_SITE_LIMIT` (default 50), otherwise a comma
/// separated list of site IDs selects those sites (also capped by the limit).
#[derive(Clone, Debug, Default)]
struct SiteExport {
    all: bool,
    ids: std::collections::BTreeSet<i64>,
    limit: usize,
}

impl SiteExport {
    const DEFAULT_LIMIT: usize = 50;
    const MAX_LIMIT: usize = 500;

    fn parse(sites: Option<&str>, limit: Option<&str>) -> Self {
        let limit = limit
            .and_then(|value| value.trim().parse::<usize>().ok())
            .filter(|value| (1..=Self::MAX_LIMIT).contains(value))
            .unwrap_or(Self::DEFAULT_LIMIT);
        let Some(raw) = sites.map(str::trim).filter(|value| !value.is_empty()) else {
            return Self {
                limit,
                ..Self::default()
            };
        };
        if raw.eq_ignore_ascii_case("all") || raw == "1" || raw.eq_ignore_ascii_case("true") {
            return Self {
                all: true,
                ids: Default::default(),
                limit,
            };
        }
        if raw == "0"
            || raw.eq_ignore_ascii_case("off")
            || raw.eq_ignore_ascii_case("false")
            || raw.eq_ignore_ascii_case("none")
        {
            return Self {
                limit,
                ..Self::default()
            };
        }
        let ids = raw
            .split(',')
            .filter_map(|part| part.trim().parse::<i64>().ok())
            .filter(|id| *id > 0)
            .take(limit)
            .collect();
        Self {
            all: false,
            ids,
            limit,
        }
    }

    fn from_env() -> Self {
        let sites = std::env::var("HERA_PROMETHEUS_SITES").ok();
        let limit = std::env::var("HERA_PROMETHEUS_SITE_LIMIT").ok();
        Self::parse(sites.as_deref(), limit.as_deref())
    }

    fn allows(&self, id: i64) -> bool {
        self.all || self.ids.contains(&id)
    }
}

fn prometheus_text(
    panel: &Connection,
    metrics: &Path,
    now: i64,
    site_export: &SiteExport,
) -> Result<String> {
    use rusqlite::OpenFlags;
    let mut out = String::new();
    out.push_str(
        "# HELP hera_collector_last_timestamp_seconds Last collector heartbeat in unix seconds.\n",
    );
    out.push_str("# TYPE hera_collector_last_timestamp_seconds gauge\n");
    let Some(db) = Connection::open_with_flags(metrics, OpenFlags::SQLITE_OPEN_READ_ONLY).ok()
    else {
        out.push_str("hera_collector_last_timestamp_seconds 0\n");
        return Ok(out);
    };
    db.busy_timeout(std::time::Duration::from_secs(2)).ok();
    let meta = |key: &str| -> Option<i64> {
        db.query_row("SELECT value FROM meta WHERE key=?", [key], |r| {
            r.get::<_, String>(0)
        })
        .ok()
        .and_then(|value| value.parse().ok())
    };
    let heartbeat = meta("heartbeat").unwrap_or(0);
    out.push_str(&format!(
        "hera_collector_last_timestamp_seconds {heartbeat}\n"
    ));
    out.push_str("# HELP hera_evaluated_at_timestamp_seconds Time the metrics were exported.\n");
    out.push_str("# TYPE hera_evaluated_at_timestamp_seconds gauge\n");
    out.push_str(&format!("hera_evaluated_at_timestamp_seconds {now}\n"));
    let stale = now - heartbeat > LIVE_STALE;

    let mut domains = std::collections::BTreeMap::new();
    if let Ok(mut stmt) = panel.prepare("SELECT id,domain FROM sites") {
        if let Ok(rows) = stmt.query_map([], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?)))
        {
            for row in rows.flatten() {
                domains.insert(row.0, row.1);
            }
        }
    }
    let mut lines: Vec<(String, String)> = Vec::new();
    let mut site_rows: Vec<(i64, String, f64)> = Vec::new();
    if let Ok(mut stmt) = db.prepare("SELECT scope,metric,value FROM latest ORDER BY scope,metric")
    {
        if let Ok(rows) = stmt.query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, f64>(2)?,
            ))
        }) {
            for (scope, metric, value) in rows.flatten() {
                if !value.is_finite() {
                    continue;
                }
                let metric = metric_name(&metric);
                if scope == "server" {
                    let name = format!("hera_server_{metric}");
                    lines.push((name.clone(), format!("{name} {value}")));
                } else if let Some(id) = scope_site(&scope) {
                    if site_export.allows(id) {
                        site_rows.push((id, metric, value));
                    }
                }
            }
        }
    }
    let mut site_ids: Vec<i64> = site_rows.iter().map(|row| row.0).collect();
    site_ids.sort_unstable();
    site_ids.dedup();
    site_ids.truncate(site_export.limit);
    for id in site_ids {
        let domain = label_escape(domains.get(&id).map(String::as_str).unwrap_or(""));
        for (row_id, metric, value) in site_rows.iter().filter(|row| row.0 == id) {
            let name = format!("hera_site_{metric}");
            lines.push((
                format!("{name}:{row_id}:{metric}"),
                format!("{name}{{site=\"{row_id}\",domain=\"{domain}\"}} {value}"),
            ));
        }
    }
    lines.sort();
    if !lines.is_empty() {
        out.push_str("# HELP hera_server_metrics Latest collector measurements for the server.\n");
        out.push_str("# TYPE hera_server_metrics gauge\n");
        for (_, line) in &lines {
            out.push_str(line);
            out.push('\n');
        }
    }
    let open_alerts: i64 = db
        .query_row(
            "SELECT count(*) FROM alerts WHERE resolved IS NULL",
            [],
            |r| r.get(0),
        )
        .unwrap_or(0);
    out.push_str("# HELP hera_alerts_open Number of currently open alerts.\n");
    out.push_str("# TYPE hera_alerts_open gauge\n");
    out.push_str(&format!("hera_alerts_open {open_alerts}\n"));
    out.push_str("# HELP hera_collector_stale Whether the collector heartbeat is stale.\n");
    out.push_str("# TYPE hera_collector_stale gauge\n");
    out.push_str(&format!("hera_collector_stale {}\n", i64::from(stale)));
    Ok(out)
}

/// Prometheus scrape endpoint with a bearer token from HERA_PROMETHEUS_TOKEN. Disabled when unset.
pub async fn prometheus(
    State(state): State<Db>,
    h: HeaderMap,
) -> std::result::Result<String, Code> {
    let expected = std::env::var("HERA_PROMETHEUS_TOKEN").unwrap_or_default();
    if expected.is_empty() {
        return Err(Code::NOT_FOUND);
    }
    let given = h
        .get(axum::http::header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "));
    if !given.is_some_and(|value| constant_eq(value.as_bytes(), expected.as_bytes())) {
        return Err(Code::UNAUTHORIZED);
    }
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |d| d.as_secs() as i64);
    let site_export = SiteExport::from_env();
    tokio::task::spawn_blocking(move || {
        let guard = state.lock().map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
        prometheus_text(&guard.0, &crate::web::metrics_path(), now, &site_export)
            .map_err(|_| Code::INTERNAL_SERVER_ERROR)
    })
    .await
    .map_err(|_| Code::INTERNAL_SERVER_ERROR)?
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

#[cfg(test)]
mod prometheus_tests {
    use super::*;

    #[test]
    fn prometheus_text_escapes_labels_and_reports_heartbeat_and_alerts() {
        let panel = Connection::open_in_memory().unwrap();
        panel.execute_batch(include_str!("../schema.sql")).unwrap();
        panel
            .execute_batch(
                "INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-');
                 INSERT INTO sites VALUES(1,'one.test',1,'Native');",
            )
            .unwrap();
        let dir = std::env::temp_dir().join(format!("hera-prom-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("metrics.db");
        let _ = std::fs::remove_file(&path);
        let db = Connection::open(&path).unwrap();
        db.execute_batch(
            "CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
             CREATE TABLE latest(scope TEXT, metric TEXT, ts INTEGER, value REAL);
             CREATE TABLE alerts(id INTEGER PRIMARY KEY, scope TEXT, kind TEXT, resolved INTEGER);
             INSERT INTO meta VALUES('heartbeat','1000');
             INSERT INTO latest VALUES('server','disk_used_pct',1000,70.5);
             INSERT INTO latest VALUES('site:1','http_up',1000,1);
             INSERT INTO latest VALUES('site:1','log_requests',1000,42);
             INSERT INTO alerts VALUES(1,'site:1','http',NULL);",
        )
        .unwrap();
        let none = SiteExport::parse(None, None);
        let all = SiteExport::parse(Some("all"), None);
        let text = prometheus_text(&panel, &path, 1005, &all).unwrap();
        assert!(text.contains("hera_collector_last_timestamp_seconds 1000\n"));
        assert!(text.contains("hera_server_disk_used_pct 70.5\n"));
        assert!(text.contains("hera_site_http_up{site=\"1\",domain=\"one.test\"} 1\n"));
        assert!(text.contains("hera_site_log_requests{site=\"1\",domain=\"one.test\"} 42\n"));
        assert!(text.contains("hera_alerts_open 1\n"));
        assert!(text.contains("hera_collector_stale 0\n"));
        assert!(text.contains("hera_evaluated_at_timestamp_seconds 1005\n"));
        assert!(constant_eq(b"token", b"token") && !constant_eq(b"token", b"tokem"));
        let default_text = prometheus_text(&panel, &path, 1005, &none).unwrap();
        assert!(default_text.contains("hera_server_disk_used_pct 70.5\n"));
        assert!(!default_text.contains("hera_site_"));
        let stale = prometheus_text(&panel, &path, 2000, &none).unwrap();
        assert!(stale.contains("hera_collector_stale 1\n"));
        let missing = prometheus_text(&panel, &dir.join("absent.db"), 1005, &none).unwrap();
        assert!(missing.contains("hera_collector_last_timestamp_seconds 0\n"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn prometheus_site_selection_is_opt_in_and_limited() {
        let panel = Connection::open_in_memory().unwrap();
        panel.execute_batch(include_str!("../schema.sql")).unwrap();
        panel
            .execute_batch(
                "INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-');
                 INSERT INTO sites VALUES(1,'one.test',1,'Native'),(2,'two.test',1,'Native'),
                   (3,'three.test',1,'Native');",
            )
            .unwrap();
        let dir = std::env::temp_dir().join(format!("hera-prom-sites-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("metrics.db");
        let _ = std::fs::remove_file(&path);
        let db = Connection::open(&path).unwrap();
        db.execute_batch(
            "CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
             CREATE TABLE latest(scope TEXT, metric TEXT, ts INTEGER, value REAL);
             CREATE TABLE alerts(id INTEGER PRIMARY KEY, scope TEXT, kind TEXT, resolved INTEGER);
             INSERT INTO meta VALUES('heartbeat','1000');
             INSERT INTO latest VALUES('server','disk_used_pct',1000,70.5);
             INSERT INTO latest VALUES('site:1','http_up',1000,1);
             INSERT INTO latest VALUES('site:2','http_up',1000,1);
             INSERT INTO latest VALUES('site:3','http_up',1000,1);",
        )
        .unwrap();
        let all_two = SiteExport::parse(Some("all"), Some("2"));
        let text = prometheus_text(&panel, &path, 1005, &all_two).unwrap();
        assert!(text.contains("hera_site_http_up{site=\"1\",domain=\"one.test\"} 1\n"));
        assert!(text.contains("hera_site_http_up{site=\"2\",domain=\"two.test\"} 1\n"));
        assert!(!text.contains("site=\"3\""));
        let explicit = SiteExport::parse(Some("3"), None);
        let text = prometheus_text(&panel, &path, 1005, &explicit).unwrap();
        assert!(text.contains("hera_site_http_up{site=\"3\",domain=\"three.test\"} 1\n"));
        assert!(!text.contains("site=\"1\"") && !text.contains("site=\"2\""));
        for raw in ["off", "false", "none", "0", ""] {
            let off = SiteExport::parse(Some(raw), None);
            let text = prometheus_text(&panel, &path, 1005, &off).unwrap();
            assert!(!text.contains("hera_site_"), "{}", raw);
        }
        let clamped = SiteExport::parse(Some("all"), Some("0"));
        assert_eq!(clamped.limit, SiteExport::DEFAULT_LIMIT);
        let clamped = SiteExport::parse(Some("all"), Some("9999"));
        assert_eq!(clamped.limit, SiteExport::DEFAULT_LIMIT);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
