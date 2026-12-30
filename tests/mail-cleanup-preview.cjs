const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {createInterface} = require("node:readline");
const {chromium} = require("../.tools/node_modules/playwright-core");
const {buildSync} = require("../ui/node_modules/esbuild");

// Exercise the dashboard against the Python handler without changing the lab or its timer.
const fixture = `
import json, os, runpy, sys, tempfile
from pathlib import Path
from datetime import datetime, timezone
if os.geteuid() != 0:
    os.fchown = lambda *args: None
m = runpy.run_path("lab/mail-admin.py")
a,b = m["DOMAINS"]
with tempfile.TemporaryDirectory() as tmp:
    m["apply"].__globals__["CONFIG"] = Path(tmp)
    entry = dict(time=datetime.now(timezone.utc).isoformat(),source="manual",actor=7,
                 removed=2,before=3,remaining=1,limit=1,days=0)
    for domain in (a,b):
        m["write"](m["state_path"]("test@"+domain),json.dumps(dict(history=[],cleanup_history=[entry]*5)),0o600)
    for line in sys.stdin:
        try:
            body = json.loads(line)
            if body == "extra":
                m["write"](m["state_path"]("other@"+a),json.dumps(dict(history=[],cleanup_history=[dict(entry,actor=888)]*6)),0o600)
                print("{}",flush=True)
                continue
            if body == "seed":
                for domain in (a,b):
                    records = [dict(entry,actor=i if domain == a else 999) for i in range(45)]
                    m["write"](m["state_path"]("test@"+domain),json.dumps(dict(history=[],cleanup_history=records)),0o600)
                result = {}
            else:
                result = m["apply"](body,7,a)
        except ValueError as e:
            result = dict(error=str(e))
        print(json.dumps(result),flush=True)
`;
(async () => {
  const bundle = buildSync({bundle:true,write:false,stdin:{loader:"tsx",resolveDir:require("node:path").resolve(__dirname,"../ui"),contents:`
    import React from "react";
    import {createRoot} from "react-dom/client";
    import {MailSettings} from "./mail";
    const domain="aksara.mail.test", retry={limit:3,initial:1,maximum:10};
    const data={domains:[domain],schedules:[{domain,retry,noticeRetry:retry,auditRetention:25,auditDays:0}],
      backups:[],mailboxes:[],aliases:[],offsite:[]};
    createRoot(document.body).render(<MailSettings backups={[]} setBackups={()=>{}} close={()=>{}}
      request={async body=>body ? window.send(body) : data}/>);
  `}}).outputFiles[0].text;
  const browser = await chromium.launch({channel:"chrome"});
  const child = process.platform === "win32"
    ? spawn("wsl.exe",["-d","Ubuntu-24.04","-u","root","--","python3","-c",fixture],{stdio:["pipe","pipe","inherit"]})
    : spawn("python3",["-c",fixture],{stdio:["pipe","pipe","inherit"]});
  const lines = createInterface({input:child.stdout})[Symbol.asyncIterator]();
  const calls = [];
  async function send(body) {
    calls.push(body);
    child.stdin.write(JSON.stringify(body)+"\n");
    for (;;) {
      const {value,done} = await lines.next();
      assert.ok(!done);
      if (value.startsWith("{")) return JSON.parse(value);
    }
  }
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(20000); page.on("pageerror",console.error);
    await page.exposeFunction("send",send);
    await page.addScriptTag({content:bundle});
    await page.getByText("Retensi audit notifikasi email S3",{exact:true}).click();
    await page.locator("summary").filter({hasText:"Riwayat pembersihan audit"}).click();
    const form = page.getByRole("form",{name:/Retensi pembersihan/});
    const limit = form.locator("[name=limit]");
    const preview = form.getByText("Pratinjau pembersihan riwayat");
    const clean = form.getByText(/Bersihkan riwayat sekarang/);
    await preview.click();
    assert.ok(await clean.isDisabled());
    await limit.fill("2");
    assert.equal(await clean.count(),0);
    await preview.click();
    await form.getByText(/5 catatan .* 3 akan dihapus .* 2 tersisa/).waitFor();
    page.once("dialog",d=>d.dismiss());
    await clean.click();
    assert.equal(calls.filter(c=>c.action==="clean_cleanup_history").length,0);
    let prompt;
    page.once("dialog",d=>{prompt=d.message(); return d.accept();});
    await clean.click();
    assert.match(prompt,/3 catatan .*aksara\.mail\.test/);
    await form.getByText(/3 catatan riwayat dihapus/).waitFor();
    assert.equal(await limit.inputValue(),"25");
    assert.equal(await page.locator("ol li").count(),2);
    console.log("PASS Chrome preview, no-op, reset, cancel, confirm, refresh and unchanged retention");
    await send("seed");
    await limit.fill("2");
    await preview.click();
    const pick = n=>form.getByLabel("Pilih catatan "+n+" test@aksara.mail.test",{exact:true});
    const next = form.getByText("Rincian berikutnya");
    const prev = form.getByText("Rincian sebelumnya");
    const selected = form.getByRole("button",{name:/Ekspor CSV pilihan/});
    await pick(20).check();
    await pick(1).check();
    await next.click();
    await pick(21).check();
    await next.click();
    await pick(43).check();
    await prev.click();
    await pick(21).uncheck();
    await prev.click();
    await pick(20).waitFor();
    assert.ok(await pick(20).isChecked());
    async function csv(button,ids) {
      const download = page.waitForEvent("download",{timeout:15000});
      let file;
      try {
        await button.click({timeout:10000});
      } catch (error) {
        console.error("CSV click failed:", await button.count(), await button.isDisabled().catch(()=>null),
          await page.locator("[role=status],[role=alert]").allTextContents(), calls.slice(-3));
        throw error;
      }
      try {
        file = await download;
      } catch (error) {
        console.error("CSV download failed:", await button.count(), await button.isDisabled().catch(()=>null),
          await page.locator("[role=status],[role=alert]").allTextContents(), calls.slice(-3));
        throw error;
      }
      const raw = require("node:fs").readFileSync(await file.path(),"utf8");
      assert.match(raw,/^\uFEFF"Waktu UTC".*"Alasan penghapusan riwayat"\r\n/);
      const rows = raw.trimEnd().split("\r\n").slice(1);
      assert.deepEqual(rows.map(row=>row.split(",")[3]),ids.map(id=>'"'+id+'"'));
      assert.ok(rows.every(row=>row.includes('"test@aksara.mail.test"')));
      // Chrome throttles more than ~10 downloads in a rapid burst on Linux; keep a steady rate.
      await new Promise(resolve=>setTimeout(resolve,200));
    }
    await csv(selected,[2,21,44]);
    await csv(form.getByText("Ekspor CSV seluruh pratinjau"),Array.from({length:43},(_,i)=>i+2));
    assert.ok(await pick(20).isChecked());
    await form.getByLabel("Mailbox pratinjau").selectOption("test@aksara.mail.test");
    await form.getByText("Ekspor CSV hasil filter").waitFor();
    assert.equal(await selected.count(),0);
    await pick(2).check();
    await next.click();
    await pick(22).check();
    await csv(selected,[3,23]);
    const allHere = form.getByText("Pilih semua di halaman ini");
    const clearHere = form.getByText("Batalkan pilihan di halaman ini");
    const checked = form.locator('input[type=checkbox]:checked');
    await allHere.click();
    assert.ok(await allHere.isDisabled());
    assert.equal(await checked.count(),20);
    const middle = Array.from({length:20},(_,i)=>i+22);
    await csv(selected,[3,...middle]);
    await next.click();
    await pick(43).waitFor();
    assert.ok(await clearHere.isDisabled());
    await allHere.click();
    assert.equal(await checked.count(),3);
    await csv(selected,[3,...middle,42,43,44]);
    await prev.click();
    await pick(21).waitFor();
    await clearHere.click();
    assert.equal(await checked.count(),0);
    assert.ok(await clearHere.isDisabled());
    await csv(selected,[3,42,43,44]);
    await prev.click();
    await pick(2).waitFor();
    assert.ok(await pick(2).isChecked());
    await clearHere.click();
    await csv(selected,[42,43,44]);
    await form.getByText("Kosongkan pilihan di semua halaman").click();
    assert.equal(await selected.count(),0);
    await send("extra");
    await preview.click();
    const allMatches = form.getByText(/Pilih semua hasil filter/);
    await form.getByText(/47 dari 47 catatan cocok/).waitFor();
    await form.getByLabel("Mailbox pratinjau").selectOption("test@aksara.mail.test");
    await form.getByText(/43 dari 47 catatan cocok/).waitFor();
    await next.click();
    await pick(22).check();
    await allMatches.click();
    assert.ok(await allMatches.isDisabled());
    assert.equal(await checked.count(),20);
    const ids = Array.from({length:43},(_,i)=>i+2);
    await csv(selected,ids);
    await next.click();
    await pick(43).waitFor();
    assert.equal(await checked.count(),3);
    await pick(42).uncheck();
    assert.ok(await allMatches.isEnabled());
    await prev.click();
    await pick(21).waitFor();
    await clearHere.click();
    await prev.click();
    await pick(1).waitFor();
    assert.equal(await checked.count(),20);
    await csv(selected,[...ids.slice(0,20),42,44]);
    const review = form.getByText("Tampilkan hanya catatan yang dicentang");
    const back = form.getByText("Kembali ke semua hasil");
    await review.click();
    await back.waitFor();
    await next.click();
    const visibleIds = ()=>form.locator("ol li").evaluateAll(items=>items.map(li=>[li.value,li.querySelector("input").checked,Number(li.innerText.match(/Akun #(\d+)/)[1])]));
    assert.deepEqual(await visibleIds(),[[41,true,42],[43,true,44]]);
    await pick(41).click();
    assert.deepEqual(await visibleIds(),[[43,true,44]]);
    await csv(selected,[...ids.slice(0,20),44]);
    await csv(form.getByText("Ekspor CSV hasil filter"),ids);
    await clearHere.click();
    assert.equal(await next.count(),0);
    assert.equal(await checked.count(),20);
    await back.click();
    await clearHere.click();
    assert.ok(await review.isDisabled());
    await pick(4).check();
    await next.click();
    await pick(27).check();
    await review.click();
    await back.waitFor();
    assert.deepEqual(await visibleIds(),[[4,true,5],[27,true,28]]);
    await back.click();
    assert.ok(await pick(27).isChecked());
    await review.click();
    await back.waitFor();
    await clearHere.click();
    assert.ok(await review.isDisabled());
    assert.equal(await checked.count(),0);
    const unchecked = form.getByText("Tampilkan hanya catatan yang belum dicentang");
    const exportUnchecked = form.getByRole("button",{name:/Ekspor CSV belum dicentang \(/});
    const exportPageUnchecked = form.getByRole("button",{name:/Ekspor CSV belum dicentang di halaman ini/});
    const exportPage = form.getByRole("button",{name:/Ekspor CSV halaman ini/});
    const exportPageSelected = form.getByRole("button",{name:/Ekspor CSV dicentang di halaman ini/});
    async function checkPageCSV() {
      const before = await visibleIds();
      assert.equal(await exportPage.innerText(),"Ekspor CSV halaman ini ("+before.length+")");
      await csv(exportPage,before.map(row=>row[2]));
      const selectedIds = before.filter(row=>row[1]).map(row=>row[2]);
      assert.equal(await exportPageSelected.innerText(),"Ekspor CSV dicentang di halaman ini ("+selectedIds.length+")");
      if (selectedIds.length) await csv(exportPageSelected,selectedIds);
      else assert.ok(await exportPageSelected.isDisabled());
      const uncheckedIds = before.filter(row=>!row[1]).map(row=>row[2]);
      assert.equal(await exportPageUnchecked.innerText(),"Ekspor CSV belum dicentang di halaman ini ("+uncheckedIds.length+")");
      if (uncheckedIds.length) await csv(exportPageUnchecked,uncheckedIds);
      else assert.ok(await exportPageUnchecked.isDisabled());
      assert.deepEqual(await visibleIds(),before);
    }
    const invert = form.getByRole("button",{name:/Balikkan pilihan di semua halaman/});
    const invertHere = form.getByRole("button",{name:"Balikkan pilihan di halaman ini",exact:true});
    await csv(exportUnchecked,ids);
    await unchecked.click();
    await back.waitFor();
    await back.click();
    await pick(27).check();
    await prev.click();
    await pick(4).check();
    await unchecked.click();
    await back.waitFor();
    const remaining = ids.filter(id=>id!==5 && id!==28);
    await csv(exportUnchecked,remaining);
    const uncheckedRows = list=>list.map(id=>[id-1,false,id]);
    assert.deepEqual(await visibleIds(),uncheckedRows(remaining.slice(0,20)));
    await next.click();
    assert.deepEqual(await visibleIds(),uncheckedRows(remaining.slice(20,40)));
    await next.click();
    assert.deepEqual(await visibleIds(),[[43,false,44]]);
    await checkPageCSV();
    await invertHere.click();
    assert.deepEqual(await visibleIds(),uncheckedRows(remaining.slice(20,40)));
    await csv(selected,[5,28,44]);
    await csv(exportUnchecked,remaining.slice(0,40));
    await invert.click();
    assert.deepEqual(await visibleIds(),uncheckedRows([5,28,44]));
    await checkPageCSV();
    await csv(selected,remaining.slice(0,40));
    await csv(exportUnchecked,[5,28,44]);
    await invert.click();
    await csv(selected,[5,28,44]);
    await csv(exportUnchecked,remaining.slice(0,40));
    assert.deepEqual(await visibleIds(),uncheckedRows(remaining.slice(20,40)));
    await csv(form.getByText("Ekspor CSV hasil filter"),ids);
    await back.click();
    assert.ok(await pick(4).isChecked());
    await next.click();
    await pick(27).waitFor();
    await invertHere.click();
    const flippedMiddle = [5,...middle.filter(id=>id!==28),44];
    assert.equal(await checked.count(),19);
    assert.equal(await pick(27).isChecked(),false);
    await checkPageCSV();
    await csv(selected,flippedMiddle);
    await csv(exportUnchecked,ids.filter(id=>!flippedMiddle.includes(id)));
    await review.click();
    await back.waitFor();
    await next.click();
    assert.deepEqual(await visibleIds(),[[43,true,44]]);
    await checkPageCSV();
    await invertHere.click();
    await csv(selected,flippedMiddle.slice(0,-1));
    await back.click();
    await invertHere.click();
    await csv(selected,[5,28]);
    await next.click();
    await pick(43).waitFor();
    assert.ok(await exportPageSelected.isDisabled());
    await checkPageCSV();
    await pick(43).check();
    await checkPageCSV();
    await invertHere.click();
    await csv(selected,[5,28,42,43]);
    await invertHere.click();
    await csv(selected,[5,28,44]);
    await prev.click();
    await pick(27).waitFor();
    await prev.click();
    await pick(4).waitFor();
    await invert.click();
    assert.equal(await checked.count(),19);
    assert.equal(await pick(4).isChecked(),false);
    await next.click();
    await pick(27).waitFor();
    assert.equal(await checked.count(),19);
    assert.equal(await pick(27).isChecked(),false);
    await next.click();
    await pick(43).waitFor();
    assert.equal(await checked.count(),2);
    assert.equal(await pick(43).isChecked(),false);
    await invert.click();
    await review.click();
    await back.waitFor();
    assert.deepEqual(await visibleIds(),[[4,true,5],[27,true,28],[43,true,44]]);
    await back.click();
    await unchecked.click();
    await back.waitFor();
    await allHere.click();
    assert.deepEqual(await visibleIds(),uncheckedRows(remaining.slice(20,40)));
    await csv(selected,ids.filter(id=>!remaining.slice(20,40).includes(id)));
    await csv(exportUnchecked,remaining.slice(20,40));
    await allHere.click();
    assert.ok(await unchecked.isDisabled());
    assert.ok(await allMatches.isDisabled());
    assert.ok(await exportUnchecked.isDisabled());
    await csv(selected,ids);
    await invert.click();
    assert.equal(await selected.count(),0);
    await csv(exportUnchecked,ids);
    await invert.click();
    await csv(selected,ids);
    await form.getByLabel("Alasan penghapusan").selectOption("age");
    await form.getByText("Tidak ada catatan yang cocok.").waitFor();
    assert.ok(await invert.isDisabled());
    assert.ok(await exportPage.isDisabled());
    assert.ok(await exportPageUnchecked.isDisabled());
    assert.ok(await exportPageSelected.isDisabled());
    assert.equal(await invertHere.count(),0);
    assert.ok(await exportUnchecked.isDisabled());
    assert.ok(await allMatches.isDisabled());
    assert.ok(await unchecked.isDisabled());
    assert.equal(await selected.count(),0);
    const query = calls.at(-1);
    assert.ok((await send({...query,domain:"selaras.mail.test",mailbox:"",page:1,token:undefined})).error);
    assert.ok((await send({...query,mailbox:"test@selaras.mail.test",page:1,token:undefined})).error);
    assert.equal(calls.filter(c=>c.action==="clean_cleanup_history").length,1);
    console.log("PASS page selection, all filtered pages, checked and unchecked views, exclusions, empty filter, CSV and tenant isolation");
  } finally {
    child.stdin.end();
    await browser.close();
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
