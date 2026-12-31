// The panel side of the Cloudflare operations: only an admin can queue them, only for a ready site, and the API
// token sitting in a queued payload is wiped when the session ends before the agent picked it up. Port 18991.
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path");
const assert = require("node:assert/strict");
const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const work = fs.mkdtempSync(path.join(os.tmpdir(), "hera-dnsops-"));
const origin = "http://127.0.0.1:18991";
const env = { ...process.env, HERA_BIND: "127.0.0.1:18991", HERA_DATA: path.join(work, "data"), HERA_PROVISION: "1" };
const TOKEN = "tok_" + "x".repeat(30);

(async () => {
  const demo = spawnSync(exe, ["init-demo"], { cwd: work, env, encoding: "utf8" });
  assert.equal(demo.status, 0, demo.stderr);
  const pass = Object.fromEntries(demo.stdout.trim().split(/\r?\n/).map((l) => l.split(" ")));
  const panel = spawn(exe, ["serve"], { cwd: work, env });
  const py = (code, ...args) => {
    const r = spawnSync("python3", ["-I", "-c", code, path.join(work, "data", "hera.db"), ...args], { encoding: "utf8" });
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
    const admin = await login("admin"), reseller = await login("studio"), customer = await login("aksara"), other = await login("bumi");
    const post = (route, body, cookie = admin) => fetch(origin + route, { method: "POST", headers: { "content-type": "application/json", "x-hera": "1", cookie }, body: JSON.stringify(body) });
    assert.equal((await post("/api/manage", { action: "Deploy", id: 1, cpu: 100, ram: 512, disk: 1, tasks: 64 })).status, 200);
    py("import sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);c.execute(\"UPDATE deployments SET state='ready'\");c.commit()");
    const queue = (kind, payload, cookie = admin, site = 1) => post("/api/ops", { site, kind, payload }, cookie);
    const setup = { zone_id: "a".repeat(32), ipv4: "93.184.216.34", email: "a@example.org", token: TOKEN };

    for (const kind of ["dns_setup", "dns_disconnect", "dns_list", "dns_change"]) {
      assert.equal((await queue(kind, setup, reseller)).status, 403, kind + " for a reseller");
      assert.equal((await queue(kind, setup, customer)).status, 403, kind + " for a customer");
    }
    assert.equal((await queue("dns_nope", {})).status, 400, "unknown kinds stay refused");
    assert.equal((await queue("dns_setup", "not an object")).status, 400);
    assert.equal((await queue("dns_setup", setup, admin, 3)).status, 403, "a site that is not deployed");

    assert.equal((await queue("database_inspect", { database: "hp_panel_4" }, customer)).status, 400, "inspection accepts no chosen schema");
    assert.equal((await queue("database_inspect", {}, reseller)).status, 403, "reseller cannot inspect another owner's site");
    assert.equal((await queue("database_inspect", {}, other)).status, 403, "other customer cannot inspect this site");
    const ownInspection = await queue("database_inspect", {}, customer);
    assert.equal(ownInspection.status, 200, "owner can inspect their own site");
    const ownJob = (await ownInspection.json()).job;
    assert.equal((await post("/api/ops", { site: 1, kind: "database_inspect", job: ownJob }, customer)).status, 200);
    assert.equal((await post("/api/ops", { site: 1, kind: "database_inspect", job: ownJob }, other)).status, 403);
    assert.equal((await post("/api/ops", { site: 1, kind: "list", job: ownJob }, customer)).status, 403);
    py("import sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);c.execute(\"UPDATE operations SET kind='list' WHERE id=?\",(sys.argv[2],));c.commit()", String(ownJob));
    assert.equal((await post("/api/ops", { site: 1, kind: "database_inspect", job: ownJob }, customer)).status, 403, "cannot disguise another job kind");
    py("import sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);c.execute(\"UPDATE operations SET state='done',result='{}',payload='{}' WHERE id=?\",(sys.argv[2],));c.commit()", String(ownJob));
    py("import sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);c.execute('INSERT INTO paused(site) VALUES(1)');c.commit()");
    assert.equal((await queue("database_inspect", {}, customer)).status, 403, "paused site cannot be inspected");
    py("import sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);c.execute('DELETE FROM paused WHERE site=1');c.commit()");

    for (const kind of ["list", "read", "write", "mkdir", "upload_start", "upload_chunk", "upload_finish", "upload_cancel", "file_search", "disk_usage", "file_copy", "file_move", "file_chmod", "file_zip", "file_unzip", "file_trash", "trash_list", "trash_restore", "trash_delete"]) {
      const payload = { path: "www/source.txt", target: "www/target.txt" };
      assert.equal((await queue(kind, payload, reseller)).status, 403, kind + " for reseller");
      assert.equal((await queue(kind, payload, other)).status, 403, kind + " for another customer");
      const own = await queue(kind, payload, customer);
      assert.equal(own.status, 200, kind + " for site owner");
      py("import sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);c.execute(\"UPDATE operations SET state='done',result='{}',payload='{}' WHERE id=?\",(sys.argv[2],));c.commit()", String((await own.json()).job));
      assert.equal((await queue(kind, payload, admin, 3)).status, 403, kind + " for a site that is not deployed");
      const response = await queue(kind, payload);
      assert.equal(response.status, 200, kind + " for admin");
      const job = (await response.json()).job;
      if (kind === "upload_start") {
        const poll = { site: 1, kind, job };
        assert.equal((await post("/api/ops", poll, customer)).status, 403, "customer cannot poll admin upload");
        assert.equal((await post("/api/ops", poll, reseller)).status, 403, "reseller cannot poll admin upload");
        assert.equal((await post("/api/ops", { ...poll, site: 3 })).status, 403, "job cannot be read using another site");
      }
      py("import sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);c.execute(\"UPDATE operations SET state='done',result='{}',payload='{}' WHERE id=?\",(sys.argv[2],));c.commit()", String(job));
    }

    // The token is in the queue only until the agent claims the job; a revoked session wipes it.
    const second = await login("admin");
    const queued = await queue("dns_setup", setup, second);
    assert.equal(queued.status, 200);
    const stored = () => py("import sqlite3,sys\nfor r in sqlite3.connect(sys.argv[1]).execute(\"SELECT payload FROM operations WHERE kind='dns_setup'\"): print(r[0])");
    assert.ok(stored().includes(TOKEN), "queued until the agent claims it");
    assert.equal((await post("/api/logout", {}, second)).status, 204);
    assert.ok(!stored().includes(TOKEN), "logging out removes the token from the queue: " + stored());
    assert.equal(stored(), "{}");

    // The reply the browser polls for never contains the payload.
    const job = await (await queue("dns_list", {})).json();
    py("import sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);c.execute(\"UPDATE operations SET state='done',result='{\\\"records\\\":[]}',payload='{}' WHERE id=?\",(sys.argv[2],));c.commit()", String(job.job));
    const done = await (await post("/api/ops", { site: 1, kind: "dns_list", job: job.job })).json();
    assert.deepEqual(done, { state: "done", result: { records: [] } });
    console.log("dns ops OK");
  } finally {
    panel.kill();
  }
})().catch((e) => { console.error(e); process.exit(1); });
