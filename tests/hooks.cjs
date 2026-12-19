// GitHub push webhooks end to end against the real panel binary: signatures, filtering, duplicates,
// limits and the admin API. The agent side is tested in tests/agent-hooks.py. Uses port 18994.
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path"), crypto = require("node:crypto");
const assert = require("node:assert/strict");
const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const work = fs.mkdtempSync(path.join(os.tmpdir(), "hera-hook-"));
const origin = "http://127.0.0.1:18994";
const env = { ...process.env, HERA_BIND: "127.0.0.1:18994", HERA_DATA: path.join(work, "data"), HERA_PROVISION: "1" };
const SHA = "0123456789abcdef0123456789abcdef01234567";

(async () => {
  const demo = spawnSync(exe, ["init-demo"], { cwd: work, env, encoding: "utf8" });
  assert.equal(demo.status, 0, demo.stderr);
  const admin = demo.stdout.match(/^admin (\S+)/m)[1], studio = demo.stdout.match(/^studio (\S+)/m)[1];
  const panel = spawn(exe, ["serve"], { cwd: work, env });
  try {
    await require("node:events").once(panel.stdout, "data");
    const login = async (name, password) => {
      const r = await fetch(origin + "/api/login", { method: "POST", headers: { "content-type": "application/json", "x-hera": "1" }, body: JSON.stringify({ name, password }) });
      assert.equal(r.status, 204);
      return r.headers.get("set-cookie").split(";")[0];
    };
    const cookie = await login("admin", admin);
    const api = (route, body, c = cookie) => fetch(origin + route, { method: "POST", headers: { "content-type": "application/json", "x-hera": "1", cookie: c }, body: JSON.stringify(body) });
    const hookApi = async (body, status = 200, c = cookie) => {
      const r = await api("/api/hook", body, c);
      assert.equal(r.status, status, JSON.stringify(body) + " " + (await r.clone().text()));
      return status === 200 ? r.json() : null;
    };
    assert.equal((await api("/api/manage", { action: "Deploy", id: 1, cpu: 100, ram: 512, disk: 1, tasks: 64 })).status, 200);

    // Only an admin configures hooks, and only for a deployed site.
    await hookApi({ site: 1, action: "get" }, 403, await login("studio", studio));
    await hookApi({ site: 2, action: "get" }, 403);
    await hookApi({ site: 1, action: "save", repo: "bad repo", branch: "main" }, 400);
    await hookApi({ site: 1, action: "save", repo: "acme/shop", branch: "a..b" }, 400);
    await hookApi({ site: 1, action: "rotate" }, 403);
    const unset = await hookApi({ site: 1, action: "get" });
    assert.equal(unset.configured, false);

    const saved = await hookApi({ site: 1, action: "save", repo: "Acme/Shop", branch: "main", enabled: true });
    assert.match(saved.secret, /^[0-9a-f]{64}$/);
    assert.equal(saved.enabled, true);
    const again = await hookApi({ site: 1, action: "get" });
    assert.equal(again.secret, undefined, "the secret is shown once");
    assert.equal(again.path, "/hook/1");
    let secret = saved.secret;

    let n = 0;
    const payload = (extra = {}) => ({ ref: "refs/heads/main", after: SHA, deleted: false, repository: { full_name: "acme/shop" }, ...extra });
    const send = async (body, { event = "push", delivery = "d-" + ++n, key = secret, type = "application/json", sign } = {}) => {
      const raw = typeof body === "string" ? body : JSON.stringify(body);
      const headers = { "content-type": type, "x-github-event": event, "x-github-delivery": delivery };
      if (sign !== null) headers["x-hub-signature-256"] = sign ?? "sha256=" + crypto.createHmac("sha256", key).update(raw).digest("hex");
      const r = await fetch(origin + "/hook/1", { method: "POST", headers, body: raw });
      return { status: r.status, body: await r.json().catch(() => null) };
    };

    // Valid push (no X-Hera header, no session): queued.
    let r = await send(payload());
    assert.deepEqual([r.status, r.body], [202, { queued: true }]);
    let state = await hookApi({ site: 1, action: "get" });
    assert.equal(state.pending, SHA);
    assert.equal(state.runs[0].outcome, "queued");

    // The same delivery id again is ignored, not queued twice.
    r = await send(payload(), { delivery: "d-1" });
    assert.deepEqual([r.status, r.body], [200, { duplicate: true }]);

    // A newer push replaces the pending one.
    const NEWER = "f".repeat(40);
    r = await send(payload({ after: NEWER }));
    assert.equal(r.status, 202);
    assert.equal((await hookApi({ site: 1, action: "get" })).pending, NEWER);

    // Signature failures all look alike, whatever the reason.
    for (const bad of [{ sign: "sha256=" + "0".repeat(64) }, { sign: null }, { sign: "sha1=abc" }, { key: "wrong" }]) {
      r = await send(payload(), bad);
      assert.equal(r.status, 401, JSON.stringify(bad));
    }
    r = await fetch(origin + "/hook/99", { method: "POST", headers: { "content-type": "application/json", "x-hub-signature-256": "sha256=" + "0".repeat(64) }, body: "{}" });
    assert.equal(r.status, 401, "unknown site answers like a bad signature");

    // Signed but not interesting: acknowledged, nothing queued.
    await hookApi({ site: 1, action: "save", repo: "acme/shop", branch: "main", enabled: true }); // clears pending
    assert.equal((await hookApi({ site: 1, action: "get" })).pending, null);
    assert.equal((await send({}, { event: "ping" })).body.pong, true);
    assert.deepEqual((await send({}, { event: "pull_request" })).body, { ignored: "event" });
    assert.deepEqual((await send(payload({ ref: "refs/heads/dev" }))).body, { ignored: "branch" });
    assert.deepEqual((await send(payload({ ref: "refs/tags/main" }))).body, { ignored: "branch" });
    assert.deepEqual((await send(payload({ deleted: true }))).body, { ignored: "branch" });
    assert.deepEqual((await send(payload({ after: "0".repeat(40) }))).body, { ignored: "branch" });
    assert.deepEqual((await send(payload({ after: "nothex" }))).body, { ignored: "branch" });
    assert.deepEqual((await send(payload({ repository: { full_name: "evil/fork" } }))).body, { ignored: "repository" });
    assert.equal((await hookApi({ site: 1, action: "get" })).pending, null, "none of those queued a deployment");
    assert.equal((await hookApi({ site: 1, action: "get" })).runs[0].outcome, "refused");

    // Malformed input.
    assert.equal((await send("{not json")).status, 400);
    assert.equal((await send(payload(), { type: "application/x-www-form-urlencoded" })).status, 400);
    assert.equal((await send(payload(), { delivery: "bad delivery!" })).status, 400);
    assert.equal((await send("x".repeat(1024 * 1024 + 1))).status, 413);

    // Host allowlist still applies to the public route.
    const evil = await new Promise((resolve, reject) => {
      const req = require("node:http").request({ host: "127.0.0.1", port: 18994, path: "/hook/1", method: "POST", agent: false, headers: { host: "evil.example", "content-type": "application/json" } }, (res) => { res.resume(); resolve(res.statusCode); });
      req.on("error", reject); req.end("{}");
    });
    assert.equal(evil, 403);

    // Rotating invalidates the old secret and drops anything queued.
    await send(payload());
    const rotated = await hookApi({ site: 1, action: "rotate" });
    assert.notEqual(rotated.secret, secret);
    assert.equal(rotated.pending, null);
    assert.equal((await send(payload())).status, 401, "old secret no longer works");
    secret = rotated.secret;
    assert.equal((await send(payload())).status, 202);

    // Disabled hooks refuse everything.
    await hookApi({ site: 1, action: "save", repo: "acme/shop", branch: "main", enabled: false });
    assert.equal((await send(payload())).status, 401);

    // Too many bad signatures stop further answers for that site, even correct ones.
    await hookApi({ site: 1, action: "save", repo: "acme/shop", branch: "main", enabled: true });
    for (let i = 0; i < 20; i++) await send(payload(), { key: "wrong" });
    assert.equal((await send(payload(), { key: "wrong" })).status, 429);
    assert.equal((await send(payload())).status, 429);
    console.log("hooks OK");
  } finally {
    panel.kill();
  }
})().catch((e) => { console.error(e); process.exit(1); });
