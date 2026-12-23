//! Dedicated MariaDB per hosting account. Only admins change it. The panel records what is wanted; the agent
//! starts the instance, moves every database of the account with a dump, checks it, and then flips `actual`.
use super::*;

const DEFAULT_RAM: u32 = 256;
const MIN_RAM: u32 = 128;
const MAX_RAM: u32 = 2048;
/// Total RAM (MiB) all dedicated instances may be given together. `HERA_DB_BUDGET` overrides it.
const DEFAULT_BUDGET: u32 = 1024;

fn budget() -> u32 {
    std::env::var("HERA_DB_BUDGET")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(DEFAULT_BUDGET)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    /// The hosting account (user id) that owns the sites.
    owner: i64,
    /// `get`, `dedicate`, `shared` or `discard`.
    action: String,
    /// `dedicate` only: RAM in MiB for the instance.
    ram: Option<u32>,
}

type Row = (String, String, u32, String, String, Option<String>, bool);

fn view(db: &Connection, owner: i64) -> Result<Value> {
    let row: Option<Row> = db
        .query_row(
            "SELECT wanted,actual,ram,state,message,leftover,discard FROM dbmodes WHERE owner=?",
            [owner],
            |r| {
                Ok((
                    r.get(0)?,
                    r.get(1)?,
                    r.get(2)?,
                    r.get(3)?,
                    r.get(4)?,
                    r.get(5)?,
                    r.get(6)?,
                ))
            },
        )
        .optional()
        .map_err(|_| ERR)?;
    let used: u32 = db
        .query_row(
            "SELECT coalesce(sum(ram),0) FROM dbmodes WHERE wanted='Dedicated'",
            [],
            |r| r.get(0),
        )
        .map_err(|_| ERR)?;
    let budget = json!({"budget": budget(), "reserved": used});
    Ok(match row {
        None => json!({"mode": "Shared", "wanted": "Shared", "state": "idle", "budget": budget}),
        Some((wanted, actual, ram, state, message, leftover, discard)) => json!({
            "mode": actual, "wanted": wanted, "ram": ram, "state": state, "message": message,
            "leftover": leftover, "discarding": discard, "budget": budget,
        }),
    })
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
        let owner = input.owner;
        // Only an account that exists, and is not one of the staff-only roles without sites, can have an instance.
        let known: bool = db
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM members WHERE id=? AND role<>'admin')",
                [owner],
                |r| r.get(0),
            )
            .map_err(|_| ERR)?;
        allowed(known)?;
        let current: Option<(String, String, String, Option<String>)> = db
            .query_row(
                "SELECT wanted,actual,state,leftover FROM dbmodes WHERE owner=?",
                [owner],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
            )
            .optional()
            .map_err(|_| ERR)?;
        let busy = (Code::CONFLICT, "Pemindahan database sedang berjalan. Tunggu sampai selesai.");
        if let Some((_, _, state, _)) = &current {
            if state == "running" && input.action != "get" {
                return Err(busy);
            }
        }
        match input.action.as_str() {
            "get" => {}
            "dedicate" => {
                let ram = input.ram.unwrap_or(DEFAULT_RAM);
                if !(MIN_RAM..=MAX_RAM).contains(&ram) {
                    return Err(INVALID);
                }
                match current {
                    Some((wanted, actual, _, _)) if wanted == "Dedicated" && actual == "Dedicated" => {
                        return Err((Code::CONFLICT, "Akun ini sudah memakai database khusus."));
                    }
                    Some(_) => {
                        // A failed attempt, a return to Shared that is still waiting, or an old copy: ask again.
                        db.execute(
                            "UPDATE dbmodes SET wanted='Dedicated',state='idle',message='',
                             ram=CASE WHEN actual='Dedicated' THEN ram ELSE ?2 END WHERE owner=?1",
                            params![owner, ram],
                        )
                        .map_err(|_| ERR)?;
                    }
                    None => {
                        db.execute(
                            "INSERT INTO dbmodes(owner,wanted,actual,ram) VALUES(?,'Dedicated','Shared',?)",
                            params![owner, ram],
                        )
                        .map_err(|_| ERR)?;
                    }
                }
                let reserved: u32 = db
                    .query_row(
                        "SELECT coalesce(sum(ram),0) FROM dbmodes WHERE wanted='Dedicated'",
                        [],
                        |r| r.get(0),
                    )
                    .map_err(|_| ERR)?;
                if reserved > budget() {
                    return Err((Code::CONFLICT, "Anggaran RAM database khusus server terlampaui."));
                }
            }
            "shared" => {
                let (wanted, actual, _, leftover) = current.ok_or(DENY)?;
                allowed(wanted == "Dedicated" || actual == "Dedicated")?;
                if actual == "Shared" && leftover.is_none() {
                    // The move never started: just withdraw the request.
                    db.execute("DELETE FROM dbmodes WHERE owner=?", [owner])
                        .map_err(|_| ERR)?;
                } else {
                    db.execute(
                        "UPDATE dbmodes SET wanted='Shared',state='idle',message='' WHERE owner=?",
                        [owner],
                    )
                    .map_err(|_| ERR)?;
                }
            }
            "discard" => {
                let (_, _, _, leftover) = current.ok_or(DENY)?;
                allowed(leftover.is_some())?;
                db.execute("UPDATE dbmodes SET discard=1,state='idle',message='' WHERE owner=?", [owner])
                    .map_err(|_| ERR)?;
            }
            _ => return Err(INVALID),
        }
        let out = view(&db, owner)?;
        db.commit().map_err(|_| ERR)?;
        if input.action != "get" {
            crate::log::event(
                "info",
                "security.database",
                serde_json::json!({"actor": user.id, "action": input.action, "owner": owner}),
            );
        }
        Ok(Json(out))
    })
    .await
    .map_err(|_| ERR)?
}
