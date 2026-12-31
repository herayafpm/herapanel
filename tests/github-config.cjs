// Per-account GitHub App settings and manifest flow against the real panel binary. Uses port 18998.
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
  const passwords = Object.fromEntries([...demo.stdout.matchAll(/^(\w+) (\S+)/gm)].map((match) => [match[1], match[2]]));
  const service = spawn(exe, ["serve"], { cwd: os.tmpdir(), env });
  try {
    await once(service.stdout, "data");
    const base = "http://127.0.0.1:18998";
    const login = async (name) => {
      const response = await fetch(base + "/api/login", {
        method: "POST",
        headers: { "content-type": "application/json", "x-hera": "1" },
        body: JSON.stringify({ name, password: passwords[name] }),
      });
      assert.equal(response.status, 204, await response.text());
      return response.headers.get("set-cookie").split(";")[0];
    };
    const client = (cookie) => async (url, body) => {
      const response = await fetch(base + url, {
        method: "POST",
        headers: { "content-type": "application/json", "x-hera": "1", cookie },
        body: JSON.stringify(body),
      });
      const text = await response.text();
      let data = text;
      try { data = JSON.parse(text); } catch { /* keep raw */ }
      return { status: response.status, data };
    };

    const adminCall = client(await login("admin"));
    const api = (body) => adminCall("/api/github", body);

    let result = await api({ action: "status", account: 3 });
    assert.equal(result.status, 200);
    assert.equal(result.data.configured, false);
    assert.equal(result.data.client_id, "");
    assert.equal(result.data.app_slug, "");
    assert.equal(result.data.install_url, null);
    assert.equal(result.data.account, 3);
    assert.equal((await api({ action: "status", account: 4 })).data.configured, false);

    result = await api({ action: "start_manifest", account: 3 });
    assert.equal(result.status, 200, JSON.stringify(result.data));
    assert.match(result.data.action_url, /^https:\/\/github\.com\/settings\/apps\/new\?state=[A-Za-z0-9]{40}$/);
    const manifest = JSON.parse(result.data.manifest);
    assert.equal(manifest.name, "HeraPanel aksara");
    assert.equal(manifest.url, base);
    assert.equal(manifest.redirect_url, base + "/");
    assert.equal(manifest.public, false);
    assert.deepEqual(manifest.default_permissions, { contents: "read", metadata: "read" });
    assert.deepEqual(manifest.default_events, []);
    assert.equal(manifest.hook_attributes, undefined);
    assert.ok(!result.data.manifest.toLowerCase().includes("secret"));
    const manifestState = new URL(result.data.action_url).searchParams.get("state");
    const other = await api({ action: "start_manifest", account: 4 });
    assert.equal(other.status, 200);
    assert.equal(JSON.parse(other.data.manifest).name, "HeraPanel selaras");

    // State is bound to the account, and a wrong account does not consume it.
    assert.equal((await api({ action: "finish_manifest", account: 4, code: "bad", state: manifestState })).status, 409);
    assert.equal((await api({ action: "finish_manifest", account: 3, code: "bad", state: manifestState })).status, 400);
    assert.equal((await api({ action: "finish_manifest", account: 3, code: "a".repeat(40), state: manifestState })).status, 409);
    assert.equal((await api({ action: "finish_manifest", account: 3, code: "a".repeat(40) })).status, 409);
    assert.equal((await api({ action: "status", account: 3 })).data.configured, false);
    assert.equal((await api({ action: "status" })).status, 400);
    assert.equal((await api({ action: "status", account: 999 })).status, 403);
    assert.equal((await api({ action: "start_manifest", account: 999 })).status, 403);

    result = await api({ action: "save_settings", account: 3, client_id: " Iv1.abc12345 ", app_slug: " herapanel-gh " });
    assert.equal(result.status, 200, JSON.stringify(result.data));
    assert.equal(result.data.configured, true);
    assert.equal(result.data.client_id, "Iv1.abc12345");
    assert.equal(result.data.app_slug, "herapanel-gh");
    assert.equal(result.data.install_url, "https://github.com/apps/herapanel-gh/installations/new");
    assert.equal(result.data.state, "disconnected");
    assert.equal((await api({ action: "status", account: 3 })).data.client_id, "Iv1.abc12345");
    assert.equal((await api({ action: "status", account: 4 })).data.configured, false);

    for (const payload of [
      { action: "save_settings", account: 3, client_id: "bad", app_slug: "valid-slug" },
      { action: "save_settings", account: 3, client_id: "Iv1.abc12345", app_slug: "Bad Slug" },
      { action: "save_settings", account: 3, client_id: "Iv1.abc12345", app_slug: "" },
    ]) {
      result = await api(payload);
      assert.equal(result.status, 400, JSON.stringify(payload));
    }
    assert.equal((await api({ action: "status", account: 3 })).data.client_id, "Iv1.abc12345");

    // Account owner and admin may manage the account; other customers and reseller parents may not.
    const ownerCall = client(await login("aksara"));
    assert.equal((await ownerCall("/api/github", { action: "status", account: 3 })).status, 200);
    assert.equal((await ownerCall("/api/github", { action: "status", account: 4 })).status, 403);
    assert.equal((await ownerCall("/api/github", { action: "status", account: 2 })).status, 403);
    result = await ownerCall("/api/github", { action: "save_settings", account: 3, client_id: "Iv1.owner12345", app_slug: "owner-gh" });
    assert.equal(result.status, 200, JSON.stringify(result.data));
    assert.equal(result.data.client_id, "Iv1.owner12345");
    assert.equal((await api({ action: "status", account: 3 })).data.app_slug, "owner-gh");
    const ownerManifest = await ownerCall("/api/github", { action: "start_manifest", account: 3 });
    assert.equal(ownerManifest.status, 200);
    const otherCustomer = client(await login("selaras"));
    assert.equal((await otherCustomer("/api/github", { action: "status", account: 3 })).status, 403);
    const reseller = client(await login("studio"));
    assert.equal((await reseller("/api/github", { action: "status", account: 3 })).status, 403);
    assert.equal((await reseller("/api/github", { action: "status", account: 4 })).status, 403);

    result = await api({ action: "save_settings", account: 3, client_id: "", app_slug: "" });
    assert.equal(result.status, 200);
    assert.equal(result.data.configured, false);
    assert.equal(result.data.client_id, "");
    assert.equal(result.data.app_slug, "");
    assert.equal((await api({ action: "status", account: 4 })).data.configured, false);
    console.log("github config OK");
  } finally {
    service.kill();
    fs.rmSync(work, { recursive: true, force: true });
  }
})().catch((error) => { console.error(error); process.exit(1); });
