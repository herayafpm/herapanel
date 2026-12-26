//! Admin controls for the panel state backup timer and manual trigger. The panel only queues a validated
//! request in SQLite; the root agent (`lab/agent.py`) executes it and writes the result back.
use super::*;
use rusqlite::TransactionBehavior;
use std::path::PathBuf;

const DEFAULT_AT: &str = "02:30";
const DEFAULT_DELAY: u32 = 5;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    action: String,
    at: Option<String>,
    delay_minutes: Option<i64>,
}

fn parse_at(value: &str) -> Option<String> {
    let (hour, minute) = value.split_once(':')?;
    if hour.is_empty() || hour.len() > 2 || minute.len() != 2 {
        return None;
    }
    if !hour.bytes().all(|b| b.is_ascii_digit()) || !minute.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let hour: u8 = hour.parse().ok()?;
    let minute: u8 = minute.parse().ok()?;
    if hour > 23 || minute > 59 {
        return None;
    }
    Some(format!("{hour:02}:{minute:02}"))
}

fn enqueue(db: &Connection, actor: &Actor, input: &Request) -> Result<Value> {
    allowed(actor.role == "admin")?;
    let (action, at, delay) = match input.action.as_str() {
        "trigger" => {
            if input.at.is_some() || input.delay_minutes.is_some() {
                return Err(INVALID);
            }
            ("trigger", None, None)
        }
        "schedule" => {
            let at = input.at.as_deref().and_then(parse_at);
            let delay = input.delay_minutes.filter(|value| (0..=60).contains(value));
            if at.is_none() || delay.is_none() {
                return Err(INVALID);
            }
            ("schedule", at, delay)
        }
        "reset" => {
            if input.at.is_some() || input.delay_minutes.is_some() {
                return Err(INVALID);
            }
            ("reset", None, None)
        }
        _ => return Err(INVALID),
    };
    let busy: bool = db
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM backup_controls WHERE state IN ('queued','running'))",
            [],
            |r| r.get(0),
        )
        .map_err(|e| db_error("backup.busy", e))?;
    if busy {
        return Err((Code::CONFLICT, "Permintaan backup lain masih diproses."));
    }
    db.execute(
        "INSERT INTO backup_controls(actor,action,at,delay_minutes) VALUES(?,?,?,?)",
        params![actor.id, action, at, delay],
    )
    .map_err(|e| db_error("backup.insert", e))?;
    Ok(json!({"ok": true, "state": "queued", "action": action}))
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
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|e| db_error("backup.transaction", e))?;
        let user = actor(&tx, &key)?;
        let out = enqueue(&tx, &user, &input)?;
        tx.commit().map_err(|e| db_error("backup.commit", e))?;
        crate::log::event(
            "info",
            "security.management",
            json!({"action": "backup_control", "kind": "backup", "actor": user.id,
                   "request": out["action"]}),
        );
        Ok(Json(out))
    })
    .await
    .map_err(|_| ERR)?
}

fn timer_dropin_path() -> PathBuf {
    std::env::var_os("HERA_BACKUP_TIMER_DROPIN")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            PathBuf::from("/etc/systemd/system/hera-state-backup.timer.d/10-schedule.conf")
        })
}

fn parse_schedule(raw: &str) -> (String, u32) {
    let mut at = DEFAULT_AT.to_string();
    let mut delay = DEFAULT_DELAY;
    for line in raw.lines() {
        let line = line.trim();
        if let Some(value) = line.strip_prefix("OnCalendar=") {
            let parts: Vec<&str> = value.split_whitespace().collect();
            if parts.len() >= 2 && parts[0] == "*-*-*" {
                if let Some(time) = parts[1].strip_suffix(":00").and_then(parse_at) {
                    at = time;
                }
            }
        } else if let Some(value) = line.strip_prefix("RandomizedDelaySec=") {
            if let Some(parsed) = value
                .strip_suffix('m')
                .and_then(|v| v.parse::<u32>().ok())
                .filter(|v| *v <= 60)
            {
                delay = parsed;
            }
        }
    }
    (at, delay)
}

pub(super) fn schedule_view() -> Value {
    let raw = std::fs::read_to_string(timer_dropin_path()).unwrap_or_default();
    let (at, delay_minutes) = parse_schedule(&raw);
    json!({"at": at, "delay_minutes": delay_minutes})
}

pub(super) fn control_view(db: &Connection) -> Value {
    let request: Option<Value> = db
        .query_row(
            "SELECT action,state,coalesce(at,''),coalesce(delay_minutes,-1),message,created,updated
             FROM backup_controls ORDER BY id DESC LIMIT 1",
            [],
            |r| {
                let action: String = r.get(0)?;
                let state: String = r.get(1)?;
                let at: String = r.get(2)?;
                let delay: i64 = r.get(3)?;
                let message: String = r.get(4)?;
                let created: i64 = r.get(5)?;
                let updated: i64 = r.get(6)?;
                Ok(json!({
                    "action": action,
                    "state": state,
                    "at": if at.is_empty() { Value::Null } else { json!(at) },
                    "delay_minutes": if delay < 0 { Value::Null } else { json!(delay) },
                    "message": message.chars().take(300).collect::<String>(),
                    "created": created,
                    "updated": updated,
                }))
            },
        )
        .optional()
        .ok()
        .flatten();
    json!({"schedule": schedule_view(), "request": request})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_and_normalizes_times() {
        assert_eq!(parse_at("3:15").as_deref(), Some("03:15"));
        assert_eq!(parse_at("23:59").as_deref(), Some("23:59"));
        for bad in ["24:00", "3:5", "03:60", "abc", "", "12:345"] {
            assert!(parse_at(bad).is_none(), "{bad}");
        }
    }

    #[test]
    fn parses_schedule_dropin_and_defaults() {
        assert_eq!(parse_schedule(""), ("02:30".into(), 5));
        let raw = "[Timer]\nOnCalendar=\nOnCalendar=*-*-* 03:15:00 UTC\nRandomizedDelaySec=2m\n";
        assert_eq!(parse_schedule(raw), ("03:15".into(), 2));
        assert_eq!(
            parse_schedule("OnCalendar=*-*-* 99:99:00 UTC\nRandomizedDelaySec=0m"),
            ("02:30".into(), 0)
        );
    }

    #[test]
    fn enqueue_controls_admin_requests_and_rejects_busy_or_invalid() {
        let db = Connection::open_in_memory().unwrap();
        db.execute_batch(include_str!("../schema.sql")).unwrap();
        db.execute(
            "INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-')",
            [],
        )
        .unwrap();
        let admin = Actor {
            id: 1,
            name: "admin".into(),
            role: "admin".into(),
        };
        let out = enqueue(
            &db,
            &admin,
            &Request {
                action: "schedule".into(),
                at: Some("3:15".into()),
                delay_minutes: Some(2),
            },
        )
        .unwrap();
        assert_eq!(
            out,
            json!({"ok": true, "state": "queued", "action": "schedule"})
        );
        let row: (String, Option<String>, Option<i64>, String) = db
            .query_row(
                "SELECT action,at,delay_minutes,state FROM backup_controls",
                [],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
            )
            .unwrap();
        assert_eq!(
            row,
            (
                "schedule".into(),
                Some("03:15".into()),
                Some(2),
                "queued".into()
            )
        );
        let busy = enqueue(
            &db,
            &admin,
            &Request {
                action: "trigger".into(),
                at: None,
                delay_minutes: None,
            },
        )
        .unwrap_err();
        assert_eq!(busy.0, Code::CONFLICT);
        db.execute("DELETE FROM backup_controls", []).unwrap();
        let customer = Actor {
            id: 1,
            name: "cust".into(),
            role: "customer".into(),
        };
        let denied = enqueue(
            &db,
            &customer,
            &Request {
                action: "trigger".into(),
                at: None,
                delay_minutes: None,
            },
        )
        .unwrap_err();
        assert_eq!(denied.0, Code::FORBIDDEN);
        for bad in [
            Request {
                action: "schedule".into(),
                at: Some("24:00".into()),
                delay_minutes: Some(2),
            },
            Request {
                action: "schedule".into(),
                at: Some("03:15".into()),
                delay_minutes: Some(61),
            },
            Request {
                action: "reset".into(),
                at: Some("03:15".into()),
                delay_minutes: None,
            },
            Request {
                action: "other".into(),
                at: None,
                delay_minutes: None,
            },
        ] {
            let error = enqueue(&db, &admin, &bad).unwrap_err();
            assert_eq!(error.0, Code::BAD_REQUEST);
        }
    }
}
