// UI-only test with a mocked API. Requires Chrome and playwright-core.
// Set HERA_PLAYWRIGHT to the installed playwright-core module path if not using .tools.
const { chromium } = require(process.env.HERA_PLAYWRIGHT || "../.tools/node_modules/playwright-core");
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");

const root = path.resolve(__dirname, "..", "ui");
const sites = [
  { id: 1, domain: "one.example", owner: "customer", app: "PHP", mode: "Native", state: "ready", cpu: 50, ram: 256, volume: 1, tasks: 64 },
  { id: 2, domain: "two.example", owner: "customer", app: "WordPress", mode: "Container", state: "ready", cpu: 50, ram: 256, volume: 1, tasks: 64 },
];
const admin = { id: 1, name: "admin", role: "admin", linux: true, mail: true, sites, accounts: [], plans: [] };
const customer = { id: 2, name: "customer", role: "customer", linux: true, mail: false, sites,
  accounts: [{ id: 2, name: "customer", package: "Basic", used: 2, slots: 5, disk: 10 }], plans: [] };

(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  const errors = [];
  let session = admin;
  let linked = false;
  let connectedSite = null;
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 850 } });
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("https://panel.test/**", async (route) => {
      const pathname = new URL(route.request().url()).pathname;
      if (pathname === "/api/me") return route.fulfill({ json: session });
      if (pathname === "/api/mail") return route.fulfill({ json: { backups: [], domains: [], mailboxes: [], aliases: [], schedules: [], offsite: [] } });
      if (pathname === "/api/modules") return route.fulfill({ json: { modules: [], collector: { state: "missing", updated: 0 }, plan: null } });
      if (pathname === "/api/monitor") return route.fulfill({ json: { now: 0, collector: { state: "missing", last: null }, server: null, sites: [], totals: null, alerts: [] } });
      if (pathname === "/api/staging") return route.fulfill({ json: { role: "production", staging: null } });
      if (pathname === "/api/ops") {
        const body = route.request().postDataJSON();
        if (!body.job) return route.fulfill({ json: { job: 1 } });
        return route.fulfill({ json: { state: "done", result: {
          git: linked, git_fetch: false, release: "", rollback: false, external: false,
          public: { dns: false, tls: "none" }, schedule: { hours: 0, next: 0 }, snapshots: [],
          entries: [], free: 1000000,
        } } });
      }
      if (pathname === "/api/github") {
        const body = route.request().postDataJSON();
        if (body.action === "status") return route.fulfill({ json: { state: "connected", configured: true, login: "test-user" } });
        if (body.action === "repositories") return route.fulfill({ json: { state: "connected", repositories: [
          { id: 42, name: "test-user/private-repo", private: true, branch: "main", size_kib: 10 },
        ], truncated: false } });
        if (body.action === "connect") {
          connectedSite = body.site; linked = true;
          return route.fulfill({ json: { state: "linked", repository: "test-user/private-repo", branch: "main" } });
        }
      }
      if (pathname === "/" || pathname === "/app.js") return route.fulfill({
        status: 200, contentType: pathname === "/" ? "text/html" : "text/javascript",
        body: fs.readFileSync(path.join(root, pathname === "/" ? "index.html" : "app.js")),
      });
      return route.fulfill({ status: 404, body: "Not found" });
    });
    await page.goto("https://panel.test/");
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    if (process.env.HERA_SCREENSHOT) await page.screenshot({ path: process.env.HERA_SCREENSHOT, fullPage: true });
    const capture = async (name, fullPage = false) => {
      if (process.env.HERA_SCREENSHOT_DIR) {
        fs.mkdirSync(process.env.HERA_SCREENSHOT_DIR, { recursive: true });
        await page.screenshot({ path: path.join(process.env.HERA_SCREENSHOT_DIR, `${name}.png`), fullPage, animations: "disabled" });
      }
    };
    await capture("dashboard", true);
    await page.getByRole("button", { name: "Git", exact: true }).click();
    assert.equal(await page.getByRole("region", { name: "Pilih situs" }).getByText("one.example").count(), 1);
    await capture("pilih-situs");
    await page.getByRole("region", { name: "Pilih situs" }).getByRole("button", { name: /one\.example/ }).click();
    await page.getByRole("heading", { name: "Hubungkan GitHub" }).waitFor();
    assert.equal(await page.locator("dialog[open]").count(), 0);
    await page.getByRole("button", { name: "Muat repositori" }).click();
    await page.getByLabel("Repositori", { exact: true }).selectOption("42");
    await capture("github");
    await page.getByRole("button", { name: "Hubungkan repositori" }).click();
    await page.getByText("Repositori tersambung. Tinjau commit sebelum menerbitkan.").waitFor();
    assert.equal(connectedSite, 1);
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "File Manager", exact: true }).click();
    await page.getByText(/MiB tersedia/).waitFor();
    await capture("file-manager");
    await page.getByRole("button", { name: "Berkas baru" }).click();
    await page.locator(".cm-content").fill("contoh draf");
    page.once("dialog", (dialog) => dialog.dismiss());
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "Backup", exact: true }).click();
    assert.equal(await page.locator(".cm-content").count(), 1, "cancel keeps the unsaved draft");
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "Backup", exact: true }).click();
    await page.getByRole("heading", { name: "Restic · lokal" }).waitFor();
    await capture("backup");
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "Volume", exact: true }).click();
    await page.getByRole("heading", { name: /Volume ext4/ }).waitFor();
    await capture("volume");
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "DNS & HTTPS", exact: true }).click();
    await page.getByRole("heading", { name: "DNS publik dan sertifikat" }).waitFor();
    await capture("dns");
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "site page overflows on mobile");
    await page.setViewportSize({ width: 1280, height: 850 });
    await page.getByRole("region", { name: "one.example" }).getByRole("button", { name: "Kembali ke daftar", exact: true }).click();
    await page.locator("aside").getByRole("button", { name: "Situs web" }).click();
    await capture("situs");
    await page.locator("aside").getByRole("button", { name: "Akun hosting" }).click();
    await capture("akun");
    await page.locator("aside").getByRole("button", { name: "Ringkasan" }).click();
    for (const name of ["Monitoring", "Module Manager", "Email internal"]) {
      await page.locator("aside").getByRole("button", { name }).click();
      const panel = page.getByRole("region", { name });
      await panel.waitFor();
      assert.equal(await page.locator("dialog[open]").count(), 0);
      await panel.getByRole("button", { name: name === "Monitoring" ? "Kembali" : "Tutup", exact: true }).click();
    }
    await page.getByRole("button", { name: "+ Tambah situs" }).click();
    await page.locator(".editor-page").getByRole("heading", { name: "Tambah situs" }).waitFor();
    assert.equal(await page.locator("dialog[open]").count(), 0);
    await page.locator(".editor-page").getByRole("button", { name: "Batal" }).click();
    await page.getByRole("searchbox", { name: "Cari" }).fill("Git");
    assert.equal(await page.getByRole("button", { name: "Git", exact: true }).count(), 1);
    assert.equal(await page.getByRole("button", { name: "Backup", exact: true }).count(), 0);
    session = customer;
    await page.setViewportSize({ width: 390, height: 844 });
    await page.reload();
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    assert.equal(await page.getByRole("button", { name: "Git", exact: true }).count(), 0);
    assert.equal(await page.getByRole("button", { name: "Tambah situs", exact: true }).count(), 1);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "mobile page overflows horizontally");
    assert.deepEqual(errors, []);
    console.log("tool directory browser OK");
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
