const { chromium } = require("../.tools/node_modules/playwright-core");
const assert = require("node:assert/strict");
const { session, linux, ready, button } = require("./mail-browser.cjs");

(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const domain = "aksara.mail.test";
    const path = "/etc/hera-mail/notice-" + domain + ".json";
    linux(["test", "!", "-e", path]);
    const admin = await session(browser, "admin");
    const owner = await session(browser, "aksara");
    const other = await session(browser, "selaras");
    for (const page of [admin, owner, other]) {
      await page.getByText("Notifikasi email backup S3", {exact:true}).click();
      const forms = page.getByRole("form", {name:/^Notifikasi /});
      assert.equal(await forms.count(), page === admin ? 2 : 1);
      for (const form of await forms.all()) {
        const suffix = (await form.getAttribute("aria-label")).split(" ")[1];
        const values = await form.locator("option").evaluateAll(nodes=>nodes.map(n=>n.value));
        assert(values.length>1 && values.every(v=>!v || v.endsWith("@"+suffix)));
      }
    }
    const form = owner.getByRole("form",{name:"Notifikasi "+domain});
    const select = form.locator("select");
    const recipient = "alice@" + domain;
    await button(form,"Kirim email uji").click();
    await owner.getByText(/Pilih mailbox tujuan email uji/).waitFor();
    await select.selectOption(recipient);
    await button(form,"Kirim email uji").click();
    await ready(owner);
    await owner.getByText("Email uji dikirim ke "+recipient+". Pengaturan tidak berubah.").waitFor();
    linux(["test","!","-e",path]);
    try {
      await button(form,"Simpan penerima").click();
      await ready(owner);
      await button(owner,"Perbarui pemakaian").click();
      await ready(owner);
      assert.equal(await select.inputValue(),recipient);
      await select.selectOption("");
      await button(form,"Simpan penerima").click();
      await ready(owner);
      assert.equal(JSON.parse(linux(["cat",path])).recipient,"");
      console.log("PASS domain selectors, test without saving, persistence and reset");
    } finally {
      linux(["python3","-"],"from pathlib import Path\nPath('"+path+"').unlink(missing_ok=True)");
    }
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
