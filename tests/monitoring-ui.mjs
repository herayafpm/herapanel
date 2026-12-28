import assert from "node:assert/strict";
import { siteStatus, segments, configuredChannels } from "../ui/monitoringLogic.ts";

const ok = { state: "ok", last: 100 };
const site = (extra = {}) => ({ id: 1, domain: "a.test", state: "ready", stopped: 0, cpu: 100, ram: 256, tasks: 32,
  metrics: { cpu_pct: { v: 1, ts: 1, stale: false } }, ...extra });
const alert = (extra = {}) => ({ scope: "site:1", domain: "a.test", kind: "http", opened: 1, updated: 1, resolved: null, detail: "", ...extra });

assert.equal(siteStatus(site(), [], ok), "✓ Sehat");
assert.equal(siteStatus(site({ stopped: 1 }), [alert()], ok), "⏸ Dihentikan", "a stopped site is not reported as an alert");
assert.equal(siteStatus(site({ state: "queued" }), [], ok), "… Belum siap");
assert.equal(siteStatus(site(), [alert()], ok), "⚠ Peringatan");
assert.equal(siteStatus(site(), [alert({ resolved: 5 })], ok), "✓ Sehat", "resolved alerts do not count");
assert.equal(siteStatus(site(), [alert({ scope: "site:2" })], ok), "✓ Sehat", "another site's alert does not count");
assert.equal(siteStatus(site({ metrics: { cpu_pct: { v: 1, ts: 1, stale: true } } }), [], ok), "◌ Kedaluwarsa");
assert.equal(siteStatus(site(), [], { state: "stale", last: 1 }), "◌ Kedaluwarsa", "a stopped collector is never healthy");
assert.equal(siteStatus(site(), [], { state: "missing", last: null }), "◌ Kedaluwarsa");
assert.equal(siteStatus(site({ metrics: {} }), [], ok), "? Belum tersedia");

const point = (t) => [t, 1, 1];
const runs = segments([point(0), point(60), point(120), point(600), point(660)], 180);
assert.deepEqual(runs.map((r) => r.length), [3, 2], "a gap breaks the line instead of drawing a zero");
assert.deepEqual(segments([], 180), []);
const notifyBase = { configured: true, enabled: true, notify_resolved: true, webhook_url: "", webhook_secret_set: false,
  telegram_token_set: false, telegram_chat: "", applied: true, sync_error: false, message: "", updated: 1,
  email: { host: "", port: 587, ssl: false, starttls: true, username: "", password_set: false, from: "", to: "" } };
assert.deepEqual(configuredChannels(notifyBase), []);
assert.deepEqual(configuredChannels({ ...notifyBase, webhook_url: "https://hook.test/x" }), ["Webhook"]);
assert.deepEqual(configuredChannels({ ...notifyBase, telegram_token_set: true, telegram_chat: "42" }), ["Telegram"]);
assert.deepEqual(configuredChannels({ ...notifyBase, email: { ...notifyBase.email, host: "smtp.test", from: "a@b.test", to: "c@d.test" } }), ["Email"]);
console.log("monitoring ui OK");
