use argon2::{password_hash::SaltString, Argon2, PasswordHash, PasswordHasher, PasswordVerifier};
use axum::{
    extract::{Path as AxumPath, State},
    http::{header, HeaderMap, HeaderValue, StatusCode as Code},
    response::{Html, IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use rand::{rngs::OsRng, Rng};
use rusqlite::{params, Connection, OptionalExtension};
use serde::Deserialize;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{
    collections::{HashMap, VecDeque},
    net::SocketAddr,
    path::PathBuf,
    sync::{Arc, Mutex, OnceLock},
    time::{Duration, Instant},
};
use tokio::sync::{OwnedSemaphorePermit, Semaphore};

include!(concat!(env!("OUT_DIR"), "/ui_assets.rs"));

fn asset_content_type(path: &str) -> &'static str {
    if path.ends_with(".js") {
        "text/javascript"
    } else if path.ends_with(".webmanifest") || path.ends_with(".json") {
        "application/manifest+json"
    } else if path.ends_with(".png") {
        "image/png"
    } else if path.ends_with(".svg") {
        "image/svg+xml"
    } else if path.ends_with(".css") {
        "text/css"
    } else {
        "application/octet-stream"
    }
}

fn asset_response(path: &str) -> Response {
    match UI_ASSETS.iter().find(|(name, _)| *name == path) {
        Some((_, bytes)) => Response::builder()
            .status(Code::OK)
            .header(header::CONTENT_TYPE, asset_content_type(path))
            .body(axum::body::Body::from(*bytes))
            .unwrap_or_else(|_| Code::INTERNAL_SERVER_ERROR.into_response()),
        None => (Code::NOT_FOUND, "Not found").into_response(),
    }
}

/// Failed login attempts per account name within the last minute.
/// Failed login attempts per account name within the last minute.
pub(crate) type Failures = HashMap<String, VecDeque<Instant>>;
pub(crate) type Db = Arc<Mutex<(Connection, Failures)>>;
pub(crate) const SESSION_SECONDS: i64 = 3600;
pub(crate) const MAX_FAILURES: usize = 8;
const MAX_FAILURE_KEYS: usize = 4096;
const UNKNOWN_PREFIX: &str = "unknown:";
const MAX_HASH_PERMITS: usize = 4;
static HASH_GATE: OnceLock<Arc<Semaphore>> = OnceLock::new();

const LOGIN_AS_TTL: Duration = Duration::from_secs(60);
const MAX_LOGIN_AS: usize = 32;

struct LoginAsGrant {
    admin: i64,
    account: i64,
    until: Instant,
}

static LOGIN_AS: OnceLock<Mutex<HashMap<String, LoginAsGrant>>> = OnceLock::new();
fn login_as_grants() -> &'static Mutex<HashMap<String, LoginAsGrant>> {
    LOGIN_AS.get_or_init(|| Mutex::new(HashMap::new()))
}

/// Bounds concurrent Argon2 work so unauthenticated requests cannot exhaust memory/CPU.
pub(crate) async fn hash_permit() -> OwnedSemaphorePermit {
    let gate = HASH_GATE.get_or_init(|| Arc::new(Semaphore::new(MAX_HASH_PERMITS)));
    gate.clone()
        .acquire_owned()
        .await
        .expect("password hash semaphore is never closed")
}

/// Long keys cannot collide with any accepted login name (<= 64 bytes).
pub(crate) fn rate_key(prefix: &str, user_id: i64) -> String {
    format!("{prefix}:{user_id:020}:{}", "x".repeat(32))
}

pub(crate) fn prune_failures(failures: &mut Failures) {
    failures.retain(|_, q| {
        q.retain(|t| t.elapsed().as_secs() < 60);
        !q.is_empty()
    });
}

pub(crate) fn throttled(failures: &Failures, key: &str) -> bool {
    failures.get(key).is_some_and(|q| q.len() >= MAX_FAILURES)
}

/// Records one failed attempt. Known-account and privileged keys are never blocked by a flood
/// of arbitrary unknown usernames, while anonymous keys stay within a fixed memory budget.
pub(crate) fn record_failure(failures: &mut Failures, key: &str) {
    prune_failures(failures);
    if let Some(attempts) = failures.get_mut(key) {
        attempts.push_back(Instant::now());
        return;
    }
    let anonymous = key.starts_with(UNKNOWN_PREFIX);
    if failures.len() >= MAX_FAILURE_KEYS {
        if anonymous {
            return;
        }
        if let Some(victim) = failures
            .iter()
            .filter(|(name, _)| name.starts_with(UNKNOWN_PREFIX))
            .min_by_key(|(_, attempts)| attempts.back().copied())
            .map(|(name, _)| name.clone())
        {
            failures.remove(&victim);
        }
    }
    failures
        .entry(key.to_owned())
        .or_default()
        .push_back(Instant::now());
}
/// Runtime settings. Defaults match the original loopback-only, working-directory layout.
#[derive(Debug, PartialEq)]
pub(crate) struct Config {
    bind: SocketAddr,
    data: PathBuf,
    hosts: Vec<String>,
    webmail: String,
    phpmyadmin: String,
    metrics: PathBuf,
    https: bool,
    hsts: u64,
}

const MAX_HSTS: u64 = 63_072_000;
const DEFAULT_WEBMAIL: &str = "https://127.0.0.1:19443/";
const DEFAULT_PHPMYADMIN: &str = "http://127.0.0.1:19444/";

impl Config {
    /// `HERA_BIND` listen address (default 127.0.0.1:8787), `HERA_DATA` data directory
    /// (default ./data), `HERA_HOSTS` extra allowed Host headers, comma separated, and
    /// `HERA_ALLOW_REMOTE=1` to listen on a non-loopback address (plain HTTP, not for the internet),
    /// `HERA_METRICS` collector database (default `<HERA_DATA>/metrics.db`),
    /// `HERA_HTTPS=1` trusts a TLS gateway on loopback (Secure cookies; needs a loopback bind),
    /// `HERA_HSTS_SECONDS` HSTS lifetime, sent only through that gateway (default 0 = off),
    /// `HERA_WEBMAIL` webmail address shown to users (http or https URL).
    fn load(get: impl Fn(&str) -> Option<String>) -> Result<Config, String> {
        let bind: SocketAddr = get("HERA_BIND")
            .unwrap_or_else(|| "127.0.0.1:8787".into())
            .parse()
            .map_err(|_| "HERA_BIND harus berbentuk alamat:port, misalnya 127.0.0.1:8787.")?;
        let https = match get("HERA_HTTPS").as_deref() {
            None | Some("") | Some("0") => false,
            Some("1") => true,
            Some(_) => return Err("HERA_HTTPS harus 1 atau 0.".into()),
        };
        if https && !bind.ip().is_loopback() {
            return Err("HERA_HTTPS=1 mengharuskan HERA_BIND loopback. Panel hanya boleh dijangkau lewat gerbang TLS (deploy/HTTPS.md).".into());
        }
        let hsts = match get("HERA_HSTS_SECONDS").filter(|v| !v.is_empty()) {
            None => 0,
            Some(v) => v
                .parse::<u64>()
                .ok()
                .filter(|n| *n <= MAX_HSTS)
                .ok_or("HERA_HSTS_SECONDS harus angka 0 sampai 63072000.")?,
        };
        if !bind.ip().is_loopback() && get("HERA_ALLOW_REMOTE").as_deref() != Some("1") {
            return Err("HERA_BIND bukan loopback. Panel hanya melayani HTTP. Setel HERA_ALLOW_REMOTE=1 jika benar-benar ingin melayani jaringan.".into());
        }
        let data = get("HERA_DATA")
            .filter(|v| !v.is_empty())
            .unwrap_or_else(|| "data".into());
        // The Host check blocks DNS rebinding, so only names that really reach this listener are allowed.
        let mut hosts = vec![bind.to_string()];
        if bind.ip().is_loopback() {
            hosts.push(format!("localhost:{}", bind.port()));
        }
        for host in get("HERA_HOSTS").unwrap_or_default().split(',') {
            let host = host.trim().to_ascii_lowercase();
            if !host.is_empty() && !hosts.contains(&host) {
                if host.len() > 255
                    || host
                        .bytes()
                        .any(|b| b.is_ascii_whitespace() || b.is_ascii_control())
                {
                    return Err("HERA_HOSTS berisi nama host yang tidak valid.".into());
                }
                hosts.push(host);
            }
        }
        let webmail = match get("HERA_WEBMAIL").filter(|v| !v.is_empty()) {
            None => DEFAULT_WEBMAIL.to_string(),
            Some(url) => {
                let valid = (url.starts_with("https://") || url.starts_with("http://"))
                    && url.len() <= 2048
                    && !url
                        .bytes()
                        .any(|b| b.is_ascii_whitespace() || b.is_ascii_control());
                if !valid {
                    return Err(
                        "HERA_WEBMAIL harus berupa alamat http:// atau https:// tanpa spasi."
                            .into(),
                    );
                }
                url
            }
        };
        let phpmyadmin = match get("HERA_PHPMYADMIN").filter(|v| !v.is_empty()) {
            None => DEFAULT_PHPMYADMIN.to_string(),
            Some(url) => {
                let valid = (url.starts_with("https://") || url.starts_with("http://"))
                    && url.len() <= 2048
                    && !url
                        .bytes()
                        .any(|b| b.is_ascii_whitespace() || b.is_ascii_control());
                if !valid {
                    return Err(
                        "HERA_PHPMYADMIN harus berupa alamat http:// atau https:// tanpa spasi."
                            .into(),
                    );
                }
                url
            }
        };
        let metrics = get("HERA_METRICS")
            .filter(|v| !v.is_empty())
            .map_or_else(|| PathBuf::from(&data).join("metrics.db"), PathBuf::from);
        Ok(Config {
            bind,
            data: data.into(),
            hosts,
            webmail,
            phpmyadmin,
            metrics,
            https,
            hsts,
        })
    }
}

static CONFIG: OnceLock<Config> = OnceLock::new();
fn settings() -> Result<&'static Config, String> {
    if let Some(config) = CONFIG.get() {
        return Ok(config);
    }
    let config = Config::load(|name| std::env::var(name).ok())?;
    Ok(CONFIG.get_or_init(|| config))
}

/// Writable panel data directory, where the database and local encryption key live.
pub(crate) fn data_dir() -> PathBuf {
    CONFIG
        .get()
        .map_or_else(|| PathBuf::from("data"), |c| c.data.clone())
}

/// Scheme users reach the panel through. HTTPS is enabled only behind the local TLS gateway.
pub(crate) fn public_scheme() -> &'static str {
    if CONFIG.get().is_some_and(|c| c.https) {
        "https"
    } else {
        "http"
    }
}

/// Webmail address for the dashboard; falls back to the default when settings are not loaded (tests).
pub(crate) fn webmail_url() -> String {
    CONFIG
        .get()
        .map_or_else(|| DEFAULT_WEBMAIL.to_string(), |c| c.webmail.clone())
}

/// Optional phpMyAdmin address; shown only after the agent marked the local service ready.
pub(crate) fn phpmyadmin_url() -> String {
    if !std::path::Path::new("/var/lib/hera-agent/phpmyadmin.ready").is_file() {
        return String::new();
    }
    CONFIG
        .get()
        .map_or_else(|| DEFAULT_PHPMYADMIN.to_string(), |c| c.phpmyadmin.clone())
}

/// Metrics database written by the collector; the panel only opens it read-only.
pub(crate) fn metrics_path() -> PathBuf {
    CONFIG
        .get()
        .map_or_else(|| PathBuf::from("data/metrics.db"), |c| c.metrics.clone())
}

const SQLITE_BUSY_TIMEOUT_MS: u64 = 10_000;

/// Opens the panel database with WAL and a busy timeout so the root agent's
/// direct SQLite writes do not turn into immediate SQLITE_BUSY 500 responses.
fn open_database(path: &std::path::Path) -> Result<Connection, String> {
    let db = Connection::open(path).map_err(|e| format!("membuka database: {e}"))?;
    db.busy_timeout(std::time::Duration::from_millis(SQLITE_BUSY_TIMEOUT_MS))
        .map_err(|e| format!("mengatur busy_timeout: {e}"))?;
    let mode: String = db
        .query_row("PRAGMA journal_mode=WAL", [], |row| row.get(0))
        .map_err(|e| format!("mengaktifkan WAL: {e}"))?;
    if !mode.eq_ignore_ascii_case("wal") {
        return Err(format!("database tidak dapat memakai WAL (mode {mode})"));
    }
    db.execute_batch("PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;")
        .map_err(|e| format!("mengatur pragma: {e}"))?;
    db.execute_batch(include_str!("schema.sql"))
        .map_err(|e| format!("migrasi skema: {e}"))?;
    migrate_site_schema(&db)?;
    migrate_php_schema(&db)?;
    db.execute_batch(include_str!("upgrade.sql"))
        .map_err(|e| format!("migrasi upgrade: {e}"))?;
    Ok(db)
}

/// Drop the retired per-site application type column from older panel databases.
fn migrate_site_schema(db: &Connection) -> Result<(), String> {
    let has_app: bool = db
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM pragma_table_info('sites') WHERE name='app')",
            [],
            |row| row.get(0),
        )
        .map_err(|e| format!("memeriksa skema situs: {e}"))?;
    if !has_app {
        return Ok(());
    }
    db.execute_batch(
        "BEGIN IMMEDIATE;
         DROP TRIGGER IF EXISTS deployment_freeze;
         ALTER TABLE sites DROP COLUMN app;
         CREATE TRIGGER IF NOT EXISTS deployment_freeze BEFORE UPDATE OF domain,owner,mode ON sites
         WHEN EXISTS(SELECT 1 FROM deployments WHERE site=old.id)
         BEGIN SELECT RAISE(ABORT,'deployed site'); END;
         COMMIT;",
    )
    .map_err(|e| format!("migrasi kolom aplikasi situs: {e}"))
}

fn migrate_php_schema(db: &Connection) -> Result<(), String> {
    let has_version: bool = db
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM pragma_table_info('deployments') WHERE name='php_version')",
            [],
            |row| row.get(0),
        )
        .map_err(|e| format!("memeriksa skema PHP: {e}"))?;
    if !has_version {
        db.execute_batch(
            "ALTER TABLE deployments ADD COLUMN php_version TEXT NOT NULL DEFAULT '8.3';",
        )
        .map_err(|e| format!("migrasi versi PHP situs: {e}"))?;
    }
    db.execute_batch(
        "INSERT OR IGNORE INTO php_versions(version,enabled) VALUES('8.2',1),('8.3',1),('8.4',1),('8.5',1);",
    )
    .map_err(|e| format!("migrasi versi PHP: {e}"))?;
    Ok(())
}

fn database() -> Result<Connection, String> {
    let data = &settings()?.data;
    std::fs::create_dir_all(data).map_err(|e| e.to_string())?;
    super::log::event(
        "info",
        "database.open",
        serde_json::json!({"path": data.join("hera.db").display().to_string()}),
    );
    open_database(&data.join("hera.db")).map_err(|e| {
        super::log::event(
            "error",
            "database.open_failed",
            serde_json::json!({"data_dir": data.display().to_string(), "error": e}),
        );
        e
    })
}
pub(crate) fn random() -> String {
    (&mut OsRng)
        .sample_iter(rand::distributions::Alphanumeric)
        .take(40)
        .map(char::from)
        .collect()
}
/// SHA-256 for high-entropy opaque session, challenge, and recovery tokens.
/// User passwords are hashed with Argon2id at login, setup, and password change.
pub(crate) fn hash(s: &str) -> String {
    format!("{:x}", Sha256::digest(s.as_bytes()))
}
pub fn demo() -> Result<(), String> {
    let mut db = database()?;
    let tx = db.transaction().map_err(|e| e.to_string())?;
    let mut credentials = Vec::new();
    for (id, name, role, parent) in [
        (1, "admin", "admin", None),
        (2, "studio", "reseller", None),
        (3, "aksara", "customer", Some(2)),
        (4, "selaras", "customer", Some(2)),
        (5, "bumi", "customer", None),
    ] {
        let password = random();
        let digest = Argon2::default()
            .hash_password(password.as_bytes(), &SaltString::generate(&mut OsRng))
            .map_err(|e| e.to_string())?
            .to_string();
        tx.execute(
            "INSERT INTO users(id,name,role,parent,digest) VALUES(?,?,?,?,?)",
            params![id, name, role, parent, digest],
        )
        .map_err(|_| "Demo already initialized or database unavailable")?;
        credentials.push((name, password));
    }
    tx.execute_batch("INSERT INTO sites(domain,owner,mode) VALUES ('aksara.example',3,'Container'),('toko.aksara.example',3,'Native'),('selaras.example',4,'Native'),('bumi.example',5,'Container');").map_err(|e|e.to_string())?;
    tx.execute_batch(include_str!("upgrade.sql"))
        .map_err(|e| e.to_string())?;
    tx.commit().map_err(|e| e.to_string())?;
    for (user, pw) in credentials {
        println!("{user} {pw}")
    }
    Ok(())
}
#[derive(Deserialize)]
struct Login {
    name: String,
    password: String,
}
fn raw_cookie(h: &HeaderMap) -> Option<&str> {
    h.get(header::COOKIE)
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.split(';').find_map(|x| x.trim().strip_prefix("hera=")))
        .filter(|t| t.len() == 40)
}
fn header_session(h: &HeaderMap) -> Option<&str> {
    h.get("x-hera-session")
        .and_then(|v| v.to_str().ok())
        .map(str::trim)
        .filter(|t| {
            t.len() == 40
                && t.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
        })
}
pub(crate) fn token(h: &HeaderMap) -> Result<String, Code> {
    header_session(h)
        .or_else(|| raw_cookie(h))
        .map(hash)
        .ok_or(Code::UNAUTHORIZED)
}
const ERR: Code = Code::INTERNAL_SERVER_ERROR;
async fn login(State(state): State<Db>, Json(input): Json<Login>) -> Result<Response, Code> {
    if input.name.len() > 64 || input.password.len() > 1024 {
        return Err(Code::UNAUTHORIZED);
    }
    let name = input.name.clone();
    let (found, failure_key) = {
        let mut guard = state.lock().map_err(|_| ERR)?;
        prune_failures(&mut guard.1);
        let found = guard
            .0
            .query_row("SELECT id,digest FROM actors WHERE name=?", [&name], |r| {
                Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?))
            })
            .optional()
            .map_err(|_| ERR)?;
        let key = match &found {
            Some((id, _)) => format!("login:{id}"),
            None => format!("{UNKNOWN_PREFIX}{name}"),
        };
        if throttled(&guard.1, &key) {
            crate::log::event(
                "warn",
                "security.login_failed",
                serde_json::json!({"reason": "throttled"}),
            );
            return Err(Code::TOO_MANY_REQUESTS);
        }
        (found, key)
    };
    let known = found.is_some();
    let (id, digest) = found.unwrap_or((0, String::new()));
    let digest_before = digest.clone();
    let permit = hash_permit().await;
    // Unknown names pay the same hashing cost so timing does not reveal accounts.
    let valid = tokio::task::spawn_blocking(move || {
        let _permit = permit;
        let argon = Argon2::default();
        if !known {
            let _ =
                argon.hash_password(input.password.as_bytes(), &SaltString::generate(&mut OsRng));
            return false;
        }
        PasswordHash::new(&digest)
            .is_ok_and(|h| argon.verify_password(input.password.as_bytes(), &h).is_ok())
    })
    .await
    .map_err(|_| ERR)?;
    if !valid {
        let mut guard = state.lock().map_err(|_| ERR)?;
        record_failure(&mut guard.1, &failure_key);
        crate::log::event(
            "warn",
            "security.login_failed",
            if known {
                serde_json::json!({"actor": id, "reason": "credentials"})
            } else {
                serde_json::json!({"reason": "credentials", "known": false})
            },
        );
        return Err(Code::UNAUTHORIZED);
    }
    let raw = random();
    let mut guard = state.lock().map_err(|_| ERR)?;
    guard.1.remove(&failure_key);
    if crate::mfa::enabled(&guard.0, id).map_err(|e| {
        crate::log::event(
            "error",
            "database.error",
            serde_json::json!({"operation": "login.mfa", "message": e.to_string()}),
        );
        ERR
    })? {
        let challenge = crate::mfa::create_challenge(&guard.0, id).map_err(|e| {
            crate::log::event(
                "error",
                "database.error",
                serde_json::json!({"operation": "login.challenge", "message": e.to_string()}),
            );
            ERR
        })?;
        let mut response = Json(serde_json::json!({"mfa": true})).into_response();
        let cookie = format!(
            "hera_mfa={challenge}; Path=/; HttpOnly; SameSite=Strict; Max-Age={}",
            crate::mfa::CHALLENGE_SECONDS
        );
        response.headers_mut().append(
            header::SET_COOKIE,
            HeaderValue::from_str(&cookie).map_err(|_| ERR)?,
        );
        response.headers_mut().append(
            header::SET_COOKIE,
            HeaderValue::from_static("hera=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"),
        );
        crate::log::event(
            "info",
            "security.mfa_challenge",
            serde_json::json!({"actor": id}),
        );
        return Ok(response);
    }
    guard
        .0
        .execute(
            "DELETE FROM sessions WHERE expires<=strftime('%s','now')",
            [],
        )
        .map_err(|_| ERR)?;
    let changed=guard
        .0
        .execute(
            "INSERT INTO sessions SELECT ?,id,strftime('%s','now')+? FROM actors WHERE id=? AND digest=?",
            params![hash(&raw), SESSION_SECONDS, id, digest_before],
        )
        .map_err(|_| ERR)?;
    if changed != 1 {
        return Err(Code::UNAUTHORIZED);
    }
    crate::log::event(
        "info",
        "security.login_success",
        serde_json::json!({"actor": id, "method": "password"}),
    );
    Ok((
        [(
            header::SET_COOKIE,
            format!("hera={raw}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_SECONDS}"),
        )],
        Code::NO_CONTENT,
    )
        .into_response())
}
async fn logout(State(state): State<Db>, h: HeaderMap) -> Result<Response, Code> {
    let via_header = header_session(&h).is_some();
    let key = token(&h)?;
    let user: Option<i64> = {
        let guard = state.lock().map_err(|_| ERR)?;
        let user = guard
            .0
            .query_row(
                "SELECT user_id FROM sessions WHERE digest=?",
                [&key],
                |row| row.get(0),
            )
            .optional()
            .map_err(|_| ERR)?;
        guard
            .0
            .execute("DELETE FROM sessions WHERE digest=?", [&key])
            .map_err(|_| ERR)?;
        user
    };
    crate::management::github::forget(&key);
    if let Some(actor) = user {
        crate::log::event(
            "info",
            "security.logout",
            serde_json::json!({"actor": actor}),
        );
    }
    if via_header {
        return Ok(Code::NO_CONTENT.into_response());
    }
    Ok((
        [(
            header::SET_COOKIE,
            "hera=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0",
        )],
        Code::NO_CONTENT,
    )
        .into_response())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct LoginAsRequest {
    account: i64,
}

async fn login_as(
    State(state): State<Db>,
    h: HeaderMap,
    Json(input): Json<LoginAsRequest>,
) -> Result<Json<Value>, Code> {
    if input.account <= 0 || input.account >= 1_000_000_000_000 {
        return Err(Code::BAD_REQUEST);
    }
    let key = token(&h)?;
    let now = Instant::now();
    let guard = state.lock().map_err(|_| ERR)?;
    let actor: Option<(i64, String)> = guard
        .0
        .query_row(
            "SELECT a.id,a.role FROM actors a JOIN sessions s ON a.id=s.user_id
             WHERE s.digest=? AND s.expires>strftime('%s','now')",
            [&key],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .optional()
        .map_err(|_| ERR)?;
    let (admin_id, role) = actor.ok_or(Code::UNAUTHORIZED)?;
    if role != "admin" && role != "reseller" {
        return Err(Code::FORBIDDEN);
    }
    let target: Option<(String, Option<i64>)> = guard
        .0
        .query_row(
            "SELECT role,parent FROM members WHERE id=?",
            [input.account],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .optional()
        .map_err(|_| ERR)?;
    let Some((target_role, parent)) = target else {
        return Err(Code::NOT_FOUND);
    };
    if role == "reseller" && (target_role != "customer" || parent != Some(admin_id)) {
        return Err(Code::FORBIDDEN);
    }
    let token = random();
    let mut map = login_as_grants().lock().map_err(|_| ERR)?;
    map.retain(|_, grant| grant.until > now);
    if map.len() >= MAX_LOGIN_AS {
        return Err(Code::TOO_MANY_REQUESTS);
    }
    map.insert(
        token.clone(),
        LoginAsGrant {
            admin: admin_id,
            account: input.account,
            until: now + LOGIN_AS_TTL,
        },
    );
    drop(map);
    drop(guard);
    crate::log::event(
        "info",
        "security.login_as_link",
        serde_json::json!({"actor": admin_id, "target": input.account}),
    );
    Ok(Json(serde_json::json!({
        "url": format!("/?login_as={token}")
    })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct LoginAsExchange {
    token: String,
}

async fn login_as_exchange(
    State(state): State<Db>,
    Json(input): Json<LoginAsExchange>,
) -> Result<Json<Value>, Code> {
    let token = input.token.trim();
    if token.len() != 40
        || !token
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
    {
        return Err(Code::UNAUTHORIZED);
    }
    let now = Instant::now();
    let grant = {
        let mut map = login_as_grants().lock().map_err(|_| ERR)?;
        map.retain(|_, grant| grant.until > now);
        map.remove(token).ok_or(Code::UNAUTHORIZED)?
    };
    let raw = random();
    let digest = hash(&raw);
    let guard = state.lock().map_err(|_| ERR)?;
    let inserted = guard
        .0
        .execute(
            "INSERT INTO sessions(digest,user_id,expires)
             SELECT ?1,id,unixepoch()+?2 FROM actors WHERE id=?3",
            params![digest, SESSION_SECONDS, grant.account],
        )
        .map_err(|_| ERR)?;
    if inserted != 1 {
        return Err(Code::UNAUTHORIZED);
    }
    crate::log::event(
        "info",
        "security.login_as",
        serde_json::json!({"actor": grant.admin, "target": grant.account}),
    );
    Ok(Json(serde_json::json!({
        "token": raw,
        "account": grant.account
    })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct PasswordChange {
    current_password: String,
    new_password: String,
}

async fn change_password(
    State(state): State<Db>,
    headers: HeaderMap,
    Json(input): Json<PasswordChange>,
) -> Result<Response, Code> {
    if input.current_password.len() > 128 || !(12..=128).contains(&input.new_password.len()) {
        return Err(Code::BAD_REQUEST);
    }
    let key = token(&headers)?;
    let (user, old_digest, limit_key) = {
        let mut guard = state.lock().map_err(|_| ERR)?;
        let (user, digest): (i64, String) = guard.0.query_row(
            "SELECT a.id,a.digest FROM sessions s JOIN actors a ON a.id=s.user_id WHERE s.digest=? AND s.expires>unixepoch()",
            [&key], |row| Ok((row.get(0)?, row.get(1)?)),
        ).optional().map_err(|_| ERR)?.ok_or(Code::UNAUTHORIZED)?;
        // This key is longer than any accepted login name, keeping the rate limits separate.
        let limit_key = rate_key("password-change", user);
        prune_failures(&mut guard.1);
        if throttled(&guard.1, &limit_key) {
            crate::log::event(
                "warn",
                "security.password_change_failed",
                serde_json::json!({"actor": user, "reason": "throttled"}),
            );
            return Err(Code::TOO_MANY_REQUESTS);
        }
        // Reserve before hashing so concurrent requests also count against the limit.
        record_failure(&mut guard.1, &limit_key);
        (user, digest, limit_key)
    };
    let checked = old_digest.clone();
    let permit = hash_permit().await;
    let new_digest = tokio::task::spawn_blocking(move || -> Result<Option<String>, Code> {
        let _permit = permit;
        let argon = Argon2::default();
        if !PasswordHash::new(&checked).is_ok_and(|hash| {
            argon
                .verify_password(input.current_password.as_bytes(), &hash)
                .is_ok()
        }) {
            return Ok(None);
        }
        Ok(Some(
            argon
                .hash_password(
                    input.new_password.as_bytes(),
                    &SaltString::generate(&mut OsRng),
                )
                .map_err(|_| ERR)?
                .to_string(),
        ))
    })
    .await
    .map_err(|_| ERR)??;
    let Some(new_digest) = new_digest else {
        crate::log::event(
            "warn",
            "security.password_change_failed",
            serde_json::json!({"actor": user, "reason": "password"}),
        );
        return Err(Code::FORBIDDEN);
    };
    let sessions = {
        let mut guard = state.lock().map_err(|_| ERR)?;
        let transaction = guard.0.transaction().map_err(|_| ERR)?;
        let changed = transaction.execute(
            "UPDATE users SET digest=?1 WHERE id=?2 AND digest=?3 AND EXISTS(SELECT 1 FROM sessions s JOIN actors a ON a.id=s.user_id WHERE s.digest=?4 AND s.user_id=?2 AND s.expires>unixepoch())",
            params![new_digest, user, old_digest, key],
        ).map_err(|_| ERR)?;
        if changed != 1 {
            return Err(Code::UNAUTHORIZED);
        }
        let sessions: Vec<String> = {
            let mut statement = transaction
                .prepare("SELECT digest FROM sessions WHERE user_id=?")
                .map_err(|_| ERR)?;
            let rows = statement
                .query_map([user], |row| row.get(0))
                .map_err(|_| ERR)?;
            rows.collect::<Result<_, _>>().map_err(|_| ERR)?
        };
        transaction
            .execute("DELETE FROM sessions WHERE user_id=?", [user])
            .map_err(|_| ERR)?;
        transaction
            .execute("DELETE FROM mfa_challenges WHERE user_id=?", [user])
            .map_err(|_| ERR)?;
        transaction.commit().map_err(|_| ERR)?;
        guard.1.remove(&limit_key);
        sessions
    };
    let revoked = sessions.len();
    for session in sessions {
        crate::management::github::forget(&session);
    }
    crate::log::event(
        "info",
        "security.password_changed",
        serde_json::json!({"actor": user, "revoked_sessions": revoked}),
    );
    Ok((
        [(
            header::SET_COOKIE,
            "hera=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0",
        )],
        Code::NO_CONTENT,
    )
        .into_response())
}
/// True only when the request came through our own TLS gateway: HTTPS mode is on, the peer is
/// on loopback, and the gateway said so. A remote client cannot forge this.
fn via_https(enabled: bool, peer: Option<std::net::IpAddr>, forwarded: &Option<String>) -> bool {
    enabled
        && peer.is_some_and(|ip| ip.is_loopback())
        && forwarded
            .as_deref()
            .is_some_and(|v| v.trim().eq_ignore_ascii_case("https"))
}

async fn protect(
    State(state): State<Db>,
    req: axum::extract::Request,
    next: axum::middleware::Next,
) -> Response {
    let headers = req.headers();
    let peer = req
        .extensions()
        .get::<axum::extract::ConnectInfo<SocketAddr>>()
        .map(|c| c.0.ip());
    let forwarded = headers
        .get("x-forwarded-proto")
        .and_then(|v| v.to_str().ok())
        .map(str::to_owned);
    let host_ok = headers
        .get("host")
        .and_then(|v| v.to_str().ok())
        .is_some_and(|host| {
            CONFIG
                .get()
                .is_some_and(|c| c.hosts.iter().any(|h| h.eq_ignore_ascii_case(host)))
        });
    if !host_ok
        || (req.method() == "POST"
            && !req.uri().path().starts_with("/hook/")
            && headers.get("x-hera").and_then(|v| v.to_str().ok()) != Some("1"))
    {
        return Code::FORBIDDEN.into_response();
    }
    // Only deliberate actions (not the 4 second polling or authentication transitions) keep a
    // session alive. Renewing on login would re-issue the old cookie after the new one.
    let renew = if header_session(headers).is_some() {
        None
    } else {
        (req.method() == "POST"
            && !req.uri().path().starts_with("/api/log")
            && !matches!(
                req.uri().path(),
                "/api/login" | "/api/login/mfa" | "/api/logout" | "/api/password"
            ))
        .then(|| raw_cookie(headers).map(str::to_owned))
        .flatten()
    };
    let secure = CONFIG
        .get()
        .is_some_and(|c| via_https(c.https, peer, &forwarded));
    let method = req.method().as_str().to_owned();
    let path = req.uri().path().to_owned();
    let started = Instant::now();
    let mut r = next.run(req).await;
    if r.status().is_server_error() {
        crate::log::event(
            "error",
            "http.server_error",
            serde_json::json!({
                "method": method,
                "path": path,
                "status": r.status().as_u16(),
                "duration_ms": started.elapsed().as_millis() as u64,
            }),
        );
    }
    if let Some(raw) = renew.filter(|_| r.status().is_success()) {
        let renewed = state.lock().is_ok_and(|g| {
            g.0.execute(
                "UPDATE sessions SET expires=strftime('%s','now')+?1 WHERE digest=?2 AND expires>strftime('%s','now')",
                params![SESSION_SECONDS, hash(&raw)],
            )
            .is_ok_and(|n| n == 1)
        });
        if renewed {
            if let Ok(v) =
                format!("hera={raw}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_SECONDS}")
                    .parse()
            {
                r.headers_mut().append(header::SET_COOKIE, v);
            }
        }
    }
    if secure {
        // Every cookie set through the gateway must never travel over plain HTTP.
        let cookies: Vec<_> = r
            .headers()
            .get_all(header::SET_COOKIE)
            .iter()
            .filter_map(|v| v.to_str().ok().map(str::to_owned))
            .collect();
        r.headers_mut().remove(header::SET_COOKIE);
        for c in cookies {
            if let Ok(v) = format!("{c}; Secure").parse() {
                r.headers_mut().append(header::SET_COOKIE, v);
            }
        }
        let seconds = CONFIG.get().map_or(0, |c| c.hsts);
        if seconds > 0 {
            if let Ok(v) = format!("max-age={seconds}").parse() {
                r.headers_mut().insert(header::STRICT_TRANSPORT_SECURITY, v);
            }
        }
    }
    r.headers_mut()
        .insert(header::X_CONTENT_TYPE_OPTIONS, "nosniff".parse().unwrap());
    r.headers_mut()
        .insert(header::REFERRER_POLICY, "no-referrer".parse().unwrap());
    r.headers_mut()
        .insert(header::CACHE_CONTROL, "no-store".parse().unwrap());
    r.headers_mut().insert(header::CONTENT_SECURITY_POLICY,"default-src 'self'; style-src 'self' 'unsafe-inline'; worker-src 'self'; manifest-src 'self'; frame-ancestors 'none'; base-uri 'none'".parse().unwrap());
    r
}
pub fn serve() -> Result<(), String> {
    let config = settings()?;
    let state = Arc::new(Mutex::new((database()?, Failures::new())));
    tokio::runtime::Runtime::new()
        .map_err(|e| e.to_string())?
        .block_on(async move {
            tokio::spawn(crate::management::github::expire_flows());
            let app = Router::new()
                .route(
                    "/",
                    get(|| async { Html(include_str!("../ui/index.html")) }),
                )
                .route(
                    "/app.js",
                    get(|| async {
                        (
                            [(header::CONTENT_TYPE, "text/javascript")],
                            include_str!("../ui/app.js"),
                        )
                    }),
                )
                .route(
                    "/manifest.webmanifest",
                    get(|| async { asset_response("manifest.webmanifest") }),
                )
                .route("/sw.js", get(|| async { asset_response("sw.js") }))
                .route(
                    "/assets/{*path}",
                    get(|AxumPath(path): AxumPath<String>| async move { asset_response(&path) }),
                )
                .route("/api/login", post(login))
                .route("/api/login/as", post(login_as))
                .route("/api/login/as/exchange", post(login_as_exchange))
                .route("/api/login/mfa", post(crate::mfa::login_mfa))
                .route("/api/mfa", post(crate::mfa::manage))
                .route("/api/logout", post(logout))
                .route("/api/password", post(change_password))
                .route("/api/me", get(crate::management::me))
                .route("/api/monitor", get(crate::management::monitor::overview))
                .route("/api/backup", post(crate::management::backup::control))
                .route("/api/notify", post(crate::management::notify::control))
                .route("/metrics", get(crate::management::monitor::prometheus))
                .route("/api/manage", post(crate::management::manage))
                .route("/api/hook", post(crate::management::hooks::configure))
                .route("/api/github", post(crate::management::github::handle))
                .route("/api/staging", post(crate::management::staging::configure))
                .route("/api/modules", post(crate::management::modules::configure))
                .route("/api/php_versions", post(crate::management::php::configure))
                .route(
                    "/api/database",
                    post(crate::management::dedicated::configure),
                )
                .route(
                    "/hook/{site}",
                    post(crate::management::hooks::receive)
                        .layer(axum::extract::DefaultBodyLimit::max(1024 * 1024)),
                )
                .route(
                    "/api/mail",
                    get(crate::management::mail_list).post(crate::management::mail_change),
                )
                .route("/api/download", get(crate::management::download))
                .route(
                    "/api/ops",
                    post(crate::management::operations)
                        .layer(axum::extract::DefaultBodyLimit::max(512 * 1024)),
                )
                .layer(axum::extract::DefaultBodyLimit::max(4096))
                .layer(axum::middleware::from_fn_with_state(state.clone(), protect))
                .with_state(state);
            let listener = tokio::net::TcpListener::bind(config.bind)
                .await
                .map_err(|e| e.to_string())?;
            println!("http://{}", config.bind);
            axum::serve(
                listener,
                app.into_make_service_with_connect_info::<SocketAddr>(),
            )
            .await
            .map_err(|e| e.to_string())
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn load(vars: &[(&str, &str)]) -> Result<Config, String> {
        Config::load(|name| {
            vars.iter()
                .find(|(k, _)| *k == name)
                .map(|(_, v)| v.to_string())
        })
    }

    #[test]
    fn database_uses_wal_and_waits_for_locks() {
        use std::time::{Duration, SystemTime, UNIX_EPOCH};
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("hera-db-test-{}-{stamp}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("hera.db");
        let first = open_database(&path).unwrap();
        let mode: String = first
            .query_row("PRAGMA journal_mode", [], |row| row.get(0))
            .unwrap();
        assert_eq!(mode.to_ascii_lowercase(), "wal");
        let timeout: i64 = first
            .query_row("PRAGMA busy_timeout", [], |row| row.get(0))
            .unwrap();
        assert_eq!(timeout, SQLITE_BUSY_TIMEOUT_MS as i64);
        // Hold a write lock on another raw connection; a new panel connection must wait, not fail at once.
        let blocker = Connection::open(&path).unwrap();
        blocker.busy_timeout(Duration::from_secs(5)).unwrap();
        blocker.execute_batch("BEGIN IMMEDIATE").unwrap();
        let (started_tx, started_rx) = std::sync::mpsc::channel();
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        let worker_path = path.clone();
        let worker = std::thread::spawn(move || {
            started_tx.send(()).unwrap();
            let db = open_database(&worker_path).unwrap();
            db.execute("INSERT INTO retired_site_ids(id) VALUES(424242)", [])
                .unwrap();
            done_tx.send(()).unwrap();
        });
        started_rx
            .recv_timeout(Duration::from_secs(2))
            .expect("worker started");
        assert!(
            done_rx.recv_timeout(Duration::from_millis(300)).is_err(),
            "write must wait while the other connection holds the lock"
        );
        blocker.execute_batch("ROLLBACK").unwrap();
        done_rx
            .recv_timeout(Duration::from_secs(2))
            .expect("write completes after the lock is released");
        worker.join().unwrap();
        let check = Connection::open(&path).unwrap();
        let saved: i64 = check
            .query_row(
                "SELECT count(*) FROM retired_site_ids WHERE id=424242",
                [],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(saved, 1);
        drop(check);
        drop(blocker);
        drop(first);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn defaults_keep_the_loopback_layout() {
        let config = load(&[]).unwrap();
        assert_eq!(config.bind, "127.0.0.1:8787".parse().unwrap());
        assert_eq!(config.data, PathBuf::from("data"));
        assert_eq!(config.hosts, ["127.0.0.1:8787", "localhost:8787"]);
        assert_eq!(config.webmail, "https://127.0.0.1:19443/");
        assert_eq!(config.metrics, PathBuf::from("data/metrics.db"));
    }

    #[test]
    fn https_mode_needs_loopback_and_validates_values() {
        let config = load(&[("HERA_HTTPS", "1"), ("HERA_HSTS_SECONDS", "600")]).unwrap();
        assert!(config.https);
        assert_eq!(config.hsts, 600);
        let config = load(&[]).unwrap();
        assert!(!config.https);
        assert_eq!(config.hsts, 0);
        assert!(!load(&[("HERA_HTTPS", "0")]).unwrap().https);
        for bad in [
            ("HERA_HTTPS", "yes"),
            ("HERA_HSTS_SECONDS", "abc"),
            ("HERA_HSTS_SECONDS", "63072001"),
            ("HERA_HSTS_SECONDS", "-1"),
        ] {
            assert!(load(&[bad]).is_err(), "{bad:?}");
        }
        assert!(load(&[
            ("HERA_HTTPS", "1"),
            ("HERA_BIND", "0.0.0.0:8787"),
            ("HERA_ALLOW_REMOTE", "1")
        ])
        .is_err());
    }

    #[test]
    fn only_the_local_gateway_can_claim_https() {
        let local: Option<std::net::IpAddr> = Some("127.0.0.1".parse().unwrap());
        let remote: Option<std::net::IpAddr> = Some("192.168.1.9".parse().unwrap());
        let https = Some("https".to_string());
        assert!(via_https(true, local, &https));
        assert!(via_https(true, local, &Some(" HTTPS ".to_string())));
        assert!(!via_https(false, local, &https));
        assert!(!via_https(true, remote, &https));
        assert!(!via_https(true, None, &https));
        assert!(!via_https(true, local, &None));
        assert!(!via_https(true, local, &Some("http".to_string())));
    }

    #[test]
    fn metrics_database_follows_data_or_its_own_setting() {
        let config = load(&[("HERA_DATA", "/var/lib/hera")]).unwrap();
        assert_eq!(config.metrics, PathBuf::from("/var/lib/hera/metrics.db"));
        let config = load(&[("HERA_METRICS", "/var/lib/hera-monitor/metrics.db")]).unwrap();
        assert_eq!(
            config.metrics,
            PathBuf::from("/var/lib/hera-monitor/metrics.db")
        );
    }

    #[test]
    fn webmail_address_is_configurable_and_validated() {
        let config = load(&[("HERA_WEBMAIL", "https://mail.example.test/")]).unwrap();
        assert_eq!(config.webmail, "https://mail.example.test/");
        assert_eq!(
            load(&[("HERA_WEBMAIL", "")]).unwrap().webmail,
            DEFAULT_WEBMAIL
        );
        for bad in [
            "javascript:alert(1)",
            "mail.example.test",
            "https://a b/",
            "ftp://x/",
        ] {
            assert!(load(&[("HERA_WEBMAIL", bad)]).is_err(), "{bad}");
        }
    }

    #[test]
    fn custom_port_data_and_hosts() {
        let config = load(&[
            ("HERA_BIND", "127.0.0.1:9000"),
            ("HERA_DATA", "/var/lib/hera"),
            ("HERA_HOSTS", " Panel.Internal:9000 ,,127.0.0.1:9000"),
        ])
        .unwrap();
        assert_eq!(config.data, PathBuf::from("/var/lib/hera"));
        assert_eq!(
            config.hosts,
            ["127.0.0.1:9000", "localhost:9000", "panel.internal:9000"]
        );
    }

    #[test]
    fn remote_binding_needs_an_explicit_opt_in() {
        assert!(load(&[("HERA_BIND", "0.0.0.0:8787")]).is_err());
        assert!(load(&[("HERA_BIND", "[::]:8787")]).is_err());
        let config = load(&[
            ("HERA_BIND", "192.168.1.5:8787"),
            ("HERA_ALLOW_REMOTE", "1"),
        ])
        .unwrap();
        assert_eq!(config.hosts, ["192.168.1.5:8787"]);
        assert!(load(&[("HERA_ALLOW_REMOTE", "yes"), ("HERA_BIND", "10.0.0.1:1")]).is_err());
    }

    #[test]
    fn rejects_malformed_settings() {
        assert!(load(&[("HERA_BIND", "localhost")]).is_err());
        assert!(load(&[("HERA_BIND", "127.0.0.1")]).is_err());
        assert!(load(&[("HERA_HOSTS", "bad host")]).is_err());
        assert_eq!(
            load(&[("HERA_DATA", "")]).unwrap().data,
            PathBuf::from("data")
        );
    }

    #[test]
    fn anonymous_failure_flood_cannot_disable_account_lockout() {
        let mut failures = Failures::new();
        for index in 0..MAX_FAILURE_KEYS {
            failures.insert(
                format!("{UNKNOWN_PREFIX}flood{index}"),
                VecDeque::from([Instant::now()]),
            );
        }
        let key = rate_key("login", 42);
        assert!(!throttled(&failures, &key));
        for _ in 0..MAX_FAILURES {
            record_failure(&mut failures, &key);
        }
        assert!(throttled(&failures, &key), "known account still locks");
        assert!(failures.len() <= MAX_FAILURE_KEYS, "map stays bounded");
        record_failure(&mut failures, &format!("{UNKNOWN_PREFIX}another"));
        assert!(
            !failures.contains_key(&format!("{UNKNOWN_PREFIX}another")),
            "anonymous entries stay capped"
        );
        let privileged = rate_key("password-change", 42);
        for _ in 0..MAX_FAILURES {
            record_failure(&mut failures, &privileged);
        }
        assert!(throttled(&failures, &privileged));
        assert!(failures.len() <= MAX_FAILURE_KEYS);
    }
}
