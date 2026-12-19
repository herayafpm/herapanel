const { chromium } = require("../.tools/node_modules/playwright-core");
const assert = require("node:assert/strict");
const {session,linux,ready,button,row,box} = require("./mail-browser.cjs");
const domain = "aksara.mail.test";
const paths = ["retry-"+domain, "offsite-"+domain, "s3-last-"+box].map(name => "/etc/hera-mail/"+name+".json");
async function post(page,data,status=200) {
  const reply = await page.request.post(`${require("./bind.cjs").origin}/api/mail`,{headers:{"X-Hera":"1"},data});
  assert.equal(reply.status(),status);
  return status===200 ? reply.json() : null;
}
(async()=>{
  const browser = await chromium.launch({channel:"chrome",headless:true});
  try {
    linux(["python3","-"],"from pathlib import Path\nimport json\nassert not any(Path(p).exists() for p in "+JSON.stringify(paths)+")\nassert not any(json.loads(p.read_text())['enabled'] for p in Path('/etc/hera-mail').glob('schedule-*.json'))");
    try {
      const admin=await session(browser,"admin");
      const saved=await post(admin,{action:"offsite",domain,enabled:true,endpoint:"http://127.0.0.1:1",bucket:"test-mail",region:"us-east-1",access:"lab",secret:"lab"});
      assert(!saved.error);
      const p=await session(browser,"aksara");
      const other=await session(browser,"selaras");
      await p.getByText("Pengaturan retry S3",{exact:true}).click();
      const form=p.getByRole("form",{name:"Retry "+domain});
      await form.locator("[name=limit]").fill("0");
      await button(form,"Simpan retry").click();
      await ready(p);
      const policy={action:"retry_policy",domain,limit:2,initial:2,maximum:4};
      await post(other,policy,403);
      for(const changes of [{limit:-1},{limit:31},{initial:5},{maximum:1441},{limit:true}]){
        assert((await post(p,{...policy,...changes})).error);
      }
      await button(row(p,box),"Backup S3").click();
      await ready(p);
      await p.getByText(/Batas retry otomatis tercapai/).waitFor();
      const status=async()=> (await post(p,{action:"mail_status"})).backups.find(r=>r.address===box);
      const job=(await status()).jobs[0];
      assert(job.exhausted && !job.nextRetry && job.limit===0);
      assert(!(await post(other,{action:"mail_status"})).backups.some(r=>r.address===box));
      const control={address:box,kind:"manual",token:job.token};
      for(const action of ["retry_now","cancel_retry"]) await post(other,{...control,action},403);
      await button(p,"Retry sekarang").click();
      await ready(p);
      const current=(await status()).jobs[0];
      assert.equal(current.attempt,2);
      assert((await post(p,{...control,action:"cancel_retry"})).error);
      p.once("dialog",d=>d.accept());
      await button(p,"Batalkan retry").click();
      await ready(p);
      assert.deepEqual((await status()).jobs,[]);
      await post(p,policy);
      linux(["systemctl","start","hera-mail-backup.service"]);
      const history=(await post(p,{action:"backup_history",address:box})).history;
      assert(history.length===2 && history[0].cancelled);
      assert.equal(await button(p,"Retry sekarang").count(),0);
      assert.equal(await p.getByTitle("Email internal").locator("[role=alert]").count(),0);
      console.log("PASS zero limit, manual override, stale token, cancellation, tenant isolation");
    } finally {
      linux(["python3","-"],"from pathlib import Path\nfor p in "+JSON.stringify(paths)+": Path(p).unlink(missing_ok=True)");
    }
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
