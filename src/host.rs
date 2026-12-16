use std::{fs, path::Path};
fn ubuntu(os: &str) -> bool {
    let value = |key: &str| {
        os.lines()
            .find_map(|line| line.strip_prefix(key))
            .map(|s| s.trim_matches('"'))
    };
    value("ID=") == Some("ubuntu") && value("VERSION_ID=") == Some("24.04")
}
fn controllers(raw: &str) -> bool {
    ["cpu", "memory", "pids", "io"]
        .iter()
        .all(|key| raw.split_whitespace().any(|x| x == *key))
}
pub fn check() -> Result<(), String> {
    if !cfg!(target_os = "linux") {
        return Err(format!(
            "Unsupported host: {}. Pilot requires Ubuntu Server 24.04 x86_64.",
            std::env::consts::OS
        ));
    }
    let read = |p: &str| fs::read_to_string(p).unwrap_or_default();
    let tests = [
        ("Ubuntu 24.04", ubuntu(&read("/etc/os-release"))),
        ("x86_64", cfg!(target_arch = "x86_64")),
        ("systemd", read("/proc/1/comm").trim() == "systemd"),
        (
            "cgroups v2",
            controllers(&read("/sys/fs/cgroup/cgroup.controllers")),
        ),
        (
            "AppArmor",
            read("/sys/module/apparmor/parameters/enabled").trim() == "Y",
        ),
    ];
    for (name, pass) in tests {
        println!("{} {name}", if pass { "OK" } else { "MISSING" })
    }
    println!(
        "Podman binary in /usr/bin: {} (rootless support not verified)",
        Path::new("/usr/bin/podman").is_file()
    );
    if tests.iter().all(|x| x.1) {
        Ok(())
    } else {
        Err("Host prerequisites incomplete".into())
    }
}
#[test]
fn accurate_detection() {
    assert!(ubuntu("ID=ubuntu\nVERSION_ID=\"24.04\""));
    assert!(!ubuntu("ID_LIKE=ubuntu\nVERSION_ID=24.04"));
    assert!(controllers("cpu io memory pids"));
    assert!(!controllers("cpuset memory io pids"));
}
