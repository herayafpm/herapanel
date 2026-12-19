// Staging sites against the real panel binary: creation rules, quota, links and the deletion guard.
// The agent side (Basic auth, promotion) is tested in tests/agent-staging.py. Uses port 18993.
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path");
const assert = require("node:assert/strict");
const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const work = fs.mkdtempSync(path.join(os.tmpdir(), "hera-staging-"));
const origin = "http://127.0.0.1:18993";
const env = { ...process.env, HERA_BIND: "127.0.0.1:18993", HERA_DATA: path.join(work, "data"), HERA_PROVISION: "1" };

(async () => {
  const demo = spawnSync(exe, ["init-demo"], { cwd: work, env, encoding: "utf8" });
  assert.equal(demo.status, 0, demo.stderr);
  const pass = Object.fromEntries(demo.stdout.trim().split(/\r?\n/).map((l) => l.split(" ")));
  const panel = spawn(exe, ["serve"], { cwd: work, env });
  try {
    await require("node:events").once(panel.stdout, "data");
    const login = async (name) => {
      const r = await fetch(origin + "/api/login", { method: "POST", headers: { "content-type": "application/json", "x-hera": "1" }, body: JSON.stringify({ name, password: pass[name] }) });
      assert.equal(r.status, 204);
      return r.headers.get("set-cookie").split(";")[0];
    };
    const admin = await login("admin"), owner = await login("studio");
    const post = (route, body, cookie = admin) => fetch(origin + route, { method: "POST", headers: { "content-type": "application/json", "x-hera": "1", cookie }, body: JSON.stringify(body) });
    const staging = async (body, status = 200, cookie = admin) => {
      const r = await post("/api/staging", body, cookie);
      assert.equal(r.status, status, JSON.stringify(body) + " " + (await r.clone().text()));
      return status === 200 ? r.json() : null;
    };
    const me = async () => (await fetch(origin + "/api/me", { headers: { cookie: admin } })).json();
    const manage = (body, cookie = admin) => post("/api/manage", body, cookie);
    for (const id of [1, 2]) assert.equal((await manage({ action: "Deploy", id, cpu: 100, ram: 512, disk: 1, tasks: 64 })).status, 200);

    // Only an admin, only for a deployed site.
    await staging({ site: 1, action: "create" }, 403, owner);
    await staging({ site: 3, action: "create" }, 403);
    assert.deepEqual(await staging({ site: 1, action: "get" }), { role: "production", staging: null });
    await staging({ site: 1, action: "rotate" }, 403);
    await staging({ site: 1, action: "create", domain: "not a domain" }, 400);
    await staging({ site: 1, action: "create", domain: "aksara.example" }, 400);
    await staging({ site: 1, action: "create", domain: "toko.aksara.example" }, 409);
    await staging({ site: 1, action: "nope" }, 400);

    // Create: same owner, app and mode; own deployment; the password is shown once.
    const made = await staging({ site: 1, action: "create" });
    assert.match(made.password, /^[0-9a-f]{32}$/);
    assert.equal(made.staging.domain, "staging.aksara.example");
    assert.equal(made.staging.user, "staging");
    const listed = (await me()).sites.find((s) => s.domain === "staging.aksara.example");
    const prod = (await me()).sites.find((s) => s.id === 1);
    assert.equal(listed.stagingOf, 1);
    assert.equal(listed.owner, prod.owner);
    assert.equal(listed.app, prod.app);
    assert.equal(listed.mode, prod.mode);
    assert.equal(listed.state, "queued", "the agent provisions it like any site");
    assert.equal(prod.stagingOf, null);
    const again = await staging({ site: 1, action: "get" });
    assert.equal(again.password, undefined, "the password is shown once");
    assert.equal(again.staging.authPending, true, "until the agent has hashed it");

    // One staging per production site, none for a staging site.
    await staging({ site: 1, action: "create", domain: "other.aksara.example" }, 403);
    await staging({ site: listed.id, action: "create" }, 403);
    const back = await staging({ site: listed.id, action: "get" });
    assert.deepEqual([back.role, back.production, back.productionDomain], ["staging", 1, "aksara.example"]);

    // Rotating gives a new password and asks the agent to hash it again.
    const rotated = await staging({ site: 1, action: "rotate" });
    assert.match(rotated.password, /^[0-9a-f]{32}$/);
    assert.notEqual(rotated.password, made.password);

    // Production cannot be deleted while it has a staging site.
    const gone = (id, domain, now = true) => manage({ action: "Delete", kind: "site", id, confirm: domain, password: pass.admin, now });
    const refused = await gone(1, "aksara.example");
    assert.equal(refused.status, 409);
    assert.match(await refused.text(), /staging/);
    assert.equal((await gone(listed.id, "staging.aksara.example")).status, 200, "the staging site itself deletes like any site");
    assert.equal((await gone(1, "aksara.example")).status, 409, "and production stays protected until the staging rows are gone");

    // The slots of the owner still count: no room, no staging.
    const account = (await me()).accounts.find((a) => a.id === prod.ownerId);
    const plan = (await me()).plans.find((p) => p.id === account.plan);
    const used = (await me()).accounts.find((a) => a.id === prod.ownerId).used;
    assert.equal((await manage({ action: "Plan", id: plan.id, name: plan.name, slots: used, disk: plan.disk })).status, 200);
    const full = await post("/api/staging", { site: 2, action: "create" });
    assert.equal(full.status, 409, await full.clone().text());
    assert.match(await full.text(), /Kuota|Alokasi/);
    assert.equal((await staging({ site: 2, action: "get" })).staging, null, "a refused create leaves nothing behind");
    console.log("staging OK");
  } finally {
    panel.kill();
  }
})().catch((e) => { console.error(e); process.exit(1); });
