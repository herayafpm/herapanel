import assert from "node:assert/strict";
import {filterAudit,emptyFilters,auditCSV} from "../ui/noticeAudit.ts";

process.env.TZ = "Asia/Jakarta";
const sample = {
  time:"2026-12-17T17:00:00Z", actor:4, recipient:"admin@example.test",
  incident:"ab12", action:"resend_notice", result:"failed", kind:"automatic",
  recovered:false, token:"secret-token", password:"secret-pass"
};
const rows = [
  {...sample,time:"2026-12-17T16:59:59Z"}, sample,
  {...sample,time:"2026-12-18T16:59:59Z",actor:42},
  {...sample,time:"2026-12-18T17:00:00Z"}
];
const day = {...emptyFilters,from:"2026-12-18",to:"2026-12-18"};
assert.deepEqual(filterAudit(rows,day),rows.slice(1,3));
assert.deepEqual(filterAudit(rows,{...day,actor:"4",result:"failed",query:" AB12 "}),[sample]);
assert.deepEqual(filterAudit(rows,{...day,result:"sent"}),[]);
assert.deepEqual(filterAudit(rows,{...day,to:"2026-12-17"}),[]);
for (const prefix of ["=","+","-","@","\t=", " \u200b@", "＝","\r\n-"]) {
  const csv = auditCSV("-source@test",[{...sample,recipient:prefix+'foo,"x"\nnext'}]);
  const lines = csv.split("\r\n");
  assert.equal(lines.length,3);
  assert.equal(lines[2],"");
  assert.ok(!csv.includes("secret-"));
  assert.ok(lines[1].includes('"\'-source@test"'));
  assert.ok(lines[1].includes('"Gagal kirim","\''));
  assert.ok(lines[1].includes('foo,""x"" next","Otomatis"'));
  assert.ok(!/[\r\n\t]/.test(lines[1]));
}
console.log("PASS local date boundaries, exact actor, result, CSV quoting, formula prefixes and field allowlist");

import {cleanupCSV,filterCleanups,emptyCleanup} from "../ui/noticeAudit.ts";
const cleanups = rows.map((r,i) => ({
  time:r.time, source:["manual","timer","rolling","policy"][i], actor:i===1 ? null : r.actor,
  address:"ops@example.test", before:11, removed:10, remaining:1, limit:1, days:0,
  token:"secret-cleanup", password:"secret-pass"
}));
const range = {...emptyCleanup,from:day.from,to:day.to};
assert.deepEqual(filterCleanups(cleanups,range),cleanups.slice(1,3));
assert.deepEqual(filterCleanups(cleanups,{...range,actor:"system"}),[cleanups[1]]);
assert.deepEqual(filterCleanups(cleanups,{...range,source:"rolling",actor:"42",mailbox:" OPS@"}),[cleanups[2]]);
assert.deepEqual(filterCleanups(cleanups,{...range,actor:"4"}),[]);
assert.deepEqual(filterCleanups(cleanups,{...range,to:"2026-12-17"}),[]);
for (const prefix of ["=","+","-","@","\t=", " \u200b@", "＝","\r\n-"]) {
  const csv = cleanupCSV([{...cleanups[1],address:prefix+'foo,"x"\nnext'}]);
  assert.equal(csv.charCodeAt(0),0xfeff);
  const parts = csv.split("\r\n");
  assert.equal(parts.length,3);
  assert.ok(!csv.includes("secret-"));
  assert.ok(parts[1].includes('Z","\''));
  assert.ok(parts[1].includes('foo,""x"" next","Otomatis · Timer","Sistem","11","10","1","1","0"'));
  assert.ok(!/[\r\n\t]/.test(parts[1]));
}
console.log("PASS cleanup date edges, actor and source combinations, CSV formula and control escaping, no secrets");
