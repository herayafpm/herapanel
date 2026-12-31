//! GitHub push webhooks: the public receiver (`POST /hook/<site>`) and the admin API that configures it.
//!
//! The receiver has no session and no `X-Hera` header, so everything rests on the HMAC signature. It only
//! queues a wanted deployment (`hook_pending`); the agent re-checks the site and does the work.
use super::*;
use axum::{body::Bytes, extract::Path};
use sha2::{Digest, Sha256};
use std::time::Instant;

/// Bad signatures per site and minute before the receiver stops answering.
const MAX_BAD: usize = 20;
/// Accepted deliveries per site and minute.
const MAX_PER_MINUTE: i64 = 30;
const KEEP_RUNS: i64 = 20;

pub(super) fn hmac_sha256(key: &[u8], msg: &[u8]) -> [u8; 32] {
    let mut block = [0u8; 64];
    if key.len() > 64 {
        block[..32].copy_from_slice(&Sha256::digest(key));
    } else {
        block[..key.len()].copy_from_slice(key);
    }
    let mut inner = Sha256::new();
    inner.update(block.map(|b| b ^ 0x36));
    inner.update(msg);
    let mut outer = Sha256::new();
    outer.update(block.map(|b| b ^ 0x5c));
    outer.update(inner.finalize());
    outer.finalize().into()
}

fn signature(key: &[u8], body: &[u8]) -> String {
    let mac = hmac_sha256(key, body);
    format!(
        "sha256={}",
        mac.iter().map(|b| format!("{b:02x}")).collect::<String>()
    )
}

/// Compares without stopping at the first difference.
fn same(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len() && a.iter().zip(b).fold(0u8, |d, (x, y)| d | (x ^ y)) == 0
}

pub(super) fn branch_ok(branch: &str) -> bool {
    (1..=91).contains(&branch.len())
        && branch.starts_with(|c: char| c.is_ascii_alphanumeric())
        && branch
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"._/-".contains(&c))
        && !branch.contains("..")
        && !branch.ends_with('/')
        && !branch.ends_with(".lock")
}

pub(super) fn repo_ok(repo: &str) -> bool {
    let part = |p: &str| {
        (1..=100).contains(&p.len())
            && p.bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c))
    };
    repo.split_once('/')
        .is_some_and(|(owner, name)| part(owner) && part(name))
}

fn sha_ok(s: &str) -> bool {
    s.len() == 40
        && s.bytes()
            .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
        && s.bytes().any(|c| c != b'0')
}

fn text<'a>(h: &'a HeaderMap, name: &str) -> Option<&'a str> {
    h.get(name).and_then(|v| v.to_str().ok())
}

fn note(db: &Connection, site: i64, commit: &str, outcome: &str, message: &str) -> Result<()> {
    db.execute(
        "INSERT INTO hook_runs(site,commit_id,outcome,message) VALUES (?1,?2,?3,?4)",
        params![site, commit, outcome, message],
    )
    .map_err(|_| ERR)?;
    db.execute(
        "DELETE FROM hook_runs WHERE site=?1 AND id NOT IN (SELECT id FROM hook_runs WHERE site=?1 ORDER BY id DESC LIMIT ?2)",
        params![site, KEEP_RUNS],
    )
    .map_err(|_| ERR)?;
    Ok(())
}

pub async fn receive(
    State(state): State<Db>,
    Path(site): Path<i64>,
    h: HeaderMap,
    body: Bytes,
) -> Result<(Code, Json<Value>)> {
    tokio::task::spawn_blocking(move || {
        let mut guard = state.lock().map_err(|_| ERR)?;
        let (db, failures) = &mut *guard;
        let key = format!("hook:{site}");
        failures.retain(|_, q| {
            q.retain(|t| t.elapsed().as_secs() < 60);
            !q.is_empty()
        });
        if failures.get(&key).is_some_and(|q| q.len() >= MAX_BAD) {
            return Err((Code::TOO_MANY_REQUESTS, "Terlalu banyak permintaan."));
        }
        let hook: Option<(String, String, String)> = db
            .query_row(
                "SELECT secret,repo,branch FROM hooks WHERE site=?1 AND enabled=1",
                [site],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )
            .optional()
            .map_err(|_| ERR)?;
        // Unknown and disabled sites do the same work and give the same answer as a bad signature.
        let secret = hook.as_ref().map_or("-", |h| h.0.as_str());
        let expected = signature(secret.as_bytes(), &body);
        let given = text(&h, "x-hub-signature-256").unwrap_or("").to_ascii_lowercase();
        if hook.is_none() || !same(expected.as_bytes(), given.as_bytes()) {
            if hook.is_some() {
                failures.entry(key).or_default().push_back(Instant::now());
            }
            return Err((Code::UNAUTHORIZED, "Tanda tangan tidak valid."));
        }
        let (_, repo, branch) = hook.unwrap();
        match text(&h, "x-github-event") {
            Some("ping") => return Ok((Code::OK, Json(json!({"pong": true})))),
            Some("push") => {}
            _ => return Ok((Code::ACCEPTED, Json(json!({"ignored": "event"})))),
        }
        let delivery = text(&h, "x-github-delivery").filter(|d| {
            (1..=64).contains(&d.len()) && d.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-')
        });
        let delivery = delivery.ok_or(INVALID)?;
        if !text(&h, "content-type").is_some_and(|t| t.starts_with("application/json")) {
            return Err(INVALID);
        }
        // The HMAC check above authenticated the exact body; only known fields of this generic
        // JSON value are read below, so no typed deserialization runs on unauthenticated input.
        let payload: Value = serde_json::from_slice(&body).map_err(|_| INVALID)?;
        db.execute(
            "DELETE FROM hook_deliveries WHERE received<unixepoch()-604800",
            [],
        )
        .map_err(|_| ERR)?;
        let recent: i64 = db
            .query_row(
                "SELECT count(*) FROM hook_deliveries WHERE site=?1 AND received>unixepoch()-60",
                [site],
                |r| r.get(0),
            )
            .map_err(|_| ERR)?;
        if recent >= MAX_PER_MINUTE {
            return Err((Code::TOO_MANY_REQUESTS, "Terlalu banyak permintaan."));
        }
        let fresh = db
            .execute(
                "INSERT OR IGNORE INTO hook_deliveries(delivery,site) VALUES (?1,?2)",
                params![delivery, site],
            )
            .map_err(|_| ERR)?;
        if fresh == 0 {
            return Ok((Code::OK, Json(json!({"duplicate": true}))));
        }
        let full_name = payload["repository"]["full_name"].as_str().unwrap_or("");
        let after = payload["after"].as_str().unwrap_or("");
        let on_branch = payload["ref"].as_str() == Some(&format!("refs/heads/{branch}"));
        if !on_branch || payload["deleted"].as_bool() == Some(true) || !sha_ok(after) {
            return Ok((Code::ACCEPTED, Json(json!({"ignored": "branch"}))));
        }
        if !full_name.eq_ignore_ascii_case(&repo) {
            note(db, site, after, "refused", "Repositori tidak cocok dengan pengaturan.")?;
            return Ok((Code::ACCEPTED, Json(json!({"ignored": "repository"}))));
        }
        db.execute(
            "INSERT INTO hook_pending(site,commit_id,delivery) VALUES (?1,?2,?3)
             ON CONFLICT(site) DO UPDATE SET commit_id=excluded.commit_id,delivery=excluded.delivery,received=unixepoch()",
            params![site, after, delivery],
        )
        .map_err(|_| ERR)?;
        db.execute(
            "UPDATE hook_runs SET outcome='superseded',message='Digantikan push yang lebih baru.' WHERE site=?1 AND outcome='queued'",
            [site],
        )
        .map_err(|_| ERR)?;
        note(db, site, after, "queued", "Menunggu agen.")?;
        Ok((Code::ACCEPTED, Json(json!({"queued": true}))))
    })
    .await
    .map_err(|_| ERR)?
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    site: i64,
    /// `get`, `save` or `rotate`.
    action: String,
    enabled: Option<bool>,
    repo: Option<String>,
    branch: Option<String>,
}

fn view(db: &Connection, site: i64) -> Result<Value> {
    let config: Option<(String, String, bool)> = db
        .query_row(
            "SELECT repo,branch,enabled FROM hooks WHERE site=?",
            [site],
            |r| Ok((r.get(0)?, r.get(1)?, r.get::<_, i64>(2)? == 1)),
        )
        .optional()
        .map_err(|_| ERR)?;
    let mut stmt = db
        .prepare("SELECT time,commit_id,outcome,message FROM hook_runs WHERE site=? ORDER BY id DESC LIMIT 20")
        .map_err(|_| ERR)?;
    let runs: Vec<Value> = stmt
        .query_map([site], |r| {
            Ok(
                json!({"time": r.get::<_, i64>(0)?, "commit": r.get::<_, String>(1)?,
                      "outcome": r.get::<_, String>(2)?, "message": r.get::<_, String>(3)?}),
            )
        })
        .map_err(|_| ERR)?
        .collect::<std::result::Result<_, _>>()
        .map_err(|_| ERR)?;
    let pending: Option<String> = db
        .query_row(
            "SELECT commit_id FROM hook_pending WHERE site=?",
            [site],
            |r| r.get(0),
        )
        .optional()
        .map_err(|_| ERR)?;
    Ok(json!({
        "configured": config.is_some(),
        "repo": config.as_ref().map(|c| c.0.clone()),
        "branch": config.as_ref().map(|c| c.1.clone()),
        "enabled": config.as_ref().is_some_and(|c| c.2),
        "path": format!("/hook/{site}"),
        "pending": pending,
        "runs": runs,
    }))
}

/// Anything queued under the old settings must not deploy under the new ones.
fn cancel(db: &Connection, site: i64) -> Result<()> {
    db.execute("DELETE FROM hook_pending WHERE site=?", [site])
        .map_err(|_| ERR)?;
    db.execute(
        "UPDATE hook_runs SET outcome='cancelled',message='Dibatalkan karena pengaturan berubah.' WHERE site=? AND outcome='queued'",
        [site],
    )
    .map_err(|_| ERR)?;
    Ok(())
}

fn new_secret() -> String {
    use rand::RngCore;
    let mut bytes = [0u8; 32];
    OsRng.fill_bytes(&mut bytes);
    bytes.iter().map(|b| format!("{b:02x}")).collect()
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
        allowed(user.role == "admin")?;
        let site = input.site;
        allowed(
            db.query_row(
                "SELECT 1 FROM deployments d WHERE d.site=?1 AND NOT EXISTS(SELECT 1 FROM deletions WHERE site=?1)",
                [site],
                |_| Ok(()),
            )
            .optional()
            .map_err(|_| ERR)?
            .is_some(),
        )?;
        let existing: Option<(String, String)> = db
            .query_row("SELECT repo,branch FROM hooks WHERE site=?", [site], |r| Ok((r.get(0)?, r.get(1)?)))
            .optional()
            .map_err(|_| ERR)?;
        let mut secret = None;
        match input.action.as_str() {
            "get" => {}
            "save" => {
                let repo = input.repo.or(existing.as_ref().map(|e| e.0.clone())).ok_or(INVALID)?;
                let branch = input.branch.or(existing.as_ref().map(|e| e.1.clone())).ok_or(INVALID)?;
                if !repo_ok(&repo) || !branch_ok(&branch) {
                    return Err(INVALID);
                }
                let enabled = input.enabled.unwrap_or(false);
                if existing.is_none() {
                    let fresh = new_secret();
                    db.execute(
                        "INSERT INTO hooks(site,secret,repo,branch,enabled) VALUES (?1,?2,?3,?4,?5)",
                        params![site, fresh, repo, branch, enabled],
                    )
                    .map_err(|_| ERR)?;
                    secret = Some(fresh);
                } else {
                    db.execute(
                        "UPDATE hooks SET repo=?2,branch=?3,enabled=?4 WHERE site=?1",
                        params![site, repo, branch, enabled],
                    )
                    .map_err(|_| ERR)?;
                }
                cancel(&db, site)?;
            }
            "rotate" => {
                allowed(existing.is_some())?;
                let fresh = new_secret();
                db.execute("UPDATE hooks SET secret=?2 WHERE site=?1", params![site, fresh])
                    .map_err(|_| ERR)?;
                cancel(&db, site)?;
                secret = Some(fresh);
            }
            _ => return Err(INVALID),
        }
        let mut out = view(&db, site)?;
        if let Some(s) = secret {
            out["secret"] = json!(s);
        }
        db.commit().map_err(|_| ERR)?;
        if input.action != "get" {
            crate::log::event(
                "info",
                "security.hook",
                serde_json::json!({"actor": user.id, "action": input.action, "site": site}),
            );
        }
        Ok(Json(out))
    })
    .await
    .map_err(|_| ERR)?
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hex(b: [u8; 32]) -> String {
        b.iter().map(|x| format!("{x:02x}")).collect()
    }

    #[test]
    fn hmac_matches_the_published_test_vectors() {
        // RFC 4231 test cases 1, 2 and 6 (a key longer than the block size).
        assert_eq!(
            hex(hmac_sha256(&[0x0b; 20], b"Hi There")),
            "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"
        );
        assert_eq!(
            hex(hmac_sha256(b"Jefe", b"what do ya want for nothing?")),
            "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
        );
        assert_eq!(
            hex(hmac_sha256(
                &[0xaa; 131],
                b"Test Using Larger Than Block-Size Key - Hash Key First"
            )),
            "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54"
        );
    }

    #[test]
    fn comparison_and_input_checks() {
        assert!(same(b"abc", b"abc"));
        assert!(!same(b"abc", b"abd"));
        assert!(!same(b"abc", b"ab"));
        assert!(branch_ok("main") && branch_ok("release/1.2") && branch_ok("a_b-c"));
        for bad in ["", "-x", "a..b", "a b", "a/", "x.lock", "a;b", "é"] {
            assert!(!branch_ok(bad), "{bad}");
        }
        assert!(repo_ok("owner/name") && repo_ok("a-b/c.d_e"));
        for bad in ["owner", "a/b/c", "/b", "a/", "a b/c", "a/b;"] {
            assert!(!repo_ok(bad), "{bad}");
        }
        assert!(sha_ok("0123456789abcdef0123456789abcdef01234567"));
        assert!(!sha_ok(&"0".repeat(40)));
        assert!(!sha_ok("ABCDEF0123456789abcdef0123456789abcdef01"));
        assert!(!sha_ok("abc"));
    }
}
