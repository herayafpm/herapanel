use crate::web::{token, Db};
use argon2::{password_hash::SaltString, Argon2, PasswordHasher};
use axum::{
    extract::State,
    http::{HeaderMap, StatusCode as Code},
    Json,
};
use rand::rngs::OsRng;
use rusqlite::{params, Connection, OptionalExtension};
use serde::Deserialize;
use serde_json::{json, Value};

type Error = (Code, &'static str);
type Result<T> = std::result::Result<T, Error>;
const INVALID: Error = (Code::BAD_REQUEST, "Periksa isian formulir.");
const DENY: Error = (Code::FORBIDDEN, "Akses tidak diizinkan.");
const AUTH: Error = (Code::UNAUTHORIZED, "Sesi berakhir.");
const ERR: Error = (Code::INTERNAL_SERVER_ERROR, "Kesalahan database.");
fn conflict(e: rusqlite::Error) -> Error {
    if e.sqlite_error_code() == Some(rusqlite::ErrorCode::ConstraintViolation) {
        (
            Code::CONFLICT,
            "Nama atau domain sudah digunakan, atau data masih terhubung.",
        )
    } else {
        ERR
    }
}
struct Actor {
    id: i64,
    name: String,
    role: String,
}
fn actor(db: &Connection, key: &str) -> Result<Actor> {
    db.query_row("SELECT a.id,a.name,a.role FROM actors a JOIN sessions s ON a.id=s.user_id WHERE s.digest=? AND s.expires>strftime('%s','now')",[key],|r|Ok(Actor{id:r.get(0)?,name:r.get(1)?,role:r.get(2)?})).optional().map_err(|_|ERR)?.ok_or(AUTH)
}
fn rows(db: &Connection, sql: &str, a: &Actor) -> Result<Vec<Value>> {
    let mut stmt = db.prepare(sql).map_err(|_| ERR)?;
    let rows = stmt
        .query_map(params![a.role, a.id], |r| r.get::<_, String>(0))
        .map_err(|_| ERR)?;
    rows.map(|r| serde_json::from_str(&r.map_err(|_| ERR)?).map_err(|_| ERR))
        .collect()
}
fn linux_enabled() -> bool {
    cfg!(target_os = "linux") && std::env::var("HERA_PROVISION").as_deref() == Ok("1")
}
fn dashboard(db: &Connection, a: &Actor) -> Result<Json<Value>> {
    let sites=rows(db,"SELECT json_object('id',s.id,'domain',s.domain,'owner',m.name,'ownerId',m.id,'app',s.app,'mode',s.mode,'paused',p.site IS NOT NULL,'blocked',m.blocked,'state',d.state,'detail',d.message,'cpu',d.cpu,'ram',d.ram,'tasks',d.tasks,'volume',d.disk)
 FROM sites s JOIN members m ON s.owner=m.id LEFT JOIN paused p ON s.id=p.site LEFT JOIN deployments d ON d.site=s.id
 WHERE ?1='admin' OR m.parent=?2 OR m.id=?2 ORDER BY s.id",a)?;
    let accounts=rows(db,"SELECT json_object('id',m.id,'name',m.name,'role',m.role,'manager',m.manager,'plan',m.plan,'package',m.package,'slots',m.slots,'disk',m.disk,'used',m.used,'suspended',m.suspended,'blocked',m.blocked)
 FROM members m WHERE ?1='admin' OR m.parent=?2 OR m.id=?2 ORDER BY m.id",a)?;
    let plans=rows(db,"SELECT json_object('id',p.id,'name',p.name,'manager',p.manager,'by',u.name,'slots',p.slots,'disk',p.disk,'used',(SELECT count(*) FROM subscriptions WHERE plan=p.id))
 FROM plans p JOIN users u ON u.id=p.manager WHERE ?1='admin' OR p.manager=?2 ORDER BY p.id",a)?;
    Ok(Json(
        json!({"linux":linux_enabled(),"id":a.id,"name":a.name,"role":a.role,"sites":sites,"accounts":accounts,"plans":plans}),
    ))
}
pub async fn me(State(state): State<Db>, h: HeaderMap) -> Result<Json<Value>> {
    let key = token(&h).map_err(|_| AUTH)?;
    tokio::task::spawn_blocking(move || {
        let guard = state.lock().map_err(|_| ERR)?;
        dashboard(&guard.0, &actor(&guard.0, &key)?)
    })
    .await
    .map_err(|_| ERR)?
}

#[derive(Deserialize)]
#[serde(tag = "action", deny_unknown_fields)]
pub enum Change {
    Plan {
        id: Option<i64>,
        name: String,
        slots: u32,
        disk: u32,
    },
    Account {
        id: Option<i64>,
        name: String,
        plan: i64,
        role: String,
        password: Option<String>,
    },
    Site {
        id: Option<i64>,
        domain: String,
        owner: i64,
        app: String,
        mode: String,
    },
    Deploy {
        id: i64,
        cpu: u32,
        ram: u32,
        disk: u32,
        tasks: u32,
    },
    Suspend {
        id: i64,
        value: bool,
    },
    Pause {
        id: i64,
        value: bool,
    },
    Delete {
        kind: String,
        id: i64,
    },
}
fn allowed(b: bool) -> Result<()> {
    if b {
        Ok(())
    } else {
        Err(DENY)
    }
}
fn domain_ok(domain: &str) -> bool {
    domain.len() <= 253
        && domain.contains('.')
        && domain.split('.').all(|s| {
            (1..=63).contains(&s.len())
                && !s.starts_with('-')
                && !s.ends_with('-')
                && s.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-')
        })
        && domain
            .rsplit('.')
            .next()
            .unwrap()
            .bytes()
            .any(|b| b.is_ascii_alphabetic())
}
fn apply(db: &Connection, a: &Actor, c: Change, digest: Option<String>) -> Result<()> {
    let admin = a.role == "admin";
    let staff = admin || a.role == "reseller";
    let check = |sql: &str, id: i64| -> Result<()> {
        allowed(
            db.query_row(sql, params![id, a.id, admin], |_| Ok(()))
                .optional()
                .map_err(|_| ERR)?
                .is_some(),
        )
    };
    let account = |id| {
        check(
            "SELECT 1 FROM members WHERE id=?1 AND (parent=?2 OR ?3)",
            id,
        )
    };
    let plan = |id| check("SELECT 1 FROM plans WHERE id=?1 AND (manager=?2 OR ?3)", id);
    let site = |id| {
        check("SELECT 1 FROM sites s JOIN members m ON m.id=s.owner WHERE s.id=?1 AND (m.id=?2 OR m.parent=?2 OR ?3)",id)
    };
    match c {
        Change::Plan {
            id,
            name,
            slots,
            disk,
        } => {
            allowed(staff)?;
            let name = name.trim();
            if !(1..=48).contains(&name.len())
                || !(1..=100000).contains(&slots)
                || !(1..=1000000).contains(&disk)
            {
                return Err(INVALID);
            }
            if let Some(id) = id {
                plan(id)?;
                db.execute(
                    "UPDATE plans SET name=?,slots=?,disk=? WHERE id=?",
                    params![name, slots, disk, id],
                )
                .map_err(conflict)?;
            } else {
                db.execute(
                    "INSERT INTO plans(manager,name,slots,disk) VALUES(?,?,?,?)",
                    params![a.id, name, slots, disk],
                )
                .map_err(conflict)?;
            }
        }
        Change::Account {
            id,
            name,
            plan: pid,
            role,
            ..
        } => {
            allowed(staff && (role == "customer" || admin && role == "reseller"))?;
            plan(pid)?;
            let manager: i64 = db
                .query_row("SELECT manager FROM plans WHERE id=?", [pid], |r| r.get(0))
                .map_err(|_| DENY)?;
            if !(3..=24).contains(&name.len())
                || !name
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
            {
                return Err(INVALID);
            }
            if let Some(id) = id {
                account(id)?;
                allowed(
                    db.query_row(
                        "SELECT 1 FROM members WHERE id=? AND role=? AND manager=?",
                        params![id, role, manager],
                        |_| Ok(()),
                    )
                    .is_ok(),
                )?;
                db.execute(
                    "UPDATE users SET name=?,digest=coalesce(?,digest) WHERE id=?",
                    params![name, digest, id],
                )
                .map_err(conflict)?;
                db.execute(
                    "UPDATE subscriptions SET plan=? WHERE uid=?",
                    params![pid, id],
                )
                .map_err(conflict)?;
                if digest.is_some() {
                    db.execute("DELETE FROM sessions WHERE user_id=?", [id])
                        .map_err(|_| ERR)?;
                }
            } else {
                allowed(manager == a.id)?;
                db.execute(
                    "INSERT INTO users(name,role,parent,digest) VALUES(?,?,?,?)",
                    params![name, role, (!admin).then_some(a.id), digest.ok_or(INVALID)?],
                )
                .map_err(conflict)?;
                db.execute(
                    "INSERT INTO subscriptions(uid,plan) VALUES(?,?)",
                    params![db.last_insert_rowid(), pid],
                )
                .map_err(conflict)?;
            }
        }
        Change::Suspend { id, value } => {
            allowed(staff)?;
            account(id)?;
            db.execute(
                "UPDATE subscriptions SET suspended=? WHERE uid=?",
                params![value, id],
            )
            .map_err(conflict)?;
            if value {
                db.execute("DELETE FROM sessions WHERE user_id=?1 OR user_id IN (SELECT id FROM users WHERE parent=?1)",[id]).map_err(|_|ERR)?;
            }
        }
        Change::Site {
            id,
            domain,
            owner,
            app,
            mode,
        } => {
            let domain = domain.trim().to_ascii_lowercase();
            if !domain_ok(&domain)
                || !matches!(app.as_str(), "PHP" | "WordPress" | "Laravel")
                || !matches!(mode.as_str(), "Native" | "Container")
            {
                return Err(INVALID);
            }
            check("SELECT 1 FROM members WHERE id=?1 AND role='customer' AND blocked=0 AND (id=?2 OR parent=?2 OR ?3)",owner)?;
            if let Some(id) = id {
                site(id)?;
                let (old_owner, old_mode): (i64, String) = db
                    .query_row("SELECT owner,mode FROM sites WHERE id=?", [id], |r| {
                        Ok((r.get(0)?, r.get(1)?))
                    })
                    .map_err(|_| ERR)?;
                allowed(old_owner == owner && (admin || mode == old_mode))?;
                db.execute(
                    "UPDATE sites SET domain=?,app=?,mode=? WHERE id=?",
                    params![domain, app, mode, id],
                )
                .map_err(conflict)?;
            } else {
                allowed(admin || mode == "Container")?;
                db.execute(
                    "INSERT INTO sites(domain,owner,app,mode) VALUES(?,?,?,?)",
                    params![domain, owner, app, mode],
                )
                .map_err(conflict)?;
            }
        }
        Change::Deploy {
            id,
            cpu,
            ram,
            disk,
            tasks,
        } => {
            allowed(admin && linux_enabled())?;
            check("SELECT 1 FROM sites s JOIN members m ON s.owner=m.id WHERE s.id=?1 AND m.blocked=0 AND ?3 AND ?2>0 AND NOT EXISTS (SELECT 1 FROM paused WHERE site=s.id)",id)?;
            if !(10..=200).contains(&cpu)
                || !(256..=2048).contains(&ram)
                || !(1..=10).contains(&disk)
                || !(32..=512).contains(&tasks)
            {
                return Err(INVALID);
            }
            let changed=db.execute("INSERT INTO deployments(site,cpu,ram,disk,tasks) VALUES(?,?,?,?,?)
              ON CONFLICT(site) DO UPDATE SET cpu=excluded.cpu,ram=excluded.ram,tasks=excluded.tasks,
              state='queued',generation=generation+1,message=''
              WHERE disk=excluded.disk AND state IN ('ready','failed','stopped')",params![id,cpu,ram,disk,tasks]).map_err(conflict)?;
            if changed == 0 {
                return Err((
                    Code::CONFLICT,
                    "Volume tetap atau provisioning masih berjalan.",
                ));
            }
        }
        Change::Pause { id, value } => {
            site(id)?;
            allowed(staff)?;
            db.execute(
                if value {
                    "INSERT OR IGNORE INTO paused VALUES(?)"
                } else {
                    "DELETE FROM paused WHERE site=?"
                },
                [id],
            )
            .map_err(conflict)?;
        }
        Change::Delete { kind, id } => {
            let sql = match kind.as_str() {
                "plan" => {
                    allowed(staff)?;
                    plan(id)?;
                    "DELETE FROM plans WHERE id=?"
                }
                "account" => {
                    allowed(staff)?;
                    account(id)?;
                    "DELETE FROM users WHERE id=?"
                }
                "site" => {
                    site(id)?;
                    "DELETE FROM sites WHERE id=?"
                }
                _ => return Err(INVALID),
            };
            db.execute(sql, [id]).map_err(conflict)?;
        }
    }
    let exceeds:bool=db.query_row("SELECT EXISTS(SELECT 1 FROM members m WHERE m.disk < (SELECT coalesce(sum(d.disk),0) FROM deployments d JOIN sites s ON d.site=s.id WHERE s.owner=m.id)) OR (SELECT coalesce(sum(ram),0) FROM deployments)>4096",[],|r|r.get(0)).map_err(|_|ERR)?;
    if exceeds || disk_exceeded(db)? {
        return Err((
            Code::CONFLICT,
            "Alokasi disk paket atau anggaran 4096 MiB server terlampaui.",
        ));
    }
    let over:bool=db.query_row("SELECT EXISTS(SELECT 1 FROM members m WHERE used>slots OR (role='reseller' AND (slots<(SELECT coalesce(sum(slots),0) FROM members WHERE parent=m.id) OR disk<(SELECT coalesce(sum(disk),0) FROM members WHERE parent=m.id))))",[],|r|r.get(0)).map_err(|_|ERR)?;
    if over {
        return Err((
            Code::CONFLICT,
            "Kuota situs atau alokasi paket reseller terlampaui.",
        ));
    }
    Ok(())
}
pub async fn manage(
    State(state): State<Db>,
    h: HeaderMap,
    Json(c): Json<Change>,
) -> Result<Json<Value>> {
    let key = token(&h).map_err(|_| AUTH)?;
    tokio::task::spawn_blocking(move || {
        let mut digest = None;
        if let Change::Account {
            password: Some(pw), ..
        } = &c
        {
            allowed(actor(&state.lock().map_err(|_| ERR)?.0, &key)?.role != "customer")?;
            if !(12..=128).contains(&pw.len()) {
                return Err(INVALID);
            }
            digest = Some(
                Argon2::default()
                    .hash_password(pw.as_bytes(), &SaltString::generate(&mut OsRng))
                    .map_err(|_| ERR)?
                    .to_string(),
            );
        }
        let mut guard = state.lock().map_err(|_| ERR)?;
        let tx = guard.0.transaction().map_err(|_| ERR)?;
        let a = actor(&tx, &key)?;
        apply(&tx, &a, c, digest)?;
        let result = dashboard(&tx, &a)?;
        tx.commit().map_err(|_| ERR)?;
        Ok(result)
    })
    .await
    .map_err(|_| ERR)?
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Operation {
    site: i64,
    kind: String,
    job: Option<i64>,
    #[serde(default)]
    payload: Value,
}

pub async fn operations(
    State(state): State<Db>,
    h: HeaderMap,
    Json(input): Json<Operation>,
) -> Result<Json<Value>> {
    let key = token(&h).map_err(|_| AUTH)?;
    tokio::task::spawn_blocking(move || {
        let mut guard = state.lock().map_err(|_| ERR)?;
        let db = guard.0.transaction().map_err(|_| ERR)?;
        let user = actor(&db, &key)?;
        allowed(linux_enabled() && user.role=="admin")?;
        let site=input.site;
        let gen:i64=db.query_row("SELECT d.generation FROM deployments d JOIN sites s ON s.id=d.site JOIN members m ON m.id=s.owner WHERE d.site=? AND d.state='ready' AND NOT m.blocked AND NOT EXISTS(SELECT 1 FROM paused WHERE site=d.site)",[site],|r|r.get(0)).optional().map_err(|_|ERR)?.ok_or(DENY)?;
        if let Some(job)=input.job {
            let (status,data):(String,String)=db.query_row("SELECT state,result FROM operations WHERE id=? AND site=? AND actor=? AND session=?",params![job,site,user.id,key],|r|Ok((r.get(0)?,r.get(1)?))).optional().map_err(|_|ERR)?.ok_or(DENY)?;
            return Ok(Json(json!({"state":status,"result":serde_json::from_str::<Value>(&data).map_err(|_|ERR)?})));
        }
        if !matches!(input.kind.as_str(),"info"|"list"|"read"|"write"|"mkdir"|"upload_start"|"upload_chunk"|"upload_finish"|"upload_cancel"|"schedule"|"git"|"publish"|"rollback"|"backup"|"copy"|"restore"|"restore_file"|"resize"|"dns"|"https") || !input.payload.is_object() {return Err(INVALID);}
        let mut disk=0;
        if input.kind=="resize" {
            disk=input.payload["size"].as_i64().ok_or(INVALID)?;
            let ok:bool=db.query_row("SELECT ?2 BETWEEN d.disk+1 AND 10 FROM deployments d WHERE d.site=?1",params![site,disk],|r|r.get(0)).map_err(|_|ERR)?;
            if !ok {return Err(INVALID);}
        }
        db.execute("DELETE FROM operations WHERE created<unixepoch()-900 AND state IN ('done','error')",[]).map_err(|_|ERR)?;
        db.execute("INSERT INTO operations(site,actor,session,generation,kind,payload,requested_disk) VALUES(?,?,?,?,?,?,?)",params![site,user.id,key,gen,input.kind,input.payload.to_string(),disk]).map_err(|_|(Code::CONFLICT,"Masih ada pekerjaan untuk situs ini."))?;
        if disk>0 && disk_exceeded(&db)? {return Err((Code::CONFLICT,"Alokasi disk paket terlampaui."));}
        let job=db.last_insert_rowid();
        db.commit().map_err(|_|ERR)?;
        Ok(Json(json!({"job":job})))
    }).await.map_err(|_|ERR)?
}

fn disk_exceeded(db: &Connection) -> Result<bool> {
    db.query_row("SELECT EXISTS(SELECT 1 FROM members m WHERE m.disk < (SELECT coalesce(sum(max(d.disk,coalesce(o.requested_disk,0))),0) FROM deployments d JOIN sites s ON d.site=s.id LEFT JOIN operations o ON o.site=d.site AND o.state IN ('queued','running') WHERE s.owner=m.id))",[],|r|r.get(0)).map_err(|_|ERR)
}
