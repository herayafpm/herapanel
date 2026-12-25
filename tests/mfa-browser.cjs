// Optional TOTP second factor in a real Chrome browser. No real credentials are used.
// Normal mode builds server credentials itself from `init-demo` in a temporary data dir.
// Set HERA_URL (and HERA_PASSWORDS JSON with an admin entry) to test an already running
// disposable server, for example a WSL build while running this script on Windows.
const { spawn, spawnSync } = require("node:child_process");
const { once } = require("node:events");
const crypto = require("node:crypto");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path"), assert = require("node:assert/strict");
const { chromium } = require(process.env.HERA_PLAYWRIGHT || "../.tools/node_modules/playwright-core");

const external = (process.env.HERA_URL || "").replace(/\/+$/, "");
const port = 19013;
const origin = external || `http://127.0.0.1:${port}`;
const work = external ? null : fs.mkdtempSync(path.join(os.tmpdir(), "hera-mfa-browser-"));
const exe = path.resolve(process.env.HERA_BIN || ("target/debug/hera" + (process.platform === "win32" ? ".exe" : "")));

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
function wrongCode(secret) {
  const now = step();
  for (let n = 0; ; n++) {
    const code = String(n).padStart(6, "0");
    if (![-1, 0, 1].some((d) => hotp(secret, now + d) === code)) return code;
  }
}

(async () => {
  let service = null;
  let pass;
  if (external) {
    pass = JSON.parse(process.env.HERA_PASSWORDS || "{}");
    assert.ok(typeof pass.admin === "string" && pass.admin.length > 0, "HERA_PASSWORDS JSON must include admin");
  } else {
    const env = { ...process.env, HERA_BIND: `127.0.0.1:${port}`, HERA_DATA: path.join(work, "data") };
    const demo = spawnSync(exe, ["init-demo"], { cwd: work, env, encoding: "utf8" });
    assert.equal(demo.status, 0, demo.stderr);
    pass = Object.fromEntries(demo.stdout.trim().split(/\r?\n/).map((line) => line.split(" ")));
    service = spawn(exe, ["serve"], { cwd: work, env });
    await Promise.race([once(service.stdout, "data"), once(service, "exit").then(() => { throw Error("Panel failed to start"); })]);
  }
  const browser = await chromium.launch({ channel: process.env.HERA_BROWSER_CHANNEL || "chrome", headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 850 } });
    page.setDefaultTimeout(15000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const assertMobile = async (label) => {
      await page.setViewportSize({ width: 390, height: 844 });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${label} overflows horizontally on mobile`);
      await page.setViewportSize({ width: 1280, height: 850 });
    };
    const login = async (password) => {
      await page.getByRole("heading", { name: "Masuk ke panel" }).waitFor();
      await page.getByLabel("Nama pengguna").fill("admin");
      await page.getByLabel("Kata sandi", { exact: true }).fill(password);
      await page.getByRole("button", { name: "Masuk", exact: true }).click();
    };

    await page.goto(origin + "/");
    await page.getByRole("heading", { name: "Masuk ke panel" }).waitFor();
    await assertMobile("login form");
    await login(pass.admin);
    await page.getByRole("heading", { name: "Ringkasan server" }).waitFor();

    // Enroll from the account settings panel after re-entering the current password.
    await page.locator(".tool-directory").getByRole("button", { name: "Verifikasi dua faktor", exact: true }).click();
    await assertMobile("MFA setup form");
    await page.getByLabel("Kata sandi saat ini").fill("wrong-password");
    await page.getByRole("button", { name: "Aktifkan verifikasi dua faktor", exact: true }).click();
    await page.getByRole("alert").filter({ hasText: "Kata sandi saat ini salah." }).waitFor();
    await page.getByLabel("Kata sandi saat ini").fill(pass.admin);
    await page.getByRole("button", { name: "Aktifkan verifikasi dua faktor", exact: true }).click();
    await page.locator("p", { hasText: "Kunci rahasia" }).locator("code").waitFor();
    await assertMobile("MFA secret setup");
    const secret = (await page.locator("p", { hasText: "Kunci rahasia" }).locator("code").textContent() || "").trim();
    assert.match(secret, /^[A-Z2-7]{32}$/);
    const uri = (await page.locator("p", { hasText: "Tautan otpauth" }).locator("code").textContent() || "").trim();
    assert.equal(uri, `otpauth://totp/HeraPanel:admin?secret=${secret}&issuer=HeraPanel&algorithm=SHA1&digits=6&period=30`);
    await page.getByLabel("Kode verifikasi", { exact: true }).fill(hotp(secret, step()));
    await page.getByRole("button", { name: "Aktifkan", exact: true }).click();
    await page.getByRole("heading", { name: "Simpan kode pemulihan" }).waitFor();
    await assertMobile("MFA recovery codes");
    const codes = await page.locator("main.workspace ul li code").allTextContents();
    assert.equal(codes.length, 8);
    assert.equal(new Set(codes).size, 8);
    for (const code of codes) {
      assert.match(code, /^[A-Z2-9]{5}(?:-[A-Z2-9]{5}){3}$/);
      assert.equal(code.replaceAll("-", "").length, 20);
    }
    await page.getByRole("button", { name: "Selesai", exact: true }).click();
    await page.getByRole("heading", { name: "Ringkasan server" }).waitFor();

    // A new sign-in stops at the second-factor form; wrong code keeps the session absent.
    await page.getByRole("button", { name: "Keluar", exact: true }).click();
    await login(pass.admin);
    await page.getByRole("button", { name: "Verifikasi", exact: true }).waitFor();
    await assertMobile("MFA login verification form");
    await page.getByLabel("Kode verifikasi", { exact: true }).fill(wrongCode(secret));
    await page.getByRole("button", { name: "Verifikasi", exact: true }).click();
    await page.getByRole("alert").filter({ hasText: "Kode verifikasi dua faktor salah." }).waitFor();
    await page.getByLabel("Kode verifikasi", { exact: true }).fill(hotp(secret, step() + 1));
    await page.getByRole("button", { name: "Verifikasi", exact: true }).click();
    await page.getByRole("heading", { name: "Ringkasan server" }).waitFor();
    await page.reload();
    await page.getByRole("heading", { name: "Ringkasan server" }).waitFor();

    // Disabling needs the current password and an unused recovery code.
    await page.locator(".tool-directory").getByRole("button", { name: "Verifikasi dua faktor", exact: true }).click();
    await page.getByText("Verifikasi dua faktor aktif.", { exact: false }).waitFor();
    await assertMobile("MFA disable form");
    await page.getByLabel("Kata sandi saat ini").fill("wrong-password");
    await page.getByLabel("Kode verifikasi atau kode pemulihan").fill(codes[0]);
    await page.getByRole("button", { name: "Nonaktifkan", exact: true }).click();
    await page.getByRole("alert").filter({ hasText: "Kata sandi saat ini salah." }).waitFor();
    await page.getByLabel("Kata sandi saat ini").fill(pass.admin);
    await page.getByLabel("Kode verifikasi atau kode pemulihan").fill(codes[0]);
    await page.getByRole("button", { name: "Nonaktifkan", exact: true }).click();
    await page.getByRole("heading", { name: "Ringkasan server" }).waitFor();

    // Ordinary login works again, and the account panel shows enrollment is available.
    await page.getByRole("button", { name: "Keluar", exact: true }).click();
    await login(pass.admin);
    await page.getByRole("heading", { name: "Ringkasan server" }).waitFor();
    assert.equal(await page.getByRole("button", { name: "Verifikasi", exact: true }).count(), 0);
    await page.locator(".tool-directory").getByRole("button", { name: "Verifikasi dua faktor", exact: true }).click();
    await page.getByRole("button", { name: "Aktifkan verifikasi dua faktor", exact: true }).waitFor();
    await page.getByRole("button", { name: "Batal", exact: true }).click();
    await page.getByRole("heading", { name: "Ringkasan server" }).waitFor();
    assert.deepEqual(errors, []);
    console.log("mfa browser OK");
  } finally {
    await browser.close();
    if (service) service.kill();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
