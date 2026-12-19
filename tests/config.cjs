// HERA_BIND / HERA_DATA / HERA_HOSTS / HERA_WEBMAIL end to end. Needs a built binary; uses port 18999.
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path"), http = require("node:http");
const assert = require("node:assert/strict");
const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const work = fs.mkdtempSync(path.join(os.tmpdir(), "hera-cfg-"));
const data = path.join(work, "elsewhere", "db");
const env = { ...process.env, HERA_BIND: "127.0.0.1:18999", HERA_DATA: data, HERA_HOSTS: "panel.internal:18999", HERA_WEBMAIL: "https://mail.example.test/" };
const get = (host) => new Promise((resolve, reject) => {
  http.get({ host: "127.0.0.1", port: 18999, path: "/", headers: { host }, agent: false }, (res) => { res.resume(); resolve(res.statusCode); }).on("error", reject);
});
(async () => {
  // Non-loopback needs the explicit opt-in and fails before touching any data.
  const refused = spawnSync(exe, ["serve"], { cwd: work, env: { ...env, HERA_BIND: "0.0.0.0:18999" }, encoding: "utf8" });
  assert.equal(refused.status, 1);
  assert.match(refused.stderr, /HERA_ALLOW_REMOTE/);
  assert.ok(!fs.existsSync(data), "no database created on refusal");

  const demo = spawnSync(exe, ["init-demo"], { cwd: work, env, encoding: "utf8" });
  assert.equal(demo.status, 0, demo.stderr);
  assert.ok(fs.existsSync(path.join(data, "hera.db")), "database lives in HERA_DATA");
  assert.ok(!fs.existsSync(path.join(work, "data")), "nothing written to ./data");

  const badMail = spawnSync(exe, ["serve"], { cwd: work, env: { ...env, HERA_WEBMAIL: "javascript:alert(1)" }, encoding: "utf8" });
  assert.equal(badMail.status, 1);
  assert.match(badMail.stderr, /HERA_WEBMAIL/);

  const service = spawn(exe, ["serve"], { cwd: os.tmpdir(), env });
  try {
    await require("node:events").once(service.stdout, "data");
    assert.equal(await get("127.0.0.1:18999"), 200);
    assert.equal(await get("localhost:18999"), 200);
    assert.equal(await get("Panel.Internal:18999"), 200);
    assert.equal(await get("127.0.0.1:8787"), 403, "default host is no longer accepted on another port");
    const login = await fetch("http://127.0.0.1:18999/api/login", { method: "POST", headers: { "content-type": "application/json", "x-hera": "1" }, body: JSON.stringify({ name: "admin", password: demo.stdout.match(/^admin (\S+)/m)[1] }) });
    assert.equal(login.status, 204);
    const me = await (await fetch("http://127.0.0.1:18999/api/me", { headers: { cookie: login.headers.get("set-cookie").split(";")[0] } })).json();
    assert.equal(me.webmail, "https://mail.example.test/", "HERA_WEBMAIL reaches the dashboard");
    assert.equal(await get("evil.example:18999"), 403);
    console.log("config OK");
  } finally {
    service.kill();
  }
})().catch((e) => { console.error(e); process.exit(1); });
