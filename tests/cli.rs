use serde_json::{json, Value};
use std::{fs, process::Command};
fn run(id: &str, change: impl FnOnce(&mut Value), expected: Option<&str>) {
    let mut v: Value = serde_json::from_str(include_str!("../examples/sites.json")).unwrap();
    change(&mut v);
    let path = std::env::temp_dir().join(format!("hera-{}-{id}.json", std::process::id()));
    fs::write(&path, v.to_string()).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_hera"))
        .arg("plan")
        .arg(&path)
        .output()
        .unwrap();
    fs::remove_file(path).unwrap();
    if let Some(msg) = expected {
        assert!(!out.status.success());
        assert!(out.stdout.is_empty());
        assert!(String::from_utf8_lossy(&out.stderr).contains(msg))
    } else {
        assert!(out.status.success());
        let plan: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(plan["unallocated_mib"], 512);
        let sites = plan["sites"].as_array().unwrap();
        assert_eq!(sites.len(), 3);
        assert_eq!(sites[0]["backend"], "podman-rootless");
        assert_eq!(sites[1]["backend"], "systemd");
        for field in ["volume", "socket", "linux_user", "database"] {
            for (i, s) in sites.iter().enumerate() {
                assert!(sites[..i].iter().all(|other| other[field] != s[field]));
            }
        }
    }
}
#[test]
fn hybrid() {
    run("hybrid", |_| {}, None)
}
#[test]
fn quota() {
    run(
        "cpu",
        |v| v["accounts"][0]["cpu_percent"] = json!(99),
        Some("quota"),
    );
    run("ram", |v| v["memory_mib"] = json!(3200), Some("budget"))
}
#[test]
fn trust() {
    run(
        "mode",
        |v| v["accounts"][0]["sites"][0]["mode"] = json!("native"),
        Some("Container required"),
    );
    run(
        "public",
        |v| v["accounts"][0]["sites"][0]["access"] = json!("public"),
        Some("Public workloads"),
    )
}
#[test]
fn identity() {
    run(
        "path",
        |v| v["accounts"][0]["id"] = json!("../tmp"),
        Some("Invalid"),
    );
    run(
        "duplicate",
        |v| v["accounts"][0]["sites"][1]["id"] = json!("blog"),
        Some("duplicate"),
    )
}

#[test]
fn matrix_preserves_everything_except_backend() {
    let invoke = |cmd| {
        Command::new(env!("CARGO_BIN_EXE_hera"))
            .args([cmd, "examples/lab.json"])
            .output()
            .unwrap()
    };
    let read = |cmd| {
        let out = invoke(cmd);
        assert!(
            out.status.success(),
            "{}",
            String::from_utf8_lossy(&out.stderr)
        );
        serde_json::from_slice::<Value>(&out.stdout).unwrap()
    };
    let matrix = read("matrix");
    assert_eq!(matrix["dry_run"], true);
    let mut expected = read("plan");
    assert_eq!(matrix["hybrid"], expected);
    for (key, backend) in [("native", "systemd"), ("container", "podman-rootless")] {
        for site in expected["sites"].as_array_mut().unwrap() {
            site["backend"] = json!(backend);
        }
        assert_eq!(matrix[key], expected);
    }
}

#[test]
fn matrix_rejects_managed_sites() {
    let out = Command::new(env!("CARGO_BIN_EXE_hera"))
        .args(["matrix", "examples/sites.json"])
        .output()
        .unwrap();
    assert!(!out.status.success());
    assert!(out.stdout.is_empty());
    assert!(String::from_utf8_lossy(&out.stderr).contains("internal"));
}
