//! Staging sites: an ordinary site (own domain, database, volume and quota) tied to one production site.
//! Only admins create them. The agent protects the staging domain with HTTP Basic auth and publishes
//! the staging commit to production on request (`promote`, see lab/siteops.py).
use super::*;

/// Small by default; the staging site is a normal site, so admins can resize it like any other.
const CPU: u32 = 50;
const RAM: u32 = 256;
const DISK: u32 = 1;
const TASKS: u32 = 64;
const USER: &str = "staging";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    /// The production site (or a staging site, for `get`).
    site: i64,
    /// `get`, `create` or `rotate`.
    action: String,
    /// `create` only. Default `staging.<production domain>`.
    domain: Option<String>,
}

fn password() -> String {
    use rand::RngCore;
    let mut bytes = [0u8; 16];
    OsRng.fill_bytes(&mut bytes);
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn view(db: &Connection, site: i64) -> Result<Value> {
    let production: Option<i64> = db
        .query_row(
            "SELECT production FROM stagings WHERE site=?",
            [site],
            |r| r.get(0),
        )
        .optional()
        .map_err(|_| ERR)?;
    if let Some(production) = production {
        let domain: String = db
            .query_row("SELECT domain FROM sites WHERE id=?", [production], |r| {
                r.get(0)
            })
            .map_err(|_| ERR)?;
        return Ok(
            json!({"role": "staging", "production": production, "productionDomain": domain}),
        );
    }
    let staging: Option<(i64, String, String, String, bool)> = db
        .query_row(
            "SELECT s.id,s.domain,coalesce(d.state,''),coalesce(d.message,''),st.password IS NOT NULL
             FROM stagings st JOIN sites s ON s.id=st.site LEFT JOIN deployments d ON d.site=s.id WHERE st.production=?",
            [site],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
        )
        .optional()
        .map_err(|_| ERR)?;
    Ok(match staging {
        None => json!({"role": "production", "staging": null}),
        Some((id, domain, state, message, auth_pending)) => json!({
            "role": "production",
            "staging": {"site": id, "domain": domain, "state": state, "message": message,
                        "user": USER, "authPending": auth_pending},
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
        let site = input.site;
        let exists = |sql: &str, id: i64| -> Result<bool> {
            db.query_row(sql, [id], |r| r.get(0)).map_err(|_| ERR)
        };
        allowed(exists(
            "SELECT EXISTS(SELECT 1 FROM deployments WHERE site=?)",
            site,
        )?)?;
        let mut shown = None;
        match input.action.as_str() {
            "get" => {}
            "create" => {
                // Staging of staging, a second staging, and a site on its way out are all refused.
                allowed(!exists(
                    "SELECT EXISTS(SELECT 1 FROM stagings WHERE site=?1 OR production=?1)",
                    site,
                )?)?;
                allowed(!exists(
                    "SELECT EXISTS(SELECT 1 FROM deletions WHERE site=?)",
                    site,
                )?)?;
                let (domain, owner, mode, php_version): (String, i64, String, String) = db
                    .query_row(
                        "SELECT s.domain,s.owner,s.mode,
                         coalesce((SELECT d.php_version FROM deployments d WHERE d.site=s.id),'8.3')
                         FROM sites s JOIN members m ON m.id=s.owner
                         WHERE s.id=? AND m.blocked=0",
                        [site],
                        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
                    )
                    .optional()
                    .map_err(|_| ERR)?
                    .ok_or(DENY)?;
                let name = input.domain.map_or_else(
                    || format!("staging.{domain}"),
                    |d| d.trim().to_ascii_lowercase(),
                );
                if !domain_ok(&name) || name == domain {
                    return Err(INVALID);
                }
                let id = insert_site(&db, &name, owner, &mode)?;
                db.execute(
                    "INSERT INTO deployments(site,cpu,ram,disk,tasks,php_version) VALUES(?,?,?,?,?,?)",
                    params![id, CPU, RAM, DISK, TASKS, php_version],
                )
                .map_err(conflict)?;
                let secret = password();
                db.execute(
                    "INSERT INTO stagings(site,production,password) VALUES(?,?,?)",
                    params![id, site, secret],
                )
                .map_err(conflict)?;
                finish_checks(&db)?;
                shown = Some(secret);
            }
            "rotate" => {
                let secret = password();
                let changed = db
                    .execute(
                        "UPDATE stagings SET password=?2 WHERE production=?1",
                        params![site, secret],
                    )
                    .map_err(|_| ERR)?;
                allowed(changed == 1)?;
                shown = Some(secret);
            }
            _ => return Err(INVALID),
        }
        let mut out = view(&db, site)?;
        if let Some(secret) = shown {
            out["password"] = json!(secret);
        }
        db.commit().map_err(|_| ERR)?;
        if input.action != "get" {
            crate::log::event(
                "info",
                "security.staging",
                serde_json::json!({"actor": user.id, "action": input.action, "site": site}),
            );
        }
        Ok(Json(out))
    })
    .await
    .map_err(|_| ERR)?
}
