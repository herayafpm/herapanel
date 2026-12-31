pub mod backup;
pub mod dedicated;
pub mod github;
pub mod hooks;
pub mod modules;
pub mod monitor;
pub mod notify;
pub mod php;
pub mod staging;
use crate::web::{token, Db};
use argon2::{password_hash::SaltString, Argon2, PasswordHash, PasswordHasher, PasswordVerifier};
use axum::{
    extract::State,
    http::{HeaderMap, StatusCode as Code},
    Json,
};
use rand::rngs::OsRng;
use rusqlite::{params, Connection, OptionalExtension};
use serde::Deserialize;
use serde_json::{json, Value};

type Error = (Code, &'static str);
type Result<T> = std::result::Result<T, Error>;
const INVALID: Error = (Code::BAD_REQUEST, "Periksa isian formulir.");
const DENY: Error = (Code::FORBIDDEN, "Akses tidak diizinkan.");
const AUTH: Error = (Code::UNAUTHORIZED, "Sesi berakhir.");
const ERR: Error = (Code::INTERNAL_SERVER_ERROR, "Kesalahan database.");
fn db_error(operation: &'static str, e: rusqlite::Error) -> Error {
    crate::log::event(
        "error",
        "database.error",
        serde_json::json!({
            "operation": operation,
            "code": e.sqlite_error_code().map(|c| format!("{c:?}")),
            "message": e.to_string(),
        }),
    );
    ERR
}
fn conflict(e: rusqlite::Error) -> Error {
    if e.sqlite_error_code() == Some(rusqlite::ErrorCode::ConstraintViolation) {
        (
            Code::CONFLICT,
            "Nama atau domain sudah digunakan, atau data masih terhubung.",
        )
    } else {
        db_error("management.conflict", e)
    }
}
struct Actor {
    id: i64,
    name: String,
    role: String,
}

#[derive(Deserialize)]
pub struct Download {
    site: i64,
    path: String,
}

pub async fn download(
    State(state): State<Db>,
    h: HeaderMap,
    axum::extract::Query(input): axum::extract::Query<Download>,
) -> Result<axum::response::Response> {
    let key = token(&h).map_err(|_| AUTH)?;
    {
        let guard = state.lock().map_err(|_| ERR)?;
        allowed(linux_enabled() && actor(&guard.0, &key)?.role == "admin")?;
    }
    if input.path.is_empty() || input.path.len() > 2048 {
        return Err(INVALID);
    }
    stream_download(input, key).await
}

#[cfg(not(target_os = "linux"))]
async fn stream_download(_: Download, _: String) -> Result<axum::response::Response> {
    Err(DENY)
}

#[cfg(target_os = "linux")]
async fn stream_download(input: Download, key: String) -> Result<axum::response::Response> {
    use axum::{body::Body, http::header, response::Response};
    use tokio::{
        io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader},
        net::UnixStream,
        time::{timeout, Duration},
    };

    let unavailable = (Code::SERVICE_UNAVAILABLE, "Layanan unduhan tidak tersedia.");
    let (size, reader) = timeout(Duration::from_secs(10), async {
        let mut socket = UnixStream::connect("/run/hera-agent/download.sock")
            .await
            .map_err(|_| unavailable)?;
        let request = json!({"site": input.site, "path": input.path, "session": key});
        socket
            .write_all(request.to_string().as_bytes())
            .await
            .map_err(|_| unavailable)?;
        socket.write_all(b"\n").await.map_err(|_| unavailable)?;
        let mut reader = BufReader::new(socket);
        let mut status = String::new();
        reader
            .read_line(&mut status)
            .await
            .map_err(|_| unavailable)?;
        if status.trim() == "busy" {
            return Err((Code::TOO_MANY_REQUESTS, "Batas unduhan bersamaan tercapai."));
        }
        let size = status
            .trim()
            .parse::<u64>()
            .map_err(|_| (Code::NOT_FOUND, "Berkas tidak tersedia atau akses ditolak."))?;
        Ok((size, reader))
    })
    .await
    .map_err(|_| unavailable)??;

    let filename = input.path.rsplit('/').next().ok_or(INVALID)?;
    let mut encoded = String::new();
    for byte in filename.bytes() {
        use std::fmt::Write;
        write!(&mut encoded, "%{byte:02X}").unwrap();
    }
    let stream =
        futures_util::stream::try_unfold((reader, size), |(mut reader, remaining)| async move {
            if remaining == 0 {
                return Ok(None);
            }
            let mut chunk = vec![0; remaining.min(64 * 1024) as usize];
            let count = reader.read(&mut chunk).await?;
            if count == 0 {
                return Err(std::io::Error::from(std::io::ErrorKind::UnexpectedEof));
            }
            chunk.truncate(count);
            Ok(Some((chunk, (reader, remaining - count as u64))))
        });
    Response::builder()
        .header(header::CONTENT_TYPE, "application/octet-stream")
        .header(header::CONTENT_LENGTH, size)
        .header(
            header::CONTENT_DISPOSITION,
            format!("attachment; filename*=UTF-8''{encoded}"),
        )
        .header("x-content-type-options", "nosniff")
        .body(Body::from_stream(stream))
        .map_err(|_| unavailable)
}
fn actor(db: &Connection, key: &str) -> Result<Actor> {
    db.query_row("SELECT a.id,a.name,a.role FROM actors a JOIN sessions s ON a.id=s.user_id WHERE s.digest=? AND s.expires>strftime('%s','now')",[key],|r|Ok(Actor{id:r.get(0)?,name:r.get(1)?,role:r.get(2)?})).optional().map_err(|e| db_error("actor", e))?.ok_or(AUTH)
}
fn rows(db: &Connection, sql: &str, a: &Actor) -> Result<Vec<Value>> {
    let mut stmt = db.prepare(sql).map_err(|e| db_error("rows.prepare", e))?;
    let rows = stmt
        .query_map(params![a.role, a.id], |r| r.get::<_, String>(0))
        .map_err(|e| db_error("rows.query", e))?;
    rows.map(|r| serde_json::from_str(&r.map_err(|e| db_error("rows.step", e))?).map_err(|_| ERR))
        .collect()
}
fn linux_enabled() -> bool {
    cfg!(target_os = "linux") && std::env::var("HERA_PROVISION").as_deref() == Ok("1")
}
/// New deployments prefer PHP 8.3 when enabled, otherwise the highest enabled version.
fn default_php_version(db: &Connection) -> Result<String> {
    db.query_row(
        "SELECT version FROM php_versions WHERE enabled=1 ORDER BY CASE WHEN version='8.3' THEN 0 ELSE 1 END, version DESC LIMIT 1",
        [],
        |r| r.get(0),
    )
    .optional()
    .map_err(|e| db_error("deploy.php_version", e))?
    .ok_or(INVALID)
}

pub async fn mail_list(State(state): State<Db>, h: HeaderMap) -> Result<Json<Value>> {
    mail_control(state, h, json!({"action":"list"})).await
}

pub async fn mail_change(
    State(state): State<Db>,
    h: HeaderMap,
    Json(request): Json<Value>,
) -> Result<Json<Value>> {
    if matches!(
        request["action"].as_str(),
        Some("domain_assign" | "domain_remove")
    ) {
        return mail_domain(state, h, request).await;
    }
    if !matches!(
        request["action"].as_str(),
        Some(
            "mailbox"
                | "alias"
                | "remove_alias"
                | "snapshots"
                | "backup"
                | "restore"
                | "schedule"
                | "offsite"
                | "test_s3"
                | "mail_status"
                | "backup_history"
                | "resend_notice"
                | "pause_notice"
                | "resume_notice"
                | "cancel_notice"
                | "cleanup_retention"
                | "audit_cleanup_history"
                | "preview_cleanup_history"
                | "clean_cleanup_history"
                | "preview_audit_cleanup"
                | "clean_audit"
                | "audit_retention"
                | "notice_retry_policy"
                | "retry_policy"
                | "retry_now"
                | "cancel_retry"
                | "notice_recipient"
                | "test_notice"
                | "sieve_get"
                | "sieve_save"
                | "antispam_save"
        )
    ) {
        return Err(INVALID);
    }
    mail_control(state, h, request).await
}

async fn mail_control(state: Db, h: HeaderMap, mut request: Value) -> Result<Json<Value>> {
    let key = token(&h).map_err(|_| AUTH)?;
    let action = request["action"].as_str().unwrap_or("").to_owned();
    let requested_account = request.get("account").and_then(Value::as_i64);
    if let Some(object) = request.as_object_mut() {
        object.remove("account");
    }
    let user = {
        let guard = state.lock().map_err(|_| ERR)?;
        let user = actor(&guard.0, &key)?;
        allowed(linux_enabled())?;
        let scope = match user.role.as_str() {
            "admin" => match requested_account {
                Some(account) => guard
                    .0
                    .query_row(
                        "SELECT domain FROM mail_domains WHERE owner=?",
                        [account],
                        |row| row.get::<_, String>(0),
                    )
                    .optional()
                    .map_err(|_| ERR)?
                    .ok_or(DENY)?,
                None => "*".to_owned(),
            },
            "customer" => {
                if let Some(account) = requested_account {
                    allowed(account == user.id)?;
                }
                guard
                    .0
                    .query_row(
                        "SELECT domain FROM mail_domains WHERE owner=?",
                        [user.id],
                        |row| row.get::<_, String>(0),
                    )
                    .optional()
                    .map_err(|_| ERR)?
                    .ok_or(DENY)?
            }
            _ => return Err(DENY),
        };
        if scope != "*" {
            allowed(
                request["action"] != "offsite"
                    && request["action"] != "test_s3"
                    && request["action"] != "antispam_save",
            )?;
            if matches!(
                request["action"].as_str(),
                Some(
                    "schedule"
                        | "cleanup_retention"
                        | "audit_cleanup_history"
                        | "preview_cleanup_history"
                        | "clean_cleanup_history"
                        | "preview_audit_cleanup"
                        | "clean_audit"
                        | "audit_retention"
                        | "notice_retry_policy"
                        | "retry_policy"
                        | "notice_recipient"
                        | "test_notice"
                )
            ) {
                allowed(request["domain"] == scope)?;
            }
            if matches!(
                request["action"].as_str(),
                Some("notice_recipient" | "test_notice")
            ) {
                if let Some(value) = request["recipient"].as_str().filter(|v| !v.is_empty()) {
                    allowed(
                        value
                            .trim()
                            .to_ascii_lowercase()
                            .ends_with(&format!("@{scope}")),
                    )?;
                }
            }
            for field in ["address", "target"] {
                if let Some(value) = request.get(field).and_then(Value::as_str) {
                    allowed(
                        value
                            .trim()
                            .to_ascii_lowercase()
                            .ends_with(&format!("@{scope}")),
                    )?;
                }
            }
        }
        json!({"actor": user.id, "scope": scope, "request": request})
    };
    let admin = user["scope"] == "*";
    let actor_id = user["actor"].as_i64();
    let mut reply = mail_broker(user).await?;
    if admin {
        attach_assignments(&state, &mut reply.0)?;
    }
    if reply.0.get("error").is_none()
        && !matches!(
            action.as_str(),
            "list" | "mail_status" | "backup_history" | "snapshots" | "sieve_get"
        )
    {
        crate::log::event(
            "info",
            "security.mail",
            serde_json::json!({"actor": actor_id, "action": action}),
        );
    }
    Ok(reply)
}

/// Domain ownership lives in SQLite. The broker only knows which domains exist.
fn assignments(db: &Connection) -> Result<Value> {
    let list = |sql: &str| -> Result<Vec<Value>> {
        let mut stmt = db.prepare(sql).map_err(|_| ERR)?;
        let rows = stmt
            .query_map([], |r| r.get::<_, String>(0))
            .map_err(|_| ERR)?;
        rows.map(|r| serde_json::from_str(&r.map_err(|_| ERR)?).map_err(|_| ERR))
            .collect()
    };
    Ok(json!({
        "assignments": list("SELECT json_object('domain',d.domain,'owner',u.name,'ownerId',d.owner) FROM mail_domains d LEFT JOIN users u ON u.id=d.owner ORDER BY d.domain")?,
        "customers": list("SELECT json_object('id',u.id,'name',u.name) FROM users u WHERE u.role='customer' AND u.id NOT IN (SELECT owner FROM mail_domains WHERE owner IS NOT NULL) ORDER BY u.name")?,
    }))
}

fn attach_assignments(state: &Db, reply: &mut Value) -> Result<()> {
    if let (Some(target), Value::Object(extra)) = (
        reply.as_object_mut(),
        assignments(&state.lock().map_err(|_| ERR)?.0)?,
    ) {
        target.extend(extra);
    }
    Ok(())
}

/// A domain may be given to a customer who has none, or re-assigned once its owner was deleted.
fn domain_available(db: &Connection, domain: &str, owner: i64) -> Result<()> {
    allowed(
        db.query_row(
            "SELECT 1 FROM members WHERE id=? AND role='customer'",
            [owner],
            |_| Ok(()),
        )
        .optional()
        .map_err(|_| ERR)?
        .is_some(),
    )?;
    let taken: bool = db
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM mail_domains WHERE (domain=?1 AND owner IS NOT NULL) OR owner=?2)",
            params![domain, owner],
            |r| r.get(0),
        )
        .map_err(|_| ERR)?;
    if taken {
        return Err((
            Code::CONFLICT,
            "Domain sudah dipakai pelanggan lain, atau pelanggan ini sudah punya domain email.",
        ));
    }
    Ok(())
}

fn link_domain(db: &Connection, domain: &str, owner: i64) -> Result<()> {
    domain_available(db, domain, owner)?;
    db.execute(
        "INSERT INTO mail_domains(domain,owner) VALUES(?1,?2) ON CONFLICT(domain) DO UPDATE SET owner=?2 WHERE owner IS NULL",
        params![domain, owner],
    )
    .map_err(conflict)?;
    Ok(())
}

async fn mail_domain(state: Db, h: HeaderMap, request: Value) -> Result<Json<Value>> {
    let key = token(&h).map_err(|_| AUTH)?;
    let assign = request["action"] == "domain_assign";
    let domain = request["domain"]
        .as_str()
        .map(|d| d.trim().to_ascii_lowercase())
        .filter(|d| domain_ok(d) && d.len() <= 60)
        .ok_or(INVALID)?;
    let owner = if assign {
        Some(request["owner"].as_i64().ok_or(INVALID)?)
    } else {
        None
    };
    let admin = {
        let guard = state.lock().map_err(|_| ERR)?;
        let user = actor(&guard.0, &key)?;
        allowed(linux_enabled() && user.role == "admin")?;
        if let Some(owner) = owner {
            domain_available(&guard.0, &domain, owner)?;
        }
        user.id
    };
    let action = if assign {
        "add_domain"
    } else {
        "remove_domain"
    };
    let mut reply = mail_broker(
        json!({"actor": admin, "scope": "*", "request": {"action": action, "domain": domain}}),
    )
    .await?;
    if reply.0.get("error").is_some() {
        return Ok(reply);
    }
    {
        let guard = state.lock().map_err(|_| ERR)?;
        match owner {
            Some(owner) => link_domain(&guard.0, &domain, owner)?,
            None => {
                guard
                    .0
                    .execute("DELETE FROM mail_domains WHERE domain=?", [&domain])
                    .map_err(|_| ERR)?;
            }
        }
    }
    attach_assignments(&state, &mut reply.0)?;
    crate::log::event(
        "info",
        "security.mail",
        serde_json::json!({"actor": admin, "action": action}),
    );
    Ok(reply)
}

#[cfg(target_os = "linux")]
const MAIL_REPLY_LIMIT: u64 = 4 * 1024 * 1024;

#[cfg(not(target_os = "linux"))]
async fn mail_broker(_: Value) -> Result<Json<Value>> {
    Err(DENY)
}

#[cfg(target_os = "linux")]
async fn mail_broker(request: Value) -> Result<Json<Value>> {
    use tokio::{
        io::{AsyncReadExt, AsyncWriteExt},
        net::UnixStream,
        time::{timeout, Duration},
    };
    let unavailable = (
        Code::SERVICE_UNAVAILABLE,
        "Layanan pengelolaan email tidak tersedia.",
    );
    let reply = timeout(Duration::from_secs(1850), async {
        let mut socket = UnixStream::connect("/run/hera-mail-admin/control.sock").await?;
        socket.write_all(request.to_string().as_bytes()).await?;
        socket.write_all(b"\n").await?;
        socket.shutdown().await?;
        let mut reply = Vec::new();
        socket
            .take(MAIL_REPLY_LIMIT + 1)
            .read_to_end(&mut reply)
            .await?;
        Ok::<_, std::io::Error>(reply)
    })
    .await
    .map_err(|_| unavailable)?
    .map_err(|_| unavailable)?;
    if reply.len() as u64 > MAIL_REPLY_LIMIT {
        return Err((
            Code::BAD_GATEWAY,
            "Balasan layanan email melebihi batas 4 MiB.",
        ));
    }
    let value: Value = serde_json::from_slice(&reply).map_err(|_| unavailable)?;
    Ok(Json(value))
}
fn dashboard(db: &Connection, a: &Actor) -> Result<Json<Value>> {
    let sites=rows(db,"SELECT json_object('id',s.id,'domain',s.domain,'owner',m.name,'ownerId',m.id,'mode',s.mode,'paused',p.site IS NOT NULL,'blocked',m.blocked,'deleteDue',dl.due,'deletePhase',dl.phase,'deleteMessage',dl.message,'state',d.state,'detail',d.message,'cpu',d.cpu,'ram',d.ram,'tasks',d.tasks,'volume',d.disk,'stagingOf',st.production)
 FROM sites s JOIN members m ON s.owner=m.id LEFT JOIN stagings st ON st.site=s.id LEFT JOIN paused p ON s.id=p.site LEFT JOIN deployments d ON d.site=s.id LEFT JOIN deletions dl ON dl.site=s.id
 WHERE ?1='admin' OR m.parent=?2 OR m.id=?2 ORDER BY s.id",a)?;
    let mail = linux_enabled()
        && (a.role == "admin"
            || a.role == "customer"
                && db
                    .query_row(
                        "SELECT EXISTS(SELECT 1 FROM mail_domains WHERE owner=?)",
                        [a.id],
                        |r| r.get::<_, bool>(0),
                    )
                    .map_err(|_| ERR)?);
    let accounts=rows(db,"SELECT json_object('id',m.id,'name',m.name,'role',m.role,'manager',m.manager,'plan',m.plan,'package',m.package,'slots',m.slots,'disk',m.disk,'used',m.used,'suspended',m.suspended,'blocked',m.blocked,'dbMode',coalesce(dm.actual,'Shared'),'dbWanted',coalesce(dm.wanted,'Shared'),'dbState',coalesce(dm.state,'idle'),'dbMessage',coalesce(dm.message,''),'dbRam',dm.ram,'dbLeftover',dm.leftover,'mailDomain',(SELECT domain FROM mail_domains WHERE owner=m.id))
 FROM members m LEFT JOIN dbmodes dm ON dm.owner=m.id WHERE ?1='admin' OR m.parent=?2 OR m.id=?2 ORDER BY m.id",a)?;
    let mfa: bool = db
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM mfa WHERE user_id=? AND enabled=1)",
            [a.id],
            |r| r.get(0),
        )
        .map_err(|e| db_error("dashboard.mfa", e))?;
    let plans=rows(db,"SELECT json_object('id',p.id,'name',p.name,'manager',p.manager,'by',u.name,'slots',p.slots,'disk',p.disk,'used',(SELECT count(*) FROM subscriptions WHERE plan=p.id))
 FROM plans p JOIN users u ON u.id=p.manager WHERE ?1='admin' OR p.manager=?2 ORDER BY p.id",a)?;
    Ok(Json(
        json!({"mail":mail,"mfa":mfa,"webmail":crate::web::webmail_url(),"phpmyadmin":crate::web::phpmyadmin_url(),"linux":linux_enabled(),"id":a.id,"name":a.name,"role":a.role,"sites":sites,"accounts":accounts,"plans":plans}),
    ))
}
pub async fn me(State(state): State<Db>, h: HeaderMap) -> Result<Json<Value>> {
    let key = token(&h).map_err(|_| AUTH)?;
    tokio::task::spawn_blocking(move || {
        let guard = state.lock().map_err(|_| ERR)?;
        dashboard(&guard.0, &actor(&guard.0, &key)?)
    })
    .await
    .map_err(|_| ERR)?
}

#[derive(Deserialize)]
#[serde(tag = "action", deny_unknown_fields)]
pub enum Change {
    Plan {
        id: Option<i64>,
        name: String,
        slots: u32,
        disk: u32,
    },
    Account {
        id: Option<i64>,
        name: String,
        plan: i64,
        role: String,
        password: Option<String>,
    },
    Site {
        id: Option<i64>,
        domain: String,
        owner: i64,
        mode: String,
    },
    Deploy {
        id: i64,
        cpu: u32,
        ram: u32,
        disk: u32,
        tasks: u32,
    },
    Suspend {
        id: i64,
        value: bool,
    },
    Pause {
        id: i64,
        value: bool,
    },
    Delete {
        kind: String,
        id: i64,
        /// Sites only: the domain typed again.
        confirm: Option<String>,
        /// Sites only: checked against the actor's password before the request reaches `apply`.
        password: Option<String>,
        /// Sites only, admin: skip the waiting period (the final backup still runs).
        now: Option<bool>,
    },
    CancelDelete {
        id: i64,
    },
    RetryDelete {
        id: i64,
    },
}

impl Change {
    /// Safe audit fields: never include names, domains, addresses or passwords.
    fn audit(&self) -> Value {
        match self {
            Change::Plan { id, .. } => json!({"action": "plan", "kind": "plan", "id": id}),
            Change::Account { id, .. } => json!({"action": "account", "kind": "account", "id": id}),
            Change::Site { id, .. } => json!({"action": "site", "kind": "site", "id": id}),
            Change::Deploy { id, .. } => json!({"action": "deploy", "kind": "site", "id": id}),
            Change::Suspend { id, value } => {
                json!({"action": "suspend", "kind": "account", "id": id, "value": value})
            }
            Change::Pause { id, value } => {
                json!({"action": "pause", "kind": "site", "id": id, "value": value})
            }
            Change::Delete { kind, id, now, .. } => json!({
                "action": "delete",
                "kind": match kind.as_str() {
                    "site" => "site",
                    "account" => "account",
                    "plan" => "plan",
                    _ => "other",
                },
                "id": id,
                "now": now.unwrap_or(false),
            }),
            Change::CancelDelete { id } => {
                json!({"action": "cancel_delete", "kind": "site", "id": id})
            }
            Change::RetryDelete { id } => {
                json!({"action": "retry_delete", "kind": "site", "id": id})
            }
        }
    }
}

/// Days a deployed site waits, stopped, before the agent removes its data.
const DELETE_WAIT_DAYS: i64 = 7;
fn allowed(b: bool) -> Result<()> {
    if b {
        Ok(())
    } else {
        Err(DENY)
    }
}

fn insert_site(db: &Connection, domain: &str, owner: i64, mode: &str) -> Result<i64> {
    let id: i64 = db
        .query_row(
            "SELECT max(coalesce((SELECT max(id) FROM sites),0),coalesce((SELECT max(id) FROM retired_site_ids),0))+1",
            [],
            |row| row.get(0),
        )
        .map_err(|_| ERR)?;
    if !(1..1_000_000_000_000).contains(&id) {
        return Err((Code::CONFLICT, "ID situs habis; hubungi administrator."));
    }
    db.execute(
        "INSERT INTO sites(id,domain,owner,mode) VALUES(?,?,?,?)",
        params![id, domain, owner, mode],
    )
    .map_err(conflict)?;
    Ok(id)
}

fn domain_ok(domain: &str) -> bool {
    domain.len() <= 253
        && domain.contains('.')
        && domain.split('.').all(|s| {
            (1..=63).contains(&s.len())
                && !s.starts_with('-')
                && !s.ends_with('-')
                && s.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-')
        })
        && domain
            .rsplit('.')
            .next()
            .unwrap()
            .bytes()
            .any(|b| b.is_ascii_alphabetic())
}
fn apply(
    db: &Connection,
    a: &Actor,
    c: Change,
    digest: Option<String>,
    reauthed: bool,
) -> Result<()> {
    let admin = a.role == "admin";
    let staff = admin || a.role == "reseller";
    let check = |sql: &str, id: i64| -> Result<()> {
        allowed(
            db.query_row(sql, params![id, a.id, admin], |_| Ok(()))
                .optional()
                .map_err(|_| ERR)?
                .is_some(),
        )
    };
    let account = |id| {
        check(
            "SELECT 1 FROM members WHERE id=?1 AND (parent=?2 OR ?3)",
            id,
        )
    };
    let plan = |id| check("SELECT 1 FROM plans WHERE id=?1 AND (manager=?2 OR ?3)", id);
    let site = |id| {
        check("SELECT 1 FROM sites s JOIN members m ON m.id=s.owner WHERE s.id=?1 AND (m.id=?2 OR m.parent=?2 OR ?3)",id)
    };
    match c {
        Change::Plan {
            id,
            name,
            slots,
            disk,
        } => {
            allowed(staff)?;
            let name = name.trim();
            if !(1..=48).contains(&name.len())
                || !(1..=100000).contains(&slots)
                || !(1..=1000000).contains(&disk)
            {
                return Err(INVALID);
            }
            if let Some(id) = id {
                plan(id)?;
                db.execute(
                    "UPDATE plans SET name=?,slots=?,disk=? WHERE id=?",
                    params![name, slots, disk, id],
                )
                .map_err(conflict)?;
            } else {
                db.execute(
                    "INSERT INTO plans(manager,name,slots,disk) VALUES(?,?,?,?)",
                    params![a.id, name, slots, disk],
                )
                .map_err(conflict)?;
            }
        }
        Change::Account {
            id,
            name,
            plan: pid,
            role,
            ..
        } => {
            allowed(staff && (role == "customer" || admin && role == "reseller"))?;
            plan(pid)?;
            let manager: i64 = db
                .query_row("SELECT manager FROM plans WHERE id=?", [pid], |r| r.get(0))
                .map_err(|_| DENY)?;
            if !(3..=24).contains(&name.len())
                || !name
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
            {
                return Err(INVALID);
            }
            if let Some(id) = id {
                account(id)?;
                allowed(
                    db.query_row(
                        "SELECT 1 FROM members WHERE id=? AND role=? AND manager=?",
                        params![id, role, manager],
                        |_| Ok(()),
                    )
                    .is_ok(),
                )?;
                db.execute(
                    "UPDATE users SET name=?,digest=coalesce(?,digest) WHERE id=?",
                    params![name, digest, id],
                )
                .map_err(conflict)?;
                db.execute(
                    "UPDATE subscriptions SET plan=? WHERE uid=?",
                    params![pid, id],
                )
                .map_err(conflict)?;
                if digest.is_some() {
                    db.execute("DELETE FROM sessions WHERE user_id=?", [id])
                        .map_err(|_| ERR)?;
                }
            } else {
                allowed(manager == a.id)?;
                db.execute(
                    "INSERT INTO users(name,role,parent,digest) VALUES(?,?,?,?)",
                    params![name, role, (!admin).then_some(a.id), digest.ok_or(INVALID)?],
                )
                .map_err(conflict)?;
                db.execute(
                    "INSERT INTO subscriptions(uid,plan) VALUES(?,?)",
                    params![db.last_insert_rowid(), pid],
                )
                .map_err(conflict)?;
            }
        }
        Change::Suspend { id, value } => {
            allowed(staff)?;
            account(id)?;
            db.execute(
                "UPDATE subscriptions SET suspended=? WHERE uid=?",
                params![value, id],
            )
            .map_err(conflict)?;
            if value {
                db.execute("DELETE FROM sessions WHERE user_id=?1 OR user_id IN (SELECT id FROM users WHERE parent=?1)",[id]).map_err(|_|ERR)?;
            }
        }
        Change::Site {
            id,
            domain,
            owner,
            mode,
        } => {
            let domain = domain.trim().to_ascii_lowercase();
            if !domain_ok(&domain) || !matches!(mode.as_str(), "Native" | "Container") {
                return Err(INVALID);
            }
            check("SELECT 1 FROM members WHERE id=?1 AND role='customer' AND blocked=0 AND (id=?2 OR parent=?2 OR ?3)",owner)?;
            if let Some(id) = id {
                site(id)?;
                let (old_owner, old_mode): (i64, String) = db
                    .query_row("SELECT owner,mode FROM sites WHERE id=?", [id], |r| {
                        Ok((r.get(0)?, r.get(1)?))
                    })
                    .map_err(|_| ERR)?;
                allowed(old_owner == owner && (admin || mode == old_mode))?;
                db.execute(
                    "UPDATE sites SET domain=?,mode=? WHERE id=?",
                    params![domain, mode, id],
                )
                .map_err(conflict)?;
            } else {
                allowed(admin || mode == "Container")?;
                insert_site(db, &domain, owner, &mode)?;
            }
        }
        Change::Deploy {
            id,
            cpu,
            ram,
            disk,
            tasks,
        } => {
            allowed(admin && linux_enabled())?;
            check("SELECT 1 FROM sites s JOIN members m ON s.owner=m.id WHERE s.id=?1 AND m.blocked=0 AND ?3 AND ?2>0 AND NOT EXISTS (SELECT 1 FROM paused WHERE site=s.id) AND NOT EXISTS (SELECT 1 FROM deletions WHERE site=s.id)",id)?;
            if !(10..=200).contains(&cpu)
                || !(256..=2048).contains(&ram)
                || !(1..=10).contains(&disk)
                || !(32..=512).contains(&tasks)
            {
                return Err(INVALID);
            }
            let php_version = default_php_version(db)?;
            let changed=db.execute("INSERT INTO deployments(site,cpu,ram,disk,tasks,php_version) VALUES(?,?,?,?,?,?)
              ON CONFLICT(site) DO UPDATE SET cpu=excluded.cpu,ram=excluded.ram,tasks=excluded.tasks,
              state='queued',generation=generation+1,message=''
              WHERE disk=excluded.disk AND state IN ('ready','failed','stopped')",params![id,cpu,ram,disk,tasks,php_version]).map_err(conflict)?;
            if changed == 0 {
                return Err((
                    Code::CONFLICT,
                    "Volume tetap atau provisioning masih berjalan.",
                ));
            }
        }
        Change::Pause { id, value } => {
            site(id)?;
            allowed(staff)?;
            db.execute(
                if value {
                    "INSERT OR IGNORE INTO paused VALUES(?)"
                } else {
                    "DELETE FROM paused WHERE site=?"
                },
                [id],
            )
            .map_err(conflict)?;
        }
        Change::Delete {
            kind,
            id,
            confirm,
            now,
            ..
        } => {
            let sql = match kind.as_str() {
                "plan" => {
                    allowed(staff)?;
                    plan(id)?;
                    "DELETE FROM plans WHERE id=?"
                }
                "account" => {
                    allowed(staff)?;
                    account(id)?;
                    "DELETE FROM users WHERE id=?"
                }
                "site" => {
                    site(id)?;
                    let domain: String = db
                        .query_row("SELECT domain FROM sites WHERE id=?", [id], |r| r.get(0))
                        .map_err(|_| ERR)?;
                    if !reauthed || confirm.as_deref() != Some(domain.as_str()) {
                        return Err((
                            Code::FORBIDDEN,
                            "Ketik ulang domain dan kata sandi Anda untuk menghapus situs.",
                        ));
                    }
                    let has_staging: bool = db
                        .query_row(
                            "SELECT EXISTS(SELECT 1 FROM stagings WHERE production=?)",
                            [id],
                            |r| r.get(0),
                        )
                        .map_err(|_| ERR)?;
                    if has_staging {
                        return Err((Code::CONFLICT, "Hapus situs staging terlebih dahulu."));
                    }
                    let deployed: bool = db
                        .query_row(
                            "SELECT EXISTS(SELECT 1 FROM deployments WHERE site=?)",
                            [id],
                            |r| r.get(0),
                        )
                        .map_err(|_| ERR)?;
                    if deployed {
                        let now = now == Some(true);
                        allowed(admin || !now)?;
                        let wait = if now { 0 } else { DELETE_WAIT_DAYS * 86400 };
                        let queued = db
                            .execute(
                                "INSERT INTO deletions(site,actor,due) VALUES(?1,?2,unixepoch()+?3)
                                 ON CONFLICT(site) DO UPDATE SET due=unixepoch()
                                 WHERE ?4 AND phase='waiting' AND due>unixepoch()",
                                params![id, a.id, wait, now],
                            )
                            .map_err(conflict)?;
                        if queued == 0 {
                            return Err((Code::CONFLICT, "Penghapusan situs sudah dijadwalkan."));
                        }
                        return finish_checks(db);
                    }
                    "DELETE FROM sites WHERE id=?"
                }
                _ => return Err(INVALID),
            };
            db.execute(sql, [id]).map_err(conflict)?;
        }
        Change::CancelDelete { id } => {
            site(id)?;
            let cancelled = db
                .execute(
                    "DELETE FROM deletions WHERE site=? AND phase='waiting'",
                    [id],
                )
                .map_err(|_| ERR)?;
            if cancelled == 0 {
                return Err((
                    Code::CONFLICT,
                    "Penghapusan tidak dapat dibatalkan: tidak dijadwalkan atau pembersihan sudah dimulai.",
                ));
            }
        }
        Change::RetryDelete { id } => {
            allowed(admin)?;
            let retried = db
                .execute(
                    "UPDATE deletions SET phase='waiting',due=unixepoch(),message='' WHERE site=? AND phase='failed'",
                    [id],
                )
                .map_err(|_| ERR)?;
            if retried == 0 {
                return Err((Code::CONFLICT, "Tidak ada pembersihan gagal untuk diulang."));
            }
        }
    }
    finish_checks(db)
}
/// Quota rules that must hold after every change.
fn finish_checks(db: &Connection) -> Result<()> {
    let exceeds:bool=db.query_row("SELECT EXISTS(SELECT 1 FROM members m WHERE m.disk < (SELECT coalesce(sum(d.disk),0) FROM deployments d JOIN sites s ON d.site=s.id WHERE s.owner=m.id)) OR (SELECT coalesce(sum(ram),0) FROM deployments)>4096",[],|r|r.get(0)).map_err(|e|db_error("finish_checks.disk", e))?;
    if exceeds || disk_exceeded(db)? {
        return Err((
            Code::CONFLICT,
            "Alokasi disk paket atau anggaran 4096 MiB server terlampaui.",
        ));
    }
    let over:bool=db.query_row("SELECT EXISTS(SELECT 1 FROM members m WHERE used>slots OR (role='reseller' AND (slots<(SELECT coalesce(sum(slots),0) FROM members WHERE parent=m.id) OR disk<(SELECT coalesce(sum(disk),0) FROM members WHERE parent=m.id))))",[],|r|r.get(0)).map_err(|e|db_error("finish_checks.quota", e))?;
    if over {
        return Err((
            Code::CONFLICT,
            "Kuota situs atau alokasi paket reseller terlampaui.",
        ));
    }
    Ok(())
}
pub async fn manage(
    State(state): State<Db>,
    h: HeaderMap,
    Json(c): Json<Change>,
) -> Result<Json<Value>> {
    let key = token(&h).map_err(|_| AUTH)?;
    let needs_hash = matches!(
        &c,
        Change::Account {
            password: Some(_),
            ..
        }
    ) || matches!(
        &c,
        Change::Delete {
            password: Some(_),
            ..
        }
    );
    let permit = if needs_hash {
        Some(crate::web::hash_permit().await)
    } else {
        None
    };
    tokio::task::spawn_blocking(move || {
        let _hash_permit = permit;
        let mut digest = None;
        if let Change::Account {
            password: Some(pw), ..
        } = &c
        {
            allowed(actor(&state.lock().map_err(|_| ERR)?.0, &key)?.role != "customer")?;
            if !(12..=128).contains(&pw.len()) {
                return Err(INVALID);
            }
            digest = Some(
                Argon2::default()
                    .hash_password(pw.as_bytes(), &SaltString::generate(&mut OsRng))
                    .map_err(|_| ERR)?
                    .to_string(),
            );
        }
        // Argon2 is slow, so the password is checked before taking the database lock for the change.
        let mut reauthed = false;
        if let Change::Delete {
            kind,
            password: Some(password),
            ..
        } = &c
        {
            if kind == "site" && password.len() <= 128 {
                let (stored, limit_key): (String, String) = {
                    let mut guard = state.lock().map_err(|_| ERR)?;
                    let user = actor(&guard.0, &key)?;
                    let limit_key = crate::web::rate_key("reauth-delete", user.id);
                    crate::web::prune_failures(&mut guard.1);
                    if crate::web::throttled(&guard.1, &limit_key) {
                        crate::log::event(
                            "warn",
                            "security.delete_site_failed",
                            serde_json::json!({"actor": user.id, "reason": "throttled"}),
                        );
                        return Err((
                            Code::TOO_MANY_REQUESTS,
                            "Terlalu banyak percobaan. Coba lagi dalam satu menit.",
                        ));
                    }
                    crate::web::record_failure(&mut guard.1, &limit_key);
                    let stored = guard
                        .0
                        .query_row("SELECT digest FROM actors WHERE id=?", [user.id], |r| {
                            r.get(0)
                        })
                        .map_err(|_| ERR)?;
                    (stored, limit_key)
                };
                reauthed = PasswordHash::new(&stored).is_ok_and(|h| {
                    Argon2::default()
                        .verify_password(password.as_bytes(), &h)
                        .is_ok()
                });
                if reauthed {
                    if let Ok(mut guard) = state.lock() {
                        guard.1.remove(&limit_key);
                    }
                }
            }
        }
        let mut guard = state.lock().map_err(|_| {
            crate::log::event(
                "error",
                "database.lock",
                serde_json::json!({"operation": "manage"}),
            );
            ERR
        })?;
        let tx = guard
            .0
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
            .map_err(|e| db_error("manage.transaction", e))?;
        let a = actor(&tx, &key)?;
        let actor_id = a.id;
        let mut audit = c.audit();
        apply(&tx, &a, c, digest, reauthed)?;
        let result = dashboard(&tx, &a)?;
        tx.commit().map_err(|e| db_error("manage.commit", e))?;
        if let Some(fields) = audit.as_object_mut() {
            fields.insert("actor".into(), actor_id.into());
        }
        crate::log::event("info", "security.management", audit);
        Ok(result)
    })
    .await
    .map_err(|_| ERR)?
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Operation {
    site: i64,
    kind: String,
    job: Option<i64>,
    password: Option<String>,
    #[serde(default)]
    payload: Value,
}

pub async fn operations(
    State(state): State<Db>,
    h: HeaderMap,
    Json(input): Json<Operation>,
) -> Result<Json<Value>> {
    let key = token(&h).map_err(|_| AUTH)?;
    let needs_hash = input.kind == "restore_full"
        && input.job.is_none()
        && input.password.as_ref().is_some_and(|p| p.len() <= 128);
    let permit = if needs_hash {
        Some(crate::web::hash_permit().await)
    } else {
        None
    };
    tokio::task::spawn_blocking(move || {
        let _hash_permit = permit;
        if input.kind == "restore_full" && input.job.is_none() {
            let password = input
                .password
                .as_ref()
                .filter(|p| p.len() <= 128)
                .ok_or(INVALID)?;
            let (digest, limit_key): (String, String) = {
                let mut guard = state.lock().map_err(|_| ERR)?;
                let user = actor(&guard.0, &key)?;
                allowed(linux_enabled() && user.role == "admin")?;
                let limit_key = crate::web::rate_key("reauth-restore-full", user.id);
                crate::web::prune_failures(&mut guard.1);
                if crate::web::throttled(&guard.1, &limit_key) {
                    crate::log::event(
                        "warn",
                        "security.restore_full_failed",
                        serde_json::json!({"actor": user.id, "reason": "throttled"}),
                    );
                    return Err((
                        Code::TOO_MANY_REQUESTS,
                        "Terlalu banyak percobaan. Coba lagi dalam satu menit.",
                    ));
                }
                crate::web::record_failure(&mut guard.1, &limit_key);
                let digest = guard
                    .0
                    .query_row("SELECT digest FROM actors WHERE id=?", [user.id], |r| r.get(0))
                    .map_err(|_| ERR)?;
                (digest, limit_key)
            };
            if !PasswordHash::new(&digest).is_ok_and(|h| {
                Argon2::default().verify_password(password.as_bytes(), &h).is_ok()
            }) {
                return Err((Code::FORBIDDEN, "Kata sandi admin tidak cocok."));
            }
            if let Ok(mut guard) = state.lock() {
                guard.1.remove(&limit_key);
            }
        }
        let mut guard = state.lock().map_err(|_| ERR)?;
        let db = guard
            .0
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
            .map_err(|e| db_error("operations.transaction", e))?;
        let user = actor(&db, &key)?;
        let site=input.site;
        let own_kind = matches!(input.kind.as_str(), "info" | "list" | "read" | "write" | "mkdir" | "file_search" | "disk_usage" | "file_copy" | "file_move" | "file_chmod" | "file_zip" | "file_unzip" | "file_trash" | "trash_list" | "trash_restore" | "trash_delete" | "upload_start" | "upload_chunk" | "upload_finish" | "upload_cancel" | "schedule" | "prune_snapshots" | "backup" | "restore_file" | "copy" | "restore" | "redirect" | "routing" | "cron" | "protect" | "ip_block" | "git" | "publish" | "rollback" | "promote" | "aliases" | "app_scan" | "logs" | "php_config" | "cert_upload" | "database_inspect" | "db_users" | "db_user_save" | "db_user_delete" | "db_extras" | "db_extra_create" | "db_extra_delete" | "bandwidth" | "sftp_accounts" | "sftp_save" | "sftp_delete" | "sftp_key_add" | "sftp_key_delete");
        let own_database = own_kind && db.query_row(
            "SELECT EXISTS(SELECT 1 FROM sites WHERE id=? AND owner=?)", params![site,user.id], |r| r.get::<_,bool>(0)
        ).map_err(|_|ERR)?;
        allowed(linux_enabled() && (user.role=="admin" || own_database))?;
        if let Some(job)=input.job {
            let (status,data,kind):(String,String,String)=db.query_row("SELECT state,result,kind FROM operations WHERE id=? AND site=? AND actor=? AND session=?",params![job,site,user.id,key],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?))).optional().map_err(|_|ERR)?.ok_or(DENY)?;
            allowed(user.role == "admin" || (kind == input.kind && matches!(kind.as_str(), "info" | "list" | "read" | "write" | "mkdir" | "file_search" | "disk_usage" | "file_copy" | "file_move" | "file_chmod" | "file_zip" | "file_unzip" | "file_trash" | "trash_list" | "trash_restore" | "trash_delete" | "upload_start" | "upload_chunk" | "upload_finish" | "upload_cancel" | "schedule" | "prune_snapshots" | "backup" | "restore_file" | "copy" | "restore" | "redirect" | "routing" | "cron" | "protect" | "ip_block" | "git" | "publish" | "rollback" | "promote" | "aliases" | "app_scan" | "logs" | "php_config" | "cert_upload" | "database_inspect" | "db_users" | "db_user_save" | "db_user_delete" | "db_extras" | "db_extra_create" | "db_extra_delete" | "bandwidth" | "sftp_accounts" | "sftp_save" | "sftp_delete" | "sftp_key_add" | "sftp_key_delete")))?;
            return Ok(Json(json!({"state":status,"result":serde_json::from_str::<Value>(&data).map_err(|_|ERR)?})));
        }
        let gen:i64=db.query_row("SELECT d.generation FROM deployments d JOIN sites s ON s.id=d.site JOIN members m ON m.id=s.owner WHERE d.site=? AND d.state='ready' AND NOT m.blocked AND NOT EXISTS(SELECT 1 FROM paused WHERE site=d.site) AND NOT EXISTS(SELECT 1 FROM deletions WHERE site=d.site)",[site],|r|r.get(0)).optional().map_err(|_|ERR)?.ok_or(DENY)?;
        if !matches!(input.kind.as_str(),"info"|"database_inspect"|"db_users"|"db_user_save"|"db_user_delete"|"db_extras"|"db_extra_create"|"db_extra_delete"|"list"|"read"|"write"|"mkdir"|"file_search"|"disk_usage"|"file_copy"|"file_move"|"file_chmod"|"file_zip"|"file_unzip"|"file_trash"|"trash_list"|"trash_restore"|"trash_delete"|"upload_start"|"upload_chunk"|"upload_finish"|"upload_cancel"|"schedule"|"prune_snapshots"|"redirect"|"routing"|"cron"|"protect"|"ip_block"|"git"|"publish"|"promote"|"rollback"|"backup"|"copy"|"restore"|"restore_full"|"restore_file"|"resize"|"dns"|"https"|"dns_setup"|"dns_disconnect"|"dns_list"|"dns_change"|"logs"|"php_config"|"bandwidth"|"cert_upload"|"sftp_accounts"|"sftp_save"|"sftp_delete"|"sftp_key_add"|"sftp_key_delete"|"sftp_host_rotate"|"aliases"|"app_scan") || !input.payload.is_object() {return Err(INVALID);}
        if input.kind == "redirect" {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 1) &&
                input.payload["rules"].as_array().is_some_and(|rules| rules.len() <= 50 && rules.iter().all(Value::is_object));
            if !valid { return Err(INVALID); }
        }
        if input.kind == "cron" {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 1) &&
                input.payload["jobs"].as_array().is_some_and(|jobs| jobs.len() <= 20 && jobs.iter().all(|job| {
                    job.as_object().is_some_and(|fields| fields.len() == 3
                        && job["schedule"].as_str().is_some_and(|value| value.len() <= 100)
                        && job["command"].as_str().is_some_and(|value| (1..=500).contains(&value.len()))
                        && job["enabled"].is_boolean())
                }));
            if !valid { return Err(INVALID); }
        }
        if input.kind == "protect" {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 2) &&
                input.payload["paths"].as_array().is_some_and(|paths| paths.len() <= 30
                    && paths.iter().all(|value| value.as_str().is_some_and(|path| (1..=200).contains(&path.len())))) &&
                input.payload["users"].as_array().is_some_and(|users| users.len() <= 20 && users.iter().all(|user| {
                    user.as_object().is_some_and(|fields| fields.len() <= 2 && !fields.is_empty()
                        && fields.keys().all(|key| key == "name" || key == "password")
                        && user["name"].as_str().is_some_and(|name| (1..=32).contains(&name.len()))
                        && user.get("password").is_none_or(|password| password.as_str().is_some_and(|value| value.len() <= 128)))
                }));
            if !valid { return Err(INVALID); }
        }
        if input.kind == "ip_block" {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 1) &&
                input.payload["ips"].as_array().is_some_and(|ips| ips.len() <= 50
                    && ips.iter().all(|value| value.as_str().is_some_and(|ip| (1..=64).contains(&ip.len()))));
            if !valid { return Err(INVALID); }
        }
        if input.kind == "logs" {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 1) &&
                input.payload["log"].as_str().is_some_and(|kind| matches!(kind, "access" | "error" | "php"));
            if !valid { return Err(INVALID); }
        }
        if input.kind == "php_config" {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 5
                && p.get("version").and_then(Value::as_str).is_some_and(|version| matches!(version, "8.2" | "8.3" | "8.4" | "8.5"))
                && p.get("memory_limit").and_then(Value::as_i64).is_some_and(|value| (32..=1024).contains(&value))
                && p.get("upload_max_filesize").and_then(Value::as_i64).is_some_and(|value| (1..=512).contains(&value))
                && p.get("post_max_size").and_then(Value::as_i64).is_some_and(|value| (1..=512).contains(&value))
                && p.get("max_execution_time").and_then(Value::as_i64).is_some_and(|value| (10..=300).contains(&value)))
                && input.payload["post_max_size"].as_i64() >= input.payload["upload_max_filesize"].as_i64();
            if !valid { return Err(INVALID); }
        }
        if input.kind == "database_inspect" && !input.payload.as_object().is_some_and(|p| p.is_empty()) {return Err(INVALID);}
        if input.kind == "db_users" && !input.payload.as_object().is_some_and(|p| p.is_empty()) {return Err(INVALID);}
        if input.kind == "db_extras" && !input.payload.as_object().is_some_and(|p| p.is_empty()) {return Err(INVALID);}
        if matches!(input.kind.as_str(), "db_extra_create" | "db_extra_delete") {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 1
                && p.keys().all(|key| key.as_str() == "suffix")
                && p.get("suffix").and_then(Value::as_str).is_some_and(|suffix| (1..=12).contains(&suffix.len())));
            if !valid { return Err(INVALID); }
        }
        if input.kind == "bandwidth" && !input.payload.as_object().is_some_and(|p| p.is_empty()) {return Err(INVALID);}
        if input.kind == "cert_upload" {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 2
                && p.get("certificate").and_then(Value::as_str).is_some_and(|value| (1..=65536).contains(&value.len()))
                && p.get("private_key").and_then(Value::as_str).is_some_and(|value| (1..=65536).contains(&value.len())));
            if !valid { return Err(INVALID); }
        }
        if input.kind == "sftp_accounts" && !input.payload.as_object().is_some_and(|p| p.is_empty()) {return Err(INVALID);}
        if input.kind == "sftp_save" {
            let valid = input.payload.as_object().is_some_and(|p| (2..=5).contains(&p.len())
                && p.keys().all(|key| matches!(key.as_str(), "suffix" | "password" | "password_disabled" | "read_only" | "key"))
                && p.get("suffix").and_then(Value::as_str).is_some_and(|suffix| (1..=12).contains(&suffix.len()))
                && p.get("password").and_then(Value::as_str).is_some_and(|password| password.len() <= 128)
                && p.get("password_disabled").is_none_or(Value::is_boolean)
                && p.get("read_only").is_none_or(Value::is_boolean)
                && p.get("key").is_none_or(|key| key.as_str().is_some_and(|value| (1..=4096).contains(&value.len()))));
            if !valid { return Err(INVALID); }
        }
        if input.kind == "sftp_delete" {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 1
                && p.get("suffix").and_then(Value::as_str).is_some_and(|suffix| (1..=12).contains(&suffix.len())));
            if !valid { return Err(INVALID); }
        }
        if input.kind == "sftp_key_add" {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 2
                && p.get("suffix").and_then(Value::as_str).is_some_and(|suffix| (1..=12).contains(&suffix.len()))
                && p.get("key").and_then(Value::as_str).is_some_and(|key| (1..=4096).contains(&key.len())));
            if !valid { return Err(INVALID); }
        }
        if input.kind == "sftp_key_delete" {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 2
                && p.get("suffix").and_then(Value::as_str).is_some_and(|suffix| (1..=12).contains(&suffix.len()))
                && p.get("fingerprint").and_then(Value::as_str).is_some_and(|fingerprint| (1..=100).contains(&fingerprint.len())));
            if !valid { return Err(INVALID); }
        }
        if input.kind == "sftp_host_rotate" && !input.payload.as_object().is_some_and(|p| p.is_empty()) {return Err(INVALID);}
        if input.kind == "aliases" {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 1
                && p.get("aliases").and_then(Value::as_array).is_some_and(|items| items.len() <= 10
                    && items.iter().all(|value| value.as_str().is_some_and(|alias| (3..=253).contains(&alias.len())))));
            if !valid { return Err(INVALID); }
        }
        if input.kind == "routing" {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 1
                && p.get("fallback").and_then(Value::as_str).is_some_and(|fallback| (1..=200).contains(&fallback.len())));
            if !valid { return Err(INVALID); }
        }
        if matches!(input.kind.as_str(), "app_scan" | "prune_snapshots") && !input.payload.as_object().is_some_and(|p| p.is_empty()) {return Err(INVALID);}
        if input.kind == "db_user_save" {
            let valid = input.payload.as_object().is_some_and(|p| (3..=4).contains(&p.len())
                && p.keys().all(|key| matches!(key.as_str(), "suffix" | "password" | "privilege" | "extras"))
                && p.get("suffix").and_then(Value::as_str).is_some_and(|suffix| (1..=16).contains(&suffix.len()))
                && p.get("password").and_then(Value::as_str).is_some_and(|password| password.len() <= 128)
                && matches!(p.get("privilege").and_then(Value::as_str), Some("read" | "write"))
                && p.get("extras").is_none_or(|extras| extras.as_array().is_some_and(|items| items.len() <= 5
                    && items.iter().all(|item| item.as_object().is_some_and(|extra| extra.len() == 2
                        && extra.keys().all(|key| matches!(key.as_str(), "suffix" | "privilege"))
                        && extra.get("suffix").and_then(Value::as_str).is_some_and(|suffix| (1..=12).contains(&suffix.len()))
                        && matches!(extra.get("privilege").and_then(Value::as_str), Some("read" | "write")))))));
            if !valid { return Err(INVALID); }
        }
        if input.kind == "db_user_delete" {
            let valid = input.payload.as_object().is_some_and(|p| p.len() == 1
                && p.get("suffix").and_then(Value::as_str).is_some_and(|suffix| (1..=16).contains(&suffix.len())));
            if !valid { return Err(INVALID); }
        }
        if input.kind=="restore_full" && !input.payload["snapshot"].as_str().is_some_and(|s|
            s.len()==64 && s.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))) {
            return Err(INVALID);
        }
        let mut disk=0;
        if input.kind=="resize" {
            disk=input.payload["size"].as_i64().ok_or(INVALID)?;
            let ok:bool=db.query_row("SELECT ?2 BETWEEN d.disk+1 AND 10 FROM deployments d WHERE d.site=?1",params![site,disk],|r|r.get(0)).map_err(|_|ERR)?;
            if !ok {return Err(INVALID);}
        }
        db.execute("DELETE FROM operations WHERE created<unixepoch()-900 AND state IN ('done','error')",[]).map_err(|_|ERR)?;
        db.execute("INSERT INTO operations(site,actor,session,generation,kind,payload,requested_disk) VALUES(?,?,?,?,?,?,?)",params![site,user.id,key,gen,input.kind,input.payload.to_string(),disk]).map_err(|_|(Code::CONFLICT,"Masih ada pekerjaan untuk situs ini."))?;
        if disk>0 && disk_exceeded(&db)? {return Err((Code::CONFLICT,"Alokasi disk paket terlampaui."));}
        let job=db.last_insert_rowid();
        db.commit().map_err(|e| db_error("operations.commit", e))?;
        crate::log::event(
            "info",
            "security.operation",
            serde_json::json!({"actor": user.id, "site": site, "kind": input.kind, "job": job}),
        );
        Ok(Json(json!({"job":job})))
    }).await.map_err(|_|ERR)?
}

fn disk_exceeded(db: &Connection) -> Result<bool> {
    db.query_row("SELECT EXISTS(SELECT 1 FROM members m WHERE m.disk < (SELECT coalesce(sum(max(d.disk,coalesce(o.requested_disk,0))),0) FROM deployments d JOIN sites s ON d.site=s.id LEFT JOIN operations o ON o.site=d.site AND o.state IN ('queued','running') WHERE s.owner=m.id))",[],|r|r.get(0)).map_err(|_|ERR)
}
#[cfg(test)]
#[path = "management_tests.rs"]
mod management_tests;
