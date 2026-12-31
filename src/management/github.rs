//! GitHub App device authorization for a loopback-only, admin-operated panel.
//! Tokens and device codes stay in memory and are never returned to the browser.
use super::*;
use serde::Serialize;
use std::{
    collections::HashMap,
    sync::{Mutex, OnceLock},
    time::{Duration, Instant},
};

const UNAVAILABLE: Error = (Code::BAD_GATEWAY, "GitHub tidak dapat dihubungi.");
const NOT_CONNECTED: Error = (Code::CONFLICT, "Hubungkan akun GitHub terlebih dahulu.");
const INVALID_REPO: Error = (Code::BAD_REQUEST, "Repositori GitHub tidak valid.");
const EXPIRED: Error = (Code::CONFLICT, "Sesi GitHub berakhir. Hubungkan kembali.");
const MAX_SESSIONS: usize = 32;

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
        device: String,
        user_code: String,
        until: Instant,
        next: Instant,
        interval: u64,
    },
    Connected {
        token: String,
        login: String,
        until: Instant,
        repos: Vec<Repo>,
        listed: Option<Instant>,
    },
}

impl Flow {
    fn until(&self) -> Instant {
        match self {
            Flow::Starting { until }
            | Flow::Pending { until, .. }
            | Flow::Connected { until, .. } => *until,
        }
    }
}

static FLOWS: OnceLock<Mutex<HashMap<String, Flow>>> = OnceLock::new();
fn flows() -> &'static Mutex<HashMap<String, Flow>> {
    FLOWS.get_or_init(|| Mutex::new(HashMap::new()))
}

const MANIFEST_TTL: Duration = Duration::from_secs(15 * 60);
const MAX_MANIFESTS: usize = 32;

#[derive(Clone)]
struct ManifestState {
    session: String,
    site: i64,
    until: Instant,
}

static MANIFESTS: OnceLock<Mutex<HashMap<String, ManifestState>>> = OnceLock::new();
fn manifests() -> &'static Mutex<HashMap<String, ManifestState>> {
    MANIFESTS.get_or_init(|| Mutex::new(HashMap::new()))
}

fn clear_flows() -> Result<()> {
    flows().lock().map_err(|_| ERR)?.clear();
    manifests().lock().map_err(|_| ERR)?.clear();
    Ok(())
}

pub(crate) fn forget(key: &str) {
    if let Ok(mut map) = flows().lock() {
        map.remove(key);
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
    site: Option<i64>,
    repo_id: Option<u64>,
    client_id: Option<String>,
    app_slug: Option<String>,
    code: Option<String>,
    state: Option<String>,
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

fn env_client_id() -> Option<String> {
    std::env::var("HERA_GITHUB_CLIENT_ID")
        .ok()
        .map(|value| value.trim().to_owned())
        .filter(|value| valid_client_id(value))
}

fn env_app_slug() -> Option<String> {
    std::env::var("HERA_GITHUB_APP_SLUG")
        .ok()
        .map(|value| value.trim().to_owned())
        .filter(|value| valid_app_slug(value))
}

#[derive(Debug, Default, PartialEq)]
struct Settings {
    client_id: String,
    app_slug: String,
}

fn settings(db: &Connection) -> Result<Settings> {
    let saved: Option<(String, String)> = db
        .query_row(
            "SELECT client_id,app_slug FROM github_settings WHERE id=1",
            [],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .optional()
        .map_err(|_| ERR)?;
    let (saved_client_id, saved_app_slug) = saved.unwrap_or_default();
    let saved_client_id = saved_client_id.trim();
    let saved_app_slug = saved_app_slug.trim();
    let client_id = if saved_client_id.is_empty() {
        env_client_id().unwrap_or_default()
    } else if valid_client_id(saved_client_id) {
        saved_client_id.to_owned()
    } else {
        return Err((Code::BAD_REQUEST, "Client ID GitHub tidak valid."));
    };
    let app_slug = if saved_app_slug.is_empty() {
        env_app_slug().unwrap_or_default()
    } else if valid_app_slug(saved_app_slug) {
        saved_app_slug.to_owned()
    } else {
        return Err((Code::BAD_REQUEST, "Slug GitHub App tidak valid."));
    };
    Ok(Settings {
        client_id,
        app_slug,
    })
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

fn manifest(origin: &str) -> Value {
    json!({
        "name": "HeraPanel",
        "description": "HeraPanel GitHub repository integration",
        "url": origin,
        "redirect_url": format!("{origin}/"),
        "public": false,
        "default_permissions": {"contents": "read", "metadata": "read"},
        "default_events": [],
    })
}

fn create_manifest_state(session: &str, site: i64) -> Result<String> {
    let now = Instant::now();
    let mut map = manifests().lock().map_err(|_| ERR)?;
    map.retain(|_, manifest| manifest.until > now);
    map.retain(|_, manifest| manifest.session != session);
    if map.len() >= MAX_MANIFESTS {
        return Err((Code::TOO_MANY_REQUESTS, "Terlalu banyak sesi GitHub."));
    }
    let state = crate::web::random();
    map.insert(
        state.clone(),
        ManifestState {
            session: session.to_owned(),
            site,
            until: now + MANIFEST_TTL,
        },
    );
    Ok(state)
}

fn take_manifest_state(state: &str, session: &str) -> Option<ManifestState> {
    let now = Instant::now();
    let mut map = manifests().lock().ok()?;
    map.retain(|_, manifest| manifest.until > now);
    if map
        .get(state)
        .is_none_or(|manifest| manifest.session != session)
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

const INVALID_CONVERSION: Error = (
    Code::BAD_GATEWAY,
    "GitHub mengembalikan pengaturan aplikasi yang tidak valid.",
);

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

fn save_settings(db: &Connection, client_id: &str, app_slug: &str) -> Result<Settings> {
    let client_id = client_id.trim();
    let app_slug = app_slug.trim();
    if client_id.is_empty() && app_slug.is_empty() {
        db.execute("DELETE FROM github_settings WHERE id=1", [])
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
            "INSERT INTO github_settings(id,client_id,app_slug,updated) VALUES(1,?,?,unixepoch())
             ON CONFLICT(id) DO UPDATE SET client_id=excluded.client_id,app_slug=excluded.app_slug,updated=unixepoch()",
            params![client_id, app_slug],
        )
        .map_err(|_| ERR)?;
    }
    settings(db)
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

fn current(key: &str) -> Result<Option<Flow>> {
    let mut map = flows().lock().map_err(|_| ERR)?;
    map.retain(|_, flow| flow.until() > Instant::now());
    Ok(map.get(key).cloned())
}

fn authorize(state: &Db, key: &str) -> Result<()> {
    let guard = state.lock().map_err(|_| ERR)?;
    allowed(linux_enabled() && actor(&guard.0, key)?.role == "admin")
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
        Some(Flow::Connected { login, .. }) => json!({"state":"connected", "login":login}),
        None => json!({"state":"disconnected"}),
    }
}

fn status_view(flow: Option<Flow>, settings: &Settings) -> Value {
    let mut view = flow_view(flow);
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
    view
}

async fn start(state: &Db, key: &str, id: &str) -> Result<Value> {
    let ticket = Instant::now() + Duration::from_secs(30);
    {
        let mut map = flows().lock().map_err(|_| ERR)?;
        map.retain(|_, value| value.until() > Instant::now());
        if let Some(flow) = map.get(key) {
            return Ok(flow_view(Some(flow.clone())));
        }
        if map.len() >= MAX_SESSIONS {
            return Err((Code::TOO_MANY_REQUESTS, "Terlalu banyak sesi GitHub."));
        }
        map.insert(key.into(), Flow::Starting { until: ticket });
    }
    let result = start_request(id).await;
    if let Err(error) = authorize(state, key) {
        let mut map = flows().lock().map_err(|_| ERR)?;
        if matches!(map.get(key), Some(Flow::Starting { until }) if *until == ticket) {
            map.remove(key);
        }
        return Err(error);
    }
    let mut map = flows().lock().map_err(|_| ERR)?;
    if !matches!(map.get(key), Some(Flow::Starting { until }) if *until == ticket && *until > Instant::now())
    {
        return Err(EXPIRED);
    }
    match result {
        Ok(flow) => {
            map.insert(key.into(), flow.clone());
            Ok(flow_view(Some(flow)))
        }
        Err(error) => {
            map.remove(key);
            Err(error)
        }
    }
}

async fn start_request(id: &str) -> Result<Flow> {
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
        device: device.into(),
        user_code: code.into(),
        until: Instant::now() + Duration::from_secs(seconds),
        next: Instant::now() + Duration::from_secs(interval),
        interval,
    })
}

async fn poll(state: &Db, key: &str, id: &str) -> Result<Value> {
    let (device, interval) = {
        let mut map = flows().lock().map_err(|_| ERR)?;
        let Some(Flow::Pending {
            device,
            until,
            next,
            interval,
            ..
        }) = map.get_mut(key)
        else {
            return Ok(flow_view(map.get(key).cloned()));
        };
        if *until <= Instant::now() {
            map.remove(key);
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
                map.remove(key);
                return Err(EXPIRED);
            }
            if let Some(Flow::Pending {
                device: current,
                next,
                interval: wait,
                ..
            }) = map.get_mut(key)
            {
                if current == &device {
                    *wait = new_interval;
                    *next = Instant::now() + Duration::from_secs(*wait);
                }
            }
            return Ok(json!({"state":"pending"}));
        }
        flows().lock().map_err(|_| ERR)?.remove(key);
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
    authorize(state, key)?;
    let duration = Duration::from_secs(
        response["expires_in"]
            .as_u64()
            .filter(|n| *n > 0)
            .ok_or((
                Code::CONFLICT,
                "GitHub App harus menggunakan token yang kedaluwarsa.",
            ))?
            .min(3600),
    );
    let flow = Flow::Connected {
        token: access.into(),
        login: login.into(),
        until: Instant::now() + duration,
        repos: Vec::new(),
        listed: None,
    };
    let mut map = flows().lock().map_err(|_| ERR)?;
    if !matches!(map.get(key), Some(Flow::Pending { device: current, until, .. }) if current == &device && *until > Instant::now())
    {
        return Err(EXPIRED);
    }
    map.insert(key.into(), flow.clone());
    Ok(flow_view(Some(flow)))
}

async fn repositories(state: &Db, key: &str) -> Result<Value> {
    let Some(Flow::Connected { token, .. }) = current(key)? else {
        return Err(NOT_CONNECTED);
    };
    let api = client()?;
    let installations = json_response(
        api.get("https://api.github.com/user/installations")
            .query(&[("per_page", 100)])
            .bearer_auth(&token),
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
                    .bearer_auth(&token),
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
    authorize(state, key)?;
    let mut map = flows().lock().map_err(|_| ERR)?;
    let Some(Flow::Connected {
        token: current,
        repos: saved,
        listed,
        until,
        ..
    }) = map.get_mut(key)
    else {
        return Err(EXPIRED);
    };
    if current != &token || *until <= Instant::now() {
        return Err(EXPIRED);
    }
    *saved = repos.clone();
    *listed = Some(Instant::now());
    Ok(json!({"state":"connected", "repositories":repos, "truncated":truncated}))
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
    if let Err(error) = authorize(&state, &key) {
        forget(&key);
        return Err(error);
    }
    let action = input.action.as_str();
    let result = match action {
        "status" => {
            let current_settings = {
                let guard = state.lock().map_err(|_| ERR)?;
                settings(&guard.0)?
            };
            status_view(current(&key)?, &current_settings)
        }
        "save_settings" => {
            let client_id = input.client_id.clone().unwrap_or_default();
            let app_slug = input.app_slug.clone().unwrap_or_default();
            let actor_id = {
                let guard = state.lock().map_err(|_| ERR)?;
                let actor = actor(&guard.0, &key)?;
                save_settings(&guard.0, &client_id, &app_slug)?;
                actor.id
            };
            clear_flows()?;
            crate::log::event(
                "info",
                "security.management",
                json!({"action": "github_settings", "kind": "github", "actor": actor_id}),
            );
            let current_settings = {
                let guard = state.lock().map_err(|_| ERR)?;
                settings(&guard.0)?
            };
            status_view(None, &current_settings)
        }
        "start_manifest" => {
            let origin = request_origin(&h).ok_or(INVALID)?;
            let site = input
                .site
                .filter(|n| (1..1_000_000_000_000).contains(n))
                .ok_or(INVALID)?;
            {
                let guard = state.lock().map_err(|_| ERR)?;
                let exists: bool = guard
                    .0
                    .query_row(
                        "SELECT EXISTS(SELECT 1 FROM sites WHERE id=?)",
                        [site],
                        |row| row.get(0),
                    )
                    .map_err(|_| ERR)?;
                if !exists {
                    return Err(INVALID);
                }
            }
            let manifest_state = create_manifest_state(&key, site)?;
            json!({
                "action_url": format!("https://github.com/settings/apps/new?state={manifest_state}"),
                "manifest": manifest(&origin).to_string(),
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
            let Some(pending) = take_manifest_state(state_value, &key) else {
                return Err(EXPIRED);
            };
            let Some(code) = input
                .code
                .as_deref()
                .filter(|value| valid_manifest_code(value))
            else {
                return Err(INVALID);
            };
            let actor_id = {
                let guard = state.lock().map_err(|_| ERR)?;
                actor(&guard.0, &key)?.id
            };
            let converted = match exchange_manifest(code).await {
                Ok(converted) => converted,
                Err(error) => {
                    crate::log::event(
                        "warn",
                        "security.management",
                        json!({"action": "github_manifest", "kind": "github", "actor": actor_id, "result": "failed"}),
                    );
                    return Err(error);
                }
            };
            let saved = {
                let guard = state.lock().map_err(|_| ERR)?;
                save_settings(&guard.0, &converted.client_id, &converted.app_slug)?
            };
            clear_flows()?;
            crate::log::event(
                "info",
                "security.management",
                json!({
                    "action": "github_manifest",
                    "kind": "github",
                    "actor": actor_id,
                    "client_id": saved.client_id,
                    "app_slug": saved.app_slug,
                }),
            );
            json!({"outcome": "ok", "site": pending.site})
        }
        "disconnect" => {
            let current_settings = {
                let guard = state.lock().map_err(|_| ERR)?;
                settings(&guard.0)?
            };
            flows().lock().map_err(|_| ERR)?.remove(&key);
            if let Ok(mut map) = manifests().lock() {
                map.retain(|_, manifest| manifest.session != key);
            }
            status_view(None, &current_settings)
        }
        _ => {
            let current_settings = {
                let guard = state.lock().map_err(|_| ERR)?;
                settings(&guard.0)?
            };
            let id = Some(current_settings.client_id.clone()).filter(|value| !value.is_empty());
            match action {
                "start" => start(&state, &key, id.as_deref().ok_or(NOT_CONNECTED)?).await?,
                "poll" => poll(&state, &key, id.as_deref().ok_or(NOT_CONNECTED)?).await?,
                "repositories" => repositories(&state, &key).await?,
                "connect" => {
                    let site = input
                        .site
                        .filter(|n| *n > 0 && *n < 1_000_000_000_000)
                        .ok_or(INVALID)?;
                    let repo_id = input.repo_id.ok_or(INVALID_REPO)?;
                    let Some(Flow::Connected {
                        token,
                        repos,
                        listed: Some(listed),
                        ..
                    }) = current(&key)?
                    else {
                        return Err(NOT_CONNECTED);
                    };
                    if listed.elapsed() > Duration::from_secs(300) {
                        return Err(EXPIRED);
                    }
                    let repo = repos
                        .iter()
                        .find(|repo| repo.id == repo_id)
                        .ok_or(INVALID_REPO)?;
                    if repo.size_kib > 262_144 {
                        return Err((Code::BAD_REQUEST, "Repositori melebihi batas ukuran."));
                    }
                    connect_agent(site, &key, repo, &token).await?;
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
    fn settings_validate_persist_and_clear() {
        let db = Connection::open_in_memory().unwrap();
        db.execute_batch(include_str!("../schema.sql")).unwrap();
        let saved = save_settings(&db, "  Iv1.abc12345  ", " herapanel-github ").unwrap();
        assert_eq!(saved.client_id, "Iv1.abc12345");
        assert_eq!(saved.app_slug, "herapanel-github");
        assert_eq!(settings(&db).unwrap(), saved);
        assert_eq!(
            save_settings(&db, "short", "valid-slug").unwrap_err().0,
            Code::BAD_REQUEST
        );
        assert_eq!(
            save_settings(&db, "Iv1.abc12345", "Bad Slug")
                .unwrap_err()
                .0,
            Code::BAD_REQUEST
        );
        assert_eq!(
            save_settings(&db, "Iv1.abc12345", "").unwrap_err().0,
            Code::BAD_REQUEST
        );
        assert_eq!(settings(&db).unwrap().client_id, "Iv1.abc12345");
        save_settings(&db, "  ", "  ").unwrap();
        let count: i64 = db
            .query_row("SELECT count(*) FROM github_settings", [], |row| row.get(0))
            .unwrap();
        assert_eq!(count, 0);
    }

    #[test]
    fn status_view_exposes_only_public_app_settings() {
        let view = status_view(
            None,
            &Settings {
                client_id: "Iv1.abc12345".into(),
                app_slug: "herapanel-github".into(),
            },
        );
        assert_eq!(view["configured"], true);
        assert_eq!(view["client_id"], "Iv1.abc12345");
        assert_eq!(view["app_slug"], "herapanel-github");
        assert_eq!(
            view["install_url"],
            "https://github.com/apps/herapanel-github/installations/new"
        );
        assert_eq!(view["state"], "disconnected");
    }

    #[test]
    fn manifest_contains_only_public_repository_read_settings() {
        let origin = "https://panel.example.test:8443";
        let manifest = manifest(origin);
        assert_eq!(manifest["name"], "HeraPanel");
        assert_eq!(manifest["url"], origin);
        assert_eq!(manifest["redirect_url"], "https://panel.example.test:8443/");
        assert_eq!(manifest["public"], false);
        assert_eq!(manifest["default_permissions"]["contents"], "read");
        assert_eq!(manifest["default_permissions"]["metadata"], "read");
        assert_eq!(manifest["default_events"], json!([]));
        assert!(manifest.get("hook_attributes").is_none());
        assert!(!manifest.to_string().contains("secret"));
        assert!(!manifest.to_string().contains("pem"));
    }

    #[test]
    fn manifest_states_bind_the_session_and_are_single_use() {
        let state = create_manifest_state("manifest-session-a", 7).unwrap();
        assert_eq!(state.len(), 40);
        assert!(take_manifest_state(&state, "manifest-session-b").is_none());
        let pending = take_manifest_state(&state, "manifest-session-a").unwrap();
        assert_eq!(pending.site, 7);
        assert!(take_manifest_state(&state, "manifest-session-a").is_none());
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

    #[test]
    fn status_never_exposes_device_or_access_token() {
        let now = Instant::now();
        let pending = flow_view(Some(Flow::Pending {
            device: "device_secret_123".into(),
            user_code: "ABCD-1234".into(),
            until: now + Duration::from_secs(60),
            next: now,
            interval: 5,
        }));
        assert_eq!(pending["user_code"], "ABCD-1234");
        assert!(!pending.to_string().contains("device_secret_123"));
        let connected = flow_view(Some(Flow::Connected {
            token: "ghu_secret_123".into(),
            login: "example".into(),
            until: now + Duration::from_secs(60),
            repos: Vec::new(),
            listed: None,
        }));
        assert_eq!(connected["login"], "example");
        assert!(!connected.to_string().contains("ghu_secret_123"));
    }
}
