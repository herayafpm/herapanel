// HERA_BIND / HERA_DATA / HERA_HOSTS end to end. Needs a built binary; uses port 18999.
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path"), http = require("node:http");
const assert = require("node:assert/strict");
const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const work = fs.mkdtempSync(path.join(os.tmpdir(), "hera-cfg-"));
const data = path.join(work, "elsewhere", "db");
const env = { ...process.env, HERA_BIND: "127.0.0.1:18999", HERA_DATA: data, HERA_HOSTS: "panel.internal:18999" };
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

  const service = spawn(exe, ["serve"], { cwd: os.tmpdir(), env });
  try {
    await require("node:events").once(service.stdout, "data");
    assert.equal(await get("127.0.0.1:18999"), 200);
    assert.equal(await get("localhost:18999"), 200);
    assert.equal(await get("Panel.Internal:18999"), 200);
    assert.equal(await get("127.0.0.1:8787"), 403, "default host is no longer accepted on another port");
    assert.equal(await get("evil.example:18999"), 403);
    console.log("config OK");
  } finally {
    service.kill();
  }
})().catch((e) => { console.error(e); process.exit(1); });
