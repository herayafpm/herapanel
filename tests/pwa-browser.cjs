// Real Chrome test for the PWA manifest, service worker, cached assets and offline shell.
// Set HERA_URL and HERA_PASSWORDS JSON to test an existing server; otherwise start the local debug binary.
const { spawn, spawnSync } = require("node:child_process");
const { once } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const assert = require("node:assert/strict");
const { chromium } = require(process.env.HERA_PLAYWRIGHT || "../.tools/node_modules/playwright-core");

const external = (process.env.HERA_URL || "").replace(/\/+$/, "");
const port = 19014;
const origin = external || `http://127.0.0.1:${port}`;
const work = external ? null : fs.mkdtempSync(path.join(os.tmpdir(), "hera-pwa-browser-"));
const exe = path.resolve(process.env.HERA_BIN || ("target/debug/hera" + (process.platform === "win32" ? ".exe" : "")));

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
    const context = await browser.newContext({ viewport: { width: 1280, height: 850 }, serviceWorkers: "allow" });
    const page = await context.newPage();
    page.setDefaultTimeout(20000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const client = await context.newCDPSession(page);
    await client.send("Page.enable");
    await page.goto(origin + "/");
    await page.getByRole("heading", { name: "Masuk ke panel" }).waitFor();
    await page.getByLabel("Nama pengguna").fill("admin");
    await page.getByLabel("Kata sandi", { exact: true }).fill(pass.admin);
    await page.getByRole("button", { name: "Masuk", exact: true }).click();
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();

    const sw = await page.evaluate(async () => {
      const registration = await Promise.race([
        navigator.serviceWorker.ready,
        new Promise((_, reject) => setTimeout(() => reject(Error("service worker timeout")), 10000)),
      ]);
      return { active: Boolean(registration.active), scope: registration.scope };
    });
    assert.equal(sw.active, true, "service worker active");
    assert.equal(sw.scope, origin + "/");

    await page.reload();
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    await page.waitForFunction(() => Boolean(navigator.serviceWorker.controller));
    await page.locator(".tool-directory").getByRole("button", { name: "Ubah kata sandi", exact: true }).click();
    await page.getByRole("heading", { name: "Ubah kata sandi" }).waitFor();
    await page.waitForFunction(async () => {
      const cache = await caches.open("hera-static-v1");
      const paths = (await cache.keys()).map((request) => new URL(request.url).pathname);
      return paths.includes("/") && paths.includes("/app.js") && paths.includes("/manifest.webmanifest") && paths.some((path) => path.startsWith("/assets/chunks/"));
    });

    const manifest = await client.send("Page.getAppManifest");
    assert.match(manifest.url, /\/manifest\.webmanifest$/);
    assert.deepEqual(manifest.errors, []);
    const manifestJson = JSON.parse(manifest.data);
    assert.equal(manifestJson.display, "standalone");
    assert.equal(manifestJson.start_url, "/");
    const installability = await client.send("Page.getInstallabilityErrors");
    const blockingErrors = installability.installabilityErrors.filter((item) => item.errorId !== "in-incognito");
    assert.deepEqual(blockingErrors, [], "Chrome reports no installability errors besides the incognito test session");
    const cached = await page.evaluate(async () => {
      const cache = await caches.open("hera-static-v1");
      return (await cache.keys()).map((request) => new URL(request.url).pathname);
    });
    assert.ok(cached.includes("/"));
    assert.ok(cached.includes("/app.js"));
    assert.ok(cached.some((path) => path.startsWith("/assets/chunks/")));

    await context.setOffline(true);
    await page.reload();
    await page.locator(".auth-page, .app-shell").first().waitFor({ timeout: 15000 });
    assert.equal(await page.locator(".boot-screen").count(), 0, "cached shell runs instead of browser offline error");
    assert.ok((await page.locator("#root").innerText()).length > 0);
    await context.setOffline(false);
    assert.deepEqual(errors, []);
    console.log("pwa browser OK", { cached: cached.length });
  } finally {
    await browser.close();
    if (service) service.kill();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
