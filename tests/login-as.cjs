// One-time login-as sessions for admin/reseller opening a customer panel. Uses port 18995.
const { spawn, spawnSync } = require("node:child_process");
const assert = require("node:assert/strict");
const { once } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const work = fs.mkdtempSync(path.join(os.tmpdir(), "hera-loginas-"));
const env = { ...process.env, HERA_BIND: "127.0.0.1:18995", HERA_DATA: path.join(work, "data"), HERA_PROVISION: "1" };
const base = "http://127.0.0.1:18995";

(async () => {
  const demo = spawnSync(exe, ["init-demo"], { cwd: work, env, encoding: "utf8" });
  assert.equal(demo.status, 0, demo.stderr);
  const passwords = Object.fromEntries([...demo.stdout.matchAll(/^(\w+) (\S+)/gm)].map((match) => [match[1], match[2]]));
  const service = spawn(exe, ["serve"], { cwd: os.tmpdir(), env });
  try {
    await once(service.stdout, "data");
    const post = async (url, body, headers = {}) => fetch(base + url, {
      method: "POST",
      headers: { "content-type": "application/json", "x-hera": "1", ...headers },
      body: JSON.stringify(body),
    });
    const login = async (name) => {
      const response = await post("/api/login", { name, password: passwords[name] });
      assert.equal(response.status, 204, await response.text());
      return response.headers.get("set-cookie").split(";")[0];
    };
    const me = async (headers) => {
      const response = await fetch(base + "/api/me", { headers });
      return { status: response.status, data: response.status === 200 ? await response.json() : await response.text() };
    };

    const admin = await login("admin");
    assert.equal((await post("/api/login/as", { account: 3 }, { cookie: admin })).status, 200);
    let created = await post("/api/login/as", { account: 3 }, { cookie: admin });
    assert.equal(created.status, 200);
    let grant = await created.json();
    assert.match(grant.url, /^\/\?login_as=[A-Za-z0-9]{40}$/);
    const linkToken = grant.url.split("login_as=")[1];
    let exchange = await post("/api/login/as/exchange", { token: linkToken });
    if (exchange.status !== 200) throw Error(await exchange.text());
    assert.equal(exchange.headers.get("set-cookie"), null, "login-as does not overwrite the admin cookie");
    const customerSession = await exchange.json();
    assert.match(customerSession.token, /^[A-Za-z0-9]{40}$/);
    const customer = await me({ "x-hera-session": customerSession.token });
    assert.equal(customer.status, 200);
    assert.equal(customer.data.id, 3);
    assert.equal(customer.data.name, "aksara");
    assert.equal(customer.data.role, "customer");
    assert.deepEqual(customer.data.sites.map((site) => site.owner), ["aksara", "aksara"]);
    assert.equal((await post("/api/login/as/exchange", { token: linkToken })).status, 401, "login-as link is single use");
    assert.equal((await me({ cookie: admin })).data.role, "admin", "admin session remains active");

    // Logout with the header session only removes the impersonated session, not the admin cookie.
    const logout = await post("/api/logout", {}, { "x-hera-session": customerSession.token });
    assert.equal(logout.status, 204);
    assert.equal(logout.headers.get("set-cookie"), null);
    assert.equal((await me({ "x-hera-session": customerSession.token })).status, 401);
    assert.equal((await me({ cookie: admin })).data.role, "admin");

    const reseller = await login("studio");
    assert.equal((await post("/api/login/as", { account: 3 }, { cookie: reseller })).status, 200);
    assert.equal((await post("/api/login/as", { account: 5 }, { cookie: reseller })).status, 403, "reseller only opens child accounts");
    const aksara = await login("aksara");
    assert.equal((await post("/api/login/as", { account: 4 }, { cookie: aksara })).status, 403, "customers cannot login-as");
    console.log("login-as OK");
  } finally {
    service.kill();
    fs.rmSync(work, { recursive: true, force: true });
  }
})().catch((error) => { console.error(error); process.exit(1); });
