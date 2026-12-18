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
    collections::VecDeque,
    sync::{Arc, Mutex},
    time::Instant,
};

pub(crate) type Db = Arc<Mutex<(Connection, VecDeque<Instant>)>>;
fn database() -> Result<Connection, String> {
    std::fs::create_dir_all("data").map_err(|e| e.to_string())?;
    let db = Connection::open("data/hera.db").map_err(|e| e.to_string())?;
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
pub(crate) fn token(h: &HeaderMap) -> Result<String, Code> {
    h.get(header::COOKIE)
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.split(';').find_map(|x| x.trim().strip_prefix("hera=")))
        .filter(|t| t.len() == 40)
        .map(hash)
        .ok_or(Code::UNAUTHORIZED)
}
const ERR: Code = Code::INTERNAL_SERVER_ERROR;
async fn login(State(state): State<Db>, Json(input): Json<Login>) -> Result<Response, Code> {
    let (id, digest) = {
        let mut guard = state.lock().map_err(|_| ERR)?;
        let q = &mut guard.1;
        q.retain(|t| t.elapsed().as_secs() < 60);
        if q.len() >= 15 {
            return Err(Code::TOO_MANY_REQUESTS);
        }
        q.push_back(Instant::now());
        guard
            .0
            .query_row(
                "SELECT id,digest FROM actors WHERE name=?",
                [input.name],
                |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?)),
            )
            .optional()
            .map_err(|_| ERR)?
            .ok_or(Code::UNAUTHORIZED)?
    };
    let digest_before = digest.clone();
    let valid = tokio::task::spawn_blocking(move || {
        PasswordHash::new(&digest).is_ok_and(|h| {
            Argon2::default()
                .verify_password(input.password.as_bytes(), &h)
                .is_ok()
        })
    })
    .await
    .map_err(|_| ERR)?;
    if !valid {
        return Err(Code::UNAUTHORIZED);
    }
    let raw = random();
    let guard = state.lock().map_err(|_| ERR)?;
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
            "INSERT INTO sessions SELECT ?,id,strftime('%s','now')+3600 FROM actors WHERE id=? AND digest=?",
            params![hash(&raw), id, digest_before],
        )
        .map_err(|_| ERR)?;
    if changed != 1 {
        return Err(Code::UNAUTHORIZED);
    }
    Ok((
        [(
            header::SET_COOKIE,
            format!("hera={raw}; Path=/; HttpOnly; SameSite=Strict; Max-Age=3600"),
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
async fn protect(req: axum::extract::Request, next: axum::middleware::Next) -> Response {
    let headers = req.headers();
    if headers.get("host").and_then(|v| v.to_str().ok()) != Some("127.0.0.1:8787")
        || (req.method() == "POST"
            && headers.get("x-hera").and_then(|v| v.to_str().ok()) != Some("1"))
    {
        return Code::FORBIDDEN.into_response();
    }
    let mut r = next.run(req).await;
    r.headers_mut()
        .insert(header::CACHE_CONTROL, "no-store".parse().unwrap());
    r.headers_mut().insert(header::CONTENT_SECURITY_POLICY,"default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'".parse().unwrap());
    r
}
pub fn serve() -> Result<(), String> {
    let state = Arc::new(Mutex::new((database()?, VecDeque::new())));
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
                .layer(axum::middleware::from_fn(protect))
                .with_state(state);
            let listener = tokio::net::TcpListener::bind("127.0.0.1:8787")
                .await
                .map_err(|e| e.to_string())?;
            println!("http://127.0.0.1:8787");
            axum::serve(listener, app).await.map_err(|e| e.to_string())
        })
}
