//! Admin settings for Monitoring alert notifications. The panel stores validated configuration in SQLite;
//! the root agent writes /var/lib/hera-monitor/notify.json (root 0600) and executes test requests.
use super::*;

const MAX_TEXT: usize = 512;
const MAX_TO: usize = 10;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    action: String,
    enabled: Option<bool>,
    notify_resolved: Option<bool>,
    webhook_url: Option<String>,
    webhook_secret: Option<String>,
    telegram_token: Option<String>,
    telegram_chat: Option<String>,
    email_host: Option<String>,
    email_port: Option<i64>,
    email_ssl: Option<bool>,
    email_starttls: Option<bool>,
    email_username: Option<String>,
    email_password: Option<String>,
    email_from: Option<String>,
    email_to: Option<String>,
}

#[derive(Clone, Default)]
struct Config {
    enabled: bool,
    notify_resolved: bool,
    webhook_url: String,
    webhook_secret: String,
    telegram_token: String,
    telegram_chat: String,
    email_host: String,
    email_port: i64,
    email_ssl: bool,
    email_starttls: bool,
    email_username: String,
    email_password: String,
    email_from: String,
    email_to: String,
}

struct Row {
    config: Config,
    applied: i64,
    message: String,
    updated: i64,
}

fn safe_text(value: &str, max: usize, no_space: bool) -> bool {
    value.chars().count() <= max
        && !value.chars().any(|c| (c as u32) < 32 || c == '\u{7f}')
        && (!no_space || !value.chars().any(char::is_whitespace))
}

fn valid_url(value: &str) -> bool {
    safe_text(value, 2048, true)
        && (value.starts_with("http://") || value.starts_with("https://"))
        && value.len() > 8
}

fn valid_address(value: &str) -> bool {
    if !safe_text(value, 254, true) || value.matches('@').count() != 1 {
        return false;
    }
    let (local, domain) = value.split_once('@').unwrap_or_default();
    !local.is_empty() && domain.contains('.') && !domain.starts_with('.') && !domain.ends_with('.')
}

fn validate(config: &Config) -> Result<()> {
    if !config.webhook_url.is_empty() && !valid_url(&config.webhook_url) {
        return Err(INVALID);
    }
    if !safe_text(&config.webhook_secret, 256, false) {
        return Err(INVALID);
    }
    let telegram = !config.telegram_token.is_empty() || !config.telegram_chat.is_empty();
    if telegram
        && (config.telegram_token.is_empty()
            || config.telegram_chat.is_empty()
            || !safe_text(&config.telegram_token, 256, true)
            || !safe_text(&config.telegram_chat, 64, true))
    {
        return Err(INVALID);
    }
    let email_any = !config.email_host.is_empty()
        || !config.email_from.is_empty()
        || !config.email_to.is_empty()
        || !config.email_username.is_empty()
        || !config.email_password.is_empty();
    if email_any {
        if config.email_host.is_empty()
            || config.email_from.is_empty()
            || config.email_to.is_empty()
            || !(1..=65535).contains(&config.email_port)
            || (config.email_ssl && config.email_starttls)
            || !safe_text(&config.email_host, 255, true)
            || !safe_text(&config.email_username, 255, true)
            || !safe_text(&config.email_password, 512, false)
            || !valid_address(&config.email_from)
        {
            return Err(INVALID);
        }
        let recipients: Vec<&str> = config
            .email_to
            .split(',')
            .map(str::trim)
            .filter(|part| !part.is_empty())
            .collect();
        if recipients.is_empty()
            || recipients.len() > MAX_TO
            || !recipients.iter().all(|part| valid_address(part))
        {
            return Err(INVALID);
        }
    }
    let channels = !config.webhook_url.is_empty()
        || (!config.telegram_token.is_empty() && !config.telegram_chat.is_empty())
        || (!config.email_host.is_empty()
            && !config.email_from.is_empty()
            && !config.email_to.is_empty());
    if config.enabled && !channels {
        return Err(INVALID);
    }
    Ok(())
}

fn load(db: &Connection) -> Result<Option<Row>> {
    let row = db
        .query_row(
            "SELECT enabled,notify_resolved,webhook_url,webhook_secret,telegram_token,telegram_chat,
                    email_host,email_port,email_ssl,email_starttls,email_username,email_password,
                    email_from,email_to,applied,message,updated
             FROM monitor_notify WHERE id=1",
            [],
            |r| {
                Ok(Row {
                    config: Config {
                        enabled: r.get::<_, i64>(0)? != 0,
                        notify_resolved: r.get::<_, i64>(1)? != 0,
                        webhook_url: r.get(2)?,
                        webhook_secret: r.get(3)?,
                        telegram_token: r.get(4)?,
                        telegram_chat: r.get(5)?,
                        email_host: r.get(6)?,
                        email_port: r.get(7)?,
                        email_ssl: r.get::<_, i64>(8)? != 0,
                        email_starttls: r.get::<_, i64>(9)? != 0,
                        email_username: r.get(10)?,
                        email_password: r.get(11)?,
                        email_from: r.get(12)?,
                        email_to: r.get(13)?,
                        ..Config::default()
                    },
                    applied: r.get(14)?,
                    message: r.get(15)?,
                    updated: r.get(16)?,
                })
            },
        )
        .optional()
        .map_err(|e| db_error("notify.load", e))?;
    Ok(row)
}

fn text(value: Option<String>, max: usize) -> Result<Option<String>> {
    value
        .map(|value| {
            let value = value.trim().to_string();
            if value.chars().count() > max
                || value.chars().any(|c| (c as u32) < 32 || c == '\u{7f}')
            {
                Err(INVALID)
            } else {
                Ok(value)
            }
        })
        .transpose()
}

fn save(db: &Connection, inner: &Request) -> Result<Value> {
    let mut config = load(db)?.map(|row| row.config).unwrap_or_else(|| Config {
        notify_resolved: true,
        email_port: 587,
        email_starttls: true,
        ..Config::default()
    });
    if let Some(value) = inner.enabled {
        config.enabled = value;
    }
    if let Some(value) = inner.notify_resolved {
        config.notify_resolved = value;
    }
    if let Some(value) = text(inner.webhook_url.clone(), 2048)? {
        config.webhook_url = value;
    }
    if let Some(value) = inner.webhook_secret.clone() {
        config.webhook_secret = value;
    }
    if let Some(value) = text(inner.telegram_token.clone(), 256)? {
        config.telegram_token = value;
    }
    if let Some(value) = text(inner.telegram_chat.clone(), 64)? {
        config.telegram_chat = value;
    }
    if let Some(value) = text(inner.email_host.clone(), 255)? {
        config.email_host = value;
    }
    if let Some(value) = inner.email_port {
        config.email_port = value;
    }
    if let Some(value) = inner.email_ssl {
        config.email_ssl = value;
    }
    if let Some(value) = inner.email_starttls {
        config.email_starttls = value;
    }
    if let Some(value) = text(inner.email_username.clone(), 255)? {
        config.email_username = value;
    }
    if let Some(value) = inner.email_password.clone() {
        config.email_password = value;
    }
    if let Some(value) = text(inner.email_from.clone(), 254)? {
        config.email_from = value;
    }
    if let Some(value) = text(inner.email_to.clone(), MAX_TEXT)? {
        config.email_to = value
            .split(',')
            .map(str::trim)
            .filter(|part| !part.is_empty())
            .collect::<Vec<_>>()
            .join(",");
    }
    validate(&config)?;
    db.execute(
        "INSERT INTO monitor_notify(
            id,enabled,notify_resolved,webhook_url,webhook_secret,telegram_token,telegram_chat,
            email_host,email_port,email_ssl,email_starttls,email_username,email_password,email_from,email_to,
            applied,message,updated)
         VALUES(1,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,'',unixepoch())
         ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled,notify_resolved=excluded.notify_resolved,
            webhook_url=excluded.webhook_url,webhook_secret=excluded.webhook_secret,
            telegram_token=excluded.telegram_token,telegram_chat=excluded.telegram_chat,
            email_host=excluded.email_host,email_port=excluded.email_port,email_ssl=excluded.email_ssl,
            email_starttls=excluded.email_starttls,email_username=excluded.email_username,
            email_password=excluded.email_password,email_from=excluded.email_from,email_to=excluded.email_to,
            applied=0,message='',updated=unixepoch()",
        params![
            config.enabled as i64,
            config.notify_resolved as i64,
            config.webhook_url,
            config.webhook_secret,
            config.telegram_token,
            config.telegram_chat,
            config.email_host,
            config.email_port,
            config.email_ssl as i64,
            config.email_starttls as i64,
            config.email_username,
            config.email_password,
            config.email_from,
            config.email_to,
        ],
    )
    .map_err(|e| db_error("notify.save", e))?;
    Ok(view(db))
}

fn queue_test_actor(db: &Connection, actor: &Actor) -> Result<Value> {
    let row = load(db)?.ok_or(INVALID)?;
    validate(&row.config)?;
    let channels = !row.config.webhook_url.is_empty()
        || (!row.config.telegram_token.is_empty() && !row.config.telegram_chat.is_empty())
        || (!row.config.email_host.is_empty()
            && !row.config.email_from.is_empty()
            && !row.config.email_to.is_empty());
    if !row.config.enabled || !channels {
        return Err(INVALID);
    }
    let busy: bool = db
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM monitor_notify_actions WHERE state IN ('queued','running'))",
            [],
            |r| r.get(0),
        )
        .map_err(|e| db_error("notify.busy", e))?;
    if busy {
        return Err((Code::CONFLICT, "Tes notifikasi lain masih diproses."));
    }
    db.execute(
        "INSERT INTO monitor_notify_actions(actor,action) VALUES(?,'test')",
        [actor.id],
    )
    .map_err(|e| db_error("notify.action", e))?;
    Ok(json!({"ok": true, "state": "queued", "action": "test"}))
}

pub(super) fn view(db: &Connection) -> Value {
    let row = match load(db) {
        Ok(Some(row)) => row,
        _ => {
            return json!({
                "configured": false,
                "enabled": false,
                "notify_resolved": true,
                "webhook_url": "",
                "webhook_secret_set": false,
                "telegram_chat": "",
                "telegram_token_set": false,
                "email": {
                    "host": "", "port": 587, "ssl": false, "starttls": true,
                    "username": "", "from": "", "to": "", "password_set": false
                },
                "applied": true,
                "sync_error": false,
                "message": "",
                "updated": 0,
                "action": null
            })
        }
    };
    let action: Option<Value> = db
        .query_row(
            "SELECT state,result,created,updated FROM monitor_notify_actions ORDER BY id DESC LIMIT 1",
            [],
            |r| {
                let state: String = r.get(0)?;
                let result: String = r.get(1)?;
                let parsed: Value = serde_json::from_str(&result).unwrap_or(Value::String(result));
                Ok(json!({
                    "state": state,
                    "result": parsed,
                    "created": r.get::<_, i64>(2)?,
                    "updated": r.get::<_, i64>(3)?,
                }))
            },
        )
        .optional()
        .ok()
        .flatten();
    json!({
        "configured": true,
        "enabled": row.config.enabled,
        "notify_resolved": row.config.notify_resolved,
        "webhook_url": row.config.webhook_url,
        "webhook_secret_set": !row.config.webhook_secret.is_empty(),
        "telegram_chat": row.config.telegram_chat,
        "telegram_token_set": !row.config.telegram_token.is_empty(),
        "email": {
            "host": row.config.email_host,
            "port": row.config.email_port,
            "ssl": row.config.email_ssl,
            "starttls": row.config.email_starttls,
            "username": row.config.email_username,
            "from": row.config.email_from,
            "to": row.config.email_to,
            "password_set": !row.config.email_password.is_empty(),
        },
        "applied": row.applied == 1,
        "sync_error": row.applied == 2,
        "message": row.message.chars().take(300).collect::<String>(),
        "updated": row.updated,
        "action": action,
    })
}

pub async fn control(
    State(state): State<Db>,
    h: HeaderMap,
    Json(input): Json<Request>,
) -> Result<Json<Value>> {
    let key = token(&h).map_err(|_| AUTH)?;
    tokio::task::spawn_blocking(move || {
        let mut guard = state.lock().map_err(|_| ERR)?;
        let tx = guard
            .0
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
            .map_err(|e| db_error("notify.transaction", e))?;
        let user = actor(&tx, &key)?;
        allowed(user.role == "admin")?;
        let out = match input.action.as_str() {
            "save" => save(&tx, &input)?,
            "test" => queue_test_actor(&tx, &user)?,
            _ => return Err(INVALID),
        };
        tx.commit().map_err(|e| db_error("notify.commit", e))?;
        crate::log::event(
            "info",
            "security.management",
            json!({"action": "monitor_notify", "kind": "monitor", "actor": user.id,
                   "request": input.action}),
        );
        Ok(Json(out))
    })
    .await
    .map_err(|_| ERR)?
}

#[cfg(test)]
mod tests {
    use super::*;

    fn db() -> Connection {
        let db = Connection::open_in_memory().unwrap();
        db.execute_batch(include_str!("../schema.sql")).unwrap();
        db.execute(
            "INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-')",
            [],
        )
        .unwrap();
        db
    }

    fn request(action: &str) -> Request {
        Request {
            action: action.into(),
            enabled: None,
            notify_resolved: None,
            webhook_url: None,
            webhook_secret: None,
            telegram_token: None,
            telegram_chat: None,
            email_host: None,
            email_port: None,
            email_ssl: None,
            email_starttls: None,
            email_username: None,
            email_password: None,
            email_from: None,
            email_to: None,
        }
    }

    #[test]
    fn saves_validates_preserves_secrets_and_hides_them() {
        let db = db();
        let mut first = request("save");
        first.enabled = Some(true);
        first.webhook_url = Some("https://hooks.example.test/abc".into());
        first.webhook_secret = Some("rahasia-webhook".into());
        first.telegram_token = Some("123:token".into());
        first.telegram_chat = Some("42".into());
        first.email_host = Some("smtp.example.test".into());
        first.email_from = Some("monitor@example.test".into());
        first.email_to = Some("a@example.test, b@example.test".into());
        let view = save(&db, &first).unwrap();
        assert_eq!(view["enabled"], true);
        assert_eq!(view["webhook_secret_set"], true);
        assert_eq!(view["telegram_token_set"], true);
        assert_eq!(view["email"]["password_set"], false);
        let raw = view.to_string();
        assert!(!raw.contains("rahasia-webhook"));
        assert!(!raw.contains("123:token"));
        assert_eq!(view["applied"], false);
        assert!(validate(&load(&db).unwrap().unwrap().config).is_ok());

        // A save without secret fields keeps stored secrets; an explicit empty value clears them.
        let mut second = request("save");
        second.enabled = Some(true);
        second.webhook_url = Some("https://hooks.example.test/new".into());
        second.email_password = Some("sandi-smtp".into());
        save(&db, &second).unwrap();
        let row = load(&db).unwrap().unwrap();
        assert_eq!(row.config.webhook_secret, "rahasia-webhook");
        assert_eq!(row.config.email_password, "sandi-smtp");
        assert_eq!(row.config.email_to, "a@example.test,b@example.test");
        assert_eq!(row.config.webhook_url, "https://hooks.example.test/new");

        let mut clear = request("save");
        clear.webhook_secret = Some(String::new());
        save(&db, &clear).unwrap();
        assert_eq!(load(&db).unwrap().unwrap().config.webhook_secret, "");
    }

    #[test]
    fn rejects_invalid_values_and_enabled_without_channels() {
        let db = db();
        for bad in [
            Request {
                enabled: Some(true),
                ..request("save")
            },
            Request {
                webhook_url: Some("ftp://example.test".into()),
                ..request("save")
            },
            Request {
                telegram_token: Some("token".into()),
                ..request("save")
            },
            Request {
                email_host: Some("smtp.example.test".into()),
                ..request("save")
            },
            Request {
                email_host: Some("smtp.example.test".into()),
                email_from: Some("monitor@example.test".into()),
                email_to: Some("bad address".into()),
                ..request("save")
            },
            Request {
                webhook_url: Some("https://ok.example.test".into()),
                email_ssl: Some(true),
                email_starttls: Some(true),
                email_from: Some("a@example.test".into()),
                email_host: Some("smtp.example.test".into()),
                email_to: Some("b@example.test".into()),
                ..request("save")
            },
        ] {
            let err = save(&db, &bad).unwrap_err();
            assert_eq!(err.0, Code::BAD_REQUEST);
        }
    }

    #[test]
    fn test_action_requires_enabled_config_and_is_not_queued_twice() {
        let db = db();
        let admin = Actor {
            id: 1,
            name: "admin".into(),
            role: "admin".into(),
        };
        assert_eq!(
            queue_test_actor(&db, &admin).unwrap_err().0,
            Code::BAD_REQUEST
        );
        let mut save_req = request("save");
        save_req.enabled = Some(true);
        save_req.webhook_url = Some("https://hooks.example.test/abc".into());
        save(&db, &save_req).unwrap();
        let out = queue_test_actor(&db, &admin).unwrap();
        assert_eq!(
            out,
            json!({"ok": true, "state": "queued", "action": "test"})
        );
        assert_eq!(queue_test_actor(&db, &admin).unwrap_err().0, Code::CONFLICT);
        let latest = view(&db)["action"].clone();
        assert_eq!(latest["state"], "queued");
    }
}
