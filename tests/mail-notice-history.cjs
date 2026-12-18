const {chromium} = require("../.tools/node_modules/playwright-core");
const assert = require("node:assert/strict");
const {linux, session, row, button, dove, box} = require("./mail-browser.cjs");
const domain = box.split("@")[1];
const policyPath = "/etc/hera-mail/delivery-retry-" + domain + ".json";
const cleanupPath = "/etc/hera-mail/cleanup-retention-" + domain + ".json";
const retentionPath = "/etc/hera-mail/audit-retention-" + domain + ".json";
const timer = "hera-mail-backup.timer";
const path = "/etc/hera-mail/s3-last-" + box + ".json";
async function post(page, data, status=200) {
  const r = await page.request.post("http://127.0.0.1:8787/api/mail", {headers:{"X-Hera":"1"},data});
  assert.equal(r.status(),status);
  if (status===200) return r.json();
}

(async () => {
  const browser = await chromium.launch({channel:"chrome",headless:true});
  let seeded = false;
  try {
    linux(["test","!","-e",policyPath]);
    linux(["test","!","-e",retentionPath]);
    linux(["test","!","-e",cleanupPath]);
    linux(["python3","-c","from pathlib import Path; assert not list(Path('/etc/hera-mail').glob('s3-last-*@"+domain+".json'))"]);
    linux(["test","!","-e","/etc/hera-mail/delivery-retry-selaras.mail.test.json"]);
    linux(["systemctl","is-active",timer]);
    linux(["systemctl","stop",timer]);
    try {
      const incident = linux(["python3","-"],`
import runpy, json
from unittest.mock import patch
from pathlib import Path
m = runpy.run_path('/opt/hera/mail-admin.py')
key = '${box}'
assert not m['state_path'](key).exists()
assert not any(json.loads(p.read_text())['enabled'] for p in Path('/etc/hera-mail').glob('schedule-*.json'))
state = {}
m['queue_notice'](state, 'manual')
event = state['outbox'][0]
event['recipient'] = key
state['history'] = [dict(time=event['time'], automatic=False, error='Uji S3')]
run = m['run']
def failing(*args, **opts):
    if 'save' in args:
        raise OSError('simulated failure')
    return run(*args, **opts)
with patch.dict(m['flush_notices'].__globals__, run=failing):
    m['save_offsite_state'](key, state)
print(event['incident'])
`).split("\n").pop();
      seeded = true;
      const owner = await session(browser,"aksara");
      const other = await session(browser,"selaras");
      const settings = {action:"notice_retry_policy",domain,limit:2,initial:3,maximum:5};
      await post(other,settings,403);
      assert.ok((await post(owner,{...settings,initial:6})).error);
      await owner.getByText("Retry pengiriman notifikasi email S3",{exact:true}).click();
      const form = owner.getByRole("form",{name:"Retry email " + domain});
      for (const key of ["limit","initial","maximum"])
        await form.locator("[name="+key+"]").fill(String(settings[key]));
      await button(form,"Simpan retry email").click();
      await owner.getByText("Retry email tersimpan untuk " + domain + ".",{exact:true}).waitFor();
      const read = async p => (await (await p.request.get("http://127.0.0.1:8787/api/mail")).json()).schedules;
      const schedules = await read(owner);
      assert.equal(schedules.length,1);
      assert.deepEqual(schedules[0].noticeRetry,{limit:2,initial:3,maximum:5});
      const neighbor = await read(other);
      assert.equal(neighbor.length,1);
      assert.equal(neighbor[0].domain,"selaras.mail.test");
      assert.deepEqual(neighbor[0].noticeRetry,{limit:10,initial:1,maximum:60});
      const history = {action:"backup_history",address:box};
      const [failed] = (await post(owner,history)).notices;
      assert.equal(failed.status,"failed");
      assert.equal(failed.attempts,1);
      assert.ok(failed.token);
      assert.equal(Date.parse(failed.nextRetry)-Date.parse(failed.lastAttempt),180000);
      linux(["systemctl","start","hera-mail-backup.service"]);
      assert.equal((await post(owner,history)).notices[0].attempts,1);
      const retry = {action:"resend_notice",address:box,token:failed.token};
      await post(other,history,403);
      await post(other,retry,403);
      assert.ok((await post(other,{...retry,address:"budi@selaras.mail.test"})).error);
      const count = () => dove(["search","-u",box,"mailbox","INBOX","header","Message-ID",incident]).split("\n").filter(Boolean).length;
      assert.equal(count(),0);
      const area = row(owner,box);
      await area.getByText("Riwayat backup S3",{exact:true}).click();
      await area.locator("[aria-live]").getByText("Gagal kirim",{exact:true}).waitFor();
      await area.getByText(/Retry otomatis 0\/2/).waitFor();
      const audit = async () => (await post(owner,history)).noticeAudit;
      assert.deepEqual(await audit(),[]);
      await area.getByText("Audit notifikasi email S3 (0)",{exact:true}).click();
      const latest = async () => (await post(owner,history)).notices[0];
      async function denied(action, token) {
        const command = {action,token,address:box};
        await post(other,command,403);
        assert.ok((await post(other,{...command,address:"budi@selaras.mail.test"})).error);
      }
      await denied("pause_notice",failed.token);
      await button(area,"Jeda").click();
      await area.locator("[aria-live]").getByText("Dijeda",{exact:true}).waitFor();
      const paused = await latest();
      assert.equal(paused.status,"paused");
      assert.equal(paused.nextRetry,null);
      assert.notEqual(paused.token,failed.token);
      assert.ok((await post(owner,retry)).error);
      assert.ok((await post(owner,{...retry,token:paused.token})).error);
      await denied("resume_notice",paused.token);
      await denied("cancel_notice",paused.token);
      await button(area,"Lanjutkan").click();
      await area.locator("[aria-live]").getByText("Gagal kirim",{exact:true}).waitFor();
      const resumed = await latest();
      assert.equal(resumed.nextRetry,failed.nextRetry);
      assert.equal(resumed.attempts,1);
      assert.notEqual(resumed.token,paused.token);
      assert.ok((await post(owner,{...retry,action:"cancel_notice",token:paused.token})).error);
      assert.equal(count(),0);
      await button(area,"Kirim ulang").click();
      await area.locator("[aria-live]").getByText("Terkirim",{exact:true}).waitFor();
      assert.equal(await button(area,"Kirim ulang").count(),0);
      assert.ok((await post(owner,retry)).error);
      const [sent] = (await post(owner,history)).notices;
      assert.equal(sent.status,"sent");
      assert.equal(sent.attempts,2);
      assert.ok(sent.sentAt && !sent.token);
      assert.equal(count(),1);
      // Simulate a crash after Dovecot saved the message but before acknowledgement.
      linux(["python3","-"],`
import runpy, json
from datetime import datetime, timezone, timedelta
m = runpy.run_path('/opt/hera/mail-admin.py')
key = '${box}'
state = m['read_state'](key)
event = state['sent_notices'].pop()
event.pop('sentAt')
event.update(token='${failed.token}', attempts=1,
             lastAttempt=(datetime.now(timezone.utc)-timedelta(minutes=4)).isoformat())
state['outbox'] = [event]
m['write'](m['state_path'](key), json.dumps(state), 0o600)
`);
      linux(["systemctl","start","hera-mail-backup.service"]);
      const [replayed] = (await post(owner,history)).notices;
      assert.equal(replayed.status,"sent");
      assert.equal(replayed.retries,1);
      assert.equal(count(),1);
      // Another phase of the same incident must have independent controls.
      linux(["python3","-"],`
import runpy, json, secrets
from datetime import datetime, timezone, timedelta
m = runpy.run_path('/opt/hera/mail-admin.py')
key = '${box}'
state = m['read_state'](key)
m['queue_notice'](state, 'manual', recovered=True)
state['outbox'][0].update(token=secrets.token_hex(16), recipient=key, attempts=1,
    lastAttempt=(datetime.now(timezone.utc)-timedelta(minutes=4)).isoformat())
m['write'](m['state_path'](key), json.dumps(state), 0o600)
`);
      await button(area,"Perbarui riwayat").click();
      await button(area,"Jeda").click();
      await area.locator("[aria-live]").getByText("Dijeda",{exact:true}).waitFor();
      const frozen = await latest();
      linux(["systemctl","start","hera-mail-backup.service"]);
      assert.deepEqual(await latest(),frozen);
      owner.once("dialog",d => d.accept());
      await button(area,"Batalkan retry email").click();
      await area.locator("[aria-live]").getByText("Dibatalkan",{exact:true}).waitFor();
      linux(["systemctl","start","hera-mail-backup.service"]);
      const [cancelled,previous] = (await post(owner,history)).notices;
      assert.equal(cancelled.status,"cancelled");
      assert.ok(cancelled.cancelledAt && !cancelled.token && !cancelled.nextRetry);
      assert.deepEqual(previous,replayed);
      for (const action of ["resume_notice","cancel_notice","resend_notice"])
        assert.ok((await post(owner,{...retry,action,token:frozen.token})).error);
      assert.equal(count(),1);
      const entries = await audit();
      assert.deepEqual(entries.map(e => [e.action,e.result]),[
        ["cancel_notice","cancelled"],["pause_notice","paused"],["resend_notice","sent"],
        ["resume_notice","resumed"],["pause_notice","paused"]
      ]);
      for (const [i,e] of entries.entries()) {
        assert.equal(e.incident,incident);
        assert.equal(e.recipient,box);
        assert.equal(e.recovered,i<2);
        assert.ok(e.actor>0 && e.actor===entries[0].actor && Date.parse(e.time));
        assert.ok(!("token" in e));
      }
      const list = area.getByRole("list",{name:"Audit notifikasi email S3"});
      await list.getByText(/Batalkan · Dibatalkan/).waitFor();
      assert.equal(await list.getByRole("listitem").count(),5);
      assert.ok((await list.innerText()).includes("Akun #"+entries[0].actor));
      await post(other,history,403);
      const foreign = await post(other,{...history,address:"budi@selaras.mail.test"});
      assert.ok(!JSON.stringify(foreign).includes(incident));
      assert.equal(await row(other,box).count(),0);
      const auditPanel = list.locator("..");
      const select = (name,value) => auditPanel.locator('[name="'+name+'"]').selectOption(value);
      const search = auditPanel.locator('[name=query]');
      const exportButton = button(auditPanel,"Ekspor CSV");
      const exportFile = async () => {
        const downloading = owner.waitForEvent("download");
        await exportButton.click();
        const file = await downloading;
        assert.match(file.suggestedFilename(),/^audit-notifikasi-[a-z0-9._-]+\.csv$/i);
        const csv = require("node:fs").readFileSync(await file.path(),"utf8");
        await file.delete();
        assert.equal(csv.charCodeAt(0),0xfeff);
        assert.ok(!csv.includes("selaras.mail.test") && !csv.includes(failed.token));
        return csv.slice(1).trimEnd().split("\r\n");
      };
      const lines = await exportFile();
      assert.equal(lines.length,6);
      await select("action","pause_notice");
      assert.equal(await list.getByRole("listitem").count(),2);
      await select("result","sent");
      assert.ok(await exportButton.isDisabled());
      await select("result","paused");
      await select("actor",String(entries[0].actor));
      await search.fill(incident.slice(0,8).toUpperCase());
      assert.deepEqual(await exportFile(),[lines[0],lines[2],lines[5]]);
      await search.fill("selaras.mail.test");
      assert.ok(await exportButton.isDisabled());
      await button(auditPanel,"Reset filter").click();
      await search.fill(box.toUpperCase());
      assert.deepEqual(await exportFile(),lines);
      await button(auditPanel,"Reset filter").click();
      console.log("PASS CSV exact subset, combined filters, reset, empty state and mailbox isolation");
      await button(area,"Perbarui riwayat").click();
      assert.deepEqual(await audit(),entries);
      const retention = {action:"audit_retention",domain,limit:100};
      assert.equal(schedules[0].auditRetention,25);
      await post(other,retention,403);
      for (const limit of [0,101,true,1.5,"10",1])
        assert.ok((await post(owner,{...retention,limit})).error);
      await owner.getByText("Retensi audit notifikasi email S3",{exact:true}).click();
      const retentionForm = owner.getByRole("form",{name:"Retensi audit "+domain});
      async function saveLimit(limit) {
        await retentionForm.locator("[name=limit]").fill(String(limit));
        const response = owner.waitForResponse(r => r.url().endsWith("/api/mail") && r.request().method()==="POST" && r.request().postDataJSON().action==="audit_retention");
        await button(retentionForm,"Simpan retensi audit").click();
        assert.equal((await (await response).json()).schedules[0].auditRetention,limit);
      }
      await saveLimit(100);
      linux(["python3","-"],`
import runpy, json
m = runpy.run_path('/opt/hera/mail-admin.py')
key = '${box}'
state = m['read_state'](key)
entries = state['notice_audit']
state['notice_audit'] = [dict(entries[i%5], incident=f'{i:08x}'+'b'*24) for i in range(100)]
m['write'](m['state_path'](key), json.dumps(state), 0o600)
`);
      await button(area,"Perbarui riwayat").click();
      await area.getByText("Halaman 1 dari 10",{exact:true}).waitFor();
      const all = await exportFile();
      assert.equal(all.length,101);
      for (let i=0;i<100;i++) assert.ok(all[i+1].endsWith('"'+i.toString(16).padStart(8,'0')+'b'.repeat(24)+'"'));
      await button(auditPanel,"Berikutnya").click();
      assert.ok((await list.innerText()).includes("0000000a"));
      assert.deepEqual(await exportFile(),all);
      await select("action","pause_notice");
      await area.getByText("Halaman 1 dari 4",{exact:true}).waitFor();
      await auditPanel.getByLabel("Baris per halaman").selectOption("25");
      await button(auditPanel,"Berikutnya").click();
      assert.equal(await list.getByRole("listitem").count(),15);
      assert.ok(await button(auditPanel,"Berikutnya").isDisabled());
      assert.deepEqual(await exportFile(),all.filter((line,i)=>!i || [1,4].includes((i-1)%5)));
      await button(auditPanel,"Sebelumnya").click();
      await button(auditPanel,"Reset filter").click();
      assert.equal((await read(owner))[0].auditDays,0);
      await post(other,{...retention,days:1,confirm:true},403);
      assert.ok((await post(owner,{...retention,days:1})).error);
      await retentionForm.locator("[name=days]").fill("1");
      owner.once("dialog",d => d.accept());
      await saveLimit(100);
      assert.equal((await read(owner))[0].auditDays,1);
      linux(["python3","-"],`
import runpy, json
from datetime import datetime, timedelta, timezone
m = runpy.run_path('/opt/hera/mail-admin.py')
key = '${box}'
state = m['read_state'](key)
for e in state['notice_audit'][37:]:
    e['time'] = (datetime.now(timezone.utc)-timedelta(days=1, minutes=1)).isoformat()
m['write'](m['state_path'](key), json.dumps(state), 0o600)
`);
      // No manual refresh. Export must revalidate the old 100-row snapshot.
      assert.deepEqual(await exportFile(),all.slice(0,38));
      await select("action","pause_notice");
      assert.deepEqual(await exportFile(),all.slice(0,38).filter((line,i)=>!i || [1,4].includes((i-1)%5)));
      await button(auditPanel,"Reset filter").click();
      const stored = () => Number(linux(["python3","-c","import json; print(len(json.load(open('"+path+"'))['notice_audit']))"]));
      const logsRequest = {action:"audit_cleanup_history",domain};
      const logs = async () => (await post(owner,logsRequest)).cleanups;
      await post(other,logsRequest,403);
      assert.deepEqual(await logs(),[]);
      assert.equal(stored(),100);
      linux(["systemctl","start","hera-mail-backup.service"]);
      assert.equal(stored(),37);
      await owner.getByText("Riwayat pembersihan audit · "+domain,{exact:true}).click();
      const logList = owner.getByRole("list",{name:"Riwayat pembersihan "+domain});
      await logList.getByText(/Timer · 63 dihapus · 37 tersisa/).waitFor();
      const logged = await logs();
      assert.equal(logged.length,1);
      assert.equal(logged[0].actor,null);
      assert.deepEqual(await exportFile(),all.slice(0,38));
      assert.deepEqual(await read(other),neighbor);
      console.log("PASS age policy, stale CSV, filtered CSV, physical cleanup by service, tenant isolation");
      const previewRequest = {action:"preview_audit_cleanup",domain,limit:12,days:1};
      await post(other,previewRequest,403);
      const {preview} = await post(owner,previewRequest);
      assert.deepEqual(preview.rows,[{address:box,total:37,remove:25,keep:12}]);
      const clean = {...previewRequest,action:"clean_audit",token:preview.token,confirm:true};
      await post(other,clean,403);
      assert.ok((await post(owner,{...clean,confirm:false})).error);
      assert.ok((await post(owner,{...clean,limit:10})).error);
      assert.ok((await post(owner,{...clean,token:"wrong"})).error);
      assert.equal(stored(),37);
      await retentionForm.locator("[name=limit]").fill("12");
      const previewButton = button(retentionForm,"Pratinjau pembersihan");
      await previewButton.click();
      await retentionForm.getByText(/37 aktivitas.*25 akan dihapus.*12 tersisa/).waitFor();
      const cleanButton = button(retentionForm,"Bersihkan sekarang (25)");
      owner.once("dialog",d => d.dismiss());
      await cleanButton.click();
      assert.equal(stored(),37);
      assert.deepEqual(await logs(),logged);
      owner.once("dialog",d => d.accept());
      await cleanButton.click();
      await retentionForm.getByText(/25 aktivitas dihapus/).waitFor();
      assert.equal(stored(),12);
      await logList.getByText(/Manual · 25 dihapus · 12 tersisa/).waitFor();
      assert.ok((await post(owner,clean)).error);
      assert.equal((await read(owner))[0].auditRetention,100);
      assert.deepEqual(await read(other),neighbor);
      assert.deepEqual(await exportFile(),all.slice(0,13));
      await previewButton.click();
      await retentionForm.getByText("Tidak ada aktivitas yang perlu dihapus.").waitFor();
      assert.ok(await button(retentionForm,"Bersihkan sekarang (0)").isDisabled());
      console.log("PASS manual preview, dismiss, confirm, stale replay, CSV and domain isolation");
      owner.once("dialog",d => d.accept());
      await saveLimit(1);
      await area.getByText("Audit notifikasi email S3 (1)",{exact:true}).waitFor();
      assert.deepEqual(await exportFile(),all.slice(0,2));
      await saveLimit(100);
      assert.equal((await audit()).length,1);
      assert.deepEqual(await read(other),neighbor);
      await logList.getByText(/Perubahan retensi · 11 dihapus · 1 tersisa/).waitFor();
      const records = await logs();
      assert.deepEqual(records.map(x=>[x.source,x.before,x.removed,x.remaining,x.actor]),[
        ["policy",12,11,1,entries[0].actor],["manual",37,25,12,entries[0].actor],["timer",100,63,37,null]
      ]);
      assert.ok(records.every(x=>x.address===box && Date.parse(x.time) && !("token" in x)));
      assert.equal(records.reduce((n,x)=>n+x.removed,0),100-stored());
      const otherLogs = await post(other,{...logsRequest,domain:"selaras.mail.test"});
      assert.ok(!JSON.stringify(otherLogs).includes(box));
      await post(other,logsRequest,403);
      const cleanupPanel = logList.locator("..");
      const choose = (name,value) => cleanupPanel.locator('[name="'+name+'"]').selectOption(value);
      const downloadLogs = button(cleanupPanel,"Ekspor CSV pembersihan");
      async function readCSV() {
        const pending = owner.waitForEvent("download");
        await downloadLogs.click();
        const file = await pending;
        assert.equal(file.suggestedFilename(),"pembersihan-audit-"+domain+".csv");
        const contents = require("node:fs").readFileSync(await file.path(),"utf8");
        await file.delete();
        assert.equal(contents.charCodeAt(0),0xfeff);
        assert.ok(!contents.includes("selaras.mail.test") && !contents.includes(preview.token));
        return contents.slice(1).trimEnd().split("\r\n");
      }
      const full = await readCSV();
      assert.equal(full.length,4);
      const labels = ["Perubahan retensi","Manual","Otomatis · Timer"];
      records.forEach((r,i) => assert.equal(full[i+1],[
        new Date(r.time).toISOString(),box,labels[i],r.actor ?? "Sistem",r.before,r.removed,r.remaining,r.limit,r.days
      ].map(x=>'"'+x+'"').join(",")));
      await choose("actor","system");
      assert.deepEqual(await readCSV(),[full[0],full[3]]);
      await choose("source","manual");
      assert.ok(await downloadLogs.isDisabled());
      await choose("actor",String(entries[0].actor));
      const mailboxFilter = cleanupPanel.locator('[name=mailbox]');
      await mailboxFilter.fill(box.toUpperCase());
      assert.equal(await logList.getByRole("listitem").count(),1);
      assert.ok((await cleanupPanel.innerText()).includes("1 dari 3 catatan · 25 aktivitas dihapus"));
      assert.deepEqual(await readCSV(),[full[0],full[2]]);
      await mailboxFilter.fill("selaras.mail.test");
      assert.ok(await downloadLogs.isDisabled());
      await button(cleanupPanel,"Reset filter pembersihan").click();
      assert.deepEqual(await readCSV(),full);
      await post(other,logsRequest,403);
      assert.equal(await other.getByText("Riwayat pembersihan audit · "+domain,{exact:true}).count(),0);
      const setting = {action:"cleanup_retention",domain,limit:100};
      await post(other,setting,403);
      for (const limit of [0,101,true,"12",2.2,1])
        assert.ok((await post(owner,{...setting,limit})).error);
      const cleanupForm = owner.getByRole("form",{name:"Retensi pembersihan "+domain});
      const limitField = cleanupForm.locator("[name=limit]");
      assert.equal(await limitField.inputValue(),"25");
      const saveCleanup = async limit => {
        await limitField.fill(String(limit));
        const response = owner.waitForResponse(r => r.url().endsWith("/api/mail") && r.request().method()==="POST" && r.request().postDataJSON().action==="cleanup_retention");
        await button(cleanupForm,"Simpan retensi pembersihan").click();
        assert.equal((await (await response).json()).cleanupLimit,limit);
      };
      await saveCleanup(100);
      const oldAudit = await audit();
      linux(["python3","-"],`
import runpy,json
from datetime import datetime,timezone,timedelta
m = runpy.run_path('/opt/hera/mail-admin.py')
key = '${box}'
state = m['read_state'](key)
old = state['cleanup_history']
now = datetime.now(timezone.utc)
state['cleanup_history'] = [dict(old[i%3],time=(now-timedelta(minutes=i)).isoformat()) for i in range(100)]
m['write'](m['state_path'](key),json.dumps(state),0o600)
`);
      await button(cleanupPanel,"Perbarui riwayat pembersihan").click();
      await cleanupPanel.getByText("Halaman 1 dari 10",{exact:true}).waitFor();
      const hundred = await readCSV();
      assert.equal(hundred.length,101);
      assert.equal(new Set(hundred).size,101);
      await button(cleanupPanel,"Berikutnya").click();
      assert.deepEqual(await readCSV(),hundred);
      await choose("source","manual");
      await cleanupPanel.getByText("Halaman 1 dari 4",{exact:true}).waitFor();
      await cleanupPanel.getByLabel("Baris pembersihan per halaman").selectOption("25");
      await button(cleanupPanel,"Berikutnya").click();
      assert.equal(await logList.getByRole("listitem").count(),8);
      assert.ok(await button(cleanupPanel,"Berikutnya").isDisabled());
      assert.deepEqual(await readCSV(),hundred.filter((line,i)=>!i || i%3===2));
      await button(cleanupPanel,"Reset filter pembersihan").click();
      await limitField.fill("1");
      owner.once("dialog",d=>d.dismiss());
      await button(cleanupForm,"Simpan retensi pembersihan").click();
      assert.equal((await logs()).length,100);
      owner.once("dialog",d=>d.accept());
      await saveCleanup(1);
      assert.deepEqual(await readCSV(),hundred.slice(0,2));
      await saveCleanup(100);
      assert.equal((await logs()).length,1);
      assert.deepEqual(await audit(),oldAudit);
      assert.deepEqual(await post(other,{...logsRequest,domain:"selaras.mail.test"}),otherLogs);
      console.log("PASS cleanup retention limits, cancellation, 100 records, 33 filtered, CSV across pages and isolation");
      console.log("PASS cleanup CSV exact columns, source/actor/mailbox filters, totals, reset and tenant isolation");
      console.log("PASS cleanup log UI, 63 timer + 25 manual + 11 policy = 99, no duplicate or foreign rows");
      console.log("PASS retention 1-100, pagination, full and filtered CSV across pages, tenant isolation");
      console.log("PASS five manual audit entries, UI, replay rejection and tenant isolation");
      console.log("PASS pause, resume, cancel, overdue timer, tenant and phase isolation");
      console.log("PASS dashboard retry policy, timer before/after deadline, lost acknowledgement");
      console.log("PASS failed delivery, tenant isolation, dashboard resend, stale token, one INBOX message");
    } finally {
      try {
        if (seeded) {
          linux(["unlink",path]);
          linux(["python3","-c","from pathlib import Path; Path('"+cleanupPath+"').unlink(missing_ok=True)"]);
          linux(["python3","-c","from pathlib import Path; Path('"+retentionPath+"').unlink(missing_ok=True)"]);
          linux(["python3","-c","from pathlib import Path; Path('"+policyPath+"').unlink(missing_ok=True)"]);
        }
      }
      finally { linux(["systemctl","start",timer]); }
    }
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode=1; });
