// GitHub App settings entered from the admin panel. Needs a built Linux binary; uses port 18998.
const { spawn, spawnSync } = require("node:child_process");
const assert = require("node:assert/strict");
const { once } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const work = fs.mkdtempSync(path.join(os.tmpdir(), "hera-ghcfg-"));
const env = {
  ...process.env,
  HERA_BIND: "127.0.0.1:18998",
  HERA_DATA: path.join(work, "data"),
  HERA_PROVISION: "1",
  HERA_GITHUB_CLIENT_ID: "",
  HERA_GITHUB_APP_SLUG: "",
};

(async () => {
  const demo = spawnSync(exe, ["init-demo"], { cwd: work, env, encoding: "utf8" });
  assert.equal(demo.status, 0, demo.stderr);
  const service = spawn(exe, ["serve"], { cwd: os.tmpdir(), env });
  try {
    await once(service.stdout, "data");
    const password = demo.stdout.match(/^admin (\S+)/m)[1];
    const login = await fetch("http://127.0.0.1:18998/api/login", {
      method: "POST",
      headers: { "content-type": "application/json", "x-hera": "1" },
      body: JSON.stringify({ name: "admin", password }),
    });
    assert.equal(login.status, 204, await login.text());
    const cookie = login.headers.get("set-cookie").split(";")[0];
    const api = async (body) => {
      const response = await fetch("http://127.0.0.1:18998/api/github", {
        method: "POST",
        headers: { "content-type": "application/json", "x-hera": "1", cookie },
        body: JSON.stringify(body),
      });
      const text = await response.text();
      let data = text;
      try { data = JSON.parse(text); } catch { /* keep raw */ }
      return { status: response.status, data };
    };

    const base = "http://127.0.0.1:18998";
    let result = await api({ action: "status" });
    assert.equal(result.status, 200);
    assert.equal(result.data.configured, false);
    assert.equal(result.data.client_id, "");
    assert.equal(result.data.app_slug, "");
    assert.equal(result.data.install_url, null);

    result = await api({ action: "start_manifest", site: 1 });
    assert.equal(result.status, 200, JSON.stringify(result.data));
    assert.match(result.data.action_url, /^https:\/\/github\.com\/settings\/apps\/new\?state=[A-Za-z0-9]{40}$/);
    const manifest = JSON.parse(result.data.manifest);
    assert.equal(manifest.name, "HeraPanel");
    assert.equal(manifest.url, base);
    assert.equal(manifest.redirect_url, base + "/");
    assert.equal(manifest.public, false);
    assert.deepEqual(manifest.default_permissions, { contents: "read", metadata: "read" });
    assert.deepEqual(manifest.default_events, []);
    assert.equal(manifest.hook_attributes, undefined);
    assert.ok(!result.data.manifest.toLowerCase().includes("secret"));
    const manifestState = new URL(result.data.action_url).searchParams.get("state");

    assert.equal((await api({ action: "finish_manifest", code: "a".repeat(40), state: "z".repeat(40) })).status, 409);
    assert.equal((await api({ action: "finish_manifest", code: "bad", state: manifestState })).status, 400);
    assert.equal((await api({ action: "finish_manifest", code: "a".repeat(40), state: manifestState })).status, 409);
    assert.equal((await api({ action: "finish_manifest", code: "a".repeat(40) })).status, 409);
    assert.equal((await api({ action: "status" })).data.configured, false);
    assert.equal((await api({ action: "start_manifest", site: 999999 })).status, 400);
    assert.equal((await api({ action: "start_manifest" })).status, 400);

    result = await api({ action: "save_settings", client_id: " Iv1.abc12345 ", app_slug: " herapanel-gh " });
    assert.equal(result.status, 200, JSON.stringify(result.data));
    assert.equal(result.data.configured, true);
    assert.equal(result.data.client_id, "Iv1.abc12345");
    assert.equal(result.data.app_slug, "herapanel-gh");
    assert.equal(result.data.install_url, "https://github.com/apps/herapanel-gh/installations/new");
    assert.equal(result.data.state, "disconnected");

    result = await api({ action: "status" });
    assert.equal(result.data.client_id, "Iv1.abc12345");
    assert.equal(result.data.app_slug, "herapanel-gh");
    assert.equal(result.data.configured, true);

    for (const payload of [
      { action: "save_settings", client_id: "bad", app_slug: "valid-slug" },
      { action: "save_settings", client_id: "Iv1.abc12345", app_slug: "Bad Slug" },
      { action: "save_settings", client_id: "Iv1.abc12345", app_slug: "" },
    ]) {
      result = await api(payload);
      assert.equal(result.status, 400, JSON.stringify(payload));
    }
    assert.equal((await api({ action: "status" })).data.client_id, "Iv1.abc12345");

    result = await api({ action: "save_settings", client_id: "", app_slug: "" });
    assert.equal(result.status, 200);
    assert.equal(result.data.configured, false);
    assert.equal(result.data.client_id, "");
    assert.equal(result.data.app_slug, "");
    console.log("github config OK");
  } finally {
    service.kill();
    fs.rmSync(work, { recursive: true, force: true });
  }
})().catch((error) => { console.error(error); process.exit(1); });
