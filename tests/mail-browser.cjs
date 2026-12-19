const { chromium } = require("../.tools/node_modules/playwright-core");
const { execFileSync } = require("node:child_process");
const assert = require("node:assert/strict");
const { randomBytes } = require("node:crypto");

function linux(args, input) {
  return execFileSync(
    "wsl.exe",
    ["-d", "Ubuntu-24.04", "-u", "root", "--", ...args],
    { encoding: "utf8", input },
  ).trim();
}
const box = process.argv[2];
assert.match(box || "", /^recovery-[a-f0-9]{10}@aksara\.mail\.test$/);
const dove = (args, input) =>
  linux(["doveadm", "-c", "/etc/hera-mail/dovecot.conf", ...args], input);
const button = (root, name) => root.getByRole("button", { name, exact: true });
const row = (page, addr) =>
  page.locator("dialog section").filter({ hasText: addr });
const ready = (p) => p.locator("dialog fieldset:enabled").waitFor();
async function session(browser, user) {
  const password = linux([
    "grep",
    "^" + user + " ",
    "/root/hera-panel-login",
  ]).split(" ")[1];
  const p = await browser.newPage({ viewport: { width: 1280, height: 850 } });
  p.setDefaultTimeout(30000);
  p.on("pageerror", (e) => console.error(e.message));
  await p.goto(`${require("./bind.cjs").origin}/`);
  await p.fill("[name=name]", user);
  await p.fill("[name=password]", password);
  await button(p, "Masuk").click();
  await p.getByTitle("Email internal").click();
  await ready(p);
  const text = await p.locator("dialog").innerText();
  for (const domain of ["aksara", "selaras"])
    assert.equal(
      text.includes(domain + ".mail.test"),
      user === "admin" || user === domain,
    );
  assert.equal(await row(p, box).count(), user === "selaras" ? 0 : 1);
  assert.equal(
    await row(p, "budi@selaras.mail.test").count(),
    user === "aksara" ? 0 : 1,
  );
  assert.equal(
    await p.locator("dialog meter").count(),
    await p.locator("dialog section").count(),
  );
  console.log(
    "PASS",
    user,
    "mailbox visibility and quota meters",
    await p.locator("dialog meter").count(),
  );
  return p;
}
async function quota(p) {
  await button(p, "Perbarui pemakaian").click();
  await ready(p);
  const line = await row(p, box).locator("div").first().innerText();
  const storage = dove(["-f", "tab", "quota", "get", "-u", box])
    .split("\n")
    .find((x) => x.includes("STORAGE"))
    .split("\t");
  const used = Number(storage[2]),
    limit = Number(storage[3]);
  assert(
    line.includes(
      limit / 1024 + " MiB (" + ((100 * used) / limit).toFixed(1) + "%)",
    ),
    line,
  );
  assert(
    line.includes(
      used < 1024 ? used + " KiB" : (used / 1024).toFixed(2) + " MiB",
    ),
    line,
  );
  console.log("PASS quota", line);
  return used;
}
async function recover(p, user) {
  const r = row(p, box);
  const tag = randomBytes(6).toString("hex");
  const save = (subject) =>
    dove(
      ["save", "-u", box, "-m", "INBOX"],
      "Subject: " + subject + "\r\n\r\n" + "x".repeat(16384) + "\r\n",
    );
  const search = (folder, subject) =>
    dove(["search", "-u", box, "mailbox", folder, "subject", subject]);
  const initial = await quota(p);
  save("before" + tag);
  assert((await quota(p)) > initial);
  await button(r, "Backup").click();
  await ready(p);
  const status = await p.locator("dialog [role=status]").innerText();
  const id = status.match(/\(([0-9a-f]{12})\)/)?.[1];
  assert(id, status);
  save("after" + tag);
  await button(r, "Restore").click();
  await ready(p);
  const prefix = "Restore-" + id;
  let confirmed = false;
  p.once("dialog", async (d) => {
    confirmed = d.message().includes(box) && d.message().includes(prefix);
    if (confirmed) await d.accept();
    else await d.dismiss();
  });
  await button(
    r.locator(".fileline").filter({ hasText: id }),
    "Pulihkan",
  ).click();
  await ready(p);
  assert(confirmed);
  assert(
    (await p.locator("dialog [role=status]").innerText()).includes(prefix),
  );
  assert(search(prefix + "/INBOX", "before" + tag));
  assert(!search(prefix + "/INBOX", "after" + tag));
  assert(search("INBOX", "after" + tag));
  assert(search("INBOX", "before" + tag));
  console.log(
    "PASS",
    user,
    "browser backup, confirmation, restore and live mail",
    prefix,
  );
  await quota(p);
}
module.exports = {linux, session, row, ready, button, dove, box};
if (require.main === module) (async () => {
  linux(["systemctl", "is-active", "hera-panel"]);
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const admin = await session(browser, "admin");
    const a = await session(browser, "aksara");
    const b = await session(browser, "selaras");
    for (const [p, foreign] of [
      [a, "budi@selaras.mail.test"],
      [b, box],
    ]) {
      await button(p, "Tambah alias").click();
      assert(!(await p.locator("dialog select").innerText()).includes(foreign));
      await p.fill("dialog [name=address]", foreign);
      await p.locator("dialog select").selectOption({ index: 1 });
      const reply = p.waitForResponse(
        (res) =>
          res.url().endsWith("/api/mail") && res.request().method() === "POST",
      );
      await button(p, "Simpan").click();
      assert.equal((await reply).status(), 403);
      await p.locator("dialog [role=alert]").waitFor();
      await button(p, "Batal").click();
      console.log("PASS foreign alias blocked", 403);
    }
    await recover(a, "aksara");
    await recover(admin, "admin");
    await button(b, "Perbarui pemakaian").click();
    await ready(b);
    assert(
      !(await b.locator("dialog").innerText()).includes("aksara.mail.test"),
    );
    for (const p of [admin, a, b]) {
      await button(p, "Tutup").click();
      await button(p, "Keluar").click();
      await button(p, "Masuk").waitFor();
    }
    console.log("PASS post-restore isolation and logout");
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
