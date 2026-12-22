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

pub(crate) fn forget(key: &str) {
    if let Ok(mut map) = flows().lock() {
        map.remove(key);
    }
}

pub(crate) async fn expire_flows() {
    loop {
        tokio::time::sleep(Duration::from_secs(60)).await;
        if let Ok(mut map) = flows().lock() {
            map.retain(|_, flow| flow.until() > Instant::now());
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    action: String,
    site: Option<i64>,
    repo_id: Option<u64>,
}

fn client_id() -> Option<String> {
    std::env::var("HERA_GITHUB_CLIENT_ID").ok().filter(|id| {
        (8..=100).contains(&id.len())
            && id
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
    })
}

fn app_slug() -> Option<String> {
    std::env::var("HERA_GITHUB_APP_SLUG").ok().filter(|slug| {
        (1..=100).contains(&slug.len())
            && slug
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
    })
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
    let id = client_id();
    let result = match input.action.as_str() {
        "status" => {
            let mut view = flow_view(current(&key)?);
            view["configured"] = json!(id.is_some());
            view["install_url"] =
                json!(app_slug()
                    .map(|slug| format!("https://github.com/apps/{slug}/installations/new")));
            view
        }
        "disconnect" => {
            flows().lock().map_err(|_| ERR)?.remove(&key);
            json!({"state":"disconnected"})
        }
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
