// Authentication hardening: login does not revive an old session cookie, MFA disable revokes
// other sessions, and password re-authentication is throttled. No real credentials are used.
const { spawn, spawnSync } = require("node:child_process");
const { once } = require("node:events");
const crypto = require("node:crypto");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path"), assert = require("node:assert/strict");

const work = fs.mkdtempSync(path.join(os.tmpdir(), "hera-hardening-"));
const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const origin = "http://127.0.0.1:19023";
const env = { ...process.env, HERA_BIND: "127.0.0.1:19023", HERA_DATA: path.join(work, "data"), HERA_PROVISION: "1" };

function base32(secret) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let buffer = 0, bits = 0;
  const out = [];
  for (const ch of secret) {
    const value = alphabet.indexOf(ch);
    if (value < 0) throw Error("invalid base32");
    buffer = (buffer << 5) | value;
    bits += 5;
    if (bits >= 8) {
      bits -= 8;
      out.push((buffer >> bits) & 0xff);
    }
  }
  return Buffer.from(out);
}
function hotp(secret, counter) {
  const msg = Buffer.alloc(8);
  msg.writeBigUInt64BE(BigInt(counter));
  const mac = crypto.createHmac("sha1", base32(secret)).update(msg).digest();
  const offset = mac[19] & 0x0f;
  return String((mac.readUInt32BE(offset) & 0x7fffffff) % 1000000).padStart(6, "0");
}
const step = () => Math.floor(Date.now() / 1000 / 30);

(async () => {
  const demo = spawnSync(exe, ["init-demo"], { cwd: work, env, encoding: "utf8" });
  assert.equal(demo.status, 0, demo.stderr);
  const pass = Object.fromEntries(demo.stdout.trim().split(/\r?\n/).map((line) => line.split(" ")));
  const service = spawn(exe, ["serve"], { cwd: work, env });
  try {
    await Promise.race([once(service.stdout, "data"), once(service, "exit").then(() => { throw Error("Panel failed to start"); })]);
    const post = (route, body, cookie = "") => fetch(origin + "/api/" + route, {
      method: "POST", headers: { cookie, "content-type": "application/json", "x-hera": "1" }, body: JSON.stringify(body),
    });
    const setCookies = (response) => response.headers.getSetCookie
      ? response.headers.getSetCookie()
      : (response.headers.get("set-cookie") || "").split(/,(?=\s*[^;=]+=)/);
    const sessionCookie = (response) => {
      const found = setCookies(response).find((value) => value.trim().startsWith("hera="));
      assert.ok(found, "session cookie present");
      return found.trim().split(";")[0];
    };
    const login = async (name) => {
      const response = await post("login", { name, password: pass[name] });
      assert.equal(response.status, 204);
      return sessionCookie(response);
    };
    const me = (cookie) => fetch(origin + "/api/me", { headers: { cookie } });

    const admin = await login("admin");
    const studio = await login("studio");
    // Re-login with an existing cookie must return only the new session cookie; the middleware
    // must not append the old cookie after it (the browser would keep the old account).
    const relogin = await post("login", { name: "studio", password: pass.studio }, admin);
    assert.equal(relogin.status, 204);
    const issued = setCookies(relogin).filter((value) => value.trim().startsWith("hera="));
    assert.equal(issued.length, 1, "only the new session cookie is issued");
    assert.equal(issued[0].trim().split(";")[0], sessionCookie(relogin));
    assert.ok(issued[0].includes("Max-Age=3600"));
    assert.notEqual(issued[0].trim().split(";")[0], admin, "old session cookie is not reissued");
    assert.equal((await me(admin)).status, 200, "switching accounts does not revoke other sessions");
    const studioSecond = sessionCookie(relogin);

    // Enabling MFA keeps the current session active.
    const setup = await post("mfa", { action: "setup", password: pass.studio }, studioSecond);
    assert.equal(setup.status, 200);
    const { secret } = await setup.json();
    const enabled = await post("mfa", { action: "enable", code: hotp(secret, step()) }, studioSecond);
    assert.equal(enabled.status, 200);
    assert.equal((await me(studio)).status, 401, "enabling MFA revokes the older session");
    // Starting an MFA login while a session cookie is present must clear it, not renew it.
    const challenge = await post("login", { name: "studio", password: pass.studio }, studioSecond);
    assert.equal(challenge.status, 200);
    assert.deepEqual(await challenge.json(), { mfa: true });
    const cookies = setCookies(challenge);
    assert.ok(cookies.some((value) => value.trim().startsWith("hera_mfa=")), "challenge cookie present");
    const panelCookies = cookies.filter((value) => value.trim().startsWith("hera="));
    assert.equal(panelCookies.length, 1, "old session cookie is not reissued during challenge");
    assert.ok(panelCookies[0].includes("Max-Age=0"), "existing panel session cookie is cleared");
    assert.equal((await me(studioSecond)).status, 200, "MFA challenge does not invalidate the current session");

    // Deleting a site requires the current password; failed attempts are throttled per actor.
    const customer = await login("aksara");
    for (let attempt = 0; attempt < 8; attempt++) {
      const response = await post("manage", {
        action: "Delete", kind: "site", id: 1, confirm: "aksara.example", password: "wrong password 123",
      }, customer);
      assert.equal(response.status, 403, `delete attempt ${attempt + 1}`);
    }
    const deleteBlocked = await post("manage", {
      action: "Delete", kind: "site", id: 1, confirm: "aksara.example", password: pass.aksara,
    }, customer);
    assert.equal(deleteBlocked.status, 429, "site delete reauth is throttled");

    // Full restore is admin-only and also requires re-authentication; throttle it the same way.
    for (let attempt = 0; attempt < 8; attempt++) {
      const response = await post("ops", {
        site: 1, kind: "restore_full", payload: { snapshot: "a".repeat(64) }, password: "wrong password 123",
      }, admin);
      assert.equal(response.status, 403, `restore attempt ${attempt + 1}`);
    }
    const restoreBlocked = await post("ops", {
      site: 1, kind: "restore_full", payload: { snapshot: "a".repeat(64) }, password: pass.admin,
    }, admin);
    assert.equal(restoreBlocked.status, 429, "full restore reauth is throttled");

    // A throttled actor does not block another actor's unrelated session/operations.
    assert.equal((await me(studioSecond)).status, 200);
    console.log("security hardening OK");
  } finally {
    service.kill();
  }
})().catch((error) => { console.error(error); process.exit(1); });
