// Dedicated MariaDB per account against the real panel binary: who may ask, the RAM budget, the state
// machine the agent drives, and what the dashboard shows. The agent side is tests/agent-dedicated.py. Port 18992.
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path");
const assert = require("node:assert/strict");
const exe = path.resolve("target/debug/hera" + (process.platform === "win32" ? ".exe" : ""));
const work = fs.mkdtempSync(path.join(os.tmpdir(), "hera-dedicated-"));
const origin = "http://127.0.0.1:18992";
const env = { ...process.env, HERA_BIND: "127.0.0.1:18992", HERA_DATA: path.join(work, "data"), HERA_PROVISION: "1", HERA_DB_BUDGET: "512" };

(async () => {
  const demo = spawnSync(exe, ["init-demo"], { cwd: work, env, encoding: "utf8" });
  assert.equal(demo.status, 0, demo.stderr);
  const pass = Object.fromEntries(demo.stdout.trim().split(/\r?\n/).map((l) => l.split(" ")));
  const panel = spawn(exe, ["serve"], { cwd: work, env });
  const sql = (q) => {
    const r = spawnSync("python3", ["-I", "-c", "import sqlite3,sys\ndb=sqlite3.connect(sys.argv[1],timeout=10,isolation_level=None)\nfor r in db.execute(sys.argv[2]): print(*r)", path.join(work, "data", "hera.db"), q], { encoding: "utf8" });
    assert.equal(r.status, 0, r.stderr);
    return r.stdout.trim();
  };
  try {
    await require("node:events").once(panel.stdout, "data");
    const login = async (name) => {
      const r = await fetch(origin + "/api/login", { method: "POST", headers: { "content-type": "application/json", "x-hera": "1" }, body: JSON.stringify({ name, password: pass[name] }) });
      assert.equal(r.status, 204);
      return r.headers.get("set-cookie").split(";")[0];
    };
    const admin = await login("admin"), owner = await login("studio");
    const post = (route, body, cookie = admin) => fetch(origin + route, { method: "POST", headers: { "content-type": "application/json", "x-hera": "1", cookie }, body: JSON.stringify(body) });
    const db = async (body, status = 200, cookie = admin) => {
      const r = await post("/api/database", body, cookie);
      assert.equal(r.status, status, JSON.stringify(body) + " " + (await r.clone().text()));
      return status === 200 ? r.json() : null;
    };
    const me = async (cookie = admin) => (await fetch(origin + "/api/me", { headers: { cookie } })).json();
    const accounts = (await me()).accounts;
    const studio = accounts.find((a) => a.name === "studio"), other = accounts.filter((a) => a.role === "customer" && a.id !== studio.id)[0];
    const adminId = accounts.find((a) => a.name === "admin");

    // Only an admin; only a real non-admin account; only known actions and sane RAM.
    await db({ owner: studio.id, action: "dedicate" }, 403, owner);
    await db({ owner: studio.id, action: "get" }, 403, owner);
    await db({ owner: 9999, action: "get" }, 403);
    if (adminId) await db({ owner: adminId.id, action: "dedicate" }, 403);
    await db({ owner: studio.id, action: "nope" }, 400);
    await db({ owner: studio.id, action: "dedicate", ram: 64 }, 400);
    await db({ owner: studio.id, action: "dedicate", ram: 4096 }, 400);
    assert.deepEqual(await db({ owner: studio.id, action: "get" }), { mode: "Shared", wanted: "Shared", state: "idle", budget: { budget: 512, reserved: 0 } });
    await db({ owner: studio.id, action: "shared" }, 403);
    await db({ owner: studio.id, action: "discard" }, 403);

    // Asking records the wish; the agent has not moved anything yet.
    const asked = await db({ owner: studio.id, action: "dedicate", ram: 256 });
    assert.equal(asked.mode, "Shared");
    assert.equal(asked.wanted, "Dedicated");
    assert.equal(asked.ram, 256);
    assert.equal(asked.budget.reserved, 256);
    const listed = (await me()).accounts.find((a) => a.id === studio.id);
    assert.deepEqual([listed.dbMode, listed.dbWanted, listed.dbState, listed.dbRam], ["Shared", "Dedicated", "idle", 256]);

    // The RAM budget covers every account together, and a refused request leaves no row behind.
    if (other) {
      await db({ owner: other.id, action: "dedicate", ram: 512 }, 409);
      assert.equal(sql(`SELECT count(*) FROM dbmodes WHERE owner=${other.id}`), "0");
      const second = await db({ owner: other.id, action: "dedicate", ram: 256 });
      assert.equal(second.budget.reserved, 512);
      await db({ owner: other.id, action: "shared" });
      assert.equal(sql(`SELECT count(*) FROM dbmodes WHERE owner=${other.id}`), "0", "withdrawing before the move leaves nothing");
    }

    // While the agent moves data nothing can be changed.
    sql(`UPDATE dbmodes SET state='running' WHERE owner=${studio.id}`);
    await db({ owner: studio.id, action: "shared" }, 409);
    await db({ owner: studio.id, action: "dedicate" }, 409);
    // After the agent switched, the account is Dedicated and cannot ask twice.
    sql(`UPDATE dbmodes SET state='idle',actual='Dedicated' WHERE owner=${studio.id}`);
    await db({ owner: studio.id, action: "dedicate" }, 409);
    // Returning to Shared is a request for the agent; the RAM stays reserved until it has finished.
    const back = await db({ owner: studio.id, action: "shared" });
    assert.deepEqual([back.mode, back.wanted], ["Dedicated", "Shared"]);
    // Changing one's mind keeps the original RAM, because the instance is still running with it.
    const again = await db({ owner: studio.id, action: "dedicate", ram: 128 });
    assert.deepEqual([again.wanted, again.ram], ["Dedicated", 256]);
    // A failed attempt can be asked for again, which clears the message.
    sql(`UPDATE dbmodes SET state='failed',message='gagal',actual='Shared' WHERE owner=${studio.id}`);
    assert.equal((await me()).accounts.find((a) => a.id === studio.id).dbMessage, "gagal");
    const retried = await db({ owner: studio.id, action: "dedicate", ram: 192 });
    assert.deepEqual([retried.state, retried.message, retried.ram], ["idle", "", 192]);

    // The old copy is discarded only on request, and only when there is one.
    await db({ owner: studio.id, action: "discard" }, 403);
    sql(`UPDATE dbmodes SET actual='Dedicated',leftover='Shared' WHERE owner=${studio.id}`);
    const discarded = await db({ owner: studio.id, action: "discard" });
    assert.equal(discarded.discarding, true);
    assert.equal(discarded.leftover, "Shared");

    // The database itself refuses an "old copy" that is the instance in use, so a discard can never hit live data.
    assert.throws(() => sql(`UPDATE dbmodes SET leftover='Dedicated' WHERE owner=${studio.id}`), /CHECK constraint/);
    console.log("dedicated OK");
  } finally {
    panel.kill();
  }
})().catch((e) => { console.error(e); process.exit(1); });
