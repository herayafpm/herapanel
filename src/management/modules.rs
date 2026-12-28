//! Module Manager. Admins see which modules are installed and healthy and ask for a plan; the agent computes it
//! from the same catalog the installer uses. The panel never changes the server: the plan comes with the command an
//! admin runs on the server to apply it.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    /// `get`, `plan`, `apply` or `migrate`.
    action: String,
    #[serde(default)]
    profile: Option<String>,
    #[serde(default)]
    web_server: Option<String>,
    #[serde(default)]
    add: Vec<String>,
    #[serde(default)]
    remove: Vec<String>,
    #[serde(default)]
    plan_id: Option<i64>,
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

fn current_web_server(db: &Connection) -> Result<Option<&'static str>> {
    let openlitespeed: bool = db
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM modules WHERE id='openlitespeed' AND enabled=1)",
            [],
            |r| r.get(0),
        )
        .map_err(|_| ERR)?;
    if openlitespeed {
        return Ok(Some("openlitespeed"));
    }
    let nginx: bool = db
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM modules WHERE id='webserver' AND enabled=1)",
            [],
            |r| r.get(0),
        )
        .map_err(|_| ERR)?;
    Ok(if nginx { Some("nginx") } else { None })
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
    let action: Option<Value> = db
        .query_row(
            "SELECT id,state,result FROM module_actions WHERE actor=? ORDER BY id DESC LIMIT 1",
            [actor],
            |r| {
                let state: String = r.get(1)?;
                let result: String = r.get(2)?;
                Ok(json!({"id": r.get::<_, i64>(0)?, "state": state, "result": parsed(result)}))
            },
        )
        .optional()
        .map_err(|_| ERR)?;
    let migration: Option<Value> = db
        .query_row(
            "SELECT id,target,state,result FROM module_migrations WHERE actor=? ORDER BY id DESC LIMIT 1",
            [actor],
            |r| {
                let state: String = r.get(2)?;
                let result: String = r.get(3)?;
                Ok(json!({"id": r.get::<_, i64>(0)?, "target": r.get::<_, String>(1)?,
                          "state": state, "result": parsed(result)}))
            },
        )
        .optional()
        .map_err(|_| ERR)?;
    Ok(json!({
        "modules": modules,
        "collector": {"state": state, "updated": updated},
        "plan": plan.map(|(id, state, result)| json!({"id": id, "state": state, "result": parsed(result)})),
        "action": action,
        "migration": migration,
        "web_server": current_web_server(db)?,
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
                    || input.plan_id.is_some()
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
            "apply" => {
                if input.profile.is_some()
                    || input.web_server.is_some()
                    || !input.add.is_empty()
                    || !input.remove.is_empty()
                {
                    return Err(INVALID);
                }
                let plan_id = input.plan_id.ok_or(INVALID)?;
                let row: Option<(String, String)> = db
                    .query_row(
                        "SELECT request,result FROM module_plans WHERE id=? AND actor=? AND state='done'",
                        params![plan_id, user.id],
                        |r| Ok((r.get(0)?, r.get(1)?)),
                    )
                    .optional()
                    .map_err(|_| ERR)?;
                let (request, result) = row.ok_or(INVALID)?;
                let result_value: Value = serde_json::from_str(&result).map_err(|_| INVALID)?;
                let has_steps = result_value["ok"] == true
                    && result_value["steps"]
                        .as_array()
                        .is_some_and(|steps| !steps.is_empty());
                if !has_steps {
                    return Err(INVALID);
                }
                let busy: bool = db
                    .query_row(
                        "SELECT EXISTS(SELECT 1 FROM module_actions WHERE state IN ('queued','running'))
                             OR EXISTS(SELECT 1 FROM module_migrations WHERE state IN ('queued','running'))",
                        [],
                        |r| r.get(0),
                    )
                    .map_err(|_| ERR)?;
                if busy {
                    return Err((Code::CONFLICT, "Penerapan modul atau migrasi lain masih berjalan."));
                }
                db.execute(
                    "INSERT INTO module_actions(actor,plan_id,request) VALUES(?,?,?)",
                    params![user.id, plan_id, request],
                )
                .map_err(|_| ERR)?;
            }
            "migrate" => {
                let target = input.web_server.as_deref().ok_or(INVALID)?;
                if !matches!(target, "nginx" | "openlitespeed")
                    || input.profile.is_some()
                    || !input.add.is_empty()
                    || !input.remove.is_empty()
                    || input.plan_id.is_some()
                {
                    return Err(INVALID);
                }
                let busy: bool = db
                    .query_row(
                        "SELECT EXISTS(SELECT 1 FROM module_actions WHERE state IN ('queued','running'))
                             OR EXISTS(SELECT 1 FROM module_migrations WHERE state IN ('queued','running'))",
                        [],
                        |r| r.get(0),
                    )
                    .map_err(|_| ERR)?;
                if busy {
                    return Err((Code::CONFLICT, "Penerapan modul atau migrasi lain masih berjalan."));
                }
                if current_web_server(&db)? == Some(target) {
                    return Err((Code::CONFLICT, "Web server sudah memakai pilihan tersebut."));
                }
                db.execute(
                    "INSERT INTO module_migrations(actor,target) VALUES(?,?)",
                    params![user.id, target],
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
