use super::*;
use axum::http::header::COOKIE;
use sha2::{Digest, Sha256};
use std::sync::{Arc, Mutex};

fn session(id: i64) -> HeaderMap {
    let mut h = HeaderMap::new();
    h.insert(COOKIE, format!("hera={id:040}").parse().unwrap());
    h
}

fn fixture() -> Db {
    let db = Connection::open_in_memory().unwrap();
    db.execute_batch(include_str!("schema.sql")).unwrap();
    db.execute_batch(include_str!("upgrade.sql")).unwrap();
    db.execute_batch("
        INSERT INTO users VALUES
          (1,'admin','admin',NULL,'-'),(2,'north','reseller',NULL,'-'),(3,'south','reseller',NULL,'-'),
          (4,'one','customer',2,'-'),(5,'two','customer',3,'-');
        INSERT INTO plans VALUES (1,1,'agency',2,10),(2,2,'north',2,10),(3,3,'south',2,10);
        INSERT INTO subscriptions VALUES (2,1,0),(3,1,0),(4,2,0),(5,3,0);
        INSERT INTO sites VALUES (1,'one.test',4,'PHP','Container'),(2,'two.test',5,'PHP','Container');
    ").unwrap();
    for id in 1..=5 {
        let key = format!("{:x}", Sha256::digest(format!("{id:040}")));
        db.execute(
            "INSERT INTO sessions VALUES(?,?,unixepoch()+600)",
            params![key, id],
        )
        .unwrap();
    }
    Arc::new(Mutex::new((db, Default::default())))
}

#[test]
fn reseller_boundaries_and_session_revocation() {
    tokio::runtime::Runtime::new().unwrap().block_on(async {
        let db = fixture();
        for (user, own, foreign, owner) in [(2, 1, 2, 5), (3, 2, 1, 4)] {
            let view = me(State(db.clone()), session(user)).await.unwrap();
            assert_eq!(view["sites"].as_array().unwrap().len(), 1);
            assert_eq!(view["sites"][0]["id"], own);
            assert!(view["accounts"]
                .as_array()
                .unwrap()
                .iter()
                .all(|m| m["id"] != owner));
            for change in [
                Change::Pause {
                    id: foreign,
                    value: true,
                },
                Change::Suspend {
                    id: owner,
                    value: true,
                },
            ] {
                assert_eq!(
                    manage(State(db.clone()), session(user), Json(change))
                        .await
                        .unwrap_err(),
                    DENY
                );
            }
            for job in [None, Some(1)] {
                let op = Operation {
                    site: foreign,
                    kind: "dns".into(),
                    job,
                    password: None,
                    payload: json!({}),
                };
                assert_eq!(
                    operations(State(db.clone()), session(user), Json(op))
                        .await
                        .unwrap_err(),
                    DENY
                );
            }
            let input = Download {
                site: foreign,
                path: "index.php".into(),
            };
            assert_eq!(
                download(
                    State(db.clone()),
                    session(user),
                    axum::extract::Query(input)
                )
                .await
                .unwrap_err(),
                DENY
            );
        }
        let _ = manage(
            State(db.clone()),
            session(1),
            Json(Change::Suspend { id: 2, value: true }),
        )
        .await
        .unwrap();
        for id in [2, 4] {
            assert_eq!(me(State(db.clone()), session(id)).await.unwrap_err(), AUTH);
        }
        assert!(me(State(db), session(3)).await.is_ok());
    })
}

#[test]
fn simultaneous_site_requests_cannot_both_take_last_slot() {
    tokio::runtime::Runtime::new().unwrap().block_on(async {
        let db = fixture();
        let gate = Arc::new(tokio::sync::Barrier::new(2));
        let jobs = ["alpha.test", "beta.test"].map(|name| {
            let db = db.clone();
            let gate = gate.clone();
            tokio::spawn(async move {
                gate.wait().await;
                let site = Change::Site {
                    id: None,
                    domain: name.into(),
                    owner: 4,
                    app: "PHP".into(),
                    mode: "Container".into(),
                };
                manage(State(db), session(2), Json(site))
                    .await
                    .map(|_| Code::OK)
                    .unwrap_or_else(|e| e.0)
            })
        });
        let mut results = Vec::new();
        for job in jobs {
            results.push(job.await.unwrap());
        }
        results.sort();
        assert_eq!(results, [Code::OK, Code::CONFLICT]);
        let view = me(State(db), session(2)).await.unwrap();
        assert_eq!(view["sites"].as_array().unwrap().len(), 2);
    })
}

#[test]
fn revocation_cancels_only_queued_jobs_for_that_session() {
    let db = fixture();
    let guard = db.lock().unwrap();
    let conn = &guard.0;
    conn.execute_batch(
        "
        INSERT INTO deployments(site,cpu,ram,disk,tasks,state)
          VALUES(1,50,512,1,128,'ready'),(2,50,512,1,128,'ready');
        INSERT INTO sessions VALUES('another-session',1,unixepoch()+300);
        INSERT INTO operations(site,actor,session,generation,kind,payload,requested_disk)
          SELECT 1,1,digest,1,'resize','{\"size\":3}',3 FROM sessions
          WHERE user_id=1 AND digest!='another-session';
        INSERT INTO operations(site,actor,session,generation,kind,payload)
          VALUES(2,1,'another-session',1,'dns','{}');
        DELETE FROM sessions WHERE user_id=1 AND digest!='another-session';
    ",
    )
    .unwrap();
    let canceled:bool=conn.query_row(
        "SELECT state='error' AND payload='{}' AND requested_disk=0 FROM operations WHERE site=1",[],|r|r.get(0)).unwrap();
    assert!(canceled);
    assert_eq!(
        conn.execute(
            "UPDATE operations SET state='running' WHERE site=1 AND state='queued'",
            []
        )
        .unwrap(),
        0
    );
    assert_eq!(
        conn.execute(
            "UPDATE operations SET state='running' WHERE site=2 AND state='queued'",
            []
        )
        .unwrap(),
        1
    );
    conn.execute("DELETE FROM sessions WHERE digest='another-session'", [])
        .unwrap();
    assert_eq!(
        conn.query_row("SELECT state FROM operations WHERE site=2", [], |r| r
            .get::<_, String>(0))
            .unwrap(),
        "running"
    );
}

#[test]
fn mail_domains_follow_customers() {
    let db = fixture();
    let guard = db.lock().unwrap();
    let c = &guard.0;
    // Only customers can own a domain; one domain per customer; owned domains are not stolen.
    assert_eq!(
        link_domain(c, "one.example", 2).unwrap_err().0,
        Code::FORBIDDEN
    );
    link_domain(c, "one.example", 4).unwrap();
    assert_eq!(
        link_domain(c, "two.example", 4).unwrap_err().0,
        Code::CONFLICT
    );
    assert_eq!(
        link_domain(c, "one.example", 5).unwrap_err().0,
        Code::CONFLICT
    );
    link_domain(c, "two.example", 5).unwrap();
    // Candidates exclude customers that already have a domain.
    let view = assignments(c).unwrap();
    assert_eq!(view["assignments"].as_array().unwrap().len(), 2);
    assert!(view["customers"].as_array().unwrap().is_empty());
    // A domain whose owner was deleted can be handed to someone else.
    c.execute("DELETE FROM sites WHERE owner=4", []).unwrap();
    c.execute("DELETE FROM users WHERE id=4", []).unwrap();
    assert_eq!(
        assignments(c).unwrap()["assignments"][0]["owner"],
        Value::Null
    );
    c.execute("INSERT INTO users VALUES(6,'three','customer',2,'-')", [])
        .unwrap();
    c.execute("INSERT INTO subscriptions VALUES(6,2,0)", [])
        .unwrap();
    link_domain(c, "one.example", 6).unwrap();
    let owner: i64 = c
        .query_row(
            "SELECT owner FROM mail_domains WHERE domain='one.example'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(owner, 6);
}

fn collector(path: &std::path::Path, now: i64) {
    let db = Connection::open(path).unwrap();
    db.execute_batch(
        "CREATE TABLE series(res TEXT,ts INTEGER,scope TEXT,metric TEXT,avg REAL,peak REAL,n INTEGER);
         CREATE TABLE latest(scope TEXT,metric TEXT,ts INTEGER,value REAL);
         CREATE TABLE alerts(id INTEGER PRIMARY KEY,scope TEXT,kind TEXT,opened INTEGER,updated INTEGER,resolved INTEGER,detail TEXT);
         CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);",
    )
    .unwrap();
    db.execute("INSERT INTO meta VALUES('heartbeat',?)", [now.to_string()])
        .unwrap();
    for (scope, metric, ts, value) in [
        ("server", "disk_used_pct", now, 70.0),
        ("site:1", "cpu_pct", now, 20.0),
        ("site:1", "mem_mib", now, 100.0),
        ("site:1", "http_up", now - 100, 1.0),
        ("site:2", "cpu_pct", now, 50.0),
        ("site:2", "mem_mib", now - 600, 300.0),
    ] {
        db.execute(
            "INSERT INTO latest VALUES(?,?,?,?)",
            params![scope, metric, ts, value],
        )
        .unwrap();
        db.execute(
            "INSERT INTO series VALUES('m',?,?,?,?,?,1)",
            params![now - 60, scope, metric, value, value + 5.0],
        )
        .unwrap();
    }
    for (scope, kind) in [("server", "disk"), ("site:1", "http"), ("site:2", "http")] {
        db.execute(
            "INSERT INTO alerts(scope,kind,opened,updated,detail) VALUES(?,?,?,?,'x')",
            params![scope, kind, now - 5, now],
        )
        .unwrap();
    }
}

#[test]
fn monitoring_respects_roles_and_marks_stale_data() {
    let now = 1_800_000_000;
    let dir = std::env::temp_dir().join(format!("hera-monitor-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("metrics.db");
    let _ = std::fs::remove_file(&path);
    collector(&path, now);
    let db = fixture();
    let guard = db.lock().unwrap();
    guard
        .0
        .execute_batch("INSERT INTO deployments(site,cpu,ram,disk,tasks,state) VALUES(1,100,256,1,32,'ready'),(2,100,256,1,32,'ready');")
        .unwrap();
    let view = |user, scope: Option<&str>, range: Option<&str>, at| {
        monitor::snapshot_for_test(&guard.0, user, scope, range, &path, at)
    };

    let admin = view(1, None, None, now).unwrap();
    assert_eq!(admin["collector"]["state"], "ok");
    assert_eq!(admin["sites"].as_array().unwrap().len(), 2);
    assert_eq!(admin["server"]["disk_used_pct"]["v"], 70.0);
    assert_eq!(admin["alerts"].as_array().unwrap().len(), 3);
    // A value older than three intervals is stale and is not counted in the totals.
    assert_eq!(admin["sites"][0]["metrics"]["http_up"]["stale"], false);
    assert_eq!(admin["sites"][1]["metrics"]["mem_mib"]["stale"], true);
    assert_eq!(admin["totals"], json!({"cpu_pct": 70.0, "mem_mib": 100.0}));

    // Resellers and customers see only their own site and never the server, even by asking for it.
    for (user, own, other) in [(2, 1, 2), (4, 1, 2), (3, 2, 1), (5, 2, 1)] {
        let mine = view(user, None, None, now).unwrap();
        assert!(mine["server"].is_null());
        assert_eq!(mine["sites"].as_array().unwrap().len(), 1);
        assert_eq!(mine["sites"][0]["id"], own);
        let alerts = mine["alerts"].as_array().unwrap();
        assert_eq!(alerts.len(), 1);
        assert_eq!(alerts[0]["scope"], format!("site:{own}"));
        assert_eq!(view(user, Some("server"), None, now).unwrap_err(), DENY);
        assert_eq!(
            view(user, Some(&format!("site:{other}")), None, now).unwrap_err(),
            DENY
        );
        let own_scope = format!("site:{own}");
        let history = view(user, Some(&own_scope), Some("day"), now).unwrap();
        assert_eq!(
            history["series"]["metrics"]["cpu_pct"][0][1],
            if own == 1 { 20.0 } else { 50.0 }
        );
    }
    assert_eq!(view(1, Some("site:999"), None, now).unwrap_err(), DENY);
    assert_eq!(
        view(1, Some("server"), Some("year"), now).unwrap_err(),
        INVALID
    );
    assert!(
        view(1, Some("server"), Some("month"), now).unwrap()["series"]["metrics"]
            .as_object()
            .unwrap()
            .is_empty()
    );

    // The collector stopped: the last time is kept and nothing is shown as current.
    let later = view(1, None, None, now + 600).unwrap();
    assert_eq!(later["collector"]["state"], "stale");
    assert_eq!(later["collector"]["last"], now);
    assert_eq!(later["server"]["disk_used_pct"]["stale"], true);
    assert_eq!(later["totals"], json!({"cpu_pct": 0.0, "mem_mib": 0.0}));

    // No collector database at all is reported as missing, not as healthy.
    let gone = view(1, None, None, now).map(|_| ()).and_then(|_| {
        monitor::snapshot_for_test(&guard.0, 1, None, None, &dir.join("absent.db"), now).map(|v| {
            assert_eq!(v["collector"]["state"], "missing");
        })
    });
    gone.unwrap();
    let _ = std::fs::remove_dir_all(&dir);
}
