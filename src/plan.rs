use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::HashSet;

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct Server {
    memory_mib: u32,
    reserved_mib: u32,
    accounts: Vec<Account>,
}
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct Account {
    id: String,
    memory_mib: u32,
    cpu_percent: u32,
    sites: Vec<Site>,
}
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct Site {
    id: String,
    access: Access,
    mode: Mode,
    memory_mib: u32,
    cpu_percent: u32,
}
#[derive(Clone, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Access {
    Internal,
    Managed,
    Public,
}
#[derive(Clone, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Mode {
    Native,
    Container,
}

fn valid(id: &str) -> bool {
    (1..=12).contains(&id.len())
        && id
            .bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit())
}

pub fn compile(input: &str) -> Result<String, String> {
    let server: Server = serde_json::from_str(input).map_err(|e| e.to_string())?;
    render(build(server)?)
}

fn render(value: Value) -> Result<String, String> {
    serde_json::to_string_pretty(&value).map_err(|e| e.to_string())
}

pub fn matrix(input: &str) -> Result<String, String> {
    let server: Server = serde_json::from_str(input).map_err(|e| e.to_string())?;
    let hybrid = build(server.clone())?;
    let mut native = server.clone();
    let mut container = server;
    let mut modes = (false, false);
    for account in &mut native.accounts {
        for site in &mut account.sites {
            if !matches!(site.access, Access::Internal) {
                return Err("Matrix requires internal sites only".into());
            }
            match site.mode {
                Mode::Native => modes.0 = true,
                Mode::Container => modes.1 = true,
            }
            site.mode = Mode::Native;
        }
    }
    if modes != (true, true) {
        return Err("Matrix requires a hybrid input with both native and container sites".into());
    }
    for account in &mut container.accounts {
        for site in &mut account.sites {
            site.mode = Mode::Container;
        }
    }
    render(json!({
        "dry_run": true,
        "native": build(native)?,
        "container": build(container)?,
        "hybrid": hybrid
    }))
}

fn build(server: Server) -> Result<Value, String> {
    let mut accounts = HashSet::new();
    let mut sites = HashSet::new();
    let mut reserved = u64::from(server.reserved_mib);
    let mut items = Vec::new();
    if reserved == 0 || server.accounts.is_empty() {
        return Err("Specify a system reserve and at least one account".into());
    }
    for a in server.accounts {
        if !valid(&a.id)
            || !accounts.insert(a.id.clone())
            || a.memory_mib == 0
            || a.cpu_percent == 0
        {
            return Err(format!("Invalid or duplicate account: {}", a.id));
        }
        reserved += u64::from(a.memory_mib);
        if reserved > u64::from(server.memory_mib) {
            return Err("Host memory budget exceeded".into());
        }
        let (mut ram, mut cpu) = (0u64, 0u64);
        for s in a.sites {
            let name = format!("hp_{}_{}", a.id, s.id);
            if !valid(&s.id)
                || !sites.insert(name.clone())
                || s.memory_mib == 0
                || s.cpu_percent == 0
            {
                return Err(format!("Invalid or duplicate site: {name}"));
            }
            ram += u64::from(s.memory_mib);
            cpu += u64::from(s.cpu_percent);
            if ram > u64::from(a.memory_mib) || cpu > u64::from(a.cpu_percent) {
                return Err(format!("Account quota exceeded: {}", a.id));
            }
            let backend = match (s.access, s.mode) {
                (Access::Public, _) => {
                    return Err(format!("Public workloads unavailable in pilot: {name}"))
                }
                (Access::Managed, Mode::Native) => {
                    return Err(format!("Container required: {name}"))
                }
                (Access::Internal, Mode::Native) => "systemd",
                (_, Mode::Container) => "podman-rootless",
            };
            items.push(json!({
                "account":a.id,"site":s.id,"backend":backend,"linux_user":name,
                "volume":format!("/srv/hera/sites/{name}"),
                "socket":format!("/run/hera/{name}/php.sock"),
                "database":name,
                "limits":{"MemoryMax":format!("{}M",s.memory_mib),"CPUQuota":format!("{}%",s.cpu_percent),"TasksMax":128}
            }));
        }
    }
    Ok(
        json!({"dry_run":true,"unallocated_mib":u64::from(server.memory_mib)-reserved,"sites":items}),
    )
}

#[cfg(test)]
mod tests {
    #[test]
    fn matrix_requires_both_modes() {
        let input = include_str!("../examples/lab.json");
        for (from, to) in [("native", "container"), ("container", "native")] {
            let error = super::matrix(&input.replace(from, to)).unwrap_err();
            assert!(error.contains("hybrid"));
        }
    }
}
