// Module Manager API against the real panel binary: admin only, request validation, one open plan per admin, and the
// shape the dashboard reads. The planner itself is tests/modules.py. Port 18990.
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path");
const assert = require("node:assert/strict");
const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const work = fs.mkdtempSync(path.join(os.tmpdir(), "hera-modules-"));
const origin = "http://127.0.0.1:18990";
const env = { ...process.env, HERA_BIND: "127.0.0.1:18990", HERA_DATA: path.join(work, "data"), HERA_PROVISION: "1" };

(async () => {
  const demo = spawnSync(exe, ["init-demo"], { cwd: work, env, encoding: "utf8" });
  assert.equal(demo.status, 0, demo.stderr);
  const pass = Object.fromEntries(demo.stdout.trim().split(/\r?\n/).map((l) => l.split(" ")));
  const panel = spawn(exe, ["serve"], { cwd: work, env });
  const sql = (q) => {
    const r = spawnSync("python3", ["-I", "-c", "import sqlite3,sys\ndb=sqlite3.connect(sys.argv[1],timeout=10,isolation_level=None)\nfor r in db.execute(sys.argv[2]): print(*r)", path.join(work, "data", "hera.db"), q], { encoding: "utf8" });
    assert.equal(r.status, 0, r.stderr);
    return r.stdout.trim();
  };
  try {
    await require("node:events").once(panel.stdout, "data");
    const login = async (name) => {
      const r = await fetch(origin + "/api/login", { method: "POST", headers: { "content-type": "application/json", "x-hera": "1" }, body: JSON.stringify({ name, password: pass[name] }) });
      assert.equal(r.status, 204);
      return r.headers.get("set-cookie").split(";")[0];
    };
    const admin = await login("admin"), reseller = await login("studio"), customer = await login("aksara");
    const call = (body, status = 200, cookie = admin) => fetch(origin + "/api/modules", { method: "POST", headers: { "content-type": "application/json", "x-hera": "1", cookie }, body: JSON.stringify(body) }).then(async (r) => {
      assert.equal(r.status, status, JSON.stringify(body) + " " + (await r.clone().text()));
      return status === 200 ? r.json() : null;
    });

    // Only an admin may look or ask.
    await call({ action: "get" }, 403, reseller);
    await call({ action: "get" }, 403, customer);
    await call({ action: "plan", profile: "standard" }, 403, reseller);
    const anonymous = await fetch(origin + "/api/modules", { method: "POST", headers: { "content-type": "application/json", "x-hera": "1" }, body: JSON.stringify({ action: "get" }) });
    assert.equal(anonymous.status, 401);

    // Before the agent has reported anything, the dashboard is told so.
    const first = await call({ action: "get" });
    assert.deepEqual(first.modules, []);
    assert.equal(first.collector.state, "missing");
    assert.equal(first.plan, null);

    // Bad requests never reach the queue.
    await call({ action: "nope" }, 400);
    await call({ action: "plan" }, 400);
    await call({ action: "plan", profile: "enterprise" }, 400);
    await call({ action: "plan", add: ["mail; reboot"] }, 400);
    await call({ action: "plan", add: ["Mail"] }, 400);
    await call({ action: "plan", add: [""] }, 400);
    await call({ action: "plan", add: Array.from({ length: 17 }, (_, i) => "m" + i) }, 400);
    await call({ action: "plan", add: ["a".repeat(33)] }, 400);
    await call({ action: "plan", web_server: "apache" }, 400);
    await call({ action: "plan", web_server: "NGINX" }, 400);
    await call({ action: "plan", extra: 1 }, 422);
    assert.equal(sql("SELECT count(*) FROM module_plans"), "0");

    // A good request is queued as given; a second one waits for the agent.
    const queued = await call({ action: "plan", profile: "standard", web_server: "openlitespeed", add: ["mail"], remove: ["git"] });
    assert.equal(queued.plan.state, "queued");
    assert.deepEqual(JSON.parse(sql("SELECT request FROM module_plans")), { profile: "standard", web_server: "openlitespeed", add: ["mail"], remove: ["git"] });
    await call({ action: "plan", profile: "full" }, 409);
    assert.equal(sql("SELECT count(*) FROM module_plans"), "1");

    // The agent answers (here played by SQL); the dashboard sees the plan and the module list.
    const result = JSON.stringify({ ok: true, steps: [], summary: "Tidak ada perubahan.", command: "" });
    sql(`UPDATE module_plans SET state='done',result='${result}'`);
    sql(`INSERT INTO modules(id,info,installed,enabled,healthy,detail,updated) VALUES('git','{"name":"Git Deployment","group":"Aplikasi"}',1,1,0,'service: x',unixepoch())`);
    const seen = await call({ action: "get" });
    assert.equal(seen.plan.state, "done");
    assert.equal(seen.plan.result.summary, "Tidak ada perubahan.");
    assert.deepEqual(seen.modules.map((m) => [m.id, m.name, m.installed, m.enabled, m.healthy, m.detail]), [["git", "Git Deployment", true, true, false, "service: x"]]);
    assert.equal(seen.collector.state, "ok");
    sql("UPDATE modules SET updated=unixepoch()-600");
    assert.equal((await call({ action: "get" })).collector.state, "stale");

    // With the answer in, the admin can ask again; another admin's plans are not shown.
    await call({ action: "plan", profile: "minimal" });
    assert.equal(sql("SELECT count(*) FROM module_plans"), "2");

    // Multi-PHP version switches are admin-only and guard in-use/last versions.
    const php = (body, status = 200, cookie = admin) => fetch(origin + "/api/php_versions", { method: "POST", headers: { "content-type": "application/json", "x-hera": "1", cookie }, body: JSON.stringify(body) }).then(async (r) => {
      const text = await r.text();
      assert.equal(r.status, status, JSON.stringify(body) + " " + text);
      return status === 200 ? JSON.parse(text) : text;
    });
    await php({ action: "get" }, 403, reseller);
    await php({ action: "get" }, 403, customer);
    const phpAnonymous = await fetch(origin + "/api/php_versions", { method: "POST", headers: { "content-type": "application/json", "x-hera": "1" }, body: JSON.stringify({ action: "get" }) });
    assert.equal(phpAnonymous.status, 401);
    let versions = (await php({ action: "get" })).versions;
    assert.deepEqual(versions.map((v) => [v.version, v.enabled, v.sites]), [["8.5", true, 0], ["8.4", true, 0], ["8.3", true, 0], ["8.2", true, 0]]);
    await php({ action: "nope" }, 400);
    await php({ action: "set" }, 400);
    await php({ action: "set", version: "8.1", enabled: false }, 400);
    await php({ action: "set", version: "8.4", enabled: false, extra: 1 }, 422);
    versions = (await php({ action: "set", version: "8.4", enabled: false })).versions;
    assert.equal(versions.find((v) => v.version === "8.4").enabled, false);
    // Leave only 8.3 active, then the last active version cannot be disabled.
    for (const version of ["8.5", "8.2"]) versions = (await php({ action: "set", version, enabled: false })).versions;
    const last = await php({ action: "set", version: "8.3", enabled: false }, 409);
    assert.match(last, /Minimal satu versi PHP harus aktif/);
    versions = (await php({ action: "set", version: "8.4", enabled: true })).versions;
    assert.equal(versions.find((v) => v.version === "8.4").enabled, true);
    sql("INSERT INTO deployments(site,cpu,ram,disk,tasks,state,php_version) VALUES(1,100,256,1,32,'ready','8.4')");
    const used = await php({ action: "set", version: "8.4", enabled: false }, 409);
    assert.match(used, /Masih ada situs yang memakai versi PHP ini/);
    assert.deepEqual((await php({ action: "get" })).versions.map((v) => [v.version, v.sites]), [["8.5", 0], ["8.4", 1], ["8.3", 0], ["8.2", 0]]);
    sql("DELETE FROM deployments WHERE site=1");
    versions = (await php({ action: "set", version: "8.4", enabled: false })).versions;
    assert.equal(versions.find((v) => v.version === "8.4").enabled, false);
    for (const version of ["8.2", "8.3", "8.4", "8.5"]) await php({ action: "set", version, enabled: true });

    // Web server migration is an explicit admin action with a single active job.
    sql("INSERT INTO modules(id,info,installed,enabled,healthy,detail,updated) VALUES('webserver','{}',1,1,1,'',unixepoch())");
    assert.equal((await call({ action: "get" })).web_server, "nginx");
    await call({ action: "migrate" }, 400);
    await call({ action: "migrate", web_server: "apache" }, 400);
    await call({ action: "migrate", web_server: "openlitespeed", add: ["git"] }, 400);
    await call({ action: "migrate", web_server: "nginx" }, 409);
    const queuedMigration = await call({ action: "migrate", web_server: "openlitespeed" });
    assert.equal(queuedMigration.migration.state, "queued");
    assert.equal(queuedMigration.migration.target, "openlitespeed");
    assert.equal(sql("SELECT target FROM module_migrations"), "openlitespeed");
    await call({ action: "migrate", web_server: "openlitespeed" }, 409);
    const pendingPlan = Number(sql("SELECT max(id) FROM module_plans"));
    sql(`UPDATE module_plans SET state='done',result='{"ok":true,"steps":[{"module":"reseller","action":"install","reason":"diminta"}]}' WHERE id=${pendingPlan}`);
    await call({ action: "apply", plan_id: pendingPlan }, 409);
    const migrationResult = JSON.stringify({ ok: true, from: "nginx", to: "openlitespeed", checkpoint: "a".repeat(64), sites: ["one.test"] });
    sql(`UPDATE module_migrations SET state='done',result='${migrationResult}'`);
    sql("UPDATE modules SET enabled=0 WHERE id='webserver'");
    sql("INSERT INTO modules(id,info,installed,enabled,healthy,detail,updated) VALUES('openlitespeed','{}',1,1,1,'',unixepoch())");
    const doneView = await call({ action: "get" });
    assert.equal(doneView.web_server, "openlitespeed");
    assert.equal(doneView.migration.state, "done");
    assert.equal(doneView.migration.result.checkpoint, "a".repeat(64));
    await call({ action: "migrate", web_server: "openlitespeed" }, 409);
    console.log("modules api OK");
  } finally {
    panel.kill();
  }
})().catch((e) => { console.error(e); process.exit(1); });
