// HERA_HTTPS end to end: the real panel binary behind a TLS-terminating proxy that behaves like
// deploy/gate/nginx.conf (forwards Host, overwrites X-Forwarded-Proto). Real nginx is NOT used here.
// Needs a built binary and openssl; uses ports 18998 (panel) and 18997 (gateway).
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path"), http = require("node:http"), https = require("node:https");
const assert = require("node:assert/strict");
const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const work = fs.mkdtempSync(path.join(os.tmpdir(), "hera-https-"));
const env = { ...process.env, HERA_BIND: "127.0.0.1:18998", HERA_DATA: path.join(work, "data"), HERA_HOSTS: "localhost:18997", HERA_HTTPS: "1", HERA_HSTS_SECONDS: "3600" };
const ssl = (...a) => { const r = spawnSync("openssl", a, { cwd: work, encoding: "utf8" }); assert.equal(r.status, 0, r.stderr); };
ssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost", "-keyout", "k.pem", "-out", "c.pem");
const cert = fs.readFileSync(path.join(work, "c.pem")), key = fs.readFileSync(path.join(work, "k.pem"));

const request = (opts, body) => new Promise((resolve, reject) => {
  const mod = opts.tls ? https : http;
  const req = mod.request({ host: "127.0.0.1", agent: false, ca: cert, servername: "localhost", ...opts }, (res) => {
    let text = ""; res.on("data", (d) => text += d); res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, text }));
  });
  req.on("error", reject); req.end(body);
});
const login = (opts, password) => request({ method: "POST", path: "/api/login", ...opts, headers: { ...opts.headers, "content-type": "application/json", "x-hera": "1" } }, JSON.stringify({ name: "admin", password }));

(async () => {
  const bad = spawnSync(exe, ["serve"], { cwd: work, env: { ...env, HERA_BIND: "0.0.0.0:18998", HERA_ALLOW_REMOTE: "1" }, encoding: "utf8" });
  assert.equal(bad.status, 1);
  assert.match(bad.stderr, /HERA_HTTPS/);
  const demo = spawnSync(exe, ["init-demo"], { cwd: work, env, encoding: "utf8" });
  assert.equal(demo.status, 0, demo.stderr);
  const password = demo.stdout.match(/^admin (\S+)/m)[1];

  const panel = spawn(exe, ["serve"], { cwd: work, env });
  // Stand-in for the gateway: terminate TLS, keep the client's Host, overwrite X-Forwarded-Proto.
  const gate = https.createServer({ cert, key }, (req, res) => {
    const headers = { ...req.headers, "x-forwarded-proto": "https" };
    const up = http.request({ host: "127.0.0.1", port: 18998, path: req.url, method: req.method, headers }, (r) => { res.writeHead(r.statusCode, r.headers); r.pipe(res); });
    up.on("error", () => { res.statusCode = 502; res.end(); });
    req.pipe(up);
  });
  try {
    await require("node:events").once(panel.stdout, "data");
    await new Promise((r) => gate.listen(18997, "127.0.0.1", r));

    // Through the gateway: Secure cookie, HSTS, hardening headers.
    const viaGate = await login({ port: 18997, tls: true, headers: { host: "localhost:18997" } }, password);
    assert.equal(viaGate.status, 204, viaGate.text);
    const cookie = viaGate.headers["set-cookie"].join("\n");
    assert.match(cookie, /^hera=[^;]+; Path=\/; HttpOnly; SameSite=Strict; Max-Age=\d+; Secure$/);
    assert.equal(viaGate.headers["strict-transport-security"], "max-age=3600");
    assert.equal(viaGate.headers["x-content-type-options"], "nosniff");
    assert.equal(viaGate.headers["referrer-policy"], "no-referrer");
    assert.match(viaGate.headers["content-security-policy"], /frame-ancestors 'none'/);

    // The renewed cookie after a POST is also Secure; logout clears it with Secure too.
    const sid = viaGate.headers["set-cookie"][0].split(";")[0];
    const out = await request({ method: "POST", path: "/api/logout", port: 18997, tls: true, headers: { host: "localhost:18997", "x-hera": "1", cookie: sid } });
    assert.match(out.headers["set-cookie"].join("\n"), /Max-Age=0; Secure$/);

    // Direct plain HTTP on loopback (no gateway header): no Secure, no HSTS, still hardened.
    const direct = await login({ port: 18998, headers: { host: "127.0.0.1:18998" } }, password);
    assert.equal(direct.status, 204);
    assert.doesNotMatch(direct.headers["set-cookie"].join("\n"), /Secure/);
    assert.equal(direct.headers["strict-transport-security"], undefined);
    assert.equal(direct.headers["x-content-type-options"], "nosniff");

    // Host allowlist and CSRF header still apply through the gateway.
    const evil = await request({ path: "/", port: 18997, tls: true, headers: { host: "evil.example:18997" } });
    assert.equal(evil.status, 403);
    const csrf = await request({ method: "POST", path: "/api/login", port: 18997, tls: true, headers: { host: "localhost:18997", "content-type": "application/json" } }, "{}");
    assert.equal(csrf.status, 403);
    console.log("https OK");
  } finally {
    panel.kill(); gate.close();
  }
})().catch((e) => { console.error(e); process.exit(1); });
