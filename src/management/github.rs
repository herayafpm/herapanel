//! Per-account GitHub App settings, device authorization, and repository mirrors.
//! Tokens are encrypted in the panel database with a key stored beside the database.
use super::*;
use chacha20poly1305::{
    aead::{Aead, KeyInit, Payload},
    ChaCha20Poly1305, Key, Nonce,
};
use rand::{rngs::OsRng, RngCore};
use serde::Serialize;
#[cfg(unix)]
use std::os::unix::fs::OpenOptionsExt;
use std::{
    collections::HashMap,
    fs::{self, OpenOptions},
    io::Write,
    path::{Path, PathBuf},
    sync::{Mutex, OnceLock},
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

const UNAVAILABLE: Error = (Code::BAD_GATEWAY, "GitHub tidak dapat dihubungi.");
const NOT_CONNECTED: Error = (Code::CONFLICT, "Hubungkan akun GitHub terlebih dahulu.");
const INVALID_REPO: Error = (Code::BAD_REQUEST, "Repositori GitHub tidak valid.");
const EXPIRED: Error = (Code::CONFLICT, "Sesi GitHub berakhir. Hubungkan kembali.");
const TOKEN_STORAGE: Error = (
    Code::INTERNAL_SERVER_ERROR,
    "Penyimpanan token GitHub tidak tersedia.",
);
const TOKEN_INVALID: Error = (
    Code::CONFLICT,
    "Token GitHub tidak dapat dibaca. Hubungkan ulang akun GitHub.",
);
const INVALID_CONVERSION: Error = (
    Code::BAD_GATEWAY,
    "GitHub mengembalikan pengaturan aplikasi yang tidak valid.",
);
const MAX_SESSIONS: usize = 32;
const MAX_MANIFESTS: usize = 32;
const MANIFEST_TTL: Duration = Duration::from_secs(15 * 60);
const MAX_TOKEN_SECONDS: u64 = 8 * 3600;

#[derive(Clone, Serialize)]
struct Repo {
    id: u64,
    name: String,
    private: bool,
    branch: String,
    size_kib: u64,
}

#[derive(Clone)]
enum Flow {
    Starting {
        until: Instant,
    },
    Pending {
        account: i64,
        device: String,
        user_code: String,
        until: Instant,
        next: Instant,
        interval: u64,
    },
}

impl Flow {
    fn until(&self) -> Instant {
        match self {
            Flow::Starting { until, .. } | Flow::Pending { until, .. } => *until,
        }
    }
}

static FLOWS: OnceLock<Mutex<HashMap<String, Flow>>> = OnceLock::new();
fn flows() -> &'static Mutex<HashMap<String, Flow>> {
    FLOWS.get_or_init(|| Mutex::new(HashMap::new()))
}

#[derive(Clone)]
struct ManifestState {
    session: String,
    account: i64,
    until: Instant,
}

static MANIFESTS: OnceLock<Mutex<HashMap<String, ManifestState>>> = OnceLock::new();
fn manifests() -> &'static Mutex<HashMap<String, ManifestState>> {
    MANIFESTS.get_or_init(|| Mutex::new(HashMap::new()))
}

fn flow_key(account: i64, session: &str) -> String {
    format!("{account}:{session}")
}

fn clear_flows() -> Result<()> {
    flows().lock().map_err(|_| ERR)?.clear();
    manifests().lock().map_err(|_| ERR)?.clear();
    Ok(())
}

pub(crate) fn forget(key: &str) {
    let suffix = format!(":{key}");
    if let Ok(mut map) = flows().lock() {
        map.retain(|flow_key, _| flow_key != key && !flow_key.ends_with(&suffix));
    }
    if let Ok(mut map) = manifests().lock() {
        map.retain(|_, manifest| manifest.session != key);
    }
}

pub(crate) async fn expire_flows() {
    loop {
        tokio::time::sleep(Duration::from_secs(60)).await;
        if let Ok(mut map) = flows().lock() {
            map.retain(|_, flow| flow.until() > Instant::now());
        }
        if let Ok(mut map) = manifests().lock() {
            map.retain(|_, manifest| manifest.until > Instant::now());
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    action: String,
    account: Option<i64>,
    site: Option<i64>,
    repo_id: Option<u64>,
    client_id: Option<String>,
    app_slug: Option<String>,
    code: Option<String>,
    state: Option<String>,
}

fn valid_account(value: i64) -> bool {
    (1..1_000_000_000_000).contains(&value)
}

fn account_allowed(db: &Connection, actor: &Actor, account: i64) -> Result<()> {
    allowed(valid_account(account))?;
    let member: bool = db
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM members WHERE id=?)",
            [account],
            |row| row.get(0),
        )
        .map_err(|_| ERR)?;
    allowed(member && (actor.role == "admin" || actor.id == account))
}

fn actor_access(state: &Db, key: &str, account: i64) -> Result<Actor> {
    let guard = state.lock().map_err(|_| ERR)?;
    allowed(linux_enabled())?;
    let actor = actor(&guard.0, key)?;
    account_allowed(&guard.0, &actor, account)?;
    Ok(actor)
}

fn valid_client_id(value: &str) -> bool {
    (8..=100).contains(&value.len())
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
}

fn valid_app_slug(value: &str) -> bool {
    (1..=100).contains(&value.len())
        && value
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

#[derive(Debug, Default, PartialEq)]
struct Settings {
    client_id: String,
    app_slug: String,
}

fn settings(db: &Connection, account: i64) -> Result<Settings> {
    let saved: Option<(String, String)> = db
        .query_row(
            "SELECT client_id,app_slug FROM account_github_settings WHERE account=?",
            [account],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .optional()
        .map_err(|_| ERR)?;
    let Some((client_id, app_slug)) = saved else {
        return Ok(Settings::default());
    };
    let client_id = client_id.trim();
    let app_slug = app_slug.trim();
    if client_id.is_empty() && app_slug.is_empty() {
        return Ok(Settings::default());
    }
    if client_id.is_empty() || app_slug.is_empty() {
        return Err((
            Code::BAD_REQUEST,
            "Client ID dan App slug harus diisi bersamaan.",
        ));
    }
    if !valid_client_id(client_id) {
        return Err((Code::BAD_REQUEST, "Client ID GitHub tidak valid."));
    }
    if !valid_app_slug(app_slug) {
        return Err((Code::BAD_REQUEST, "Slug GitHub App tidak valid."));
    }
    Ok(Settings {
        client_id: client_id.to_owned(),
        app_slug: app_slug.to_owned(),
    })
}

fn save_settings(
    db: &Connection,
    account: i64,
    client_id: &str,
    app_slug: &str,
) -> Result<Settings> {
    let client_id = client_id.trim();
    let app_slug = app_slug.trim();
    if client_id.is_empty() && app_slug.is_empty() {
        db.execute(
            "DELETE FROM account_github_settings WHERE account=?",
            [account],
        )
        .map_err(|_| ERR)?;
        db.execute(
            "DELETE FROM account_github_connections WHERE account=?",
            [account],
        )
        .map_err(|_| ERR)?;
    } else {
        if client_id.is_empty() || app_slug.is_empty() {
            return Err((
                Code::BAD_REQUEST,
                "Client ID dan App slug harus diisi bersamaan.",
            ));
        }
        if !valid_client_id(client_id) {
            return Err((Code::BAD_REQUEST, "Client ID GitHub tidak valid."));
        }
        if !valid_app_slug(app_slug) {
            return Err((Code::BAD_REQUEST, "Slug GitHub App tidak valid."));
        }
        db.execute(
            "INSERT INTO account_github_settings(account,client_id,app_slug,updated)
             VALUES(?,?,?,unixepoch())
             ON CONFLICT(account) DO UPDATE SET client_id=excluded.client_id,app_slug=excluded.app_slug,updated=unixepoch()",
            params![account, client_id, app_slug],
        )
        .map_err(|_| ERR)?;
        // A changed App invalidates any user token issued by the previous App.
        db.execute(
            "DELETE FROM account_github_connections WHERE account=?",
            [account],
        )
        .map_err(|_| ERR)?;
    }
    settings(db, account)
}

fn hex_encode(bytes: &[u8]) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for &byte in bytes {
        out.push(DIGITS[(byte >> 4) as usize] as char);
        out.push(DIGITS[(byte & 0x0f) as usize] as char);
    }
    out
}

fn hex_decode(value: &str) -> Option<Vec<u8>> {
    if !value.len().is_multiple_of(2) {
        return None;
    }
    let digit = |byte: u8| match byte {
        b'0'..=b'9' => Some(byte - b'0'),
        b'a'..=b'f' => Some(byte - b'a' + 10),
        b'A'..=b'F' => Some(byte - b'A' + 10),
        _ => None,
    };
    let bytes = value.as_bytes();
    let mut out = Vec::with_capacity(bytes.len() / 2);
    for pair in bytes.as_chunks::<2>().0 {
        out.push((digit(pair[0])? << 4) | digit(pair[1])?);
    }
    Some(out)
}

fn key_path() -> PathBuf {
    crate::web::data_dir().join("github.key")
}

fn read_key(path: &Path) -> Result<[u8; 32]> {
    let metadata = fs::symlink_metadata(path).map_err(|_| TOKEN_STORAGE)?;
    if !metadata.file_type().is_file() || metadata.file_type().is_symlink() {
        return Err(TOKEN_STORAGE);
    }
    let bytes = fs::read(path).map_err(|_| TOKEN_STORAGE)?;
    let key: [u8; 32] = bytes.try_into().map_err(|_| TOKEN_STORAGE)?;
    Ok(key)
}

fn load_or_create_key(path: &Path) -> Result<[u8; 32]> {
    match fs::symlink_metadata(path) {
        Ok(_) => return read_key(path),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
        Err(_) => return Err(TOKEN_STORAGE),
    }
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|_| TOKEN_STORAGE)?;
    }
    let mut key = [0u8; 32];
    OsRng.fill_bytes(&mut key);
    let mut options = OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    options.mode(0o600);
    match options.open(path) {
        Ok(mut file) => {
            file.write_all(&key).map_err(|_| TOKEN_STORAGE)?;
            let _ = file.sync_all();
            Ok(key)
        }
        Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => read_key(path),
        Err(_) => Err(TOKEN_STORAGE),
    }
}

fn seal_token(key: &[u8; 32], account: i64, token: &str) -> Result<String> {
    let cipher = ChaCha20Poly1305::new(Key::from_slice(key));
    let mut nonce = [0u8; 12];
    OsRng.fill_bytes(&mut nonce);
    let aad = format!("hera-github-account:{account}");
    let ciphertext = cipher
        .encrypt(
            Nonce::from_slice(&nonce),
            Payload {
                msg: token.as_bytes(),
                aad: aad.as_bytes(),
            },
        )
        .map_err(|_| TOKEN_STORAGE)?;
    let mut sealed = Vec::with_capacity(12 + ciphertext.len());
    sealed.extend_from_slice(&nonce);
    sealed.extend_from_slice(&ciphertext);
    Ok(format!("v1:{}", hex_encode(&sealed)))
}

fn open_token(key: &[u8; 32], account: i64, stored: &str) -> Result<String> {
    let encoded = stored.strip_prefix("v1:").ok_or(TOKEN_INVALID)?;
    let sealed = hex_decode(encoded).ok_or(TOKEN_INVALID)?;
    if sealed.len() < 12 + 16 {
        return Err(TOKEN_INVALID);
    }
    let (nonce, ciphertext) = sealed.split_at(12);
    let cipher = ChaCha20Poly1305::new(Key::from_slice(key));
    let aad = format!("hera-github-account:{account}");
    let plaintext = cipher
        .decrypt(
            Nonce::from_slice(nonce),
            Payload {
                msg: ciphertext,
                aad: aad.as_bytes(),
            },
        )
        .map_err(|_| TOKEN_INVALID)?;
    String::from_utf8(plaintext).map_err(|_| TOKEN_INVALID)
}

fn unix_now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs() as i64)
        .unwrap_or(0)
}

struct StoredConnection {
    login: String,
    token: String,
}

fn connection(db: &Connection, account: i64) -> Result<Option<StoredConnection>> {
    let row: Option<(String, String, i64)> = db
        .query_row(
            "SELECT login,token,expires FROM account_github_connections WHERE account=?",
            [account],
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
        )
        .optional()
        .map_err(|_| ERR)?;
    let Some((login, sealed, expires)) = row else {
        return Ok(None);
    };
    if expires <= unix_now() {
        db.execute(
            "DELETE FROM account_github_connections WHERE account=?",
            [account],
        )
        .map_err(|_| ERR)?;
        return Ok(None);
    }
    let key = load_or_create_key(&key_path())?;
    let token = open_token(&key, account, &sealed)?;
    Ok(Some(StoredConnection { login, token }))
}

fn connection_status(db: &Connection, account: i64) -> Result<Option<(String, i64)>> {
    let row: Option<(String, i64)> = db
        .query_row(
            "SELECT login,expires FROM account_github_connections WHERE account=?",
            [account],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .optional()
        .map_err(|_| ERR)?;
    Ok(row.filter(|(_, expires)| *expires > unix_now()))
}

fn store_connection(
    db: &Connection,
    account: i64,
    login: &str,
    token: &str,
    expires_in: u64,
) -> Result<()> {
    let key = load_or_create_key(&key_path())?;
    let sealed = seal_token(&key, account, token)?;
    let expires = unix_now() + expires_in.clamp(1, MAX_TOKEN_SECONDS) as i64;
    db.execute(
        "INSERT INTO account_github_connections(account,login,token,expires,updated)
         VALUES(?,?,?,?,unixepoch())
         ON CONFLICT(account) DO UPDATE SET login=excluded.login,token=excluded.token,expires=excluded.expires,updated=unixepoch()",
        params![account, login, sealed, expires],
    )
    .map_err(|_| ERR)?;
    Ok(())
}

fn request_origin(h: &HeaderMap) -> Option<String> {
    let host = h.get("host")?.to_str().ok()?.trim();
    if host.is_empty()
        || host.len() > 255
        || host.starts_with('.')
        || host.ends_with('.')
        || !host
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b".:-[]".contains(&b))
    {
        return None;
    }
    Some(format!("{}://{host}", crate::web::public_scheme()))
}

fn manifest_name(account_name: &str) -> String {
    format!("HeraPanel {account_name}")
        .chars()
        .take(34)
        .collect()
}

fn manifest(origin: &str, account_name: &str) -> Value {
    json!({
        "name": manifest_name(account_name),
        "description": "HeraPanel GitHub repository integration",
        "url": origin,
        "redirect_url": format!("{origin}/"),
        "public": false,
        "default_permissions": {"contents": "read", "metadata": "read"},
        "default_events": [],
    })
}

fn create_manifest_state(session: &str, account: i64) -> Result<String> {
    let now = Instant::now();
    let mut map = manifests().lock().map_err(|_| ERR)?;
    map.retain(|_, manifest| manifest.until > now);
    map.retain(|_, manifest| !(manifest.session == session && manifest.account == account));
    if map.len() >= MAX_MANIFESTS {
        return Err((Code::TOO_MANY_REQUESTS, "Terlalu banyak sesi GitHub."));
    }
    let state = crate::web::random();
    map.insert(
        state.clone(),
        ManifestState {
            session: session.to_owned(),
            account,
            until: now + MANIFEST_TTL,
        },
    );
    Ok(state)
}

fn take_manifest_state(state: &str, session: &str, account: i64) -> Option<ManifestState> {
    let now = Instant::now();
    let mut map = manifests().lock().ok()?;
    map.retain(|_, manifest| manifest.until > now);
    if map
        .get(state)
        .is_none_or(|manifest| manifest.session != session || manifest.account != account)
    {
        return None;
    }
    map.remove(state)
}

fn valid_manifest_code(value: &str) -> bool {
    (8..=128).contains(&value.len())
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

fn conversion_settings(response: &Value) -> Result<Settings> {
    let client_id = response["client_id"]
        .as_str()
        .filter(|value| valid_client_id(value))
        .ok_or(INVALID_CONVERSION)?;
    let app_slug = response["slug"]
        .as_str()
        .filter(|value| valid_app_slug(value))
        .ok_or(INVALID_CONVERSION)?;
    Ok(Settings {
        client_id: client_id.to_owned(),
        app_slug: app_slug.to_owned(),
    })
}

async fn exchange_manifest(code: &str) -> Result<Settings> {
    let api = client()?;
    let response = json_response(api.post(format!(
        "https://api.github.com/app-manifests/{code}/conversions"
    )))
    .await?;
    conversion_settings(&response)
}

fn repo_name(name: &str) -> bool {
    let Some((owner, repo)) = name.split_once('/') else {
        return false;
    };
    !owner.is_empty()
        && owner.len() <= 39
        && !owner.starts_with('-')
        && !owner.ends_with('-')
        && owner
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-')
        && !repo.is_empty()
        && repo.len() <= 100
        && !repo.starts_with('-')
        && !repo.contains("..")
        && repo
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b))
}

fn token_ok(token: &str) -> bool {
    (10..=512).contains(&token.len())
        && token
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

fn client() -> Result<reqwest::Client> {
    reqwest::Client::builder()
        .user_agent("HeraPanel-GitHub-App")
        .timeout(Duration::from_secs(20))
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .map_err(|_| UNAVAILABLE)
}

async fn json_response(req: reqwest::RequestBuilder) -> Result<Value> {
    let mut response = req
        .header("Accept", "application/json")
        .send()
        .await
        .map_err(|_| UNAVAILABLE)?;
    if !response.status().is_success() || response.content_length().is_some_and(|n| n > 2_000_000) {
        return Err(UNAVAILABLE);
    }
    let mut bytes = Vec::new();
    while let Some(chunk) = response.chunk().await.map_err(|_| UNAVAILABLE)? {
        if bytes.len() + chunk.len() > 2_000_000 {
            return Err(UNAVAILABLE);
        }
        bytes.extend_from_slice(&chunk);
    }
    serde_json::from_slice(&bytes).map_err(|_| UNAVAILABLE)
}

fn current_flow(account: i64, session: &str) -> Result<Option<Flow>> {
    let key = flow_key(account, session);
    let mut map = flows().lock().map_err(|_| ERR)?;
    map.retain(|_, flow| flow.until() > Instant::now());
    Ok(map.get(&key).cloned())
}

fn flow_view(flow: Option<Flow>) -> Value {
    match flow {
        Some(Flow::Starting { .. }) => json!({"state":"starting"}),
        Some(Flow::Pending {
            user_code,
            until,
            interval,
            ..
        }) => json!({
            "state":"pending", "user_code":user_code, "verification_uri":"https://github.com/login/device",
            "expires_in":until.saturating_duration_since(Instant::now()).as_secs(), "interval":interval
        }),
        None => json!({"state":"disconnected"}),
    }
}

fn status_view(db: &Connection, account: i64, flow: Option<Flow>) -> Result<Value> {
    let settings = settings(db, account)?;
    let mut view = if flow.is_some() {
        flow_view(flow)
    } else if let Some((login, _)) = connection_status(db, account)? {
        json!({"state":"connected", "login":login})
    } else {
        json!({"state":"disconnected"})
    };
    view["configured"] = json!(!settings.client_id.is_empty());
    view["client_id"] = json!(settings.client_id);
    view["app_slug"] = json!(settings.app_slug);
    view["install_url"] = json!(if settings.app_slug.is_empty() {
        None
    } else {
        Some(format!(
            "https://github.com/apps/{}/installations/new",
            settings.app_slug
        ))
    });
    view["account"] = json!(account);
    Ok(view)
}

async fn start(state: &Db, key: &str, account: i64, id: &str) -> Result<Value> {
    let map_key = flow_key(account, key);
    let ticket = Instant::now() + Duration::from_secs(30);
    {
        let mut map = flows().lock().map_err(|_| ERR)?;
        map.retain(|_, value| value.until() > Instant::now());
        if let Some(flow) = map.get(&map_key) {
            return Ok(flow_view(Some(flow.clone())));
        }
        if map.len() >= MAX_SESSIONS {
            return Err((Code::TOO_MANY_REQUESTS, "Terlalu banyak sesi GitHub."));
        }
        map.insert(map_key.clone(), Flow::Starting { until: ticket });
    }
    let result = start_request(id, account).await;
    if let Err(error) = actor_access(state, key, account) {
        let mut map = flows().lock().map_err(|_| ERR)?;
        if matches!(map.get(&map_key), Some(Flow::Starting { until, .. }) if *until == ticket) {
            map.remove(&map_key);
        }
        return Err(error);
    }
    let mut map = flows().lock().map_err(|_| ERR)?;
    if !matches!(map.get(&map_key), Some(Flow::Starting { until, .. }) if *until == ticket && *until > Instant::now())
    {
        return Err(EXPIRED);
    }
    match result {
        Ok(flow) => {
            map.insert(map_key, flow.clone());
            Ok(flow_view(Some(flow)))
        }
        Err(error) => {
            map.remove(&map_key);
            Err(error)
        }
    }
}

async fn start_request(id: &str, account: i64) -> Result<Flow> {
    let api = client()?;
    let response = json_response(
        api.post("https://github.com/login/device/code")
            .form(&[("client_id", id)]),
    )
    .await?;
    let device = response["device_code"]
        .as_str()
        .filter(|s| token_ok(s))
        .ok_or(UNAVAILABLE)?;
    let code = response["user_code"]
        .as_str()
        .filter(|s| {
            (4..=32).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
        })
        .ok_or(UNAVAILABLE)?;
    let seconds = response["expires_in"]
        .as_u64()
        .filter(|n| (1..=1800).contains(n))
        .ok_or(UNAVAILABLE)?;
    let interval = response["interval"].as_u64().unwrap_or(5).max(5);
    if interval > 300 {
        return Err(UNAVAILABLE);
    }
    Ok(Flow::Pending {
        account,
        device: device.into(),
        user_code: code.into(),
        until: Instant::now() + Duration::from_secs(seconds),
        next: Instant::now() + Duration::from_secs(interval),
        interval,
    })
}

async fn poll(state: &Db, key: &str, account: i64, id: &str) -> Result<Value> {
    let map_key = flow_key(account, key);
    let (device, interval) = {
        let mut map = flows().lock().map_err(|_| ERR)?;
        let Some(Flow::Pending {
            account: flow_account,
            device,
            until,
            next,
            interval,
            ..
        }) = map.get_mut(&map_key)
        else {
            return Ok(flow_view(map.get(&map_key).cloned()));
        };
        if *flow_account != account {
            return Ok(flow_view(map.get(&map_key).cloned()));
        }
        if *until <= Instant::now() {
            map.remove(&map_key);
            return Err(EXPIRED);
        }
        if *next > Instant::now() {
            return Ok(json!({"state":"pending"}));
        }
        *next = Instant::now() + Duration::from_secs(*interval);
        (device.clone(), *interval)
    };
    let api = client()?;
    let response = json_response(
        api.post("https://github.com/login/oauth/access_token")
            .form(&[
                ("client_id", id),
                ("device_code", &device),
                ("grant_type", "urn:ietf:params:oauth:grant-type:device_code"),
            ]),
    )
    .await?;
    if let Some(error) = response["error"].as_str() {
        if error == "authorization_pending" {
            return Ok(json!({"state":"pending"}));
        }
        if error == "slow_down" {
            let mut map = flows().lock().map_err(|_| ERR)?;
            let new_interval = response["interval"]
                .as_u64()
                .unwrap_or(interval + 5)
                .max(interval + 5);
            if new_interval > 300 {
                map.remove(&map_key);
                return Err(EXPIRED);
            }
            if let Some(Flow::Pending {
                device: current,
                next,
                interval: wait,
                ..
            }) = map.get_mut(&map_key)
            {
                if current == &device {
                    *wait = new_interval;
                    *next = Instant::now() + Duration::from_secs(*wait);
                }
            }
            return Ok(json!({"state":"pending"}));
        }
        flows().lock().map_err(|_| ERR)?.remove(&map_key);
        return Err(EXPIRED);
    }
    let access = response["access_token"]
        .as_str()
        .filter(|s| token_ok(s))
        .ok_or(UNAVAILABLE)?;
    let user = json_response(api.get("https://api.github.com/user").bearer_auth(access)).await?;
    let login = user["login"]
        .as_str()
        .filter(|s| {
            !s.is_empty()
                && s.len() <= 100
                && s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
        })
        .ok_or(UNAVAILABLE)?;
    actor_access(state, key, account)?;
    let expires_in = response["expires_in"].as_u64().filter(|n| *n > 0).ok_or((
        Code::CONFLICT,
        "GitHub App harus menggunakan token yang kedaluwarsa.",
    ))?;
    {
        let guard = state.lock().map_err(|_| ERR)?;
        store_connection(&guard.0, account, login, access, expires_in)?;
    }
    flows().lock().map_err(|_| ERR)?.remove(&map_key);
    let guard = state.lock().map_err(|_| ERR)?;
    status_view(&guard.0, account, None)
}

async fn list_repositories(token: &str) -> Result<(Vec<Repo>, bool)> {
    let api = client()?;
    let installations = json_response(
        api.get("https://api.github.com/user/installations")
            .query(&[("per_page", 100)])
            .bearer_auth(token),
    )
    .await?;
    let installs = installations["installations"]
        .as_array()
        .ok_or(UNAVAILABLE)?;
    let mut repos = Vec::new();
    let mut truncated = installations["total_count"].as_u64().unwrap_or(0) > 20;
    for installation in installs.iter().take(20) {
        let id = installation["id"].as_u64().ok_or(UNAVAILABLE)?;
        let mut page = 1;
        loop {
            let url = format!("https://api.github.com/user/installations/{id}/repositories");
            let data = json_response(
                api.get(url)
                    .query(&[("per_page", 100), ("page", page)])
                    .bearer_auth(token),
            )
            .await?;
            let rows = data["repositories"].as_array().ok_or(UNAVAILABLE)?;
            for row in rows {
                let (Some(id), Some(name), Some(private), Some(branch), Some(size)) = (
                    row["id"].as_u64(),
                    row["full_name"].as_str(),
                    row["private"].as_bool(),
                    row["default_branch"].as_str(),
                    row["size"].as_u64(),
                ) else {
                    continue;
                };
                if repo_name(name) && branch.len() <= 255 && !branch.chars().any(char::is_control) {
                    repos.push(Repo {
                        id,
                        name: name.into(),
                        private,
                        branch: branch.into(),
                        size_kib: size,
                    });
                }
            }
            if rows.len() < 100 {
                break;
            }
            if page == 5 {
                truncated = true;
                break;
            }
            page += 1;
        }
    }
    Ok((repos, truncated))
}

async fn repositories(state: &Db, key: &str, account: i64) -> Result<Value> {
    let connection = {
        let guard = state.lock().map_err(|_| ERR)?;
        connection(&guard.0, account)?
    };
    let Some(connection) = connection else {
        return Err(NOT_CONNECTED);
    };
    let (repos, truncated) = list_repositories(&connection.token).await?;
    actor_access(state, key, account)?;
    Ok(
        json!({"state":"connected", "login":connection.login, "repositories":repos, "truncated":truncated}),
    )
}

#[cfg(target_os = "linux")]
async fn connect_agent(site: i64, key: &str, repo: &Repo, token: &str) -> Result<()> {
    use tokio::{
        io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader},
        net::UnixStream,
        time::timeout,
    };
    let request = json!({"site":site,"session":key,"repo":repo.name,"token":token});
    timeout(Duration::from_secs(180), async {
        let mut socket = UnixStream::connect("/run/hera-agent/github.sock")
            .await
            .map_err(|_| UNAVAILABLE)?;
        socket
            .write_all(request.to_string().as_bytes())
            .await
            .map_err(|_| UNAVAILABLE)?;
        socket.write_all(b"\n").await.map_err(|_| UNAVAILABLE)?;
        let mut reader = BufReader::new(socket.take(1024));
        let mut reply = String::new();
        reader
            .read_line(&mut reply)
            .await
            .map_err(|_| UNAVAILABLE)?;
        if reply.trim() != "ok" {
            return Err((
                Code::CONFLICT,
                "Repositori tidak dapat dihubungkan. Periksa akses dan mirror situs.",
            ));
        }
        Ok(())
    })
    .await
    .map_err(|_| UNAVAILABLE)?
}

#[cfg(not(target_os = "linux"))]
async fn connect_agent(_: i64, _: &str, _: &Repo, _: &str) -> Result<()> {
    Err(DENY)
}

pub async fn handle(
    State(state): State<Db>,
    h: HeaderMap,
    Json(input): Json<Request>,
) -> Result<Json<Value>> {
    let key = token(&h).map_err(|_| AUTH)?;
    let account = input
        .account
        .filter(|value| valid_account(*value))
        .ok_or(INVALID)?;
    let actor = actor_access(&state, &key, account)?;
    let action = input.action.as_str();
    let result = match action {
        "status" => {
            let flow = current_flow(account, &key)?;
            let guard = state.lock().map_err(|_| ERR)?;
            status_view(&guard.0, account, flow)?
        }
        "save_settings" => {
            let client_id = input.client_id.clone().unwrap_or_default();
            let app_slug = input.app_slug.clone().unwrap_or_default();
            {
                let guard = state.lock().map_err(|_| ERR)?;
                save_settings(&guard.0, account, &client_id, &app_slug)?;
            }
            clear_flows()?;
            crate::log::event(
                "info",
                "security.management",
                json!({"action": "github_settings", "kind": "github", "actor": actor.id, "account": account}),
            );
            let guard = state.lock().map_err(|_| ERR)?;
            status_view(&guard.0, account, None)?
        }
        "start_manifest" => {
            let origin = request_origin(&h).ok_or(INVALID)?;
            let account_name: String = {
                let guard = state.lock().map_err(|_| ERR)?;
                guard
                    .0
                    .query_row("SELECT name FROM users WHERE id=?", [account], |row| {
                        row.get(0)
                    })
                    .map_err(|_| INVALID)?
            };
            let manifest_state = create_manifest_state(&key, account)?;
            json!({
                "action_url": format!("https://github.com/settings/apps/new?state={manifest_state}"),
                "manifest": manifest(&origin, &account_name).to_string(),
            })
        }
        "finish_manifest" => {
            let Some(state_value) = input
                .state
                .as_deref()
                .filter(|value| (1..=80).contains(&value.len()))
            else {
                return Err(EXPIRED);
            };
            let Some(_pending) = take_manifest_state(state_value, &key, account) else {
                return Err(EXPIRED);
            };
            let Some(code) = input
                .code
                .as_deref()
                .filter(|value| valid_manifest_code(value))
            else {
                return Err(INVALID);
            };
            let converted = match exchange_manifest(code).await {
                Ok(converted) => converted,
                Err(error) => {
                    crate::log::event(
                        "warn",
                        "security.management",
                        json!({"action": "github_manifest", "kind": "github", "actor": actor.id, "account": account, "result": "failed"}),
                    );
                    return Err(error);
                }
            };
            actor_access(&state, &key, account)?;
            {
                let guard = state.lock().map_err(|_| ERR)?;
                save_settings(&guard.0, account, &converted.client_id, &converted.app_slug)?;
            }
            clear_flows()?;
            crate::log::event(
                "info",
                "security.management",
                json!({
                    "action": "github_manifest",
                    "kind": "github",
                    "actor": actor.id,
                    "account": account,
                    "client_id": converted.client_id,
                    "app_slug": converted.app_slug,
                }),
            );
            json!({"outcome": "ok", "account": account})
        }
        "disconnect" => {
            {
                let guard = state.lock().map_err(|_| ERR)?;
                guard
                    .0
                    .execute(
                        "DELETE FROM account_github_connections WHERE account=?",
                        [account],
                    )
                    .map_err(|_| ERR)?;
            }
            flows()
                .lock()
                .map_err(|_| ERR)?
                .remove(&flow_key(account, &key));
            if let Ok(mut map) = manifests().lock() {
                map.retain(|_, manifest| !(manifest.session == key && manifest.account == account));
            }
            let guard = state.lock().map_err(|_| ERR)?;
            status_view(&guard.0, account, None)?
        }
        _ => {
            let settings = {
                let guard = state.lock().map_err(|_| ERR)?;
                settings(&guard.0, account)?
            };
            let id = Some(settings.client_id.as_str())
                .filter(|value| !value.is_empty())
                .ok_or(NOT_CONNECTED)?;
            match action {
                "start" => start(&state, &key, account, id).await?,
                "poll" => poll(&state, &key, account, id).await?,
                "repositories" => repositories(&state, &key, account).await?,
                "connect" => {
                    let site = input
                        .site
                        .filter(|n| *n > 0 && *n < 1_000_000_000_000)
                        .ok_or(INVALID)?;
                    let repo_id = input.repo_id.ok_or(INVALID_REPO)?;
                    let connection = {
                        let guard = state.lock().map_err(|_| ERR)?;
                        let owner: Option<i64> = guard
                            .0
                            .query_row("SELECT owner FROM sites WHERE id=?", [site], |row| {
                                row.get(0)
                            })
                            .optional()
                            .map_err(|_| ERR)?;
                        if owner != Some(account) {
                            return Err(INVALID);
                        }
                        connection(&guard.0, account)?
                    };
                    let Some(connection) = connection else {
                        return Err(NOT_CONNECTED);
                    };
                    let (repos, _) = list_repositories(&connection.token).await?;
                    actor_access(&state, &key, account)?;
                    let repo = repos
                        .iter()
                        .find(|repo| repo.id == repo_id)
                        .ok_or(INVALID_REPO)?;
                    if repo.size_kib > 262_144 {
                        return Err((Code::BAD_REQUEST, "Repositori melebihi batas ukuran."));
                    }
                    connect_agent(site, &key, repo, &connection.token).await?;
                    json!({"state":"linked", "repository":repo.name, "branch":repo.branch})
                }
                _ => return Err(INVALID),
            }
        }
    };
    Ok(Json(result))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_db() -> Connection {
        let db = Connection::open_in_memory().unwrap();
        db.execute_batch(include_str!("../schema.sql")).unwrap();
        db.execute_batch(
            "INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','x'),(3,'aksara','customer','x');
             INSERT INTO plans(id,manager,name,slots,disk) VALUES(1,1,'test',5,20);
             INSERT INTO subscriptions(uid,plan) VALUES(3,1);",
        )
        .unwrap();
        db
    }

    fn temp_key_path(tag: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        std::env::temp_dir().join(format!(
            "hera-github-key-{tag}-{}-{nanos}.key",
            std::process::id()
        ))
    }

    #[test]
    fn validates_repository_and_token_values() {
        assert!(repo_name("octocat/hello-world"));
        for bad in [
            "owner",
            "owner/repo/extra",
            "-owner/repo",
            "owner/../repo",
            "owner/repo?x",
            "owner/-repo",
            "owner/repo.git\n",
        ] {
            assert!(!repo_name(bad));
        }
        assert!(token_ok("ghu_1234567890123"));
        assert!(!token_ok("bad\nheader"));
    }

    #[test]
    fn settings_validate_persist_per_account_and_clear() {
        let db = test_db();
        let saved = save_settings(&db, 3, "  Iv1.abc12345  ", " herapanel-github ").unwrap();
        assert_eq!(saved.client_id, "Iv1.abc12345");
        assert_eq!(saved.app_slug, "herapanel-github");
        assert_eq!(settings(&db, 3).unwrap(), saved);
        assert_eq!(settings(&db, 99).unwrap(), Settings::default());
        assert_eq!(
            save_settings(&db, 3, "short", "valid-slug").unwrap_err().0,
            Code::BAD_REQUEST
        );
        assert_eq!(
            save_settings(&db, 3, "Iv1.abc12345", "Bad Slug")
                .unwrap_err()
                .0,
            Code::BAD_REQUEST
        );
        assert_eq!(
            save_settings(&db, 3, "Iv1.abc12345", "").unwrap_err().0,
            Code::BAD_REQUEST
        );
        assert_eq!(settings(&db, 3).unwrap().client_id, "Iv1.abc12345");
        save_settings(&db, 3, "  ", "  ").unwrap();
        let count: i64 = db
            .query_row(
                "SELECT count(*) FROM account_github_settings WHERE account=3",
                [],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(count, 0);
    }

    #[test]
    fn status_exposes_only_public_app_settings() {
        let db = test_db();
        save_settings(&db, 3, "Iv1.abc12345", "herapanel-github").unwrap();
        let view = status_view(&db, 3, None).unwrap();
        assert_eq!(view["configured"], true);
        assert_eq!(view["client_id"], "Iv1.abc12345");
        assert_eq!(view["app_slug"], "herapanel-github");
        assert_eq!(view["account"], 3);
        assert_eq!(
            view["install_url"],
            "https://github.com/apps/herapanel-github/installations/new"
        );
        assert_eq!(view["state"], "disconnected");
    }

    #[test]
    fn tokens_are_sealed_with_account_context_and_private_key_file() {
        let path = temp_key_path("seal");
        let key = load_or_create_key(&path).unwrap();
        assert_eq!(fs::read(&path).unwrap(), key);
        let sealed = seal_token(&key, 3, "ghu_example_token_123").unwrap();
        assert!(sealed.starts_with("v1:"));
        assert!(!sealed.contains("ghu_example_token_123"));
        assert_eq!(
            open_token(&key, 3, &sealed).unwrap(),
            "ghu_example_token_123"
        );
        assert_eq!(open_token(&key, 4, &sealed).unwrap_err().0, Code::CONFLICT);
        let other = load_or_create_key(&temp_key_path("other")).unwrap();
        assert_eq!(
            open_token(&other, 3, &sealed).unwrap_err().0,
            Code::CONFLICT
        );
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(fs::metadata(&path).unwrap().permissions().mode() & 0o077, 0);
        }
        let _ = fs::remove_file(path);
    }

    #[test]
    fn manifest_contains_only_public_repository_read_settings() {
        let origin = "https://panel.example.test:8443";
        let manifest = manifest(origin, "aksara");
        assert_eq!(manifest["name"], "HeraPanel aksara");
        assert_eq!(manifest["url"], origin);
        assert_eq!(manifest["redirect_url"], "https://panel.example.test:8443/");
        assert_eq!(manifest["public"], false);
        assert_eq!(manifest["default_permissions"]["contents"], "read");
        assert_eq!(manifest["default_permissions"]["metadata"], "read");
        assert_eq!(manifest["default_events"], json!([]));
        assert!(manifest.get("hook_attributes").is_none());
        assert!(!manifest.to_string().contains("secret"));
        assert!(!manifest.to_string().contains("pem"));
        assert_eq!(manifest_name(&"x".repeat(30)).chars().count(), 34);
    }

    #[test]
    fn manifest_states_bind_the_session_and_account() {
        let state = create_manifest_state("manifest-session-a", 3).unwrap();
        assert_eq!(state.len(), 40);
        assert!(take_manifest_state(&state, "manifest-session-b", 3).is_none());
        assert!(take_manifest_state(&state, "manifest-session-a", 4).is_none());
        let pending = take_manifest_state(&state, "manifest-session-a", 3).unwrap();
        assert_eq!(pending.account, 3);
        assert!(take_manifest_state(&state, "manifest-session-a", 3).is_none());
    }

    #[test]
    fn manifest_conversion_ignores_private_credentials() {
        let response = json!({
            "id": 123,
            "slug": "herapanel-github",
            "client_id": "Iv1.abc12345",
            "client_secret": "secret-value",
            "pem": "pem-value",
            "webhook_secret": "hook-value"
        });
        assert_eq!(
            conversion_settings(&response).unwrap(),
            Settings {
                client_id: "Iv1.abc12345".into(),
                app_slug: "herapanel-github".into(),
            }
        );
        assert_eq!(
            conversion_settings(&json!({"slug": "Bad Slug", "client_id": "Iv1.abc12345"}))
                .unwrap_err()
                .0,
            Code::BAD_GATEWAY
        );
        assert_eq!(
            conversion_settings(&json!({"slug": "valid-slug", "client_id": "short"}))
                .unwrap_err()
                .0,
            Code::BAD_GATEWAY
        );
    }

    #[test]
    fn manifest_codes_are_strictly_validated() {
        assert!(valid_manifest_code(
            "a180b1a3d263c81bc6441d7b990bae27d4c10679"
        ));
        for bad in ["", "short", "bad/code", "bad?code", "bad code"] {
            assert!(!valid_manifest_code(bad), "{bad:?}");
        }
    }
}
