use argon2::{password_hash::SaltString, Argon2, PasswordHash, PasswordHasher, PasswordVerifier};
use axum::{
    extract::State,
    http::{header, HeaderMap, StatusCode as Code},
    response::{Html, IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use rand::{rngs::OsRng, Rng};
use rusqlite::{params, Connection, OptionalExtension};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::{
    collections::{HashMap, VecDeque},
    net::SocketAddr,
    path::PathBuf,
    sync::{Arc, Mutex, OnceLock},
    time::Instant,
};

/// Failed login attempts per account name within the last minute.
pub(crate) type Failures = HashMap<String, VecDeque<Instant>>;
pub(crate) type Db = Arc<Mutex<(Connection, Failures)>>;
const SESSION_SECONDS: i64 = 3600;
const MAX_FAILURES: usize = 8;
/// Runtime settings. Defaults match the original loopback-only, working-directory layout.
#[derive(Debug, PartialEq)]
pub(crate) struct Config {
    bind: SocketAddr,
    data: PathBuf,
    hosts: Vec<String>,
    webmail: String,
    metrics: PathBuf,
}

const DEFAULT_WEBMAIL: &str = "https://127.0.0.1:19443/";

impl Config {
    /// `HERA_BIND` listen address (default 127.0.0.1:8787), `HERA_DATA` data directory
    /// (default ./data), `HERA_HOSTS` extra allowed Host headers, comma separated, and
    /// `HERA_ALLOW_REMOTE=1` to listen on a non-loopback address (plain HTTP, not for the internet),
    /// `HERA_METRICS` collector database (default `<HERA_DATA>/metrics.db`),
    /// `HERA_WEBMAIL` webmail address shown to users (http or https URL).
    fn load(get: impl Fn(&str) -> Option<String>) -> Result<Config, String> {
        let bind: SocketAddr = get("HERA_BIND")
            .unwrap_or_else(|| "127.0.0.1:8787".into())
            .parse()
            .map_err(|_| "HERA_BIND harus berbentuk alamat:port, misalnya 127.0.0.1:8787.")?;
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
        let metrics = get("HERA_METRICS")
            .filter(|v| !v.is_empty())
            .map_or_else(|| PathBuf::from(&data).join("metrics.db"), PathBuf::from);
        Ok(Config {
            bind,
            data: data.into(),
            hosts,
            webmail,
            metrics,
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

/// Webmail address for the dashboard; falls back to the default when settings are not loaded (tests).
pub(crate) fn webmail_url() -> String {
    CONFIG
        .get()
        .map_or_else(|| DEFAULT_WEBMAIL.to_string(), |c| c.webmail.clone())
}

/// Metrics database written by the collector; the panel only opens it read-only.
pub(crate) fn metrics_path() -> PathBuf {
    CONFIG
        .get()
        .map_or_else(|| PathBuf::from("data/metrics.db"), |c| c.metrics.clone())
}

fn database() -> Result<Connection, String> {
    let data = &settings()?.data;
    std::fs::create_dir_all(data).map_err(|e| e.to_string())?;
    let db = Connection::open(data.join("hera.db")).map_err(|e| e.to_string())?;
    db.execute_batch(include_str!("schema.sql"))
        .map_err(|e| e.to_string())?;
    db.execute_batch(include_str!("upgrade.sql"))
        .map_err(|e| e.to_string())?;
    Ok(db)
}
fn random() -> String {
    (&mut OsRng)
        .sample_iter(rand::distributions::Alphanumeric)
        .take(40)
        .map(char::from)
        .collect()
}
fn hash(s: &str) -> String {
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
    tx.execute_batch("INSERT INTO sites(domain,owner,app,mode) VALUES ('aksara.example',3,'WordPress','Container'),('toko.aksara.example',3,'Laravel','Native'),('selaras.example',4,'PHP','Native'),('bumi.example',5,'Laravel','Container');").map_err(|e|e.to_string())?;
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
pub(crate) fn token(h: &HeaderMap) -> Result<String, Code> {
    raw_cookie(h).map(hash).ok_or(Code::UNAUTHORIZED)
}
const ERR: Code = Code::INTERNAL_SERVER_ERROR;
async fn login(State(state): State<Db>, Json(input): Json<Login>) -> Result<Response, Code> {
    if input.name.len() > 64 || input.password.len() > 1024 {
        return Err(Code::UNAUTHORIZED);
    }
    let name = input.name.clone();
    let found = {
        let mut guard = state.lock().map_err(|_| ERR)?;
        let failures = &mut guard.1;
        failures.retain(|_, q| {
            q.retain(|t| t.elapsed().as_secs() < 60);
            !q.is_empty()
        });
        if failures.get(&name).is_some_and(|q| q.len() >= MAX_FAILURES) {
            return Err(Code::TOO_MANY_REQUESTS);
        }
        guard
            .0
            .query_row("SELECT id,digest FROM actors WHERE name=?", [&name], |r| {
                Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?))
            })
            .optional()
            .map_err(|_| ERR)?
    };
    let known = found.is_some();
    let (id, digest) = found.unwrap_or((0, String::new()));
    let digest_before = digest.clone();
    // Unknown names pay the same hashing cost so timing does not reveal accounts.
    let valid = tokio::task::spawn_blocking(move || {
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
        // Cap the map so random names cannot grow memory without bound.
        if guard.1.len() < 4096 || guard.1.contains_key(&name) {
            guard.1.entry(name).or_default().push_back(Instant::now());
        }
        return Err(Code::UNAUTHORIZED);
    }
    let raw = random();
    let mut guard = state.lock().map_err(|_| ERR)?;
    guard.1.remove(&name);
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
    let key = token(&h)?;
    state
        .lock()
        .map_err(|_| ERR)?
        .0
        .execute("DELETE FROM sessions WHERE digest=?", [key])
        .map_err(|_| ERR)?;
    Ok((
        [(
            header::SET_COOKIE,
            "hera=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0",
        )],
        Code::NO_CONTENT,
    )
        .into_response())
}
async fn protect(
    State(state): State<Db>,
    req: axum::extract::Request,
    next: axum::middleware::Next,
) -> Response {
    let headers = req.headers();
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
            && headers.get("x-hera").and_then(|v| v.to_str().ok()) != Some("1"))
    {
        return Code::FORBIDDEN.into_response();
    }
    // Only deliberate actions (not the 4 second polling) keep a session alive.
    let renew = (req.method() == "POST" && !req.uri().path().starts_with("/api/log"))
        .then(|| raw_cookie(headers).map(str::to_owned))
        .flatten();
    let mut r = next.run(req).await;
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
                r.headers_mut().insert(header::SET_COOKIE, v);
            }
        }
    }
    r.headers_mut()
        .insert(header::CACHE_CONTROL, "no-store".parse().unwrap());
    r.headers_mut().insert(header::CONTENT_SECURITY_POLICY,"default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'".parse().unwrap());
    r
}
pub fn serve() -> Result<(), String> {
    let config = settings()?;
    let state = Arc::new(Mutex::new((database()?, Failures::new())));
    tokio::runtime::Runtime::new()
        .map_err(|e| e.to_string())?
        .block_on(async move {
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
                .route("/api/login", post(login))
                .route("/api/logout", post(logout))
                .route("/api/me", get(crate::management::me))
                .route("/api/monitor", get(crate::management::monitor::overview))
                .route("/api/manage", post(crate::management::manage))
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
            axum::serve(listener, app).await.map_err(|e| e.to_string())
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
    fn defaults_keep_the_loopback_layout() {
        let config = load(&[]).unwrap();
        assert_eq!(config.bind, "127.0.0.1:8787".parse().unwrap());
        assert_eq!(config.data, PathBuf::from("data"));
        assert_eq!(config.hosts, ["127.0.0.1:8787", "localhost:8787"]);
        assert_eq!(config.webmail, "https://127.0.0.1:19443/");
        assert_eq!(config.metrics, PathBuf::from("data/metrics.db"));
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
}
