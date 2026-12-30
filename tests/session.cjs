const { spawn, execFileSync } = require("node:child_process");
const fs = require("node:fs"),
  path = require("node:path"),
  assert = require("node:assert/strict");
const cwd = fs.mkdtempSync(
  path.join(require("node:os").tmpdir(), "hera-test-"),
);
const exe = path.resolve(
  "target/debug/hera" + (process.platform === "win32" ? ".exe" : ""),
);
const url = require("./bind.cjs").origin;
async function test() {
  const demo = execFileSync(exe, ["init-demo"], { cwd, encoding: "utf8" });
  const passwords = Object.fromEntries(
    demo
      .trim()
      .split(/\r?\n/)
      .map((l) => l.split(" ")),
  );
  const service = spawn(exe, ["serve"], { cwd });
  let logs = "";
  service.stderr.on("data", (chunk) => {
    logs += chunk.toString();
  });
  try {
    await Promise.race([
      require("node:events").once(service.stdout, "data"),
      require("node:events")
        .once(service, "exit")
        .then(() => {
          throw Error("Server failed");
        }),
    ]);
    const post = (action, data, cookie = "") =>
      fetch(url + "/api/" + action, {
        method: "POST",
        headers: { cookie, "content-type": "application/json", "x-hera": "1" },
        body: JSON.stringify(data),
      });
    const me = (cookie) =>
      fetch(url + "/api/me?role=admin", { headers: { cookie } });
    assert.equal((await me("")).status, 401);
    assert.equal((await fetch(url + "/api/monitor")).status, 401);
    assert.equal(
      (await post("login", { name: "admin", password: "wrong" })).status,
      401,
    );
    for (const [name, owners] of Object.entries({
      admin: ["aksara", "aksara", "selaras", "bumi"],
      studio: ["aksara", "aksara", "selaras"],
      aksara: ["aksara", "aksara"],
      bumi: ["bumi"],
    })) {
      const login = await post("login", { name, password: passwords[name] });
      assert.equal(login.status, 204);
      const cookie = login.headers.get("set-cookie").split(";")[0];
      const data = await (await me(cookie)).json();
      assert.equal(data.webmail, process.env.HERA_WEBMAIL || "https://127.0.0.1:19443/");
      assert.deepEqual(
        data.sites.map((s) => s.owner),
        owners,
      );
      const watch = await fetch(url + "/api/monitor", { headers: { cookie } });
      assert.equal(watch.status, 200);
      const view = await watch.json();
      assert.equal(view.collector.state, "missing", "no collector database yet: reported, not healthy");
      assert.equal(view.server, null);
      assert.equal(
        (await fetch(url + "/api/monitor?scope=server", { headers: { cookie } })).status,
        name === "admin" ? 200 : 403,
        "server metrics are admin only",
      );
      assert.equal((await post("logout", null, cookie)).status, 204);
      assert.equal((await me(cookie)).status, 401);
      console.log(name, "OK");
    }
    const signIn = async (name, password = passwords[name]) => {
      const r = await post("login", { name, password });
      assert.equal(r.status, 204);
      return r.headers.get("set-cookie").split(";")[0];
    };
    const change = async (cookie, action, body, status = 200) => {
      const r = await post("manage", { action, ...body }, cookie);
      if (r.status !== status)
        throw Error(action + " " + r.status + " " + (await r.text()));
      if (status === 200) return r.json();
    };
    const admin = await signIn("admin"),
      studio = await signIn("studio"),
      customer = await signIn("aksara");
    const planInput = { name: "Mini", slots: 1, disk: 5 };
    await change(customer, "Plan", planInput, 403);
    await change(studio, "Suspend", { id: 5, value: true }, 403);
    {
      // Out of scope even with a correct confirmation, so the 403 is about scope and not the form.
      const foreign = (await (await me(admin)).json()).sites.find((x) => x.id === 4);
      await change(studio, "Delete", { kind: "site", id: 4, confirm: foreign.domain, password: passwords.studio }, 403);
    }
    let d = await change(studio, "Plan", planInput);
    const plan = d.plans.find((p) => p.name === "Mini").id;
    const acct = {
      name: "testuser",
      plan,
      role: "customer",
      password: "demo-test-account-155",
    };
    d = await change(studio, "Account", acct);
    const id = d.accounts.find((a) => a.name === "testuser").id;
    const login = await signIn(acct.name, acct.password);
    const site = {
      domain: "one.example",
      mode: "Container",
      owner: id,
    };
    await change(customer, "Site", site, 403);
    await change(login, "Site", { ...site, mode: "Native" }, 403);
    d = await change(login, "Site", site);
    const sid = d.sites[0].id;
    await change(login, "Site", { ...site, domain: "two.example" }, 409);
    await change(studio, "Plan", { ...planInput, id: plan, disk: 100 }, 409);
    await change(studio, "Delete", { kind: "plan", id: plan }, 409);
    await change(studio, "Delete", { kind: "account", id }, 409);
    d = await change(studio, "Site", {
      ...site,
      domain: "new.example",
      id: sid,
    });
    assert.equal(d.sites.find((s) => s.id === sid).domain, "new.example");
    await change(studio, "Pause", { id: sid, value: true });
    await change(studio, "Suspend", { id, value: true });
    assert.equal((await me(login)).status, 401);
    assert.equal(
      (await post("login", { name: acct.name, password: acct.password }))
        .status,
      401,
    );
    await change(studio, "Suspend", { id, value: false });
    d = await change(studio, "Account", {
      ...acct,
      id,
      name: "renamed",
      password: null,
    });
    assert.equal(d.sites.find((s) => s.id === sid).paused, 1);
    const domain = d.sites.find((x) => x.id === sid).domain;
    await change(studio, "Delete", { kind: "site", id: sid }, 403);
    await change(studio, "Delete", { kind: "site", id: sid, confirm: domain, password: "not the password" }, 403);
    await change(studio, "Delete", { kind: "site", id: sid, confirm: "other." + domain, password: passwords.studio }, 403);
    assert.ok((await change(studio, "Suspend", { id, value: false })).sites.some((x) => x.id === sid), "unconfirmed deletes keep the site");
    await change(studio, "Delete", { kind: "site", id: sid, confirm: domain, password: passwords.studio });
    await change(studio, "Delete", { kind: "account", id });
    await change(studio, "Delete", { kind: "plan", id: plan });
    await change(admin, "Suspend", { id: 2, value: true });
    assert.equal((await me(studio)).status, 401);
    assert.equal((await me(customer)).status, 401);
    await change(admin, "Suspend", { id: 2, value: false });
    console.log("management OK");
    await new Promise((resolve) => setTimeout(resolve, 100));
    assert.ok(logs.includes('"event":"security.management"'), "management audit event missing");
    assert.ok(logs.includes('"action":"account"') && logs.includes('"action":"site"'), "management actions missing from audit log");
    for (const password of Object.values(passwords)) assert.ok(!logs.includes(password), "management audit log leaked a password");
    if (process.env.TEST_BROWSER) {
      const b = await require("playwright").chromium.launch({
        channel: "chrome",
      });
      try {
        const p = await b.newPage();
        p.setDefaultTimeout(8000);
        await p.goto(url);
        await p.fill("[name=name]", "aksara");
        await p.fill("[name=password]", passwords.aksara);
        await p.click("form button.primary");
        await p.waitForSelector("article");
        assert.equal(await p.locator("article").count(), 2);
        if (process.env.HERA_SCREENSHOTS)
          await p.screenshot({
            path: path.join(require("os").tmpdir(), "hera-customer.png"),
          });
        await p.reload();
        await p.waitForSelector("article");
        await p.fill("[type=search]", "toko");
        assert.equal(await p.locator("article").count(), 1);
        await p.click("header .logout-btn");
        await p.waitForSelector("form");
        console.log("React OK");
        const screenshot = async (tag) => {
          if (process.env.HERA_SCREENSHOTS)
            await p.screenshot({
              path: path.join(require("os").tmpdir(), "hera-" + tag + ".png"),
            });
        };
        await p.fill("[name=name]", "studio");
        await p.fill("[name=password]", passwords.studio);
        await p.click("form button.primary");
        await p.waitForSelector("article");
        await screenshot("reseller");
        const button = async (text) =>
          p.getByRole("button", { name: text, exact: true }).first().click();
        const save = async () => {
          await button("Simpan");
          await p.waitForSelector(".editor-page", {
            state: "detached",
            timeout: 5000,
          });
          await p.waitForFunction(() => !window.location.hash.startsWith("#/edit/"));
        };
        await button("Paket hosting");
        await p.getByRole("heading", { name: "Paket hosting", exact: true }).waitFor();
        await button("+ Tambah paket");
        await p.fill(".editor-page input[name=name]", "Browser");
        await save();
        await p.click("header .brand-button");
        await p.getByRole("heading", { name: "Semua alat", exact: true }).waitFor();
        await button("Akun hosting");
        await p.getByRole("heading", { name: "Akun hosting", exact: true }).waitFor();
        await button("+ Tambah akun");
        await p.fill(".editor-page [name=name]", "browseruser");
        await p.fill(".editor-page [name=password]", "browser-test-only");
        await p.selectOption(".editor-page [name=plan]", { index: 1 });
        await save();
        await p.click("header .brand-button");
        await p.getByRole("heading", { name: "Semua alat", exact: true }).waitFor();
        await button("Tambah situs");
        await p.fill("[name=domain]", "browser.example");
        await p.selectOption(".editor-page [name=owner]", { label: "browseruser" });
        await save();
        await p
          .locator("article")
          .filter({ hasText: "browser.example" })
          .getByText("Edit")
          .click();
        await p.fill("[name=domain]", "new-browser.example");
        await save();
        await p.reload();
        await p.waitForSelector("article");
        await button("Hapus new-browser.example");
        await p.fill(".editor-page [name=confirm]", "new-browser.example");
        await p.fill(".editor-page [name=password]", passwords.studio);
        await button("Hapus");
        await p.waitForSelector(".editor-page", { state: "detached" });
        await p.waitForFunction(() => !window.location.hash.startsWith("#/edit/"));
        await button("Akun hosting");
        await p.setViewportSize({ width: 390, height: 844 });
        await screenshot("mobile");
        assert(
          await p.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
        );
        await p.click("header .logout-btn");
        await p.waitForSelector("form");
        console.log("Browser CRUD OK");
      } finally {
        await b.close();
      }
    }
  } finally {
    service.kill();
  }
}
test().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
