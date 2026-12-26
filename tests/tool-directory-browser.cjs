// UI-only test with a mocked API. Requires Chrome and playwright-core.
// Set HERA_PLAYWRIGHT to the installed playwright-core module path if not using .tools.
const { chromium } = require(process.env.HERA_PLAYWRIGHT || "../.tools/node_modules/playwright-core");
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");

const root = path.resolve(__dirname, "..", "ui");
const sites = [
  { id: 1, domain: "one.example", owner: "customer", ownerId: 2, mode: "Native", state: "ready", cpu: 50, ram: 256, volume: 1, tasks: 64 },
  { id: 2, domain: "two.example", owner: "other", ownerId: 3, mode: "Container", state: "ready", cpu: 50, ram: 256, volume: 1, tasks: 64 },
];
const admin = { id: 1, name: "admin", role: "admin", linux: true, mail: true, phpmyadmin: "http://127.0.0.1:19444/", sites, accounts: [{ id: 2, name: "customer", role: "customer", used: 2, slots: 5, disk: 10, package: "Basic" }], plans: [] };
const customer = { id: 2, name: "customer", role: "customer", linux: true, mail: false, phpmyadmin: "http://127.0.0.1:19444/", sites: [sites[0]],
  accounts: [{ id: 2, name: "customer", package: "Basic", used: 1, slots: 5, disk: 10 }], plans: [] };

(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  const uploadDir = fs.mkdtempSync(path.join(require("node:os").tmpdir(), "hera-upload-ui-"));
  const uploadFixture = path.join(uploadDir, "resume.bin"), cancelFixture = path.join(uploadDir, "cancel.bin"), errorFixture = path.join(uploadDir, "error.bin"), finishFixture = path.join(uploadDir, "finish.bin");
  fs.writeFileSync(uploadFixture, Buffer.alloc(600000, 97));
  fs.writeFileSync(cancelFixture, Buffer.alloc(600000, 98));
  fs.writeFileSync(errorFixture, Buffer.alloc(600000, 99));
  fs.writeFileSync(finishFixture, Buffer.alloc(32, 100));
  const errors = [];
  let session = admin;
  let linked = false;
  let connectedSite = null;
  const opsRequests = [];
  const passwordRequests = [];
  const databaseRequests = [];
  let dbView = { mode: "Shared", wanted: "Shared", state: "idle", budget: { budget: 1024, reserved: 0 } };
  let holdDb = false, releaseDb, markDb;
  let inspectFails = false;
  const dbHeld = new Promise((resolve) => { markDb = resolve; });
  let holdMe = false, releaseMe;
  let markHeld;
  const meHeld = new Promise((resolve) => { markHeld = resolve; });
  let trashEntries = [];
  let folderIsEmpty = false;
  let redirectRules = [];
  let domainAliases = [];
  let cronJobs = [];
  let protect = { paths: [], users: [] };
  let blockedIps = [];
  const mailData = { backups: [], domains: ["aksara.mail.test"], antispam: { enabled: false, required_score: 5, whitelist: [], blacklist: [], rewrite_subject: false }, mailboxes: [{ address: "alice@aksara.mail.test", quota: 100, usedKiB: 10 }], aliases: [], schedules: [], offsite: [], assignments: [], customers: [] };
  let databaseUsers = [];
  let extraDatabases = [];
  let backupSchedule = { hours: 0, next: 0, keep: 0 };
  let backupControl = { schedule: { at: "02:30", delay_minutes: 5 }, request: null };
  const backupRequests = [];
  let routing = "index.php";
  let phpVersions = [{ version: "8.5", enabled: true, sites: 0 }, { version: "8.4", enabled: true, sites: 0 }, { version: "8.3", enabled: true, sites: 2 }, { version: "8.2", enabled: true, sites: 0 }];
  const phpRequests = [];
  let sftpAccounts = [];
  let sftpHostKey = { fingerprint: "SHA256:" + "H".repeat(43), type: "ssh-ed25519", comment: "hera-sftp host key" };
  let phpInfo = { version: "8.3", memory_limit: 64, upload_max_filesize: 8, post_max_size: 8, max_execution_time: 30 };
  let sieveState = { rules: [], vacation: { enabled: false, subject: "", message: "", days: 7 }, antispam: { enabled: false, action: "junk", whitelist: [], blacklist: [] }, active: "", script_active: false, previous: "", scripts: [] };
  const sieveRequests = [];
  const antispamRequests = [];
  let usagePath = "";
  const uploadOffsets = new Map();
  let holdChunk = false, releaseChunk, markChunk, holdFinish = false, releaseFinish, markFinish;
  let failChunk = false, failFinish = false;
  const nextChunk = () => new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(Error("upload chunk was not reached")), 20000);
    holdChunk = true; markChunk = () => { clearTimeout(timer); resolve(); };
  });
  const nextFinish = () => new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(Error("upload finalization was not reached")), 20000);
    holdFinish = true; markFinish = () => { clearTimeout(timer); resolve(); };
  });
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 850 }, serviceWorkers: "block" });
    const page = await context.newPage();
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("https://panel.test/**", async (route) => {
      const pathname = new URL(route.request().url()).pathname;
      if (pathname === "/api/me") {
        const snapshot = session;
        if (holdMe) await new Promise((resolve) => { holdMe = false; releaseMe = resolve; markHeld(); });
        return route.fulfill({ json: snapshot });
      }
      if (pathname === "/api/password") {
        const body = route.request().postDataJSON();
        passwordRequests.push(body);
        return route.fulfill({ status: body.current_password === "correct/pass" ? 204 : 403, body: "" });
      }
      if (pathname === "/api/database") {
        const body = route.request().postDataJSON();
        databaseRequests.push(body);
        const snapshot = { ...dbView };
        if (body.action === "get" && holdDb) await new Promise((resolve) => { holdDb = false; releaseDb = resolve; markDb(); });
        if (body.action === "dedicate") dbView = { ...dbView, wanted: "Dedicated", ram: body.ram };
        if (body.action === "shared") dbView = { ...dbView, wanted: "Shared" };
        if (body.action === "discard") dbView = { ...dbView, leftover: null };
        return route.fulfill({ json: body.action === "get" ? snapshot : dbView });
      }
      if (pathname === "/api/mail") {
        const body = route.request().postData() ? route.request().postDataJSON() : null;
        if (!body) return route.fulfill({ json: mailData });
        if (body.action === "mail_status") return route.fulfill({ json: { backups: [] } });
        if (body.action === "sieve_get") return route.fulfill({ json: { ...mailData, sieve: sieveState } });
        if (body.action === "antispam_save") {
          antispamRequests.push(body);
          mailData.antispam = { enabled: body.enabled, required_score: body.required_score, whitelist: body.whitelist, blacklist: body.blacklist, rewrite_subject: body.rewrite_subject };
          return route.fulfill({ json: mailData });
        }
        if (body.action === "sieve_save") {
          sieveRequests.push(body);
          const antispam = body.antispam || sieveState.antispam;
          const active = body.rules.length || body.vacation.enabled || antispam.enabled;
          sieveState = { rules: body.rules, vacation: body.vacation, antispam, active: active ? "hera-panel" : "", script_active: active, previous: active ? "roundcube" : "", scripts: active ? ["hera-panel", "roundcube"] : ["roundcube"] };
          return route.fulfill({ json: { ...mailData, sieve: sieveState } });
        }
        return route.fulfill({ json: mailData });
      }
      if (pathname === "/api/modules") return route.fulfill({ json: { modules: [], collector: { state: "missing", updated: 0 }, plan: null } });
      if (pathname === "/api/php_versions") {
        const body = route.request().postDataJSON();
        phpRequests.push(body);
        if (body.action === "set") {
          const item = phpVersions.find((entry) => entry.version === body.version);
          if (item) item.enabled = body.enabled;
        }
        return route.fulfill({ json: { versions: phpVersions } });
      }
      if (pathname === "/api/backup") {
        const body = route.request().postDataJSON();
        backupRequests.push(body);
        if (body.action === "schedule") backupControl = { schedule: { at: body.at, delay_minutes: body.delay_minutes }, request: { action: "schedule", state: "done", at: body.at, delay_minutes: body.delay_minutes, message: "Jadwal backup disimpan." } };
        if (body.action === "reset") backupControl = { schedule: { at: "02:30", delay_minutes: 5 }, request: { action: "reset", state: "done", message: "Jadwal backup dikembalikan ke bawaan." } };
        if (body.action === "trigger") backupControl = { ...backupControl, request: { action: "trigger", state: "done", message: "Permintaan backup dikirim; status diperbarui setelah layanan selesai." } };
        return route.fulfill({ json: { ok: true, state: "queued", action: body.action } });
      }
      if (pathname === "/api/monitor") return route.fulfill({ json: { now: 1700000000, collector: { state: "ok", last: 1700000000 }, server: null, sites: session.sites.map((site) => ({ ...site, stopped: 0, metrics: { volume_used_pct: { v: 75, ts: 1700000000, stale: false }, volume_used_mib: { v: 3, ts: 1700000000, stale: false }, volume_total_mib: { v: 4, ts: 1700000000, stale: false }, volume_inode_pct: { v: 25, ts: 1699999000, stale: true } } })), totals: null, alerts: [{ scope: "site:1", domain: "one.example", kind: "volume_inode", opened: 1699999000, updated: 1700000000, resolved: null, detail: "Inode volume terpakai 90%." }], backup: { available: true, ok: true, last_attempt: 1700000000, last_success: 1700000000, stale: false, error: null, snapshot: "a".repeat(64), hostname: "srv", offsite: { configured: false, ok: null, last_success: null, error: null } }, backup_control: backupControl } });
      if (pathname === "/api/staging") return route.fulfill({ json: { role: "production", staging: null } });
      if (pathname === "/api/ops") {
        const body = route.request().postDataJSON();
        if (!body.job) {
          opsRequests.push(body);
          if (body.kind === "file_trash") trashEntries = [{ id: "a".repeat(32), path: body.payload.path, size: 7, deleted: 1700000000, folder: body.payload.path === "www", empty: body.payload.path === "www" && folderIsEmpty }];
          if (body.kind === "trash_restore" || body.kind === "trash_delete") trashEntries = [];
          if (body.kind === "disk_usage") usagePath = body.payload.path;
          if (body.kind === "redirect") redirectRules = body.payload.rules;
          if (body.kind === "cron") cronJobs = body.payload.jobs;
          if (body.kind === "protect") protect = { paths: body.payload.paths, users: body.payload.users.map((user) => user.name) };
          if (body.kind === "ip_block") blockedIps = body.payload.ips;
          if (body.kind === "php_config") phpInfo = body.payload;
          if (body.kind === "routing") routing = body.payload.fallback;
          if (body.kind === "schedule") backupSchedule = { ...backupSchedule, ...body.payload };
          return route.fulfill({ json: { job: 1 } });
        }
        if (body.kind === "logs") {
          const kind = opsRequests.filter((entry) => entry.kind === "logs").at(-1)?.payload?.log;
          return route.fulfill({ json: { state: "done", result: { kind, text: kind === "access" ? "baris log akses\n" : "", size: kind === "access" ? 16 : 0, truncated: false, ...(kind === "access" ? { summary: { requests: 12, bytes: 3145728, errors: 2, truncated: false } } : {}) } } });
        }
        if (body.kind === "disk_usage") return route.fulfill({ json: { state: "done", result: {
          entries: usagePath ? [{ name: "index.php", bytes: 4096, folder: false }] : [{ name: "www", bytes: 8192, folder: true }, { name: "contoh.txt", bytes: 4096, folder: false }],
          bytes: usagePath ? 4096 : 12288, scanned: 3, skipped: 1, truncated: false,
        } } });
        if (body.kind === "file_search") return route.fulfill({ json: { state: "done", result: {
          entries: [{ path: "www/assets", folder: true }, { path: "www/docs/report.txt", folder: false }],
          scanned: 8, skipped: 1, truncated: false,
        } } });
        if (body.kind === "database_inspect") return route.fulfill({ json: inspectFails
          ? { state: "error", result: { error: "Database tidak dapat diperiksa. Periksa layanan MariaDB." } }
          : { state: "done", result: { present: true, tables: 3, bytes: 2097152, items: [{ name: "wp_posts", kind: "table", bytes: 1048576 }, { name: "active_users", kind: "view", bytes: 0 }], truncated: true } } });
        if (["db_users", "db_user_save", "db_user_delete"].includes(body.kind)) {
          const request = opsRequests.filter((entry) => entry.kind === body.kind && entry.site === body.site).at(-1);
          if (body.kind === "db_user_save") {
            const suffix = request.payload.suffix;
            const extras = Array.isArray(request.payload.extras) ? request.payload.extras : [];
            const existing = databaseUsers.find((user) => user.suffix === suffix);
            if (existing) { existing.privilege = request.payload.privilege; existing.extras = extras; }
            else databaseUsers.push({ name: `hp_panel_${body.site}_${suffix}`, suffix, privilege: request.payload.privilege, extras });
            databaseUsers.sort((left, right) => left.suffix.localeCompare(right.suffix));
          } else if (body.kind === "db_user_delete") {
            databaseUsers = databaseUsers.filter((user) => user.suffix !== request.payload.suffix);
          }
          return route.fulfill({ json: { state: "done", result: { users: databaseUsers } } });
        }
        if (["db_extras", "db_extra_create", "db_extra_delete"].includes(body.kind)) {
          const request = opsRequests.filter((entry) => entry.kind === body.kind && entry.site === body.site).at(-1);
          if (body.kind === "db_extra_create") {
            const suffix = request.payload.suffix;
            if (!extraDatabases.some((item) => item.suffix === suffix)) extraDatabases.push({ suffix, name: `hp_panel_${body.site}_${suffix}` });
            extraDatabases.sort((left, right) => left.suffix.localeCompare(right.suffix));
          } else if (body.kind === "db_extra_delete") {
            extraDatabases = extraDatabases.filter((item) => item.suffix !== request.payload.suffix);
            for (const user of databaseUsers) user.extras = user.extras.filter((grant) => grant.suffix !== request.payload.suffix);
          }
          return route.fulfill({ json: { state: "done", result: { databases: extraDatabases } } });
        }
        if (body.kind === "bandwidth") {
          return route.fulfill({ json: { state: "done", result: { requests: body.site === 1 ? 10 : 20, bytes: body.site === 1 ? 1048576 : 2097152, errors: 1, truncated: false,
            history: body.site === 1
              ? [{ month: "2026-10", requests: 4, bytes: 524288, errors: 0 }, { month: "2026-11", requests: 6, bytes: 1048576, errors: 1 }]
              : [{ month: "2026-11", requests: 8, bytes: 1048576, errors: 0 }, { month: "2026-12", requests: 12, bytes: 2097152, errors: 1 }] } } });
        }
        if (body.kind === "aliases") {
          const request = opsRequests.filter((entry) => entry.kind === "aliases" && entry.site === body.site).at(-1);
          domainAliases = request.payload.aliases;
          return route.fulfill({ json: { state: "done", result: { aliases: domainAliases } } });
        }
        if (body.kind === "schedule") return route.fulfill({ json: { state: "done", result: { message: "Jadwal backup tersimpan." } } });
        if (body.kind === "prune_snapshots") return route.fulfill({ json: { state: "done", result: { removed: 2, message: "Snapshot lama dihapus." } } });
        if (body.kind === "routing") {
          return route.fulfill({ json: { state: "done", result: { routing, message: "Fallback routing tersimpan." } } });
        }
        if (body.kind === "app_scan") {
          return route.fulfill({ json: { state: "done", result: {
            findings: [{ id: "wordpress", label: "WordPress", category: "framework", language: "php", version: "7.2", evidence: ["wp-includes/version.php", "wp-config.php"] }],
            scanned: 12, skipped: 1, entries: 10, truncated: false, time: 1700000000,
          } } });
        }
        if (["sftp_accounts", "sftp_save", "sftp_delete", "sftp_key_add", "sftp_key_delete", "sftp_host_rotate"].includes(body.kind)) {
          const request = opsRequests.filter((entry) => entry.kind === body.kind && entry.site === body.site).at(-1);
          const keySummary = (value) => {
            const parts = String(value).trim().split(/\s+/);
            const fingerprint = "SHA256:" + Buffer.from(String(value)).toString("base64").replace(/[^A-Za-z0-9+/]/g, "A").padEnd(43, "A").slice(0, 43);
            return { fingerprint, type: parts[0] || "ssh-ed25519", comment: parts.slice(2).join(" ") };
          };
          if (body.kind === "sftp_save") {
            const suffix = request.payload.suffix;
            let account = sftpAccounts.find((item) => item.suffix === suffix);
            if (!account) {
              account = { username: `hs_${body.site}_${suffix}`, suffix, password: true, read_only: false, keys: [] };
              sftpAccounts.push(account);
            }
            if (typeof request.payload.password_disabled === "boolean") account.password = !request.payload.password_disabled;
            if (typeof request.payload.read_only === "boolean") account.read_only = request.payload.read_only;
            if (request.payload.key) account.keys.push(keySummary(request.payload.key));
            sftpAccounts.sort((left, right) => left.suffix.localeCompare(right.suffix));
          } else if (body.kind === "sftp_delete") {
            sftpAccounts = sftpAccounts.filter((account) => account.suffix !== request.payload.suffix);
          } else if (body.kind === "sftp_key_add") {
            const account = sftpAccounts.find((item) => item.suffix === request.payload.suffix);
            if (account && !account.keys.some((key) => key.fingerprint === keySummary(request.payload.key).fingerprint)) account.keys.push(keySummary(request.payload.key));
          } else if (body.kind === "sftp_key_delete") {
            const account = sftpAccounts.find((item) => item.suffix === request.payload.suffix);
            if (account) account.keys = account.keys.filter((key) => key.fingerprint !== request.payload.fingerprint);
          } else if (body.kind === "sftp_host_rotate") {
            const next = sftpHostKey.fingerprint[7] === "H" ? "G" : "H";
            sftpHostKey = { ...sftpHostKey, fingerprint: "SHA256:" + next.repeat(43) };
          }
          return route.fulfill({ json: { state: "done", result: { accounts: sftpAccounts, host_key: sftpHostKey } } });
        }
        if (body.kind.startsWith("upload_")) {
          const request = opsRequests.filter((entry) => entry.kind === body.kind).at(-1).payload;
          if (body.kind === "upload_chunk" && holdChunk) await new Promise((resolve) => { holdChunk = false; releaseChunk = resolve; markChunk(); });
          if (body.kind === "upload_finish" && holdFinish) await new Promise((resolve) => { holdFinish = false; releaseFinish = resolve; markFinish(); });
          if (body.kind === "upload_finish" && failFinish) {
            failFinish = false;
            return route.fulfill({ json: { state: "error", result: { error: "Simulasi respons akhir hilang." } } });
          }
          if (body.kind === "upload_chunk" && failChunk) {
            failChunk = false;
            return route.fulfill({ json: { state: "error", result: { error: "Simulasi unggahan gagal." } } });
          }
          let offset = uploadOffsets.get(request.upload) ?? 0;
          if (body.kind === "upload_chunk") {
            assert.equal(request.offset, offset);
            offset += Buffer.from(request.content, "base64").length;
            uploadOffsets.set(request.upload, offset);
          }
          if (body.kind === "upload_cancel") uploadOffsets.delete(request.upload);
          return route.fulfill({ json: { state: "done", result: { offset } } });
        }
        return route.fulfill({ json: { state: "done", result: {
          git: linked, git_fetch: false, release: "", rollback: false, external: false,
          public: { dns: false, tls: "none" }, schedule: backupSchedule, snapshots: (opsRequests.filter((entry) => entry.kind === "info").at(-1)?.payload?.snapshot_offset === 20 ? ["b".repeat(64)] : Array.from({ length: 20 }, (_, i) => i === 0 ? "a".repeat(64) : i.toString(16).padStart(2, "0").repeat(32))).map((id) => ({ id, time: "2024-01-01T00:00:00Z", copied: false })),
          ...(body.kind === "info" ? { snapshot_total: 21, snapshot_offset: opsRequests.filter((entry) => entry.kind === "info").at(-1)?.payload?.snapshot_offset ?? 0, cron: cronJobs, protect, ips: blockedIps, php: phpInfo, php_versions: phpVersions.filter((entry) => entry.enabled).map((entry) => entry.version), aliases: domainAliases, routing } : {}),
          ...(body.kind === "restore_file" ? { restored: "www/index.php.restore-abc" } : {}),
          ...(body.kind === "restore" ? { restored: "restore-test" } : {}),
          ...(body.kind === "restore_full" ? { message: "Pemulihan simulasi selesai." } : {}),
          entries: body.kind === "list" ? [{ name: "www", folder: true, size: 0, mode: 493 }, { name: ".htaccess", folder: false, size: 3, mode: 420 }, { name: "contoh.txt", folder: false, size: 7, mode: 420, modified: 1700000000000 }, { name: "sample.zip", folder: false, size: 12, mode: 420, modified: 1600000000000 }] : body.kind === "trash_list" ? trashEntries : [], free: 1000000,
          redirects: redirectRules,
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
      const staticFiles = { "/": "index.html", "/app.js": "app.js", "/manifest.webmanifest": "assets/manifest.webmanifest", "/sw.js": "assets/sw.js" };
      if (pathname === "/" || pathname === "/app.js" || pathname === "/manifest.webmanifest" || pathname === "/sw.js" || pathname.startsWith("/assets/")) {
        const file = staticFiles[pathname] ?? "assets/" + pathname.slice("/assets/".length);
        const types = { ".html": "text/html", ".js": "text/javascript", ".webmanifest": "application/manifest+json", ".png": "image/png", ".svg": "image/svg+xml" };
        return route.fulfill({ status: 200, contentType: types[path.extname(file)] || "application/octet-stream", body: fs.readFileSync(path.join(root, file)) });
      }
      return route.fulfill({ status: 404, body: "Not found" });
    });
    await page.goto("https://panel.test/");
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    await page.getByText("6.0 / 8.0 MiB", { exact: true }).waitFor();
    await page.getByText("2 / 2", { exact: true }).waitFor();
    assert.equal(new URL(page.url()).hash, "#/home");
    assert.equal(await page.locator('script[type="module"]').getAttribute("src"), "/app.js");
    assert.equal(await page.locator('link[rel="manifest"]').getAttribute("href"), "/manifest.webmanifest");
    const manifest = await page.evaluate(() => fetch("/manifest.webmanifest").then((response) => response.json()));
    assert.equal(manifest.name, "HeraPanel");
    assert.equal(manifest.display, "standalone");
    assert.ok(manifest.icons.some((icon) => icon.sizes === "192x192" && icon.type === "image/png"));
    assert.ok(manifest.icons.some((icon) => icon.purpose === "maskable"));
    for (const icon of manifest.icons) {
      const asset = await page.evaluate((src) => fetch(src).then((response) => ({ status: response.status, type: response.headers.get("content-type") })), icon.src);
      assert.equal(asset.status, 200, "PWA icon " + icon.src);
      assert.equal(asset.type, "image/png");
    }
    const worker = await page.evaluate(() => fetch("/sw.js").then(async (response) => ({ status: response.status, text: await response.text() })));
    assert.equal(worker.status, 200);
    assert.match(worker.text, /addEventListener\("fetch"/);
    assert.equal(await page.locator(".category-shortcuts a").count(), 5);
    assert.deepEqual(await page.locator(".category-shortcuts a").allTextContents(), ["Situs dan domain", "File dan deployment", "Akun dan paket", "Server dan layanan", "Preferensi akun"]);
    await page.getByRole("button", { name: "Atur urutan kelompok", exact: true }).click();
    await page.locator(".tool-group").filter({ hasText: "Situs dan domain" }).getByRole("button", { name: "Turun", exact: true }).click();
    assert.deepEqual(await page.locator(".category-shortcuts a").allTextContents(), ["File dan deployment", "Situs dan domain", "Akun dan paket", "Server dan layanan", "Preferensi akun"]);
    assert.deepEqual(await page.evaluate(() => JSON.parse(localStorage.getItem("hera.groups.order") || "[]")), ["files", "sites", "accounts", "services", "preferences"]);
    await page.locator(".tool-group").filter({ hasText: "Situs dan domain" }).getByRole("button", { name: "Naik", exact: true }).click();
    assert.deepEqual(await page.locator(".category-shortcuts a").allTextContents(), ["Situs dan domain", "File dan deployment", "Akun dan paket", "Server dan layanan", "Preferensi akun"]);
    await page.getByRole("button", { name: "Selesai mengatur urutan", exact: true }).click();
    await page.locator(".tool-directory").getByRole("button", { name: "Situs web", exact: true }).click();
    await page.waitForFunction(() => location.hash === "#/site");
    assert.equal(await page.getByRole("heading", { name: "Situs web", exact: true }).count(), 1);
    assert.equal(await page.locator("aside").count(), 0, "sidebar is removed");
    assert.equal(await page.getByRole("tablist", { name: "Tab menu" }).count(), 1);
    assert.equal(await page.getByRole("tab").count(), 2, "opening a menu creates a new tab");
    assert.equal(await page.locator(".menu-tab.on").getByRole("tab").textContent(), "Situs web");
    assert.equal(await page.locator(".menu-tab.on").getByRole("tab").getAttribute("aria-selected"), "true");
    await page.locator(".brand-button").click();
    await page.waitForFunction(() => location.hash === "#/home");
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    assert.equal(await page.getByRole("tab").count(), 2, "returning home reuses the Ringkasan tab");
    assert.equal(await page.locator(".menu-tab.on").getByRole("tab").textContent(), "Ringkasan");
    await page.getByRole("tab", { name: "Situs web", exact: true }).click();
    await page.waitForFunction(() => location.hash === "#/site");
    await page.getByRole("heading", { name: "Situs web", exact: true }).waitFor();
    await page.getByRole("button", { name: "Tab baru", exact: true }).click();
    await page.waitForFunction(() => location.hash === "#/home");
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    assert.equal(await page.getByRole("tab").count(), 3);
    assert.equal(await page.locator(".menu-tab.on").getByRole("tab").textContent(), "Ringkasan");
    await page.locator(".menu-tab.on .tab-close").click();
    await page.waitForFunction(() => location.hash === "#/site");
    await page.getByRole("heading", { name: "Situs web", exact: true }).waitFor();
    assert.equal(await page.getByRole("tab").count(), 2, "closing the active tab activates its neighbor");
    await page.locator(".brand-button").click();
    await page.waitForFunction(() => location.hash === "#/home");
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    await page.locator(".tool-directory").getByRole("button", { name: "Panel pelanggan", exact: true }).click();
    await page.getByRole("heading", { name: "Panel pelanggan", exact: true }).waitFor();
    await page.waitForFunction(() => location.hash === "#/panel/2");
    await page.getByLabel("Akun pelanggan").waitFor();
    assert.deepEqual(await page.locator(".panel-quota b").allTextContents(), ["Basic", "2 / 5", "10 GB"]);
    assert.equal(await page.locator(".tool-group").count(), 3);
    assert.equal(await page.locator("#panel-sites article").count(), 1);
    await page.locator("#panel-sites").getByText("one.example").waitFor();
    await page.getByRole("button", { name: "Tambah situs", exact: true }).click();
    await page.locator(".editor-page").getByRole("heading", { name: "Tambah situs" }).waitFor();
    await page.waitForFunction(() => location.hash.startsWith("#/edit/site"));
    assert.equal(await page.getByLabel("Pemilik").inputValue(), "2");
    await page.getByLabel("Domain").fill("draft.example");
    await page.getByRole("tab", { name: "Situs web", exact: true }).click();
    await page.getByRole("heading", { name: "Situs web", exact: true }).waitFor();
    await page.locator(".menu-tab").filter({ hasText: "Tambah situs" }).getByRole("tab").click();
    await page.locator(".editor-page").getByRole("heading", { name: "Tambah situs" }).waitFor();
    assert.equal(await page.getByLabel("Domain").inputValue(), "draft.example", "editor draft survives tab switch");
    assert.equal(await page.getByLabel("Pemilik").inputValue(), "2");
    await page.locator(".editor-page").getByRole("button", { name: "Batal" }).click();
    await page.getByRole("heading", { name: "Panel pelanggan", exact: true }).waitFor();
    await page.waitForFunction(() => location.hash === "#/panel/2");
    await page.getByRole("button", { name: "Tambah situs", exact: true }).click();
    await page.locator(".editor-page").getByRole("heading", { name: "Tambah situs" }).waitFor();
    assert.equal(await page.getByLabel("Domain").inputValue(), "", "cancelling the editor clears its draft");
    await page.locator(".editor-page").getByRole("button", { name: "Batal" }).click();
    await page.getByRole("heading", { name: "Panel pelanggan", exact: true }).waitFor();
    await page.locator(".brand-button").click();
    await page.waitForFunction(() => location.hash === "#/home");
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    const toolDirectory = page.locator(".tool-directory");
    for (const name of ["Panel pelanggan", "Situs web", "Tambah situs", "DNS & HTTPS", "Pengalihan", "Cron", "Keamanan situs", "Routing & scan",
      "File Manager", "Git", "Backup", "Volume", "Akun hosting", "Paket hosting", "Database situs", "Bandwidth situs",
      "PHP", "SFTP", "Log", "Monitoring", "Module Manager", "Email internal", "Ubah kata sandi", "Verifikasi dua faktor"]) {
      assert.equal(await toolDirectory.getByRole("button", { name, exact: true }).count(), 1, `dashboard tile ${name}`);
    }
    if (process.env.HERA_SCREENSHOT) await page.screenshot({ path: process.env.HERA_SCREENSHOT, fullPage: true });
    const capture = async (name, fullPage = false) => {
      if (process.env.HERA_SCREENSHOT_DIR) {
        fs.mkdirSync(process.env.HERA_SCREENSHOT_DIR, { recursive: true });
        await page.screenshot({ path: path.join(process.env.HERA_SCREENSHOT_DIR, `${name}.png`), fullPage, animations: "disabled" });
      }
    };
    await capture("dashboard", true);
    await page.locator(".tool-directory").getByRole("button", { name: "Bandwidth situs", exact: true }).click();
    await page.getByRole("heading", { name: "Bandwidth situs", exact: true }).waitFor();
    assert.equal(await page.locator(".tab-bar").isVisible(), true, "subpages keep the browser-like tab bar");
    assert.equal(await page.locator(".menu-tab.on").getByRole("tab").textContent(), "Bandwidth situs");
    assert.equal(await page.locator(".menu-tab.on .tab-close").count(), 1, "tabs can be closed");
    assert.equal(new URL(page.url()).hash, "#/bandwidth");
    await page.locator("header .search").waitFor();
    await page.getByText(/30 permintaan/).waitFor();
    await page.getByText(/3\.00 MiB/).first().waitFor();
    await page.getByRole("img", { name: "Grafik bandwidth bulanan" }).first().waitFor();
    await page.getByText(/Riwayat bulanan:/).first().waitFor();
    await page.locator("p").filter({ hasText: "2026-11 6 permintaan" }).waitFor();
    assert.equal(opsRequests.filter((entry) => entry.kind === "bandwidth").length, 2);
    await page.getByRole("button", { name: "Kembali ke daftar", exact: true }).click();
    await page.getByRole("heading", { name: "Semua alat", exact: true }).waitFor();
    await page.locator(".tool-directory").getByRole("button", { name: "Database situs", exact: true }).click();
    await page.getByRole("heading", { name: "Database situs" }).waitFor();
    assert.equal(await page.getByRole("button", { name: "Buka phpMyAdmin", exact: true }).count(), 1);
    await page.getByText("hp_panel_1", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Periksa database one.example" }).click();
    await page.getByText("Ditemukan · 3 tabel/view · perkiraan 2.00 MiB").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "database_inspect").at(-1).payload, {});
    await page.getByRole("button", { name: "Lihat tabel one.example" }).click();
    await page.getByRole("heading", { name: "Tabel dan view" }).waitFor();
    await page.getByText("wp_posts", { exact: true }).waitFor();
    await page.getByText("Daftar mungkin tidak lengkap karena batas 100 objek atau perubahan saat pemeriksaan.").waitFor();
    await page.getByLabel("Cari tabel atau view").fill("wp_");
    assert.equal(await page.getByText("active_users", { exact: true }).count(), 0);
    await page.getByLabel("Cari tabel atau view").fill("not-found");
    await page.getByText("Tidak ada hasil.").waitFor();
    await page.getByLabel("Cari tabel atau view").fill("");
    await capture("database-tabel");
    await page.evaluate(() => document.documentElement.classList.add("dark"));
    await capture("database-tabel-dark");
    await page.evaluate(() => document.documentElement.classList.remove("dark"));
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "database tables overflow on mobile");
    await page.setViewportSize({ width: 1280, height: 850 });
    await page.getByRole("button", { name: "Kembali ke database" }).click();
    inspectFails = true;
    await page.getByRole("button", { name: "Periksa database one.example" }).click();
    await page.getByRole("alert").waitFor();
    assert.equal(await page.getByRole("alert").textContent(), "Database tidak dapat diperiksa. Periksa layanan MariaDB.");
    assert.equal(await page.locator(".database-item").filter({ hasText: "one.example" }).getByText("Ditemukan · 3 tabel/view · perkiraan 2.00 MiB").count(), 0, "failed recheck must not show stale results");
    inspectFails = false;
    await page.getByRole("button", { name: "Periksa database one.example" }).click();
    await page.getByText("Ditemukan · 3 tabel/view · perkiraan 2.00 MiB").waitFor();
    await page.getByRole("button", { name: "Lihat tabel one.example" }).click();
    await page.getByText("wp_posts", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Kembali ke database" }).click();
    await page.getByRole("button", { name: "Periksa database two.example" }).click();
    await page.locator(".database-item").filter({ hasText: "two.example" }).getByText("Ditemukan · 3 tabel/view · perkiraan 2.00 MiB").waitFor();
    await capture("database-situs");
    await page.getByLabel("Cari database atau situs").fill("two.example");
    assert.equal(await page.getByText("hp_panel_1", { exact: true }).count(), 0);
    assert.equal(await page.getByText("hp_panel_2", { exact: true }).count(), 1);
    await page.getByLabel("Cari database atau situs").fill("missing");
    await page.getByText("Tidak ada hasil.").waitFor();
    await page.getByLabel("Cari database atau situs").fill("one.example");
    await page.getByRole("button", { name: "Kelola pengguna database one.example" }).click();
    await page.getByRole("heading", { name: "Pengguna database", exact: true }).waitFor();
    await page.getByText("Belum ada pengguna database tambahan.").waitFor();
    await page.getByText("Belum ada database tambahan.").waitFor();
    await page.getByText("Tambahkan database tambahan di bawah lebih dulu untuk memberi akses.").waitFor();
    await page.getByLabel("Akhiran database tambahan", { exact: true }).fill("archive");
    await page.getByRole("button", { name: "Tambah database", exact: true }).click();
    await page.getByText("Database tambahan dibuat.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "db_extra_create").at(-1).payload, { suffix: "archive" });
    await page.getByText("hp_panel_1_archive", { exact: true }).waitFor();
    await page.getByLabel("Akhiran nama pengguna").fill("app");
    await page.getByLabel("Kata sandi", { exact: true }).fill("Sandi-Db-123!");
    await page.getByLabel("Hak akses", { exact: true }).selectOption("write");
    await page.getByLabel("hp_panel_1_archive", { exact: true }).selectOption("read");
    await page.getByRole("button", { name: "Tambah pengguna", exact: true }).click();
    await page.getByText("Pengguna database ditambahkan.").waitFor();
    await page.getByText("hp_panel_1_app", { exact: true }).waitFor();
    await page.getByText("Database tambahan: archive (Hanya baca)").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "db_user_save").at(-1).payload, {
      suffix: "app", password: "Sandi-Db-123!", privilege: "write", extras: [{ suffix: "archive", privilege: "read" }],
    });
    await page.getByRole("button", { name: "Edit hp_panel_1_app" }).click();
    await page.getByLabel("Hak akses", { exact: true }).selectOption("read");
    await page.getByLabel("hp_panel_1_archive", { exact: true }).selectOption("write");
    await page.getByRole("button", { name: "Simpan perubahan", exact: true }).click();
    await page.getByText("Pengguna database diperbarui.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "db_user_save").at(-1).payload, {
      suffix: "app", password: "", privilege: "read", extras: [{ suffix: "archive", privilege: "write" }],
    });
    await page.locator(".database-object").filter({ hasText: "hp_panel_1_app" }).getByText("Database tambahan: archive (Baca dan tulis)").waitFor();
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("button", { name: "Hapus hp_panel_1_app" }).click();
    await page.getByText("Pengguna database dihapus.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "db_user_delete").at(-1).payload, { suffix: "app" });
    await page.getByText("Belum ada pengguna database tambahan.").waitFor();
    await page.getByRole("heading", { name: "Database tambahan", exact: true }).waitFor();
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("button", { name: "Hapus hp_panel_1_archive" }).click();
    await page.getByText("Database tambahan dihapus.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "db_extra_delete").at(-1).payload, { suffix: "archive" });
    await page.getByText("Belum ada database tambahan.").waitFor();
    await page.getByRole("button", { name: "Kembali ke database" }).click();
    await page.getByRole("heading", { name: "Database situs" }).waitFor();
    await page.getByRole("button", { name: "Backup situs" }).click();
    await page.getByRole("heading", { name: "Backup", exact: true }).waitFor();
    await page.getByRole("region", { name: "one.example" }).getByRole("button", { name: "Kembali ke daftar" }).click();
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    await page.locator(".tool-directory").getByRole("button", { name: "Git", exact: true }).click();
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
    await page.getByRole("button", { name: "▸ www" }).waitFor();
    const listedNames = () => page.locator(".ops .file-entry .file-name").allTextContents();
    assert.equal(await page.getByRole("button", { name: ".htaccess", exact: true }).count(), 1);
    await page.getByLabel("Tampilkan berkas tersembunyi").uncheck();
    assert.equal(await page.getByRole("button", { name: ".htaccess", exact: true }).count(), 0);
    assert.deepEqual(await listedNames(), ["▸ www", "contoh.txt", "sample.zip"]);
    await page.getByLabel("Urutkan berkas").selectOption("size-desc");
    assert.deepEqual(await listedNames(), ["▸ www", "sample.zip", "contoh.txt"]);
    await page.getByLabel("Urutkan berkas").selectOption("name-desc");
    assert.deepEqual(await listedNames(), ["▸ www", "sample.zip", "contoh.txt"]);
    await page.getByLabel("Urutkan berkas").selectOption("modified-desc");
    assert.deepEqual(await listedNames(), ["▸ www", "contoh.txt", "sample.zip"]);
    await page.getByLabel("Urutkan berkas").selectOption("modified-asc");
    assert.deepEqual(await listedNames(), ["▸ www", "sample.zip", "contoh.txt"]);
    assert.ok((await page.locator(".file-entry").filter({ has: page.getByRole("button", { name: "contoh.txt", exact: true }) }).innerText()).includes("Diubah:"));
    await page.getByLabel("Jenis berkas").selectOption("file");
    await page.getByLabel("Cari di folder").fill("contoh");
    assert.deepEqual(await listedNames(), ["contoh.txt"]);
    const listCount = opsRequests.filter((entry) => entry.kind === "list").length;
    await page.getByRole("button", { name: "Muat ulang berkas" }).click();
    await page.getByRole("button", { name: "Muat ulang berkas" }).waitFor({ state: "visible" });
    await page.waitForFunction(() => !document.querySelector('fieldset:disabled') && document.querySelector('input[aria-label="Cari di folder"]')?.value === "contoh");
    assert.equal(opsRequests.filter((entry) => entry.kind === "list").length, listCount + 1);
    assert.deepEqual(await listedNames(), ["contoh.txt"]);
    await page.getByLabel("Jenis berkas").selectOption("folder");
    await page.getByText("Tidak ada hasil.").waitFor();
    await page.getByLabel("Cari di folder").fill("");
    assert.deepEqual(await listedNames(), ["▸ www"]);
    await page.getByLabel("Cari di folder").fill("www");
    await page.getByRole("button", { name: "▸ www" }).click();
    await page.waitForFunction(() => document.querySelector('input[aria-label="Cari di folder"]')?.value === "");
    await page.getByRole("navigation", { name: "Lokasi folder" }).getByRole("button", { name: "www", exact: true }).waitFor();
    await page.getByRole("tab", { name: "Situs web", exact: true }).click();
    await page.getByRole("heading", { name: "Situs web", exact: true }).waitFor();
    await page.locator(".menu-tab").filter({ hasText: "one.example" }).getByRole("tab").click();
    await page.getByRole("heading", { name: "File Manager" }).waitFor();
    await page.getByRole("navigation", { name: "Lokasi folder" }).getByRole("button", { name: "www", exact: true }).waitFor();
    assert.equal(opsRequests.filter((entry) => entry.kind === "list").at(-1).payload.path, "www", "active folder survives tab switch");
    await page.getByRole("navigation", { name: "Lokasi folder" }).getByRole("button", { name: "Direktori utama" }).click();
    await page.getByRole("button", { name: "▸ www" }).waitFor();
    await page.getByLabel("Jenis berkas").selectOption("all");
    await page.getByLabel("Urutkan berkas").selectOption("name-asc");
    await page.getByRole("button", { name: "Cari di subfolder" }).click();
    const checkbox = await page.getByLabel("Sertakan nama tersembunyi").boundingBox();
    const checkboxLabel = await page.locator(".search-hidden span").boundingBox();
    assert.ok(Math.abs(checkbox.x - checkboxLabel.x) < 20, "hidden-name checkbox is detached from its label");
    await page.getByLabel("Nama yang dicari").fill("report");
    await page.getByRole("button", { name: "Cari", exact: true }).click();
    await page.getByText("www/docs/report.txt").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "file_search").at(-1).payload, { path: "", query: "report", hidden: false });
    await capture("cari-subfolder");
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "search results overflow on mobile");
    await page.setViewportSize({ width: 1280, height: 850 });
    await page.getByLabel("Nama yang dicari").fill("other");
    assert.equal(await page.getByText("www/docs/report.txt").count(), 0, "editing the query clears stale results");
    await page.getByLabel("Nama yang dicari").fill("report");
    await page.getByLabel("Sertakan nama tersembunyi").check();
    await page.getByRole("button", { name: "Cari", exact: true }).click();
    await page.getByText("www/docs/report.txt").waitFor();
    assert.equal(opsRequests.filter((entry) => entry.kind === "file_search").at(-1).payload.hidden, true);
    await page.getByRole("button", { name: "Buka folder induk" }).click();
    await page.getByRole("navigation", { name: "Lokasi folder" }).waitFor();
    assert.equal(opsRequests.filter((entry) => entry.kind === "list").at(-1).payload.path, "www/docs");
    await page.getByRole("navigation", { name: "Lokasi folder" }).getByRole("button", { name: "Direktori utama" }).click();
    await page.getByRole("button", { name: "Folder baru" }).click();
    await page.getByRole("heading", { name: "Folder baru" }).waitFor();
    await page.getByLabel("Nama folder").fill("bad/name");
    assert.equal(await page.getByRole("button", { name: "Buat folder" }).isEnabled(), false);
    await page.getByLabel("Nama folder").fill("assets");
    assert.equal(await page.getByRole("button", { name: "Buat folder" }).evaluate((el) => getComputedStyle(el).backgroundColor), "rgb(49, 91, 220)");
    await capture("folder-baru");
    await page.getByRole("button", { name: "Batal", exact: true }).click();
    assert.equal(opsRequests.filter((entry) => entry.kind === "mkdir").length, 0);
    await page.getByRole("button", { name: "Folder baru" }).click();
    await page.getByLabel("Nama folder").fill("assets");
    await page.getByRole("button", { name: "Buat folder" }).click();
    await page.getByText("Folder berhasil dibuat.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "mkdir").at(-1).payload, { path: "assets" });
    await capture("file-manager");
    assert.ok((await page.getByRole("button", { name: "sample.zip", exact: true }).boundingBox()).width >= 100, "file name has too little space");
    await page.evaluate(() => document.documentElement.classList.add("dark"));
    await capture("file-manager-dark");
    assert.equal(await page.getByRole("button", { name: "Buang contoh.txt" }).evaluate((el) => getComputedStyle(el).color), "rgb(255, 159, 169)");
    await page.evaluate(() => document.documentElement.classList.remove("dark"));
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "file manager overflows on mobile");
    await capture("file-manager-mobile", true);
    await page.setViewportSize({ width: 1280, height: 850 });
    await page.getByRole("button", { name: "Pemakaian disk" }).click();
    await page.getByRole("region", { name: "Pemakaian disk" }).getByText(/12\.0 KiB/).waitFor();
    await capture("pemakaian-disk");
    await page.getByRole("region", { name: "Pemakaian disk" }).getByRole("button", { name: "www" }).click();
    await page.getByRole("region", { name: "Pemakaian disk" }).getByText("index.php").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "disk_usage").at(-1).payload, { path: "www" });
    await page.getByRole("region", { name: "Pemakaian disk" }).getByRole("button", { name: "↑ Induk" }).click();
    await page.getByRole("region", { name: "Pemakaian disk" }).getByRole("button", { name: "Kembali ke berkas" }).click();
    await page.getByRole("button", { name: "▸ www" }).click();
    await page.getByRole("navigation", { name: "Lokasi folder" }).getByRole("button", { name: "Direktori utama" }).click();
    await page.getByRole("button", { name: "Arsipkan www" }).click();
    await page.getByText("Sumber: /www").waitFor();
    assert.equal(await page.locator(".file-entry").count(), 0);
    await capture("arsipkan-folder");
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "archive form overflows on mobile");
    await page.setViewportSize({ width: 1280, height: 850 });
    await page.getByLabel("Jalur tujuan").fill("dibatalkan.zip");
    await page.getByRole("button", { name: "Batal", exact: true }).click();
    assert.equal(opsRequests.filter((entry) => entry.kind === "file_zip").length, 0);
    await page.getByRole("button", { name: "Arsipkan www" }).click();
    assert.equal(await page.getByLabel("Jalur tujuan").inputValue(), "");
    await page.getByLabel("Jalur tujuan").fill("web.zip");
    await page.getByLabel("Jalur tujuan").press("Enter");
    await page.getByText("Arsip berhasil dibuat.").waitFor();
    assert.deepEqual(opsRequests.find((entry) => entry.kind === "file_zip").payload, { path: "www", target: "web.zip" });
    await page.getByRole("button", { name: "Ekstrak sample.zip" }).click();
    await page.getByLabel("Jalur tujuan").fill("hasil");
    await page.getByRole("button", { name: "Ekstrak arsip", exact: true }).click();
    await page.getByText("Arsip berhasil diekstrak.").waitFor();
    assert.deepEqual(opsRequests.find((entry) => entry.kind === "file_unzip").payload, { path: "sample.zip", target: "hasil" });
    await page.getByRole("button", { name: "Salin folder www" }).click();
    await page.getByLabel("Jalur tujuan").fill("www-copy");
    await page.getByRole("button", { name: "Salin folder", exact: true }).click();
    await page.getByText("Folder berhasil disalin.").waitFor();
    assert.deepEqual(opsRequests.find((entry) => entry.kind === "file_copy").payload, { path: "www", target: "www-copy" });
    await page.getByRole("button", { name: "Pindahkan folder www" }).click();
    await page.getByLabel("Jalur tujuan").fill("www-baru");
    await page.getByRole("button", { name: "Pindahkan folder", exact: true }).click();
    await page.getByText("Folder berhasil dipindahkan.").waitFor();
    assert.deepEqual(opsRequests.find((entry) => entry.kind === "file_move").payload, { path: "www", target: "www-baru" });
    await page.getByRole("button", { name: "Ubah izin contoh.txt" }).click();
    await page.getByText("Lokasi: /contoh.txt").waitFor();
    assert.equal(await page.getByText("Folder berhasil dipindahkan.").count(), 0);
    assert.equal(await page.locator(".file-entry").count(), 0);
    await capture("ubah-izin");
    await page.getByRole("button", { name: "Batal", exact: true }).click();
    assert.equal(opsRequests.filter((entry) => entry.kind === "file_chmod").length, 0);
    await page.getByRole("button", { name: "Ubah izin contoh.txt" }).click();
    await page.getByLabel("Izin", { exact: true }).selectOption("0600");
    await page.getByRole("button", { name: "Simpan izin" }).click();
    await page.getByText("Izin berhasil diubah.").waitFor();
    assert.deepEqual(opsRequests.find((entry) => entry.kind === "file_chmod").payload, { path: "contoh.txt", mode: "0600" });
    await page.locator(".file-entry").filter({ hasText: "contoh.txt" }).getByRole("button", { name: "Salin", exact: true }).click();
    await page.getByLabel("Jalur tujuan").fill("www/copy.txt");
    await page.getByRole("button", { name: "Salin berkas", exact: true }).click();
    await page.getByText("Berkas berhasil diproses.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "file_copy")[1].payload, { path: "contoh.txt", target: "www/copy.txt" });
    await page.locator(".file-entry").filter({ hasText: "contoh.txt" }).getByRole("button", { name: "Pindahkan", exact: true }).click();
    await page.getByLabel("Jalur tujuan").fill("www/moved.txt");
    await page.getByRole("button", { name: "Pindahkan berkas", exact: true }).click();
    await page.getByText("Berkas berhasil diproses.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "file_move")[1].payload, { path: "contoh.txt", target: "www/moved.txt" });
    await page.getByRole("button", { name: "Buang contoh.txt" }).click();
    await page.getByText("Berkas dipindahkan ke tempat sampah.").waitFor();
    await page.getByRole("button", { name: "Tempat sampah" }).click();
    await page.getByRole("button", { name: "Pulihkan contoh.txt" }).click();
    await page.getByText("Berkas dipulihkan.").waitFor();
    await page.getByRole("button", { name: "Kembali ke berkas" }).click();
    await page.getByRole("button", { name: "Buang contoh.txt" }).click();
    await page.getByRole("button", { name: "Tempat sampah" }).click();
    await page.getByRole("button", { name: "Hapus permanen contoh.txt" }).click();
    await page.getByRole("heading", { name: "Tinjau penghapusan permanen" }).waitFor();
    await page.getByText("Lokasi: /contoh.txt").waitFor();
    await capture("hapus-permanen");
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "trash review overflows on mobile");
    await page.setViewportSize({ width: 1280, height: 850 });
    await page.getByRole("button", { name: "Batal", exact: true }).click();
    assert.equal(opsRequests.filter((entry) => entry.kind === "trash_delete").length, 0);
    await page.getByRole("button", { name: "Hapus permanen contoh.txt" }).click();
    await page.getByRole("button", { name: "Hapus permanen", exact: true }).click();
    await page.getByText("Berkas dihapus permanen.").waitFor();
    await page.getByRole("button", { name: "Kembali ke berkas" }).click();
    const trashCount = opsRequests.filter((entry) => entry.kind === "file_trash").length;
    await page.getByRole("button", { name: "Buang folder www" }).click();
    await page.getByRole("heading", { name: "Tinjau folder yang akan dibuang" }).waitFor();
    await page.getByText("Lokasi: /www").waitFor();
    await page.getByRole("button", { name: "Batal", exact: true }).click();
    assert.equal(opsRequests.filter((entry) => entry.kind === "file_trash").length, trashCount);
    await page.getByRole("button", { name: "Buang folder www" }).click();
    await page.getByRole("button", { name: "Pindahkan ke tempat sampah" }).click();
    await page.getByText("Folder dipindahkan ke tempat sampah.").waitFor();
    await page.getByRole("button", { name: "Tempat sampah" }).click();
    assert.equal(await page.getByRole("button", { name: "Hapus permanen www" }).isDisabled(), false);
    await page.getByRole("button", { name: "Hapus permanen www" }).click();
    await page.getByText("Hapus permanen folder ini beserta seluruh isinya? Tindakan ini tidak dapat dibatalkan.").waitFor();
    await page.getByRole("button", { name: "Batal", exact: true }).click();
    await page.getByRole("button", { name: "Pulihkan www" }).click();
    await page.getByText("Folder dipulihkan.").waitFor();
    await page.getByRole("button", { name: "Kembali ke berkas" }).click();
    folderIsEmpty = true;
    await page.getByRole("button", { name: "Buang folder www" }).click();
    await page.getByRole("button", { name: "Pindahkan ke tempat sampah" }).click();
    await page.getByRole("button", { name: "Tempat sampah" }).click();
    await page.getByRole("button", { name: "Hapus permanen www" }).click();
    await page.getByRole("button", { name: "Hapus permanen", exact: true }).click();
    await page.getByText("Folder dihapus permanen.").waitFor();
    await page.getByRole("button", { name: "Kembali ke berkas" }).click();
    const pauseChunk = nextChunk();
    await page.locator('input[type="file"]').setInputFiles(uploadFixture);
    await pauseChunk;
    assert.equal(await page.evaluate(() => { const event = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(event); return event.defaultPrevented; }), true);
    await capture("unggahan");
    await page.getByRole("button", { name: "Jeda unggahan" }).click();
    await page.getByText("Menunggu potongan aktif selesai…").waitFor();
    releaseChunk();
    await page.getByText("Unggahan dijeda. Pilih kembali berkas yang sama untuk melanjutkan.").waitFor();
    const firstStart = opsRequests.filter((entry) => entry.kind === "upload_start").at(-1).payload;
    assert.equal(uploadOffsets.get(firstStart.upload), 262144);
    assert.equal(opsRequests.filter((entry) => entry.kind === "upload_finish").length, 0);
    const finishing = nextFinish();
    await page.locator('input[type="file"]').setInputFiles(uploadFixture);
    await finishing;
    await page.getByText("Menyelesaikan unggahan…").waitFor();
    assert.equal(await page.getByRole("button", { name: "Batalkan unggahan" }).count(), 0);
    releaseFinish();
    await page.getByText("Unggah selesai.").waitFor();
    const starts = opsRequests.filter((entry) => entry.kind === "upload_start");
    assert.equal(starts.at(-1).payload.upload, firstStart.upload, "reselecting the same file resumes its transfer");
    assert.equal(uploadOffsets.get(firstStart.upload), 600000);
    const cancelChunk = nextChunk();
    await page.locator('input[type="file"]').setInputFiles(cancelFixture);
    await cancelChunk;
    await page.getByRole("button", { name: "Batalkan unggahan" }).click();
    releaseChunk();
    await page.getByText("Unggahan dibatalkan dan data sementara dihapus.").waitFor();
    const canceled = opsRequests.filter((entry) => entry.kind === "upload_cancel").at(-1).payload;
    assert.equal(canceled.path, "cancel.bin");
    assert.equal(uploadOffsets.has(canceled.upload), false);
    assert.equal(opsRequests.filter((entry) => entry.kind === "upload_finish").length, 1);
    failChunk = true;
    await page.locator('input[type="file"]').setInputFiles(errorFixture);
    await page.getByText("Simulasi unggahan gagal.").waitFor();
    await page.getByText("Unggahan terhenti. Pilih kembali berkas asli untuk melanjutkan atau membatalkan.").waitFor();
    assert.equal(await page.getByRole("region", { name: "Unggahan berlangsung" }).count(), 0);
    assert.equal(opsRequests.filter((entry) => entry.kind === "upload_finish").length, 1);
    failFinish = true;
    await page.locator('input[type="file"]').setInputFiles(finishFixture);
    await page.getByText("Status akhir unggahan belum pasti. Muat ulang daftar, hapus pencarian atau filter, lalu periksa berkas sebelum mengulang.").waitFor();
    assert.equal(await page.evaluate(() => { const event = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(event); return event.defaultPrevented; }), false);
    await page.getByRole("button", { name: "Berkas baru" }).click();
    await page.locator(".cm-content").fill("contoh draf");
    await page.waitForFunction(() => { const event = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(event); return event.defaultPrevented; });
    await page.reload();
    await page.getByText("Draf yang belum disimpan dipulihkan.").waitFor();
    assert.equal(await page.locator(".cm-content").textContent(), "contoh draf");
    await page.waitForFunction(() => { const event = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(event); return event.defaultPrevented; });
    page.once("dialog", (dialog) => dialog.dismiss());
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "Backup", exact: true }).click();
    assert.equal(await page.locator(".cm-content").count(), 1, "cancel keeps the unsaved draft");
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "Backup", exact: true }).click();
    await page.getByRole("heading", { name: "Restic · lokal" }).waitFor();
    assert.equal(await page.evaluate(() => sessionStorage.getItem("hera.file-draft.1")), null);
    await page.getByText("Menampilkan 1–20 dari 21").waitFor();
    await page.waitForFunction(() => !document.querySelector('.ops fieldset:disabled'));
    await page.getByLabel("Retensi backup", { exact: true }).selectOption("3");
    await page.getByText("Jadwal backup tersimpan.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "schedule").at(-1).payload, { keep: 3 });
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("button", { name: "Hapus snapshot lama sekarang", exact: true }).click();
    await page.getByText("Snapshot lama dihapus.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "prune_snapshots").at(-1).payload, {});
    await capture("backup");
    await page.getByRole("button", { name: "Snapshot lebih lama" }).click();
    await page.getByText(/bbbbbbbbbbbb/).waitFor();
    await page.getByText("Menampilkan 21–21 dari 21").waitFor();
    assert.equal(opsRequests.filter((entry) => entry.kind === "info").at(-1).payload.snapshot_offset, 20);
    await page.getByRole("button", { name: "Snapshot lebih baru" }).click();
    await page.getByText(/aaaaaaaaaaaa/).waitFor();
    assert.equal(opsRequests.filter((entry) => entry.kind === "info").at(-1).payload.snapshot_offset, 0);
    await page.getByRole("button", { name: "Pulihkan situs ke salinan" }).first().click();
    await page.getByRole("heading", { name: "Pulihkan ke salinan terpisah" }).waitFor();
    assert.equal(await page.getByRole("heading", { name: "Restic · lokal" }).count(), 0);
    await capture("pemulihan-salinan");
    await page.getByRole("button", { name: "Batal", exact: true }).click();
    assert.equal(opsRequests.filter((entry) => entry.kind === "restore").length, 0);
    await page.getByRole("button", { name: "Pulihkan situs ke salinan" }).first().click();
    await page.getByRole("button", { name: "Buat salinan pemulihan" }).click();
    await page.getByText("Salinan terverifikasi di restore-test").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "restore").at(-1).payload, { snapshot: "a".repeat(64) });
    await page.getByRole("button", { name: "Pulihkan berkas", exact: true }).first().click();
    await page.getByRole("heading", { name: "Pulihkan satu berkas" }).waitFor();
    assert.equal(await page.getByRole("heading", { name: "Restic · lokal" }).count(), 0);
    await page.getByLabel("Jalur relatif berkas dalam snapshot").fill("www/index.php");
    await capture("pemulihan-berkas");
    await page.getByRole("button", { name: "Batal", exact: true }).click();
    assert.equal(opsRequests.filter((entry) => entry.kind === "restore_file").length, 0);
    await page.getByRole("button", { name: "Pulihkan berkas", exact: true }).first().click();
    assert.equal(await page.getByLabel("Jalur relatif berkas dalam snapshot").inputValue(), "");
    await page.getByLabel("Jalur relatif berkas dalam snapshot").fill("www/index.php");
    await page.getByRole("button", { name: "Pulihkan berkas", exact: true }).click();
    await page.getByText("Berkas dipulihkan ke www/index.php.restore-abc").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "restore_file").at(-1).payload, { snapshot: "a".repeat(64), path: "www/index.php" });
    await page.getByRole("button", { name: "Pulihkan penuh" }).first().click();
    await page.getByRole("heading", { name: "Pulihkan situs aktif one.example" }).waitFor();
    assert.equal(await page.getByRole("heading", { name: "Restic · lokal" }).count(), 0);
    assert.equal(await page.getByRole("button", { name: "Pulihkan berkas" }).count(), 0);
    await page.getByLabel("Kata sandi admin").fill("synthetic-password");
    await page.getByRole("button", { name: "Batal", exact: true }).click();
    assert.equal(opsRequests.filter((entry) => entry.kind === "restore_full").length, 0);
    await page.getByRole("button", { name: "Pulihkan penuh" }).first().click();
    assert.equal(await page.getByLabel("Kata sandi admin").inputValue(), "");
    await capture("pemulihan-penuh");
    await page.getByLabel("Kata sandi admin").fill("synthetic-password");
    await page.getByRole("button", { name: "Ganti situs dan MariaDB" }).click();
    await page.getByText("Pemulihan simulasi selesai.").waitFor();
    const restoreRequest = opsRequests.filter((entry) => entry.kind === "restore_full").at(-1);
    assert.deepEqual(restoreRequest.payload, { snapshot: "a".repeat(64) });
    assert.equal(restoreRequest.password, "synthetic-password");
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "Volume", exact: true }).click();
    await page.getByRole("heading", { name: /Volume ext4/ }).waitFor();
    await capture("volume");
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "DNS & HTTPS", exact: true }).click();
    await page.getByRole("heading", { name: "DNS publik dan sertifikat" }).waitFor();
    await page.getByLabel("Sertifikat (PEM)", { exact: true }).fill("-----BEGIN CERTIFICATE-----\nsertifikat\n-----END CERTIFICATE-----");
    await page.getByLabel("Kunci privat (PEM)", { exact: true }).fill("-----BEGIN PRIVATE KEY-----\nkunci\n-----END PRIVATE KEY-----");
    await page.getByRole("button", { name: "Pasang sertifikat", exact: true }).click();
    await page.getByText("Sertifikat manual terpasang.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "cert_upload").at(-1).payload, {
      certificate: "-----BEGIN CERTIFICATE-----\nsertifikat\n-----END CERTIFICATE-----",
      private_key: "-----BEGIN PRIVATE KEY-----\nkunci\n-----END PRIVATE KEY-----",
    });
    await page.getByRole("heading", { name: "Subdomain dan alias", exact: true }).waitFor();
    await page.getByText("Belum ada subdomain atau alias.").waitFor();
    await page.getByLabel("Subdomain", { exact: true }).fill("www.one.example");
    await page.getByRole("button", { name: "Tambah subdomain", exact: true }).click();
    await page.getByText("Alias domain tersimpan.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "aliases").at(-1).payload, { aliases: ["www.one.example"] });
    await page.locator(".fileline").filter({ hasText: "www.one.example" }).waitFor();
    await capture("dns");
    assert.equal(new URL(page.url()).hash, "#/site/1/4");
    await page.reload();
    await page.getByRole("heading", { name: "DNS publik dan sertifikat" }).waitFor();
    await page.locator(".fileline").filter({ hasText: "www.one.example" }).waitFor();
    await page.getByRole("tab", { name: "Situs web", exact: true }).click();
    await page.getByRole("heading", { name: "Situs web", exact: true }).waitFor();
    assert.equal(new URL(page.url()).hash, "#/site");
    await page.locator(".menu-tab").filter({ hasText: "one.example" }).getByRole("tab").click();
    await page.getByRole("heading", { name: "DNS publik dan sertifikat" }).waitFor();
    assert.equal(new URL(page.url()).hash, "#/site/1/4");
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "File Manager", exact: true }).click();
    await page.waitForFunction(() => location.hash === "#/site/1/0");
    await page.goBack();
    await page.getByRole("heading", { name: "DNS publik dan sertifikat" }).waitFor();
    await page.waitForFunction(() => location.hash === "#/site/1/4");
    await page.locator(".fileline").filter({ hasText: "www.one.example" }).getByRole("button", { name: "Hapus", exact: true }).click();
    await page.getByText("Belum ada subdomain atau alias.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "aliases").at(-1).payload, { aliases: [] });
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "site page overflows on mobile");
    await page.waitForFunction(() => {
      const box = document.querySelector(".tab-scroll").getBoundingClientRect();
      const active = document.querySelector(".menu-tab.on").getBoundingClientRect();
      return active.left >= box.left - 1 && active.right <= box.right + 1;
    });
    await page.setViewportSize({ width: 1280, height: 850 });
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "Pengalihan", exact: true }).click();
    await page.getByRole("heading", { name: "Pengalihan URL" }).waitFor();
    assert.equal(await page.getByText("Belum ada aturan pengalihan.").count(), 1);
    await page.getByLabel("Jalur sumber").fill("/promo");
    await page.getByLabel("Tujuan").fill("/baru");
    await page.getByLabel("Status HTTP").selectOption("302");
    await page.getByRole("button", { name: "Tambah pengalihan", exact: true }).click();
    await page.getByText(/\/baru \(302\)/).waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "redirect").at(-1).payload, { rules: [{ from: "/promo", to: "/baru", status: 302 }] });
    await page.locator(".row").filter({ hasText: "/promo" }).getByRole("button", { name: "Hapus", exact: true }).click();
    await page.getByText("Belum ada aturan pengalihan.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "redirect").at(-1).payload, { rules: [] });
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "Cron", exact: true }).click();
    await page.getByRole("heading", { name: "Cron situs" }).waitFor();
    assert.equal(await page.getByText("Belum ada pekerjaan cron.").count(), 1);
    await page.getByLabel("Jadwal", { exact: true }).fill("*/10 * * * *");
    await page.getByLabel("Perintah", { exact: true }).fill("php /data/www/artisan schedule:run");
    await page.getByRole("button", { name: "Tambah pekerjaan", exact: true }).click();
    await page.getByText("*/10 * * * *").waitFor();
    await page.getByRole("button", { name: "Simpan cron", exact: true }).click();
    await page.getByText("Jadwal cron tersimpan.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "cron").at(-1).payload, { jobs: [{ schedule: "*/10 * * * *", command: "php /data/www/artisan schedule:run", enabled: true }] });
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "Keamanan", exact: true }).click();
    await page.getByRole("heading", { name: "Perlindungan folder", exact: true }).waitFor();
    await page.getByLabel("Jalur folder", { exact: true }).fill("/anggota");
    await page.getByRole("button", { name: "Tambah folder", exact: true }).click();
    await page.getByText("/anggota", { exact: true }).waitFor();
    await page.getByLabel("Nama pengguna", { exact: true }).fill("anggota");
    await page.getByLabel("Kata sandi", { exact: true }).fill("rahasia123");
    await page.getByRole("button", { name: "Tambah pengguna", exact: true }).click();
    await page.getByText("(baru)").waitFor();
    await page.getByRole("button", { name: "Simpan perlindungan folder", exact: true }).click();
    await page.getByText("Perlindungan folder tersimpan.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "protect").at(-1).payload, { paths: ["/anggota"], users: [{ name: "anggota", password: "rahasia123" }] });
    await page.getByLabel("Alamat IP atau CIDR", { exact: true }).fill("203.0.113.7");
    await page.getByRole("button", { name: "Tambahkan blokir", exact: true }).click();
    await page.getByText("Aturan alamat IP tersimpan.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "ip_block").at(-1).payload, { ips: ["203.0.113.7"] });
    await page.locator(".row").filter({ hasText: "203.0.113.7" }).getByRole("button", { name: "Hapus", exact: true }).click();
    await page.waitForFunction(() => document.body.innerText.includes("Belum ada alamat IP yang diblokir."));
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "ip_block").at(-1).payload, { ips: [] });
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "Log", exact: true }).click();
    await page.getByRole("heading", { name: "Log situs", exact: true }).waitFor();
    await page.locator(".log-view").filter({ hasText: "baris log akses" }).waitFor();
    await page.locator("p").filter({ hasText: "Ringkasan log akses tersimpan:" }).filter({ hasText: "12 · 3.00 MiB · 2 error 4xx/5xx" }).waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "logs").at(-1).payload, { log: "access" });
    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: "Unduh log", exact: true }).click();
    assert.equal((await downloadPromise).suggestedFilename(), "one.example-access.log");
    await page.getByLabel("Jenis log", { exact: true }).selectOption("php");
    await page.getByText("Belum ada isi log.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "logs").at(-1).payload, { log: "php" });
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "PHP", exact: true }).click();
    await page.getByRole("heading", { name: "Konfigurasi PHP", exact: true }).waitFor();
    assert.deepEqual(await page.getByLabel("Versi PHP", { exact: true }).locator("option").allTextContents(), ["8.5", "8.4", "8.3", "8.2"]);
    await page.getByLabel("Versi PHP", { exact: true }).selectOption("8.4");
    await page.getByLabel("memory_limit (MiB)", { exact: true }).fill("128");
    await page.getByLabel("upload_max_filesize (MiB)", { exact: true }).fill("16");
    await page.getByLabel("post_max_size (MiB)", { exact: true }).fill("20");
    await page.getByLabel("max_execution_time (detik)", { exact: true }).fill("60");
    await page.getByRole("button", { name: "Simpan konfigurasi PHP", exact: true }).click();
    await page.getByText("Konfigurasi PHP tersimpan.", { exact: true }).waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "php_config").at(-1).payload, { version: "8.4", memory_limit: 128, upload_max_filesize: 16, post_max_size: 20, max_execution_time: 60 });
    assert.equal(await page.getByLabel("memory_limit (MiB)", { exact: true }).inputValue(), "128");
    assert.equal(await page.getByLabel("Versi PHP", { exact: true }).inputValue(), "8.4");
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "Routing & scan", exact: true }).click();
    await page.getByRole("heading", { name: "Routing PHP", exact: true }).waitFor();
    assert.equal(await page.getByLabel("Fallback routing", { exact: true }).inputValue(), "index.php");
    await page.getByLabel("Fallback routing", { exact: true }).fill("404");
    await page.getByRole("button", { name: "Simpan fallback", exact: true }).click();
    await page.getByText("Fallback routing tersimpan.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "routing").at(-1).payload, { fallback: "404" });
    assert.equal(await page.getByLabel("Fallback routing", { exact: true }).inputValue(), "404");
    await page.getByRole("button", { name: "Scan jenis aplikasi", exact: true }).click();
    await page.getByText("Scan aplikasi selesai.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "app_scan").at(-1).payload, {});
    await page.getByText("wp-includes/version.php, wp-config.php").waitFor();
    await page.getByText("Versi: 7.2").waitFor();
    await page.getByRole("navigation", { name: "Alat situs" }).getByRole("button", { name: "SFTP", exact: true }).click();
    await page.getByRole("heading", { name: "Akun SFTP", exact: true }).waitFor();
    await page.locator("p").filter({ hasText: "Kunci host SSH SFTP:" }).filter({ hasText: "SHA256:" + "H".repeat(43) }).waitFor();
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("button", { name: "Rotasi kunci host", exact: true }).click();
    await page.getByText("Kunci host SFTP dirotasi.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "sftp_host_rotate").at(-1).payload, {});
    await page.locator("p").filter({ hasText: "Kunci host SSH SFTP:" }).filter({ hasText: "SHA256:" + "G".repeat(43) }).waitFor();
    await page.getByText("Belum ada akun SFTP tambahan.").waitFor();
    await page.getByLabel("Akhiran akun SFTP", { exact: true }).fill("app");
    await page.getByLabel("Kata sandi", { exact: true }).fill("Sandi-Sftp-123!");
    await page.getByRole("button", { name: "Tambah akun SFTP", exact: true }).click();
    await page.getByText("Akun SFTP ditambahkan.").waitFor();
    await page.getByText("hs_1_app", { exact: true }).waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "sftp_save").at(-1).payload, { suffix: "app", password: "Sandi-Sftp-123!", read_only: false });
    await page.getByRole("button", { name: "Edit hs_1_app" }).click();
    await page.getByRole("heading", { name: "Kunci publik SSH", exact: true }).waitFor();
    await page.getByText("Belum ada kunci SSH.").waitFor();
    const sftpPublicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIui-test ui@test";
    await page.getByLabel("Kunci publik SSH", { exact: true }).fill(sftpPublicKey);
    await page.getByRole("button", { name: "Tambah kunci SSH", exact: true }).click();
    await page.getByText("Kunci SSH ditambahkan.", { exact: true }).waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "sftp_key_add").at(-1).payload, { suffix: "app", key: sftpPublicKey });
    await page.locator(".fileline").filter({ hasText: "ssh-ed25519" }).filter({ hasText: "ui@test" }).waitFor();
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("button", { name: /^Hapus kunci SSH SHA256:/ }).click();
    await page.getByText("Kunci SSH dihapus.", { exact: true }).waitFor();
    const removedKey = opsRequests.filter((entry) => entry.kind === "sftp_key_delete").at(-1).payload;
    assert.equal(removedKey.suffix, "app");
    assert.match(removedKey.fingerprint, /^SHA256:[A-Za-z0-9+/]{43}$/);
    await page.getByText("Belum ada kunci SSH.").waitFor();
    await page.getByRole("checkbox", { name: "Akun hanya baca (tanpa unggah, ubah, hapus, atau ganti nama)", exact: true }).check();
    await page.getByRole("button", { name: "Simpan perubahan", exact: true }).click();
    await page.getByText("Akun SFTP diperbarui.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "sftp_save").at(-1).payload, { suffix: "app", password: "", read_only: true });
    await page.locator(".fileline").filter({ hasText: "hs_1_app" }).filter({ hasText: "Hanya baca" }).waitFor();
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("button", { name: "Hapus hs_1_app" }).click();
    await page.getByText("Akun SFTP dihapus.").waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "sftp_delete").at(-1).payload, { suffix: "app" });
    await page.getByText("Belum ada akun SFTP tambahan.").waitFor();
    await page.getByLabel("Akhiran akun SFTP", { exact: true }).fill("keyonly");
    await page.getByRole("checkbox", { name: "Buat akun tanpa kata sandi (gunakan kunci SSH)", exact: true }).check();
    const keyOnlyPublic = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIkey-only key@test";
    await page.getByLabel("Kunci publik SSH", { exact: true }).fill(keyOnlyPublic);
    await page.getByRole("button", { name: "Tambah akun SFTP", exact: true }).click();
    await page.getByText("Akun SFTP ditambahkan.", { exact: true }).waitFor();
    assert.deepEqual(opsRequests.filter((entry) => entry.kind === "sftp_save").at(-1).payload, { suffix: "keyonly", password: "", password_disabled: true, read_only: false, key: keyOnlyPublic });
    await page.locator(".fileline").filter({ hasText: "hs_1_keyonly" }).filter({ hasText: "Tanpa sandi" }).waitFor();
    page.once("dialog", (dialog) => dialog.accept());
    await page.getByRole("button", { name: "Hapus hs_1_keyonly" }).click();
    await page.getByText("Akun SFTP dihapus.", { exact: true }).waitFor();
    await page.getByText("Belum ada akun SFTP tambahan.").waitFor();
    await page.getByRole("region", { name: "one.example" }).getByRole("button", { name: "Kembali ke daftar", exact: true }).click();
    await page.locator(".brand-button").click();
    await page.waitForFunction(() => location.hash === "#/home");
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    await page.locator(".tool-directory").getByRole("button", { name: "Situs web", exact: true }).click();
    await capture("situs");
    await page.locator(".brand-button").click();
    await page.waitForFunction(() => location.hash === "#/home");
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    await page.locator(".tool-directory").getByRole("button", { name: "Akun hosting", exact: true }).click();
    await capture("akun");
    await page.getByRole("button", { name: "Database", exact: true }).click();
    await page.getByText("Mode saat ini:").waitFor();
    await page.getByLabel("RAM instance (MiB)").fill("64");
    assert.equal(await page.getByRole("button", { name: "Pindah ke instance khusus" }).isEnabled(), false);
    await page.getByLabel("RAM instance (MiB)").fill("256");
    await page.getByRole("button", { name: "Pindah ke instance khusus" }).click();
    await page.getByRole("heading", { name: "Tinjau pemindahan database" }).waitFor();
    await capture("database-tinjau");
    await page.getByRole("button", { name: "Batal", exact: true }).click();
    assert.equal(databaseRequests.filter((entry) => entry.action === "dedicate").length, 0);
    holdDb = true;
    await Promise.race([dbHeld, new Promise((_, reject) => setTimeout(() => reject(Error("database poll not reached")), 12000))]);
    await page.getByRole("button", { name: "Pindah ke instance khusus" }).click();
    await page.getByRole("button", { name: "Mulai pemindahan" }).click();
    await page.getByText("Menunggu agen memulai pemindahan ke:").waitFor();
    releaseDb();
    await page.waitForTimeout(300);
    await page.getByText("Menunggu agen memulai pemindahan ke:").waitFor();
    assert.deepEqual(databaseRequests.filter((entry) => entry.action === "dedicate").at(-1), { owner: 2, action: "dedicate", ram: 256 });
    await page.getByRole("region", { name: "Database" }).getByRole("button", { name: "Tutup" }).click();
    dbView = { mode: "Dedicated", wanted: "Dedicated", state: "idle", leftover: "Shared", ram: 256, budget: { budget: 1024, reserved: 256 } };
    await page.getByRole("button", { name: "Database", exact: true }).click();
    await page.getByRole("button", { name: "Hapus salinan lama" }).click();
    await page.getByText("Lokasi salinan:").waitFor();
    await page.getByRole("button", { name: "Batal", exact: true }).click();
    assert.equal(databaseRequests.filter((entry) => entry.action === "discard").length, 0);
    await page.getByRole("button", { name: "Hapus salinan lama" }).click();
    await page.getByRole("button", { name: "Hapus salinan lama" }).click();
    await page.getByRole("button", { name: "Kembali ke instance bersama" }).click();
    await page.getByRole("button", { name: "Mulai pemindahan" }).click();
    await page.getByText("Menunggu agen memulai pemindahan ke:").waitFor();
    assert.equal(databaseRequests.filter((entry) => entry.action === "discard").length, 1);
    assert.deepEqual(databaseRequests.filter((entry) => entry.action === "shared").at(-1), { owner: 2, action: "shared" });
    await page.getByRole("region", { name: "Database" }).getByRole("button", { name: "Tutup" }).click();
    await page.locator(".brand-button").click();
    await page.waitForFunction(() => location.hash === "#/home");
    for (const name of ["Monitoring", "Module Manager", "Email internal"]) {
      await page.locator(".tool-directory").getByRole("button", { name, exact: true }).click();
      const panel = page.getByRole("region", { name });
      await panel.waitFor();
      if (name === "Monitoring") {
        await panel.getByText(/Inode volume situs/).waitFor();
        await panel.getByRole("region", { name: "Backup state panel" }).getByText(/Backup state panel terakhir berhasil/).waitFor();
        await panel.getByRole("region", { name: "Backup state panel" }).getByText("Salinan offsite belum dikonfigurasi.").waitFor();
        const backupPanel = panel.getByRole("region", { name: "Backup state panel" });
        await backupPanel.getByText("Jadwal: 02:30 UTC, delay acak 5 menit").waitFor();
        await backupPanel.getByRole("button", { name: "Jalankan backup sekarang" }).click();
        await backupPanel.getByText("Permintaan backup dikirim; status diperbarui setelah layanan selesai.").waitFor();
        assert.deepEqual(backupRequests.at(-1), { action: "trigger" });
        await backupPanel.getByLabel("Jadwal harian (UTC)").fill("03:15");
        await backupPanel.getByLabel("Delay acak (menit)").fill("2");
        await backupPanel.getByRole("button", { name: "Simpan jadwal" }).click();
        await backupPanel.getByText("Jadwal: 03:15 UTC, delay acak 2 menit").waitFor();
        assert.deepEqual(backupRequests.at(-1), { action: "schedule", at: "03:15", delay_minutes: 2 });
        await backupPanel.getByRole("button", { name: "Reset jadwal" }).click();
        await backupPanel.getByText("Jadwal: 02:30 UTC, delay acak 5 menit").waitFor();
        assert.deepEqual(backupRequests.at(-1), { action: "reset" });
        await page.setViewportSize({ width: 390, height: 844 });
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "monitoring backup controls overflow on mobile");
        await page.setViewportSize({ width: 1280, height: 850 });
        const row = panel.getByRole("row").filter({ hasText: "one.example" });
        await row.getByText("75.0 % (3.0 / 4.0 MiB)").waitFor();
        await row.getByText(/Kedaluwarsa \(terakhir 25.0 %/).waitFor();
      }
      if (name === "Module Manager") {
        const phpPanel = panel.getByRole("region", { name: "Versi PHP" });
        await phpPanel.waitFor();
        await phpPanel.getByText("Dipakai 2 situs").waitFor();
        assert.equal(await phpPanel.getByRole("button", { name: "Nonaktifkan PHP 8.3" }).isDisabled(), true);
        await phpPanel.getByRole("button", { name: "Nonaktifkan PHP 8.4" }).click();
        await panel.getByText("PHP 8.4 dinonaktifkan.").waitFor();
        assert.deepEqual(phpRequests.at(-1), { action: "set", version: "8.4", enabled: false });
        await phpPanel.getByRole("button", { name: "Aktifkan PHP 8.4" }).click();
        await panel.getByText("PHP 8.4 diaktifkan.").waitFor();
        assert.deepEqual(phpRequests.at(-1), { action: "set", version: "8.4", enabled: true });
        const profileSelect = panel.locator("label").filter({ hasText: "Profil" }).locator("select");
        await profileSelect.selectOption("minimal");
        await page.locator(".brand-button").click();
        await page.getByRole("heading", { name: "Semua alat" }).waitFor();
        await page.locator(".menu-tab").filter({ hasText: "Module Manager" }).getByRole("tab").click();
        await page.getByRole("region", { name: "Module Manager" }).waitFor();
        assert.equal(await page.getByRole("region", { name: "Module Manager" }).locator("label").filter({ hasText: "Profil" }).locator("select").inputValue(), "minimal", "module plan selection survives tab switch");
        await page.getByRole("region", { name: "Module Manager" }).locator("label").filter({ hasText: "Profil" }).locator("select").selectOption("");
      }
      assert.equal(await page.locator("dialog[open]").count(), 0);
      await panel.getByRole("button", { name: name === "Monitoring" ? "Kembali" : "Tutup", exact: true }).click();
    }
    await page.locator(".tool-directory").getByRole("button", { name: "Email internal", exact: true }).click();
    const mailPanel = page.getByRole("region", { name: "Email internal" });
    await mailPanel.waitFor();
    const antispamForm = mailPanel.locator("section").filter({ hasText: "SpamAssassin lokal" });
    await antispamForm.getByLabel("Aktifkan antispam", { exact: true }).check();
    await antispamForm.getByLabel("Skor spam minimum", { exact: true }).fill("4");
    await antispamForm.getByLabel("Tandai subjek spam", { exact: true }).check();
    await antispamForm.getByLabel("Daftar putih antispam", { exact: true }).fill("friend@example.test");
    await antispamForm.getByLabel("Daftar hitam antispam", { exact: true }).fill("spammer@example.test");
    await page.locator(".brand-button").click();
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    await page.locator(".menu-tab").filter({ hasText: "Email internal" }).getByRole("tab").click();
    mailPanel.waitFor();
    await mailPanel.getByLabel("Skor spam minimum").waitFor();
    await page.waitForFunction(() => {
      const label = [...document.querySelectorAll("label")].find((node) => node.textContent?.includes("Skor spam minimum"));
      return label?.querySelector("input")?.value === "4";
    });
    assert.equal(await antispamForm.locator("textarea").nth(0).inputValue(), "friend@example.test", "mail form draft survives tab switch");
    assert.equal(await antispamForm.locator("textarea").nth(1).inputValue(), "spammer@example.test");
    assert.equal(await mailPanel.getByLabel("Aktifkan antispam", { exact: true }).isChecked(), true);
    await antispamForm.getByRole("button", { name: "Simpan antispam", exact: true }).click();
    await mailPanel.getByText("Pengaturan antispam tersimpan.", { exact: true }).waitFor();
    assert.deepEqual(antispamRequests.at(-1), {
      action: "antispam_save", enabled: true, required_score: 4, rewrite_subject: true,
      whitelist: ["friend@example.test"], blacklist: ["spammer@example.test"],
    });
    const mailboxRow = mailPanel.locator("section").filter({ hasText: "alice@aksara.mail.test" });
    await mailboxRow.getByRole("button", { name: "Edit alice@aksara.mail.test", exact: true }).waitFor();
    await mailboxRow.getByRole("button", { name: "Filter email", exact: true }).click();
    await mailboxRow.getByRole("button", { name: "Simpan filter", exact: true }).waitFor();
    await mailboxRow.getByLabel("Nilai", { exact: true }).fill("promo");
    await mailboxRow.getByLabel("Tujuan", { exact: true }).fill("Promo");
    await mailboxRow.getByRole("button", { name: "Tambah aturan", exact: true }).click();
    await mailboxRow.locator(".fileline").filter({ hasText: "promo" }).waitFor();
    await mailboxRow.getByLabel("Aktifkan balasan otomatis", { exact: true }).check();
    await mailboxRow.getByLabel("Subjek balasan", { exact: true }).fill("Cuti");
    await mailboxRow.getByLabel("Pesan balasan", { exact: true }).fill("Sedang cuti.");
    await mailboxRow.getByRole("button", { name: "Simpan filter", exact: true }).click();
    await mailboxRow.getByText("Filter email tersimpan.", { exact: true }).waitFor();
    assert.deepEqual(sieveRequests.at(-1), {
      action: "sieve_save", address: "alice@aksara.mail.test",
      rules: [{ field: "subject", op: "contains", value: "promo", action: "folder", target: "Promo" }],
      vacation: { enabled: true, subject: "Cuti", message: "Sedang cuti.", days: 7 },
      antispam: { enabled: false, action: "junk", whitelist: [], blacklist: [] },
    });
    await mailboxRow.getByText("Script Sieve panel aktif.").waitFor();
    await mailboxRow.getByRole("button", { name: "Kosongkan filter", exact: true }).click();
    await mailboxRow.getByText("Filter panel dikosongkan.", { exact: true }).waitFor();
    assert.deepEqual(sieveRequests.at(-1), {
      action: "sieve_save", address: "alice@aksara.mail.test", rules: [],
      vacation: { enabled: false, subject: "", message: "", days: 7 },
      antispam: { enabled: false, action: "junk", whitelist: [], blacklist: [] },
    });
    await mailboxRow.getByText("Belum ada script Sieve aktif.").waitFor();
    await mailboxRow.getByLabel("Aktifkan pemindahan spam berdasarkan header X-Spam-Flag", { exact: true }).check();
    await mailboxRow.getByLabel("Daftar putih spam mailbox", { exact: true }).fill("friend@example.test");
    await mailboxRow.getByLabel("Daftar hitam spam mailbox", { exact: true }).fill("spam@example.test");
    await mailboxRow.getByRole("button", { name: "Simpan filter", exact: true }).click();
    await mailboxRow.getByText("Filter email tersimpan.", { exact: true }).waitFor();
    assert.deepEqual(sieveRequests.at(-1), {
      action: "sieve_save", address: "alice@aksara.mail.test", rules: [],
      vacation: { enabled: false, subject: "", message: "", days: 7 },
      antispam: { enabled: true, action: "junk", whitelist: ["friend@example.test"], blacklist: ["spam@example.test"] },
    });
    await mailboxRow.getByText("Script Sieve panel aktif.").waitFor();
    await mailboxRow.getByLabel("Aktifkan pemindahan spam berdasarkan header X-Spam-Flag", { exact: true }).uncheck();
    await mailboxRow.getByRole("button", { name: "Simpan filter", exact: true }).click();
    await mailboxRow.getByText("Filter email tersimpan.", { exact: true }).waitFor();
    await mailboxRow.getByText("Belum ada script Sieve aktif.").waitFor();
    await mailPanel.getByRole("button", { name: "Tutup", exact: true }).click();
    await page.getByRole("button", { name: "+ Tambah situs" }).click();
    await page.locator(".editor-page").getByRole("heading", { name: "Tambah situs" }).waitFor();
    assert.equal(await page.locator("dialog[open]").count(), 0);
    await page.locator(".editor-page").getByRole("button", { name: "Batal" }).click();
    await page.getByRole("searchbox", { name: "Cari" }).fill("Git");
    assert.equal(await page.locator(".tool-directory").getByRole("button", { name: "Git", exact: true }).count(), 1);
    assert.equal(await page.locator(".tool-directory").getByRole("button", { name: "Backup", exact: true }).count(), 0);
    holdMe = true;
    await meHeld;
    await page.getByRole("searchbox", { name: "Cari" }).fill("");
    await page.locator(".tool-directory").getByRole("button", { name: "Ubah kata sandi", exact: true }).click();
    await page.getByRole("heading", { name: "Ubah kata sandi" }).waitFor();
    await capture("ubah-sandi");
    await page.getByLabel("Kata sandi saat ini").fill("wrong");
    await page.getByLabel("Kata sandi baru", { exact: true }).fill("new-password-123");
    await page.getByLabel("Konfirmasi kata sandi baru").fill("does-not-match");
    await page.getByRole("button", { name: "Simpan" }).click();
    await page.getByText("Konfirmasi sandi baru tidak cocok.").waitFor();
    assert.equal(passwordRequests.length, 0);
    await page.getByLabel("Konfirmasi kata sandi baru").fill("new-password-123");
    await page.getByRole("button", { name: "Simpan" }).click();
    await page.getByText("Kata sandi saat ini salah.").waitFor();
    await page.getByLabel("Kata sandi saat ini").pressSequentially("correct/pass");
    assert.equal(await page.getByLabel("Kata sandi saat ini").inputValue(), "correct/pass");
    await page.getByLabel("Kata sandi baru", { exact: true }).fill("new/password-123");
    await page.getByLabel("Konfirmasi kata sandi baru").fill("new/password-123");
    await page.getByRole("button", { name: "Simpan" }).click();
    await page.getByText("Kata sandi diperbarui. Silakan masuk kembali.").waitFor();
    assert.deepEqual(passwordRequests.at(-1), { current_password: "correct/pass", new_password: "new/password-123" });
    releaseMe();
    await page.waitForTimeout(150);
    assert.equal(await page.getByRole("heading", { name: "Masuk ke panel" }).count(), 1, "a stale poll must not restore the old session");
    session = customer;
    await page.setViewportSize({ width: 390, height: 844 });
    await page.reload();
    await page.getByRole("heading", { name: "Ubah kata sandi" }).waitFor();
    await page.locator(".brand-button").click();
    await page.waitForFunction(() => location.hash === "#/home");
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    assert.equal(await page.locator(".tool-directory").getByRole("button", { name: "Git", exact: true }).count(), 0);
    assert.equal(await page.locator(".tool-directory").getByRole("button", { name: "Tambah situs", exact: true }).count(), 1);
    assert.equal(await page.locator("header .prefs").isVisible(), true, "preferences stay reachable on mobile");
    assert.deepEqual(await page.evaluate(() => {
      const header = document.querySelector("header").getBoundingClientRect();
      const bar = document.querySelector(".tab-bar").getBoundingClientRect();
      return {
        overlap: Math.abs(header.bottom - bar.top) > 1,
        overflow: document.documentElement.scrollWidth > innerWidth,
      };
    }), { overlap: false, overflow: false }, "mobile header, preferences and tab bar fit the viewport");
    await page.locator(".tool-directory").getByRole("button", { name: "Database situs", exact: true }).click();
    await page.getByText("hp_panel_1", { exact: true }).waitFor();
    assert.equal(await page.getByText("hp_panel_2", { exact: true }).count(), 0);
    assert.equal(await page.getByRole("button", { name: "Backup situs" }).count(), 0);
    assert.equal(await page.getByRole("button", { name: "Periksa database one.example" }).count(), 1);
    await page.getByRole("button", { name: "Periksa database one.example" }).click();
    await page.getByText("Ditemukan · 3 tabel/view · perkiraan 2.00 MiB").waitFor();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "database inventory overflows on mobile");
    await page.getByRole("button", { name: "Lihat tabel one.example" }).click();
    await page.getByText("wp_posts", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Kembali ke database" }).click();
    await page.getByRole("button", { name: "Kembali ke daftar" }).click();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "mobile page overflows horizontally");
    session = { ...admin, linux: false, mail: false };
    await page.reload();
    await page.getByRole("heading", { name: "Semua alat" }).waitFor();
    assert.equal(await page.locator(".tool-directory").getByRole("button", { name: "Git", exact: true }).count(), 0);
    assert.equal(await page.locator(".tool-directory").getByRole("button", { name: "Module Manager", exact: true }).count(), 0);
    await page.getByText("Data disimpan di SQLite. Pengelolaan Linux tidak diaktifkan.").waitFor();
    session = null;
    await page.reload();
    await page.getByRole("heading", { name: "Masuk ke panel" }).waitFor();
    await page.getByLabel("Nama pengguna").waitFor();
    await page.getByLabel("Kata sandi", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Tampilkan kata sandi", exact: true }).click();
    assert.equal(await page.locator('input[name="password"]').getAttribute("type"), "text");
    await page.getByRole("button", { name: "Sembunyikan kata sandi", exact: true }).click();
    assert.equal(await page.locator('input[name="password"]').getAttribute("type"), "password");
    await page.getByRole("button", { name: "Ganti ke mode gelap", exact: true }).click();
    assert.equal(await page.evaluate(() => document.documentElement.classList.contains("dark")), true);
    await page.getByRole("button", { name: "Ganti ke mode terang", exact: true }).click();
    assert.equal(await page.evaluate(() => document.documentElement.classList.contains("dark")), false);
    await page.getByRole("button", { name: "English", exact: true }).click();
    await page.getByRole("heading", { name: "Sign in to the panel" }).waitFor();
    assert.equal(await page.getByRole("button", { name: "English", exact: true }).getAttribute("aria-pressed"), "true");
    await page.getByRole("button", { name: "Bahasa Indonesia", exact: true }).click();
    await page.getByRole("heading", { name: "Masuk ke panel" }).waitFor();
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "login page overflows on mobile");
    assert.deepEqual(errors, []);
    console.log("tool directory browser OK");
  } finally {
    await browser.close();
    fs.unlinkSync(uploadFixture);
    fs.unlinkSync(cancelFixture);
    fs.unlinkSync(errorFixture);
    fs.unlinkSync(finishFixture);
    fs.rmdirSync(uploadDir);
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
