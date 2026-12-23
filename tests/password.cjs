// Password changes against a disposable panel/database. No real user credentials are used.
const { spawn, spawnSync } = require("node:child_process");
const { once } = require("node:events");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path"), assert = require("node:assert/strict");
const work = fs.mkdtempSync(path.join(os.tmpdir(), "hera-password-"));
const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const origin = "http://127.0.0.1:19009";
const env = { ...process.env, HERA_BIND: "127.0.0.1:19009", HERA_DATA: path.join(work, "data"), HERA_PROVISION: "1" };

(async () => {
  const demo = spawnSync(exe, ["init-demo"], { cwd: work, env, encoding: "utf8" });
  assert.equal(demo.status, 0, demo.stderr);
  const pass = Object.fromEntries(demo.stdout.trim().split(/\r?\n/).map((line) => line.split(" ")));
  const service = spawn(exe, ["serve"], { cwd: work, env });
  try {
    await Promise.race([once(service.stdout, "data"), once(service, "exit").then(() => { throw Error("Panel failed to start"); })]);
    const post = (route, body, cookie = "", extra = { "x-hera": "1" }) => fetch(origin + "/api/" + route, {
      method: "POST", headers: { cookie, "content-type": "application/json", ...extra }, body: JSON.stringify(body),
    });
    const me = (cookie) => fetch(origin + "/api/me", { headers: { cookie } });
    const login = async (name, password = pass[name]) => {
      const response = await post("login", { name, password });
      assert.equal(response.status, 204);
      return response.headers.get("set-cookie").split(";")[0];
    };
    const change = (cookie, current, next) => post("password", { current_password: current, new_password: next }, cookie);
    const py = (code) => {
      const result = spawnSync("python3", ["-I", "-c", code, path.join(work, "data", "hera.db")], { encoding: "utf8" });
      assert.equal(result.status, 0, result.stderr);
      return result.stdout.trim();
    };
    assert.equal((await change("", "wrong", "new-password-123")).status, 401);
    const admin = await login("admin"), admin2 = await login("admin"), other = await login("aksara");
    assert.equal((await post("password", { current_password: pass.admin, new_password: "new-password-123" }, admin, {})).status, 403);
    assert.equal((await post("password", { current_password: pass.admin, new_password: "new-password-123", user_id: 3 }, admin)).status, 422);
    assert.equal((await change(admin, pass.admin, "short")).status, 400);
    assert.equal((await change(admin, "x".repeat(129), "new-password-123")).status, 400);
    assert.equal((await change(admin, "wrong", "new-password-123")).status, 403);
    assert.equal((await me(admin)).status, 200);
    assert.equal((await post("manage", { action: "Deploy", id: 1, cpu: 100, ram: 512, disk: 1, tasks: 64 }, admin)).status, 200);
    py("import sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);c.execute(\"UPDATE deployments SET state='ready'\");c.commit()");
    assert.equal((await post("ops", { site: 1, kind: "list", payload: {} }, admin2)).status, 200);
    const changed = await change(admin, pass.admin, "new-password-123");
    assert.equal(changed.status, 204);
    assert.match(changed.headers.get("set-cookie") || "", /Max-Age=0/);
    assert.equal((await me(admin)).status, 401);
    assert.equal((await me(admin2)).status, 401);
    assert.equal((await me(other)).status, 200, "another account's session remains valid");
    assert.equal(py("import sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);print(c.execute(\"SELECT state||':'||payload FROM operations WHERE kind='list'\").fetchone()[0])"), "error:{}");
    assert.equal((await post("login", { name: "admin", password: pass.admin })).status, 401);
    await login("admin", "new-password-123");

    for (const name of ["studio", "aksara"]) {
      const first = await login(name), second = await login(name);
      const next = name + "-new-password-123";
      assert.equal((await change(first, pass[name], next)).status, 204, name);
      assert.equal((await me(first)).status, 401);
      assert.equal((await me(second)).status, 401);
      assert.equal((await post("login", { name, password: pass[name] })).status, 401);
      await login(name, next);
    }
    const limited = await login("bumi");
    for (let i = 0; i < 8; i++) assert.equal((await change(limited, "wrong", "new-password-123")).status, 403);
    assert.equal((await change(limited, pass.bumi, "new-password-123")).status, 429);
    await login("bumi" ); // The password-change throttle is separate from the login throttle.

    const race = await login("selaras");
    const results = await Promise.all([change(race, pass.selaras, "first-new-password"), change(race, pass.selaras, "second-new-password")]);
    assert.deepEqual(results.map((response) => response.status).sort(), [204, 401]);
    console.log("password change OK");
  } finally { service.kill(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
