// Language and theme: every shown text has an English entry, nothing is left untranslated, and the
// preference logic behaves. Run from the repo root: node tests/i18n.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { buildSync } from "../ui/node_modules/esbuild/lib/main.js";
import { sources, scan, uiDir } from "./i18n-lib.mjs";

const bundle = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "hera-i18n-")), "i18n.mjs");
buildSync({ entryPoints: [path.join(uiDir, "i18n.ts")], bundle: true, format: "esm", outfile: bundle, logLevel: "silent" });
const i18n = await import(pathToFileURL(bundle).href);
// The dictionary is read from the bundle through t() itself, and from source for the key audit.
const dictSource = fs.readFileSync(path.join(uiDir, "en.ts"), "utf8");
const dict = new Map([...dictSource.matchAll(/^  ("(?:[^"\\]|\\.)*"): ("(?:[^"\\]|\\.)*"),$/gm)].map((m) => [JSON.parse(m[1]), JSON.parse(m[2])]));
assert.equal(dict.size, (dictSource.match(/^  "/gm) ?? []).length, "every dictionary line parses and has no duplicate key");

const used = new Set(), problems = [];
for (const file of sources()) {
  const r = scan(file);
  for (const k of r.keys) used.add(k.key);
  for (const x of r.raw) problems.push(`${file}:${x.line} untranslated ${x.kind}: ${JSON.stringify(x.text)}`);
  for (const x of r.topLevel) problems.push(`${file}:${x.line} t() runs once at load, so it ignores the language: ${JSON.stringify(x.key)}`);
  for (const x of r.dynamic) problems.push(`${file}:${x.line} t() takes a fixed text or a looked-up label, not a built string`);
}
assert.deepEqual(problems, [], problems.join("\n"));

// Words only used through a lookup (t(titles[kind])) cannot be seen as call sites.
const lookups = new Set(["situs", "akun", "paket", "Bahasa", "Otomatis", "Terang", "Gelap",
  // Errors raised by the agent (lab/siteops.py) and shown as the result of an operation.
  "Commit staging belum ada di cabang produksi. Gabungkan dulu.", "Situs ini tidak punya staging.", "Staging belum siap.",
  "Staging belum punya rilis dari Git.", "Commit tidak valid.",
  // Errors returned by the mail broker (lab/mail-admin.py) and shown by the mail panel.
  "Pengaturan antispam tidak valid.", "Maksimal 50 alamat pada daftar putih.", "Maksimal 50 alamat pada daftar hitam.",
  "Alamat daftar antispam tidak valid.", "Alamat duplikat pada daftar antispam.", "Skor spam harus antara 1 dan 20.",
  "Alamat tidak boleh ada di daftar putih dan hitam sekaligus.", "Berkas pengaturan antispam tidak aman.",
  "Berkas pengaturan antispam terlalu besar.", "Berkas pengaturan antispam tidak valid.",
  "Antispam belum dipasang di server.", "Konfigurasi Postfix tidak ditemukan.", "Layanan antispam gagal dimuat ulang.",
  "Pengaturan antispam mailbox tidak valid.", "Tindakan spam mailbox harus junk atau discard.",
  "Jalur scan tidak valid.", "Permintaan scan aplikasi tidak valid.",
  "WordPress", "Laravel", "CodeIgniter", "Yii", "PHP kustom", "HTML statis", "Kosong / tidak terdeteksi"]);
const serverMessages = new Set();
// Messages the panel and the agent store or return and the dashboard then shows.
for (const f of ["src/management.rs", "src/management/monitor.rs", "src/management/hooks.rs", "src/management/github.rs", "src/management/dedicated.rs", "src/management/php.rs", "src/web.rs", "src/mfa.rs", "lab/webhook.py", "lab/dbmove.py", "src/management/modules.rs", "lab/cron.py", "lab/dirprotect.py", "lab/ipblock.py", "lab/sitelogs.py", "lab/bwhistory.py", "lab/aliases.py", "lab/dbextra.py", "lab/dbusers.py", "lab/appscan.py", "lab/routing.py", "lab/phpconfig.py", "lab/certupload.py", "lab/sftpauth.py"]) {
  const file = path.join(uiDir, "..", f);
  const quote = f.endsWith(".py") ? /'([A-Z][^'{}]{8,}\.)'/g : /"([A-Z][^"]{8,}\.)"/g;
  const source = fs.readFileSync(file, "utf8");
  for (const m of source.matchAll(quote)) serverMessages.add(m[1]);
  for (const m of source.matchAll(/message='([^']+\.)'/g)) serverMessages.add(m[1]); // inside SQL
}
// Planner messages the Module Manager shows (lab/modules.py also has command-line texts that never reach the dashboard).
for (const m of ["Profil tidak dikenal.", "Satu modul tidak boleh ditambah dan dihapus sekaligus.", "Modul belum tersedia.", "Web server tidak dikenal.", "Pergantian web server pada instalasi berjalan memerlukan rencana migrasi tersendiri.",
  "Modul wajib tidak bisa dinonaktifkan.", "Modul belum terpasang.", "Dibutuhkan oleh modul yang diminta.", "Permintaan tidak valid."]) serverMessages.add(m);
// The module catalog's own texts, shown by the Module Manager.
const catalog = JSON.parse(fs.readFileSync(path.join(uiDir, "..", "lab/modules.json"), "utf8"));
for (const m of Object.values(catalog.modules)) for (const k of ["group", "description", "availability", "manual"]) if (m[k]) serverMessages.add(m[k]);
assert.ok(serverMessages.size >= 4, "server messages found in src/");
for (const m of serverMessages) if (!/^HERA_/.test(m)) used.add(m);

const missing = [...used].filter((k) => !dict.has(k));
assert.deepEqual(missing, [], "missing English text:\n" + missing.join("\n"));
const unused = [...dict.keys()].filter((k) => !used.has(k) && !lookups.has(k));
assert.deepEqual(unused, [], "English entries nobody uses:\n" + unused.join("\n"));

const slots = (s) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join();
for (const [k, v] of dict) {
  assert.ok(v.trim().length > 0, `empty English for ${k}`);
  assert.equal(slots(v), slots(k), `placeholders differ for ${k}`);
  assert.equal(/^\s/.test(v), /^\s/.test(k), `leading space differs for ${JSON.stringify(k)}`);
  assert.equal(/\s$/.test(v), /\s$/.test(k), `trailing space differs for ${JSON.stringify(k)}`);
}

// Runtime behaviour.
const { t, setLang, getLang, setTheme, getTheme, parseLang, parseTheme, isDark, locale } = i18n;
assert.equal(getLang(), "id");
assert.equal(t("Simpan"), "Simpan", "Indonesian is the source text");
assert.equal(t("Dihapus {time}", { time: "x" }), "Dihapus x");
setLang("en");
assert.equal(getLang(), "en");
assert.equal(t("Simpan"), "Save");
assert.equal(t("Dihapus {time}", { time: "Mon" }), "Deleted Mon");
assert.equal(t("tidak ada kuncinya"), "tidak ada kuncinya", "unknown text is shown as is");
assert.equal(t("Dihapus {time}", {}), "Deleted {time}", "a missing value keeps its placeholder");
assert.equal(t("Sesi berakhir."), "The session has ended.", "known API messages translate too");
assert.equal(locale(), "en-US");
setLang("id");
assert.equal(locale(), "id-ID");
assert.deepEqual(["en", "id", "xx", null, undefined, ""].map(parseLang), ["en", "id", "id", "id", "id", "id"]);
assert.deepEqual(["dark", "light", "auto", "xx", null].map(parseTheme), ["dark", "light", "auto", "auto", "auto"]);
assert.equal(isDark("auto", true), true);
assert.equal(isDark("auto", false), false);
assert.equal(isDark("light", true), false, "an explicit light choice beats the system");
assert.equal(isDark("dark", false), true, "an explicit dark choice beats the system");
setTheme("dark");
assert.equal(getTheme(), "dark");
console.log("i18n OK", dict.size, "entries");
