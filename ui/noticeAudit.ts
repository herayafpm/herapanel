export const auditActions = {pause_notice:"Jeda", resume_notice:"Lanjutkan", cancel_notice:"Batalkan", resend_notice:"Kirim ulang"};
export const auditResults = {paused:"Dijeda", resumed:"Dilanjutkan", cancelled:"Dibatalkan", sent:"Terkirim", failed:"Gagal kirim"};
export type NoticeAudit = {
  actor:number; action:keyof typeof auditActions; result:keyof typeof auditResults;
  incident:string; kind:string; recovered:boolean; recipient:string; time:string;
};
export const emptyFilters = {action:"", result:"", actor:"", from:"", to:"", query:""};

function localDay(time:string) {
  const date = new Date(time);
  return [date.getFullYear(), date.getMonth()+1, date.getDate()].map(n => String(n).padStart(2,"0")).join("-");
}

export function filterAudit(rows:NoticeAudit[], filters:typeof emptyFilters) {
  const query = filters.query.trim().toLowerCase();
  return rows.filter(row => {
    const day = localDay(row.time);
    return (!filters.action || row.action === filters.action)
      && (!filters.result || row.result === filters.result)
      && (!filters.actor || String(row.actor) === filters.actor)
      && (!filters.from || day >= filters.from)
      && (!filters.to || day <= filters.to)
      && (!query || row.recipient.toLowerCase().includes(query) || row.incident.toLowerCase().includes(query));
  });
}

function csvCell(value:string|number) {
  // Flatten control characters and neutralize spreadsheet formulas, including full-width prefixes.
  let text = String(value).replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/g," ");
  if (/^[\s\p{Cf}]*[=+@-]/u.test(text.normalize("NFKC"))) text = "'" + text;
  return '"' + text.replace(/"/g,'""') + '"';
}

export function auditCSV(address:string, rows:NoticeAudit[]) {
  const header = ["Waktu UTC","Mailbox sumber","ID akun","Tindakan","Hasil","Penerima","Jenis backup","Fase","ID insiden"];
  const data = rows.map(row => [
    new Date(row.time).toISOString(), address, row.actor, auditActions[row.action], auditResults[row.result],
    row.recipient, row.kind === "automatic" ? "Otomatis" : "Manual",
    row.recovered ? "Backup pulih" : "Batas retry tercapai", row.incident
  ]);
  return csvRows([header,...data]);
}

function csvRows(rows:(string|number)[][]) {
  return "\uFEFF" + rows.map(row => row.map(csvCell).join(",")).join("\r\n") + "\r\n";
}

export const cleanupSources = {
  manual:"Manual", timer:"Otomatis · Timer", policy:"Perubahan retensi", rolling:"Otomatis · Aktivitas baru"
};
export type CleanupRecord = {
  time:string; source:keyof typeof cleanupSources; actor:number|null; address:string;
  before:number; removed:number; remaining:number; limit:number; days:number;
};

export const emptyCleanup = {source:"", actor:"", mailbox:"", from:"", to:""};

export function filterCleanups(rows:CleanupRecord[], filters:typeof emptyCleanup) {
  const mailbox = filters.mailbox.trim().toLowerCase();
  return rows.filter(row => {
    const day = localDay(row.time);
    return (!filters.source || row.source === filters.source)
      && (!filters.actor || String(row.actor ?? "system") === filters.actor)
      && row.address.toLowerCase().includes(mailbox)
      && (!filters.from || day >= filters.from)
      && (!filters.to || day <= filters.to);
  });
}

export const cleanupReasons = {age:"Mencapai batas umur",limit:"Melebihi batas jumlah"};
export type CleanupDetail = CleanupRecord & {reason:keyof typeof cleanupReasons};
const cleanupHeader = ["Waktu UTC","Mailbox","Sumber","ID akun","Sebelum","Dihapus","Tersisa","Batas aktivitas","Umur maksimum (hari)"];
function cleanupCells(r:CleanupRecord) {
  return [new Date(r.time).toISOString(), r.address, cleanupSources[r.source], r.actor ?? "Sistem",
    r.before, r.removed, r.remaining, r.limit, r.days];
}
export function cleanupCSV(rows:CleanupRecord[]) {
  return csvRows([cleanupHeader,...rows.map(cleanupCells)]);
}
export function previewCSV(rows:CleanupDetail[]) {
  return csvRows([[...cleanupHeader,"Alasan penghapusan riwayat"],
    ...rows.map(r => [...cleanupCells(r),cleanupReasons[r.reason]])]);
}
