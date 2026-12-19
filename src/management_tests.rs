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
