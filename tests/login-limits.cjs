// Per-account login throttling, session renewal on actions. Needs the HERA_BIND port (default 8787) free and a built binary.
const { spawn, execFileSync } = require("node:child_process");
const fs = require("node:fs"),
  path = require("node:path"),
  assert = require("node:assert/strict");
const cwd = fs.mkdtempSync(path.join(require("node:os").tmpdir(), "hera-limit-"));
const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const url = require("./bind.cjs").origin;
(async () => {
  const demo = execFileSync(exe, ["init-demo"], { cwd, encoding: "utf8" });
  const pw = Object.fromEntries(demo.trim().split(/\r?\n/).map((l) => l.split(" ")));
  const service = spawn(exe, ["serve"], { cwd });
  try {
    await require("node:events").once(service.stdout, "data");
    const login = (name, password) =>
      fetch(url + "/api/login", {
        method: "POST",
        headers: { "content-type": "application/json", "x-hera": "1" },
        body: JSON.stringify({ name, password }),
      });
    for (let i = 0; i < 8; i++) assert.equal((await login("admin", "salah")).status, 401);
    assert.equal((await login("admin", "salah")).status, 429);
    assert.equal((await login("admin", pw.admin)).status, 429, "admin locked after failures");
    // Other accounts, and a valid login, are not affected by admin's failures.
    const ok = await login("studio", pw.studio);
    assert.equal(ok.status, 204);
    const cookie = ok.headers.get("set-cookie").split(";")[0];
    // GET polling does not renew; a POST action does.
    const poll = await fetch(url + "/api/me", { headers: { cookie } });
    assert.equal(poll.status, 200);
    assert.equal(poll.headers.get("set-cookie"), null);
    const act = await fetch(url + "/api/manage", {
      method: "POST",
      headers: { cookie, "content-type": "application/json", "x-hera": "1" },
      body: JSON.stringify({ action: "Suspend", id: 999999, value: false }),
    });
    assert.notEqual(act.status, 200);
    assert.equal(act.headers.get("set-cookie"), null, "failed action must not renew");
    const good = await fetch(url + "/api/manage", {
      method: "POST",
      headers: { cookie, "content-type": "application/json", "x-hera": "1" },
      body: JSON.stringify({ action: "Plan", name: "Uji", slots: 1, disk: 1 }),
    });
    assert.equal(good.status, 200);
    assert.match(good.headers.get("set-cookie") || "", /Max-Age=3600/, "successful action renews");
    console.log("login limits OK");
  } finally {
    service.kill();
  }
})().catch((e) => { console.error(e); process.exit(1); });
