const { chromium } = require("../.tools/node_modules/playwright-core");
const assert = require("node:assert/strict");
const {
  linux,
  session,
  row,
  ready,
  button,
  dove,
  box,
} = require("./mail-browser.cjs");
const domain = "aksara.mail.test",
  other = "selaras.mail.test";
const tool = (...args) => linux(["/opt/hera/mailbox-backup.py", ...args]);
const snapshots = (addr) => JSON.parse(tool("snapshots", addr));
const policy = async (p) =>
  (
    await (
      await p.request.get(`${require("./bind.cjs").origin}/api/mail`, {
        headers: { "X-Hera": "1" },
      })
    ).json()
  ).schedules;
async function save(p, s) {
  const form = p.getByRole("form", { name: "Jadwal " + domain });
  await form.locator("[name=enabled]").setChecked(s.enabled);
  await form.locator("[name=mailbox]").selectOption(s.mailbox);
  await form.locator("[name=time]").fill(s.time);
  await form.locator("[name=keep]").fill(String(s.keep));
  if (s.enabled) p.once("dialog", (d) => d.accept());
  await button(form, "Simpan jadwal").click();
  await ready(p);
  assert(
    (await p.locator("dialog [role=status]").innerText()).includes(domain),
  );
}
(async () => {
  linux(["systemctl", "is-active", "hera-mail-backup.timer"]);
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const a = await session(browser, "aksara"),
      b = await session(browser, "selaras"),
      admin = await session(browser, "admin");
    const [original] = await policy(a),
      neighbor = await policy(b);
    assert.equal(original.domain, domain);
    assert.equal(neighbor.length, 1);
    assert.equal(neighbor[0].domain, other);
    assert(!original.enabled && !neighbor[0].enabled);
    assert.notEqual(original.last?.day, linux(["date", "-u", "+%F"]));
    const before = snapshots(box);
    assert(
      before.length && before.every((s) => !s.automatic),
      "Use a recovery fixture with manual snapshots only",
    );
    const foreign = snapshots("budi@" + other);
    const settings = {
      domain,
      enabled: true,
      time: "00:00",
      keep: 2,
      mailbox: box,
    };
    for (const [p, data, status] of [
      [b, settings, 403],
      [a, { ...settings, domain: other }, 403],
      [a, { ...settings, keep: 0 }, 200],
      [a, { ...settings, mailbox: "budi@" + other }, 200],
    ]) {
      const res = await p.request.post(`${require("./bind.cjs").origin}/api/mail`, {
        headers: { "X-Hera": "1" },
        data: { action: "schedule", ...data },
      });
      assert.equal(res.status(), status);
      if (status === 200) assert((await res.json()).error);
    }
    assert.deepEqual(await policy(a), [original]);
    console.log("PASS cross-domain schedule denial and input validation");
    const previous = [];
    for (const n of [2, 1]) {
      const day = linux(["date", "-u", "-d", n + " days ago", "+%F"]);
      previous.push(tool("automatic", box, day, "2"));
    }
    const marker = "scheduled" + Date.now();
    dove(
      ["save", "-u", box, "-m", "INBOX"],
      "Subject: " + marker + "\r\n\r\ntimer\r\n",
    );
    await a.locator("dialog summary").click();
    try {
      await save(a, settings);
      assert.equal(
        (await policy(admin)).find((s) => s.domain === domain).keep,
        2,
      );
      console.log("PASS browser schedule saved; waiting for timer");
      await assert.doesNotReject(async () => {
        for (let n = 0; n < 50; n++) {
          const [current] = await policy(a);
          if (current.last?.day === linux(["date", "-u", "+%F"])) {
            assert.equal(current.last.total, 1);
            assert.equal(current.last.failed, 0);
            return;
          }
          await new Promise((r) => setTimeout(r, 2000));
        }
        assert.fail("timer overdue");
      });
      const after = snapshots(box),
        auto = after.filter((s) => s.automatic);
      assert.equal(auto.length, 2);
      assert.equal(auto[1].id, previous[1]);
      assert(!auto.some((s) => s.id === previous[0]));
      assert.deepEqual(
        after.filter((s) => !s.automatic),
        before,
      );
      linux(["systemctl", "start", "hera-mail-backup.service"]);
      assert.deepEqual(snapshots(box), after);
      assert.deepEqual(await policy(b), neighbor);
      assert.deepEqual(snapshots("budi@" + other), foreign);
      console.log(
        "PASS timer, rotation 3 -> 2, manual and neighbor preserved, same-day deduplication",
      );
      const id = auto[0].id.slice(0, 12),
        r = row(a, box);
      await button(r, "Restore").click();
      await ready(a);
      const line = r.locator(".fileline").filter({ hasText: id });
      assert((await line.innerText()).includes("Otomatis"));
      a.once("dialog", (d) => d.accept());
      await button(line, "Pulihkan").click();
      await ready(a);
      assert(
        dove([
          "search",
          "-u",
          box,
          "mailbox",
          "Restore-" + id + "/INBOX",
          "subject",
          marker,
        ]),
      );
      assert(
        dove(["search", "-u", box, "mailbox", "INBOX", "subject", marker]),
      );
      console.log("PASS automatic restore from dashboard", id);
    } finally {
      await save(a, original);
      assert(!(await policy(a))[0].enabled);
      console.log("PASS schedule disabled after test");
    }
    for (const p of [a, b, admin]) {
      await button(p, "Tutup").click();
      await button(p, "Keluar").click();
      await button(p, "Masuk").waitFor();
    }
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
