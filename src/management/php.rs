//! Multi-PHP runtime versions. Admins may disable an unused version so it is no longer offered to sites;
//! a version still used by a deployed site cannot be disabled. Keeps the panel-side switch in SQLite so the
//! agent and panel agree without a separate daemon.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    action: String,
    version: Option<String>,
    enabled: Option<bool>,
}

fn version_ok(value: &str) -> bool {
    (3..=16).contains(&value.len())
        && value.bytes().all(|b| b.is_ascii_digit() || b == b'.')
        && value.contains('.')
}

fn view(db: &Connection) -> Result<Value> {
    let mut statement = db
        .prepare(
            "SELECT p.version,p.enabled,
             (SELECT count(*) FROM deployments d WHERE d.php_version=p.version)
             FROM php_versions p ORDER BY p.version DESC",
        )
        .map_err(|_| ERR)?;
    let rows = statement
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, bool>(1)?,
                row.get::<_, i64>(2)?,
            ))
        })
        .map_err(|_| ERR)?;
    let mut versions = Vec::new();
    for row in rows {
        let (version, enabled, sites) = row.map_err(|_| ERR)?;
        versions.push(json!({"version": version, "enabled": enabled, "sites": sites}));
    }
    Ok(json!({"versions": versions}))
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
            "set" => {
                let version = input.version.ok_or(INVALID)?;
                let enabled = input.enabled.ok_or(INVALID)?;
                if !version_ok(&version) {
                    return Err(INVALID);
                }
                let current: Option<bool> = db
                    .query_row(
                        "SELECT enabled FROM php_versions WHERE version=?",
                        [&version],
                        |row| row.get(0),
                    )
                    .optional()
                    .map_err(|_| ERR)?;
                let current = current.ok_or(INVALID)?;
                if !enabled && current {
                    let sites: i64 = db
                        .query_row(
                            "SELECT count(*) FROM deployments WHERE php_version=?",
                            [&version],
                            |row| row.get(0),
                        )
                        .map_err(|_| ERR)?;
                    if sites > 0 {
                        return Err((
                            Code::CONFLICT,
                            "Masih ada situs yang memakai versi PHP ini.",
                        ));
                    }
                    let active: i64 = db
                        .query_row(
                            "SELECT count(*) FROM php_versions WHERE enabled=1",
                            [],
                            |row| row.get(0),
                        )
                        .map_err(|_| ERR)?;
                    if active <= 1 {
                        return Err((Code::CONFLICT, "Minimal satu versi PHP harus aktif."));
                    }
                }
                db.execute(
                    "UPDATE php_versions SET enabled=? WHERE version=?",
                    params![enabled, version],
                )
                .map_err(|_| ERR)?;
                crate::log::event(
                    "info",
                    "security.php_version",
                    json!({"actor": user.id, "version": version, "enabled": enabled}),
                );
            }
            _ => return Err(INVALID),
        }
        let out = view(&db)?;
        db.commit().map_err(|_| ERR)?;
        Ok(Json(out))
    })
    .await
    .map_err(|_| ERR)?
}
