const { chromium } = require("../.tools/node_modules/playwright-core");
const { execFileSync } = require("node:child_process");
(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const p = await browser.newPage({ viewport: { width: 1280, height: 850 } });
    p.setDefaultTimeout(12000);
    p.on("pageerror", (e) => console.log("error", e.message));
    await p.goto(`${require("./bind.cjs").origin}/`);
    const pw = execFileSync(
      "wsl.exe",
      [
        "-d",
        "Ubuntu-24.04",
        "-u",
        "root",
        "--",
        "grep",
        "^admin ",
        "/root/hera-panel-login",
      ],
      { encoding: "utf8" },
    )
      .trim()
      .split(" ")[1];
    await p.fill("[name=name]", "admin");
    await p.fill("[name=password]", pw);
    const btn = (name) => p.getByRole("button", { name, exact: true });
    await btn("Masuk").click();
    await p
      .locator("article")
      .filter({ hasText: "selaras.example" })
      .getByText("Kelola", { exact: true })
      .click();
    await btn("Berkas baru").click();
    await p.locator(".cm-content").fill("uji editor");
    p.once("dialog", (d) => d.accept());
    await btn("Kembali").click();
    for (const t of ["Git", "Backup", "Volume", "DNS & HTTPS"]) {

      await btn(t).click();
      await p.locator(".ops fieldset:enabled").waitFor();
      console.log(
        t,
        (await p.locator(".ops fieldset").innerText()).slice(0, 95),
      );
    }
    await p.setViewportSize({ width: 390, height: 844 });
    console.log(
      "overflow",
      await p.locator(".ops").evaluate((el) => el.scrollWidth - el.clientWidth),
    );
    await btn("Kembali ke daftar").click();
    await p.request.post(`${require("./bind.cjs").origin}/api/logout`, {headers:{"X-Hera":"1"}});
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e.message.slice(0, 400));
  process.exitCode = 1;
});
