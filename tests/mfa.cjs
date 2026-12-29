// Optional TOTP second factor for the signed-in account. No real credentials are used.
const { spawn, spawnSync } = require("node:child_process");
const { once } = require("node:events");
const crypto = require("node:crypto");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path"), assert = require("node:assert/strict");

const work = fs.mkdtempSync(path.join(os.tmpdir(), "hera-mfa-"));
const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const port = 19012;
const origin = `http://127.0.0.1:${port}`;
const env = { ...process.env, HERA_BIND: `127.0.0.1:${port}`, HERA_DATA: path.join(work, "data") };

function base32(secret) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let buffer = 0, bits = 0;
  const out = [];
  for (const ch of secret) {
    const value = alphabet.indexOf(ch);
    assert.ok(value >= 0, `invalid base32 in ${secret}`);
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
  const key = base32(secret);
  const msg = Buffer.alloc(8);
  msg.writeBigUInt64BE(BigInt(counter));
  const mac = crypto.createHmac("sha1", key).update(msg).digest();
  const offset = mac[19] & 0x0f;
  const value = (mac.readUInt32BE(offset) & 0x7fffffff) % 1000000;
  return String(value).padStart(6, "0");
}
const step = () => Math.floor(Date.now() / 1000 / 30);
// A code guaranteed not to match any accepted time window.
function wrongCode(...secrets) {
  const now = step();
  for (let n = 0; ; n++) {
    const code = String(n).padStart(6, "0");
    if (secrets.every((secret) => ![-1, 0, 1].some((d) => hotp(secret, now + d) === code))) return code;
  }
}

(async () => {
  const demo = spawnSync(exe, ["init-demo"], { cwd: work, env, encoding: "utf8" });
  assert.equal(demo.status, 0, demo.stderr);
  const pass = Object.fromEntries(demo.stdout.trim().split(/\r?\n/).map((line) => line.split(" ")));
  const originalSecrets = Object.values(pass);
  const service = spawn(exe, ["serve"], { cwd: work, env });
  let logs = "";
  service.stderr.on("data", (chunk) => { logs += chunk.toString(); });
  try {
    await Promise.race([once(service.stdout, "data"), once(service, "exit").then(() => { throw Error("Panel failed to start"); })]);

    const post = (route, body, cookie = "") =>
      fetch(origin + "/api/" + route, {
        method: "POST",
        headers: { "content-type": "application/json", "x-hera": "1", cookie },
        body: JSON.stringify(body),
      });
    const me = (cookie) => fetch(origin + "/api/me", { headers: { cookie } });
    const setCookies = (response) =>
      response.headers.getSetCookie
        ? response.headers.getSetCookie()
        : (response.headers.get("set-cookie") || "").split(/,(?=\s*[^;=]+=)/);
    const cookie = (response, name) => {
      const found = setCookies(response).find((value) => value.trim().startsWith(name + "="));
      return found ? found.trim().split(";")[0] : "";
    };
    const assertCookie = (response, name, ...flags) => {
      const value = setCookies(response).find((entry) => entry.trim().startsWith(name + "=")) || "";
      for (const flag of flags) assert.ok(value.includes(flag), `${name} cookie ${value} lacks ${flag}`);
    };
    const login = async (name, password = pass[name]) => {
      const response = await post("login", { name, password });
      assert.equal(response.status, 204, `ordinary login for ${name}`);
      assertCookie(response, "hera", "HttpOnly", "SameSite=Strict", "Max-Age=3600");
      return cookie(response, "hera");
    };
    const completeMfa = async (challenge, code) => {
      const response = await post("login/mfa", { code }, challenge);
      return response;
    };
    const freshChallenge = async (name, password = pass[name]) => {
      const response = await post("login", { name, password });
      assert.equal(response.status, 200);
      assert.deepEqual(await response.json(), { mfa: true });
      assert.equal(cookie(response, "hera"), "hera=", "partial login clears any panel session");
      assertCookie(response, "hera", "Max-Age=0");
      assertCookie(response, "hera_mfa", "HttpOnly", "SameSite=Strict", "Max-Age=300");
      const challenge = cookie(response, "hera_mfa");
      assert.match(challenge, /^hera_mfa=[A-Za-z0-9]{40}$/);
      return challenge;
    };

    // Without MFA enrollment, login behaves exactly as before.
    assert.equal((await post("login", { name: "admin", password: "wrong-password" })).status, 401);
    const first = await login("admin");
    const other = await login("admin");
    let current = await (await me(first)).json();
    assert.equal(current.mfa, false);
    assert.equal((await post("mfa", { action: "setup" })).status, 401);
    assert.equal((await post("mfa", { action: "setup" }, "hera=" + "0".repeat(40))).status, 401);
    assert.equal((await post("mfa", { action: "unknown" }, first)).status, 400);

    const noCsrf = await fetch(origin + "/api/mfa", {
      method: "POST",
      headers: { "content-type": "application/json", cookie: first },
      body: JSON.stringify({ action: "setup", password: pass.admin }),
    });
    assert.equal(noCsrf.status, 403, "setup requires the CSRF header");
    assert.equal((await post("mfa", { action: "setup" }, first)).status, 403, "setup requires the current password");
    assert.equal((await post("mfa", { action: "setup", password: "wrong-password" }, first)).status, 403, "setup rejects a wrong password");
    assert.equal((await me(first)).status, 200, "failed setup keeps the session");
    const setup = await post("mfa", { action: "setup", password: pass.admin }, first);
    assert.equal(setup.status, 200);
    const enrolled = await setup.json();
    assert.match(enrolled.secret, /^[A-Z2-7]{32}$/);
    assert.ok(enrolled.uri.startsWith(`otpauth://totp/HeraPanel:admin?secret=${enrolled.secret}`));
    assert.ok(enrolled.uri.includes("issuer=HeraPanel"));

    const s0 = step();
    const enableNow = hotp(enrolled.secret, s0);
    const bad = wrongCode(enrolled.secret);
    assert.equal((await post("mfa", { action: "enable", code: bad }, first)).status, 403);
    assert.equal((await post("mfa", { action: "enable", code: "12345" }, first)).status, 403);
    const enabled = await post("mfa", { action: "enable", code: enableNow }, first);
    assert.equal(enabled.status, 200, await enabled.clone().text());
    const { recovery_codes: codes } = await enabled.json();
    assert.equal(codes.length, 8);
    assert.equal(new Set(codes).size, 8);
    for (const code of codes) {
      assert.match(code, /^[A-Z2-9]{5}(?:-[A-Z2-9]{5}){3}$/);
      assert.equal(code.replaceAll("-", "").length, 20);
    }
    assert.equal((await (await me(first)).json()).mfa, true);
    assert.equal((await me(other)).status, 401, "enabling MFA revokes other sessions");
    assert.equal((await post("mfa", { action: "setup", password: pass.admin }, first)).status, 409, "already active");

    assert.equal((await post("logout", {}, first)).status, 204);
    assert.equal((await me(first)).status, 401, "logged out session is gone");
    const challenge = await freshChallenge("admin");
    assert.equal((await me("")).status, 401);
    assert.equal((await me(challenge)).status, 401, "a pending challenge is not a session");

    // Wrong code and a replayed enrollment code are refused without creating a session.
    assert.equal((await completeMfa(challenge, bad)).status, 403);
    assert.equal((await completeMfa(challenge, enableNow)).status, 403, "TOTP replay is refused");
    assert.equal((await me(challenge)).status, 401);
    const nextCode = hotp(enrolled.secret, step() + 1);
    const verified = await completeMfa(challenge, nextCode);
    assert.equal(verified.status, 204);
    const session = cookie(verified, "hera");
    assert.match(session, /^hera=[A-Za-z0-9]{40}$/);
    assertCookie(verified, "hera", "HttpOnly", "SameSite=Strict", "Max-Age=3600");
    assert.equal(cookie(verified, "hera_mfa"), "hera_mfa=", "challenge cookie is cleared");
    assertCookie(verified, "hera_mfa", "Max-Age=0");
    current = await (await me(session)).json();
    assert.equal(current.name, "admin");
    assert.equal(current.mfa, true);

    // Recovery codes are single use; another unused code remains valid.
    assert.equal((await post("logout", {}, session)).status, 204);
    const ch1 = await freshChallenge("admin");
    const recovery = await completeMfa(ch1, codes[0]);
    assert.equal(recovery.status, 204);
    const recSession = cookie(recovery, "hera");
    assert.equal((await me(recSession)).status, 200);
    assert.equal((await post("logout", {}, recSession)).status, 204);
    const ch2 = await freshChallenge("admin");
    assert.equal((await completeMfa(ch2, codes[0])).status, 403, "used recovery code is refused");
    const recovery2 = await completeMfa(ch2, codes[1]);
    assert.equal(recovery2.status, 204);
    const session2 = cookie(recovery2, "hera");
    assert.equal((await me(session2)).status, 200);

    // Disabling requires the current password and a fresh factor; failures change nothing.
    const otherSession = cookie(await completeMfa(await freshChallenge("admin"), codes[3]), "hera");
    assert.equal((await me(otherSession)).status, 200);
    assert.equal((await post("mfa", { action: "disable", password: "wrong-password", code: codes[2] }, session2)).status, 403);
    assert.equal((await post("mfa", { action: "disable", password: pass.admin, code: wrongCode(enrolled.secret) }, session2)).status, 403);
    assert.equal((await me(otherSession)).status, 200, "failed disable keeps sessions");
    const disabled = await post("mfa", { action: "disable", password: pass.admin, code: codes[2] }, session2);
    assert.equal(disabled.status, 200);
    assert.deepEqual(await disabled.json(), { enabled: false });
    assert.equal((await me(otherSession)).status, 401, "disabling MFA revokes other sessions");
    assert.equal((await (await me(session2)).json()).mfa, false);
    assert.equal((await post("mfa", { action: "disable", password: pass.admin, code: codes[3] }, session2)).status, 409, "disable requires active MFA");
    assert.equal((await post("logout", {}, session2)).status, 204);
    assert.equal((await me(await login("admin"))).status, 200, "ordinary login works again after disabling");

    // A pending login challenge is invalidated by changing the account password.
    const studio = await login("studio");
    const studioSetup = await (await post("mfa", { action: "setup", password: pass.studio }, studio)).json();
    const studioCode = hotp(studioSetup.secret, step());
    assert.equal((await post("mfa", { action: "enable", code: studioCode }, studio)).status, 200);
    const pending = await freshChallenge("studio");
    const newStudioPassword = "studio-new-password-123";
    assert.equal((await post("password", { current_password: "wrong-password", new_password: newStudioPassword }, studio)).status, 403);
    const changed = await post("password", { current_password: pass.studio, new_password: newStudioPassword }, studio);
    assert.equal(changed.status, 204);
    pass.studio = newStudioPassword;
    assert.equal((await me(studio)).status, 401, "password change revokes the existing session");
    assert.equal((await completeMfa(pending, hotp(studioSetup.secret, step() + 1))).status, 401, "password change clears pending MFA challenges");
    const studioChallenge = await freshChallenge("studio");
    const verifiedStudio = await completeMfa(studioChallenge, hotp(studioSetup.secret, step() + 1));
    assert.equal(verifiedStudio.status, 204);
    const studioSession = cookie(verifiedStudio, "hera");
    assert.equal((await me(studioSession)).status, 200);
    assert.equal((await post("logout", {}, studioSession)).status, 204);

    // Failed second-factor attempts are throttled per account.
    const throttleChallenge = await freshChallenge("studio");
    const wrongStudio = wrongCode(studioSetup.secret);
    for (let i = 0; i < 8; i++) {
      assert.equal((await completeMfa(throttleChallenge, wrongStudio)).status, 403, `attempt ${i + 1}`);
    }
    assert.equal((await completeMfa(throttleChallenge, hotp(studioSetup.secret, step() + 1))).status, 429);

    // Security events are logged without passwords, TOTP secrets, recovery codes or sessions.
    await new Promise((resolve) => setTimeout(resolve, 100));
    for (const event of [
      "security.login_failed", "security.login_success", "security.logout",
      "security.mfa_setup_failed", "security.mfa_setup", "security.mfa_challenge",
      "security.mfa_enable_failed", "security.mfa_enabled",
      "security.mfa_login_failed", "security.mfa_disable_failed", "security.mfa_disabled",
      "security.password_change_failed", "security.password_changed",
    ]) {
      assert.ok(logs.includes(`"event":"${event}"`), `audit event missing: ${event}`);
    }
    for (const secret of [...originalSecrets, pass.admin, newStudioPassword, enrolled.secret, studioSetup.secret, ...codes]) {
      assert.ok(!logs.includes(secret), "audit log leaked a secret");
    }
    for (const token of [first, challenge, session, session2, studioSession]) {
      const value = token.split("=")[1];
      if (value) assert.ok(!logs.includes(value), "audit log leaked a session token");
    }
    console.log("mfa OK");
  } finally {
    service.kill();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
