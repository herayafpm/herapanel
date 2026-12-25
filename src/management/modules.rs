//! Module Manager. Admins see which modules are installed and healthy and ask for a plan; the agent computes it
//! from the same catalog the installer uses. The panel never changes the server: the plan comes with the command an
//! admin runs on the server to apply it.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    /// `get` or `plan`.
    action: String,
    #[serde(default)]
    profile: Option<String>,
    #[serde(default)]
    web_server: Option<String>,
    #[serde(default)]
    add: Vec<String>,
    #[serde(default)]
    remove: Vec<String>,
}

fn id_ok(id: &str) -> bool {
    (1..=32).contains(&id.len())
        && id.as_bytes()[0].is_ascii_lowercase()
        && id
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_')
}

fn parsed(text: String) -> Value {
    serde_json::from_str(&text).unwrap_or(Value::Null)
}

fn view(db: &Connection, actor: i64) -> Result<Value> {
    let mut statement = db
        .prepare(
            "SELECT id,info,installed,enabled,healthy,detail,updated FROM modules ORDER BY rowid",
        )
        .map_err(|_| ERR)?;
    let rows = statement
        .query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, bool>(2)?,
                r.get::<_, bool>(3)?,
                r.get::<_, bool>(4)?,
                r.get::<_, String>(5)?,
                r.get::<_, i64>(6)?,
            ))
        })
        .map_err(|_| ERR)?;
    let mut modules = Vec::new();
    let mut updated = 0;
    for row in rows {
        let (id, info, installed, enabled, healthy, detail, at) = row.map_err(|_| ERR)?;
        updated = updated.max(at);
        let mut entry = parsed(info);
        entry["id"] = json!(id);
        entry["installed"] = json!(installed);
        entry["enabled"] = json!(enabled);
        entry["healthy"] = json!(healthy);
        entry["detail"] = json!(detail);
        modules.push(entry);
    }
    let now: i64 = db
        .query_row("SELECT unixepoch()", [], |r| r.get(0))
        .map_err(|_| ERR)?;
    let state = if modules.is_empty() {
        "missing"
    } else if now - updated > 120 {
        "stale"
    } else {
        "ok"
    };
    let plan: Option<(i64, String, String)> = db
        .query_row(
            "SELECT id,state,result FROM module_plans WHERE actor=? ORDER BY id DESC LIMIT 1",
            [actor],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()
        .map_err(|_| ERR)?;
    Ok(json!({
        "modules": modules,
        "collector": {"state": state, "updated": updated},
        "plan": plan.map(|(id, state, result)| json!({"id": id, "state": state, "result": parsed(result)})),
    }))
}

pub async fn configure(
    State(state): State<Db>,
    h: HeaderMap,
    Json(input): Json<Request>,
) -> Result<Json<Value>> {
    let key = token(&h).map_err(|_| AUTH)?;
    tokio::task::spawn_blocking(move || {
        let mut guard = state.lock().map_err(|_| ERR)?;
        let db = guard.0.transaction().map_err(|_| ERR)?;
        let user = actor(&db, &key)?;
        allowed(user.role == "admin" && linux_enabled())?;
        match input.action.as_str() {
            "get" => {}
            "plan" => {
                let profile_ok = input
                    .profile
                    .as_deref()
                    .is_none_or(|p| matches!(p, "minimal" | "standard" | "full"));
                let server_ok = input
                    .web_server
                    .as_deref()
                    .is_none_or(|s| matches!(s, "nginx" | "openlitespeed"));
                let ids_ok = input.add.len() <= 16
                    && input.remove.len() <= 16
                    && input.add.iter().chain(&input.remove).all(|id| id_ok(id));
                if !profile_ok
                    || !server_ok
                    || !ids_ok
                    || (input.profile.is_none()
                        && input.web_server.is_none()
                        && input.add.is_empty()
                        && input.remove.is_empty())
                {
                    return Err(INVALID);
                }
                let waiting: bool = db
                    .query_row(
                        "SELECT EXISTS(SELECT 1 FROM module_plans WHERE actor=? AND state='queued')",
                        [user.id],
                        |r| r.get(0),
                    )
                    .map_err(|_| ERR)?;
                if waiting {
                    return Err((Code::CONFLICT, "Permintaan rencana sebelumnya belum dijawab agen."));
                }
                let request = json!({"profile": input.profile, "web_server": input.web_server, "add": input.add, "remove": input.remove});
                db.execute(
                    "INSERT INTO module_plans(actor,request) VALUES(?,?)",
                    params![user.id, request.to_string()],
                )
                .map_err(|_| ERR)?;
            }
            _ => return Err(INVALID),
        }
        let out = view(&db, user.id)?;
        db.commit().map_err(|_| ERR)?;
        if input.action != "get" {
            crate::log::event(
                "info",
                "security.modules",
                serde_json::json!({"actor": user.id, "action": input.action}),
            );
        }
        Ok(Json(out))
    })
    .await
    .map_err(|_| ERR)?
}
