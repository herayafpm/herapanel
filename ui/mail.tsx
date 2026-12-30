import { t, stamp } from "./i18n";
import { Icon } from "./icons";
import {cleanupCSV, cleanupSources, emptyCleanup, filterCleanups, type CleanupRecord, auditActions, auditResults, auditCSV, emptyFilters, filterAudit, type NoticeAudit} from "./noticeAudit";
import {cleanupReasons, previewCSV, type CleanupDetail} from "./noticeAudit";
import React, { useEffect, useRef, useState } from "react";
import { useFormDraft } from "./formDraft";

type Mailbox = { address: string; quota: number; usedKiB: number | null };
type Alias = { address: string; target: string };
type RetryPolicy = {limit:number;initial:number;maximum:number};
type Schedule = {auditDays:number;auditRetention:number;noticeRetry:RetryPolicy;recipient:string;retry:RetryPolicy;domain: string; enabled: boolean; time: string; keep: number; mailbox: string; last?: {time: string; total: number; failed: number}};
type RetryJob = {kind:"manual"|"automatic"; token:string; attempt:number; limit:number; error:string; nextRetry?:string; paused:boolean; exhausted:boolean};
export type BackupStatus = {cancelled?:boolean; jobs?:RetryJob[];attempt?:number; pendingError?:string; retryAttempt?:number; nextRetry?:string; paused?:boolean; address:string; time:string; automatic:boolean; error?:string; snapshot?:string; lastSuccess?:string};
type Notice = {
  incident:string; recovered:boolean; kind:string; recipient:string; time:string;
  retries?:number; limit?:number; nextRetry?:string; attempts?:number; lastAttempt?:string; sentAt?:string; token?:string;
  cancelledAt?:string;
  status:"sent"|"pending"|"failed"|"paused"|"cancelled";
};
type CleanupPreview = {
  review?: {unchecked:boolean; page:number; records:Map<number,CleanupDetail>};
  details?:CleanupDetail[]; page?:number; pages?:number;
  matched?:number; mailbox?:string; reason?:keyof typeof cleanupReasons; selectionToken?:string|null;
  first?:number; pickToken?:string|null; picks?:number[];
  rows:{address:string;total:number;remove:number;keep:number}[];
  remove:number; token:string; limit:number; days:number;
};
type MailData = { antispam?: Antispam; cleanupLimit?:number; cleanupDays?:number; cleanups?:CleanupRecord[]; preview?:CleanupPreview; removed?:number; noticeAudit?:NoticeAudit[]; notices?:Notice[]; history?:BackupStatus[]; backups:BackupStatus[]; offsite: {domain:string; enabled:boolean; endpoint?:string; bucket?:string; region?:string}[]; schedules: Schedule[]; snapshots?: { id: string; time: string; automatic: boolean }[]; result?: string; domains: string[]; mailboxes: Mailbox[]; aliases: Alias[]; assignments?: {domain:string; owner:string|null; ownerId:number|null}[]; customers?: {id:number; name:string}[] };
type MailReply = MailData | { error: string } | null;
type SieveRule = { field: "from" | "to" | "subject"; op: "contains" | "is"; value: string; action: "folder" | "discard"; target: string };
type SieveVacation = { enabled: boolean; subject: string; message: string; days: number };
type SieveAntispam = { enabled: boolean; action: "junk" | "discard"; whitelist: string[]; blacklist: string[] };
type SieveData = { rules: SieveRule[]; vacation: SieveVacation; antispam: SieveAntispam; active: string; script_active: boolean; previous: string; scripts: string[] };
type SieveReply = MailData & { sieve?: SieveData };
type Antispam = { enabled: boolean; required_score: number; whitelist: string[]; blacklist: string[]; rewrite_subject: boolean };

function downloadCSV(name:string,csv:string) {
    const blob = new Blob([csv], {type:"text/csv;charset=utf-8"});
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = name.replace(/[^a-z0-9._-]/gi,"_") + ".csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function AuditHistory({audit,address,reload}:{audit:NoticeAudit[];address:string;reload:()=>Promise<NoticeAudit[]>}) {
  const [filters,setFilters] = useState(emptyFilters);
  const filtered = filterAudit(audit,filters);
  const [page,setPage] = useState(1);
  const [size,setSize] = useState(10);
  const pages = Math.max(1,Math.ceil(filtered.length / size));
  const current = Math.min(page,pages);
  const offset = (current - 1) * size;
  const field = (key:keyof typeof filters) => ({
    name:key, value:filters[key],
    onChange:(event:React.ChangeEvent<HTMLInputElement|HTMLSelectElement>) =>
      { setPage(1); setFilters({...filters,[key]:event.currentTarget.value}); }
  });
  const [exporting,setExporting] = useState(false);
  const [exportError,setExportError] = useState("");
  async function download() {
    setExporting(true);
    setExportError("");
    let fresh:NoticeAudit[];
    try {
      fresh = filterAudit(await reload(),filters);
      if (!fresh.length) {
        setExportError(t("Tidak ada aktivitas yang masih sesuai dengan filter."));
        return;
      }
    } catch {
      setExportError(t("Gagal memeriksa retensi. CSV tidak diunduh."));
      return;
    } finally {
      setExporting(false);
    }
    downloadCSV("audit-notifikasi-" + address,auditCSV(address,fresh));
  }
  return (
      <details>
        <summary style={{cursor:"pointer"}}>{t("Audit notifikasi email S3 (")}{audit.length})</summary>
        {exportError && <p role="alert">{t(exportError)}</p>}
        {!audit.length ? <p>{t("Belum ada tindakan manual.")}</p> :
          <>
          <div style={{display:"flex",flexWrap:"wrap",gap:8,alignItems:"end"}}>
            <label>{t("Tindakan")}<select {...field("action")}>
              <option value="">{t("Semua tindakan")}</option>
              {Object.entries(auditActions).map(([key,label]) => <option key={key} value={key}>{t(label)}</option>)}
            </select></label>
            <label>{t("Hasil")}<select {...field("result")}>
              <option value="">{t("Semua hasil")}</option>
              {Object.entries(auditResults).map(([key,label]) => <option key={key} value={key}>{t(label)}</option>)}
            </select></label>
            <label>{t("Akun")}<select {...field("actor")}>
              <option value="">{t("Semua akun")}</option>
              {[...new Set(audit.map(item => item.actor))].map(id => <option key={id} value={id}>#{id}</option>)}
            </select></label>
            <label>{t("Dari tanggal")}<input type="date" placeholder="2026-01-31" {...field("from")}/></label>
            <label>{t("Sampai tanggal")}<input type="date" placeholder="2026-01-31" {...field("to")}/></label>
            <label>{t("Penerima atau ID insiden")}<input type="search" placeholder={t("Cari penerima atau ID insiden")} {...field("query")}/></label>
            <button type="button" onClick={() => {setFilters(emptyFilters); setPage(1);}}>{t("Reset filter")}</button>
            <button type="button" disabled={exporting || !filtered.length} onClick={download}>{t("Ekspor CSV")}</button>
          </div>
          <p role="status">{filters.to && filters.from > filters.to ? t("Tanggal awal melebihi tanggal akhir.")
            : filtered.length + t(" dari ") + audit.length + t(" aktivitas · Tanggal lokal, CSV dalam UTC · Ekspor mencakup semua halaman hasil filter")}</p>
          <div style={{display:"flex",alignItems:"center",gap:8,flexWrap:"wrap"}}>
            <label>{t("Baris per halaman")}<select value={size} onChange={e => {setPage(1); setSize(Number(e.target.value));}}>
              {[5,10,25,50].map(n => <option key={n}>{n}</option>)}
            </select></label>
            <button type="button" disabled={current <= 1} onClick={() => setPage(current-1)}>{t("Sebelumnya")}</button>
            <span aria-live="polite">{filtered.length ? t("Halaman ") + current + t(" dari ") + pages : t("Tidak ada hasil")}</span>
            <button type="button" disabled={current >= pages} onClick={() => setPage(current+1)}>{t("Berikutnya")}</button>
          </div>
          <ol start={offset+1} aria-label={t("Audit notifikasi email S3")} style={{maxHeight:240,overflowY:"auto"}}>
            {filtered.slice(offset,offset+size).map(entry => <li key={entry.time + entry.incident}>
              <strong>{t(auditActions[entry.action])} · {t(auditResults[entry.result])}</strong><br/>
              {stamp(entry.time)} {t("· Akun #")}{entry.actor}<br/>
              {entry.recovered ? t("Backup pulih") : t("Batas retry tercapai")} · {entry.kind === "automatic" ? t("Otomatis") : t("Manual")} · {entry.recipient} {t("· Insiden")} {entry.incident.slice(0,8)}
            </li>)}
          </ol></>}
      </details>
  );
}

function BackupHistory({row, request, schedule, auditVersion}: {auditVersion:number;schedule?:Schedule; row:BackupStatus; request:(body?:object)=>Promise<MailReply>}) {
  const [open, toggle] = useState(false);
  const [audit, setAudit] = useState<NoticeAudit[]>([]);
  const [notices, setNotices] = useState<Notice[]>([]);
  const [sending, setSending] = useState(false);
  const [version, refresh] = useState(0);
  async function control(action:keyof typeof auditActions, token:string) {
    if (action === "cancel_notice" && !window.confirm(t("Batalkan retry email ini? Pesan ini tidak dapat dikirim ulang setelah dibatalkan."))) return;
    setSending(true);
    try {
      const reply = await request({action,address:row.address,token});
      if (!reply || "error" in reply || !reply.notices) throw Error();
      setAudit(reply.noticeAudit ?? []);
      setNotices(reply.notices);
    } catch {
      fail(t("Perubahan belum terkonfirmasi. Perbarui riwayat untuk memeriksa status."));
    } finally {
      setSending(false);
    }
  }
  const [items, setItems] = useState<BackupStatus[]>();
  const [error, fail] = useState("");
  useEffect(() => {
    if (!open) return;
    let active = true;
    fail("");
    request({action:"backup_history",address:row.address}).then(reply => {
      if (!active) return;
      if (!reply || "error" in reply || !reply.history) throw Error(t("Riwayat tidak tersedia."));
      setItems(reply.history);
      setAudit(reply.noticeAudit ?? []);
      setNotices(reply.notices ?? []);
    }).catch(() => { if (active) fail(t("Gagal memuat riwayat S3.")); });
    return () => {active = false;};
  }, [open, version, auditVersion, JSON.stringify(schedule?.noticeRetry), schedule?.auditRetention, schedule?.auditDays, row.address, row.time, row.cancelled, row.jobs?.length]);
  return <details onToggle={event => toggle(event.currentTarget.open)}>
    <summary style={{cursor:"pointer"}}>{t("Riwayat backup S3")}</summary>
    <button type="button" disabled={sending} onClick={() => refresh(n => n + 1)}>{t("Perbarui riwayat")}</button>
    {error ? <p role="alert">{t(error)}</p> : !items ? <p>{t("Memuat riwayat…")}</p> :
      <>
      <strong style={{display:"block"}}>{t("Riwayat pengiriman notifikasi S3")}</strong>
      <div aria-live="polite">
        {!notices.length ? <p>{t("Belum ada catatan pengiriman.")}</p> :
          <ol style={{maxHeight:240,overflowY:"auto"}}>{notices.map(item =>
            <li key={item.incident + String(item.recovered)}>
              {item.recovered ? t("Backup pulih") : t("Batas retry tercapai")} · {item.kind === "automatic" ? t("Otomatis") : t("Manual")} · {item.recipient}<br/>
              <strong>{({sent:t("Terkirim"),failed:t("Gagal kirim"),pending:t("Menunggu"),paused:t("Dijeda"),cancelled:t("Dibatalkan")})[item.status]}</strong>
              {" · "}{stamp(item.cancelledAt ?? item.sentAt ?? item.lastAttempt ?? item.time)} · {item.attempts ?? 0} {t("percobaan")}{" "}
              {item.status === "failed" && <div>
                {t("Retry otomatis")} {item.retries ?? 0}/{item.limit} · {item.nextRetry
                  ? t("Berikutnya ") + stamp(item.nextRetry)
                  : item.limit === 0 ? t("Nonaktif") : t("Batas tercapai")}
              </div>}
              {item.status === "paused" && <div>{t("Retry otomatis")} {item.retries ?? 0}/{item.limit} {t("· Menunggu dilanjutkan")}</div>}
              {item.token && <div>
                {item.status === "paused"
                  ? <button type="button" disabled={sending} onClick={() => control("resume_notice",item.token!)}>{t("Lanjutkan")}</button>
                  : <>
                    <button type="button" disabled={sending} onClick={() => control("resend_notice",item.token!)}>{t("Kirim ulang")}</button>{" "}
                    <button type="button" disabled={sending} onClick={() => control("pause_notice",item.token!)}>{t("Jeda")}</button>
                  </>}{" "}
                <button type="button" disabled={sending} onClick={() => control("cancel_notice",item.token!)}>{t("Batalkan retry email")}</button>
              </div>}
            </li>
          )}</ol>}
      </div>
      <AuditHistory audit={audit.slice(0,schedule?.auditRetention)} address={row.address} reload={async () => {
        const reply = await request({action:"backup_history",address:row.address});
        if (!reply || "error" in reply || !reply.noticeAudit) throw Error();
        setAudit(reply.noticeAudit);
        return reply.noticeAudit;
      }}/>
      <strong>{t("Percobaan backup S3")}</strong>
      <ol style={{maxHeight:240,overflowY:"auto"}}>{items.map(item =>
        <li key={item.time}>{stamp(item.time)} · {item.automatic ? t("Otomatis") : t("Manual")} · {item.cancelled && t("Retry dibatalkan · ")}{t("Percobaan")} {item.attempt ?? 1} · {item.error ? t("Gagal — ") + item.error : t("Berhasil · ") + item.snapshot?.slice(0,12)}</li>
      )}</ol></>}
  </details>;
}

function CleanupHistory({domain,request,version}: {
  domain:string; request:(body?:object)=>Promise<MailReply>; version:string;
}) {
  const [open,toggle] = useState(false);
  const [refresh,reload] = useState(0);
  const [rows,setRows] = useState<CleanupRecord[]>();
  const [limit,setLimit] = useState(25);
  const [days,setDays] = useState(0);
  const [saving,setSaving] = useState(false);
  const [message,setMessage] = useState("");
  const [page,setPage] = useState(1);
  const [size,setSize] = useState(10);
  const [error,setError] = useState(false);
  const [filters,setFilters] = useState(emptyCleanup);
  const [exporting,setExporting] = useState(false);
  const filtered = filterCleanups(rows ?? [],filters);
  const pages = Math.max(1,Math.ceil(filtered.length / size));
  const current = Math.min(page,pages);
  const offset = (current-1)*size;
  const field = (key:keyof typeof filters) => ({
    name:key, value:filters[key], disabled:exporting,
    onChange:(e:React.ChangeEvent<HTMLInputElement|HTMLSelectElement>) =>
      {setPage(1); setFilters({...filters,[key]:e.currentTarget.value});}
  });
  const [preview,setPreview] = useState<CleanupPreview>();
  function resetPreview() { setPreview(undefined); setMessage(""); }
  async function readPreview(form:HTMLFormElement, mode:"all"|"page"|"pageSelected"|"pageUnselected"|"selected"|"unselected"|"review"|"unchecked") {
    if (!preview?.matched || !preview.pages || !form.reportValidity()) return;
    const reviewing = mode === "review" || mode === "unchecked";
    const included = mode === "pageSelected" ? selectedOnPage :
      mode === "pageUnselected" ? unselectedOnPage :
      mode === "page" ? new Set(pagePositions) : mode === "selected" ? picked : undefined;
    const expected = included ? included.size :
      mode === "unselected" ? preview.matched - picked.size : preview.matched;
    if (expected <= 0 || (mode !== "all" && !preview.pickToken)) return;
    const fields = new FormData(form);
    const query = {action:"preview_cleanup_history",domain,token:preview.token,
      mailbox:preview.mailbox,reason:preview.reason,
      limit:Number(fields.get("limit")),days:Number(fields.get("days"))};
    setExporting(true);
    try {
      const rows = new Map<number,CleanupDetail>();
      let seen = 0;
      for (let page=1;page<=preview.pages;page++) {
        const reply = await request({...query,page});
        if (!reply || "error" in reply) throw Error();
        const part = reply.preview;
        if (!part?.details || part.token !== preview.token || part.page !== page ||
            part.pages !== preview.pages || part.remove !== preview.remove ||
            part.mailbox !== preview.mailbox || part.reason !== preview.reason || part.matched !== preview.matched) throw Error();
        if (part.first !== seen+1 || (mode !== "all" && part.pickToken !== preview.pickToken)) throw Error();
        for (const detail of part.details) {
          seen++;
          if (included && !included.has(seen)) continue;
          if (mode === "unselected" && picked.has(seen)) continue;
          rows.set(seen,detail);
        }
      }
      if (seen !== preview.matched || rows.size !== expected) throw Error();
      if (reviewing) {
        setPreview(current=>current === preview ? {...preview,review:{unchecked:mode === "unchecked",page:1,records:rows}} : current);
        return;
      }
      const scope = mode === "pageSelected" ? "pilihan-halaman-"+currentPage+"-" :
        mode === "pageUnselected" ? "belum-dicentang-halaman-"+currentPage+"-" :
        mode === "page" ? "halaman-"+currentPage+"-" :
        mode === "selected" ? "pilihan-" : mode === "unselected" ? "belum-dicentang-" : "";
      downloadCSV("pratinjau-pembersihan-"+scope+domain,previewCSV([...rows.values()]));
    } catch {
      setPreview(undefined);
      setMessage(reviewing ? t("Rincian tidak dapat ditampilkan. Buat pratinjau baru.") : t("CSV tidak diunduh. Buat pratinjau baru untuk memeriksa data terkini."));
    } finally { setExporting(false); }
  }
  async function cleanHistory(form:HTMLFormElement, execute:boolean, page?:number,
    mailbox=preview?.mailbox, reason:string|undefined=preview?.reason) {
    if (!form.reportValidity()) return;
    const fields = new FormData(form);
    const picks = execute ? preview?.picks : undefined;
    const filtered = execute && !picks?.length && !!(preview?.mailbox || preview?.reason);
    const count = picks?.length || (filtered ? preview?.matched : preview?.remove);
    if (execute) {
      if (!count || (filtered && !preview?.selectionToken) || (picks?.length && !preview?.pickToken)) return;
      const scope = picks?.length ? t("Hanya catatan yang dicentang di semua halaman: ") +
        (preview?.mailbox || t("Semua mailbox")) + " · " + (preview?.reason ? t(cleanupReasons[preview.reason]) : t("Semua alasan")) + ". " :
        filtered ? t("Hanya hasil filter di semua halaman (") + (preview?.mailbox || t("Semua mailbox")) +
        " · " + (preview?.reason ? t(cleanupReasons[preview.reason]) : t("Semua alasan")) + "). " : "";
      if (!window.confirm(t("Hapus permanen ") + count + t(" catatan riwayat pembersihan di ") +
          domain + "? " + scope + t("Audit notifikasi dan retensi tersimpan tidak berubah."))) return;
    }
    if (!page) resetPreview();
    setSaving(true);
    try {
      const reply = await request({action:execute ? "clean_cleanup_history" : "preview_cleanup_history",
        domain,limit:Number(fields.get("limit")),days:Number(fields.get("days")),
        ...(picks?.length ? {picks,mailbox,reason} : filtered ? {filtered:true,mailbox,reason} : page ? {mailbox,reason} : {}),
        confirm:execute,page,token:picks?.length ? preview?.pickToken : filtered ? preview?.selectionToken : execute || page ? preview?.token : undefined});
      if (!reply || "error" in reply) throw Error();
      if (!execute && reply.preview?.details && reply.preview.page === (page ?? 1) &&
          (!page || reply.preview.token === preview?.token)) {
        const same = page && reply.preview.pickToken === preview?.pickToken;
        setPreview({...reply.preview,picks:same ? preview?.picks : []});
      }
      else if (execute && reply.removed && reply.removed === count) {
        setMessage(reply.removed + t(" catatan riwayat dihapus. Retensi tersimpan tidak berubah."));
        form.reset();
        setPage(1);
        reload(n => n+1);
      } else throw Error();
    } catch {
      setPreview(undefined);
      setMessage(t("Permintaan belum terkonfirmasi. Buat pratinjau baru untuk memeriksa data terkini."));
    } finally { setSaving(false); }
  }
  async function saveLimit(event:React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = Number(new FormData(event.currentTarget).get("limit"));
    const age = Number(new FormData(event.currentTarget).get("days"));
    const reduce = value < limit || (age > 0 && (!days || age < days));
    if (reduce && !window.confirm(t("Hapus permanen riwayat pembersihan di luar ") + value +
      t(" catatan terbaru per mailbox di ") + domain + (age ? t(" atau berumur minimal ") + age + t(" hari") : "") + t("? Audit notifikasi tetap tersimpan."))) return;
    setSaving(true);
    resetPreview();
    try {
      const reply = await request({action:"cleanup_retention",domain,limit:value,days:age,confirm:reduce});
      if (!reply || "error" in reply || !reply.cleanups || reply.cleanupLimit !== value || reply.cleanupDays !== age) throw Error();
      setLimit(value);
      setDays(age);
      setRows(reply.cleanups);
      setPage(1);
      setMessage(t("Retensi riwayat pembersihan tersimpan."));
    } catch {
      setMessage(t("Penyimpanan belum terkonfirmasi. Perbarui riwayat pembersihan."));
    } finally { setSaving(false); }
  }
  async function load() {
    const reply = await request({action:"audit_cleanup_history",domain});
    if (!reply || "error" in reply || !reply.cleanups || !reply.cleanupLimit) throw Error();
    return {items:reply.cleanups,limit:reply.cleanupLimit,days:reply.cleanupDays ?? 0};
  }
  async function download() {
    setExporting(true);
    try {
      const {items:fresh,limit,days} = await load();
      setDays(days);
      setLimit(limit);
      setRows(fresh);
      const matches = filterCleanups(fresh,filters);
      if (matches.length) downloadCSV("pembersihan-audit-" + domain,cleanupCSV(matches));
    } catch {
      setError(true);
    } finally {
      setExporting(false);
    }
  }
  useEffect(() => {
    if (!open) return;
    let active = true;
    setError(false);
    setRows(undefined);
    setPreview(undefined);
    load().then(({items,limit,days}) => {
      if (active) {setRows(items); setLimit(limit); setDays(days); }
    }).catch(() => { if (active) setError(true); });
    return () => {active = false;};
  }, [domain,open,refresh,version]);
  const review = preview?.review;
  const reviewSize = 20;
  const picked = new Set(preview?.picks);
  const positions = review ? [...review.records.keys()].filter(n=>picked.has(n) !== review.unchecked) : [];
  const detailPages = review ? Math.ceil(positions.length/reviewSize) : preview?.pages ?? 1;
  const currentPage = review ? Math.min(review.page,detailPages) : preview?.page ?? 1;
  const visible = review
    ? positions.slice((currentPage-1)*reviewSize,currentPage*reviewSize).map(position=>({position,r:review.records.get(position)!}))
    : preview?.details?.map((r,i)=>({position:(preview.first ?? 1)+i,r})) ?? [];
  const pagePositions = visible.map(item=>item.position);
  function updatePicks(picks:number[]) {
    if (!preview) return;
    const remaining = review?.unchecked ? (preview.matched ?? 0)-picks.length : picks.length;
    setPreview({...preview,picks,review:remaining ? review : undefined});
  }
  function invertPicks() {
    if (!preview?.matched || !preview.pickToken) return;
    const next:number[] = [];
    for (let position=1;position<=preview.matched;position++) {
      if (!picked.has(position)) next.push(position);
    }
    updatePicks(next);
  }
  function changePage(form:HTMLFormElement,page:number) {
    if (preview && review) setPreview({...preview,review:{...review,page}});
    else cleanHistory(form,false,page);
  }
  const otherPicks = preview?.picks?.filter(n=>!pagePositions.includes(n)) ?? [];
  const selectedOnPage = new Set(pagePositions.filter(n=>picked.has(n)));
  const unselectedOnPage = new Set(pagePositions.filter(n=>!picked.has(n)));
  const pickedHere = selectedOnPage.size;
  return <details onToggle={e => toggle(e.currentTarget.open)}>
    <summary style={{cursor:"pointer"}}>{t("Riwayat pembersihan audit ·")} {domain}</summary>
    <button type="button" disabled={exporting || saving} onClick={() => reload(n => n+1)}>{t("Perbarui riwayat pembersihan")}</button>
    {rows && !error && <form aria-label={t("Retensi pembersihan ") + domain} onChange={resetPreview} onSubmit={saveLimit}>
      <label>{t("Catatan pembersihan per mailbox")}
        <input key={limit} name="limit" type="number" placeholder="100" required min={1} max={100} defaultValue={limit} disabled={saving || exporting}/>
      </label>
      <label>{t("Umur riwayat pembersihan (hari)")}
        <input key={days} name="days" type="number" placeholder="30" required min={0} max={365} defaultValue={days} disabled={saving || exporting}/>
      </label>
      <p>{t("Isi 0 untuk menonaktifkan batas umur. Timer memeriksa riwayat setiap menit saat layanan berjalan. Satu hari dihitung 24 jam.")}</p>
      <button disabled={saving || exporting}>{t("Simpan retensi pembersihan")}</button>
      <button type="button" disabled={saving || exporting} onClick={e => cleanHistory(e.currentTarget.form!,false)}>{t("Pratinjau pembersihan riwayat")}</button>
      {preview && <div>
        <p>{domain} {t("· Maksimal")} {preview.limit} {t("catatan per mailbox ·")} {preview.days ? preview.days + t(" hari") : t("Tanpa batas umur")}{t(". Ringkasan sebelum filter.")}</p>
        <ul style={{maxHeight:180,overflowY:"auto"}}>{preview.rows.map(item =>
          <li key={item.address}>{item.address} · {item.total} {t("catatan ·")} {item.remove} {t("akan dihapus ·")} {item.keep} {t("tersisa")}</li>)}</ul>
        {!!preview.remove && preview.details && <div role="region" aria-label={t("Rincian penghapusan")} onChange={e=>e.stopPropagation()}>
          <label>{t("Mailbox pratinjau")}<select disabled={saving || exporting} value={preview.mailbox}
            onChange={e=>cleanHistory(e.currentTarget.form!,false,1,e.currentTarget.value,preview.reason)}>
            <option value="">{t("Semua mailbox")}</option>
            {preview.rows.filter(r=>r.remove).map(r=><option key={r.address} value={r.address}>{r.address}</option>)}
          </select></label>
          <label>{t("Alasan penghapusan")}<select disabled={saving || exporting} value={preview.reason}
            onChange={e=>cleanHistory(e.currentTarget.form!,false,1,preview.mailbox,e.currentTarget.value)}>
            <option value="">{t("Semua alasan")}</option>
            {Object.entries(cleanupReasons).map(([key,label])=><option key={key} value={key}>{t(label)}</option>)}
          </select></label>
          <button type="button" disabled={saving || exporting || (!preview.mailbox && !preview.reason)}
            onClick={e=>cleanHistory(e.currentTarget.form!,false,1,"","")}>{t("Reset filter pratinjau")}</button>
          <p aria-live="polite">{preview.matched} {t("dari")} {preview.remove} {t("catatan cocok.")} {preview.picks?.length || 0} {t("dipilih di semua halaman.")}</p>
          <p>{t("Centang catatan di satu atau beberapa halaman untuk mengekspor atau menghapus pilihan Anda. Mengubah filter akan mengosongkan pilihan.")}</p>
          <button type="button" disabled={saving || exporting || (!review && !preview.picks?.length)}
            onClick={e=>review ? setPreview({...preview,review:undefined}) : readPreview(e.currentTarget.form!,"review")}>
            {review ? t("Kembali ke semua hasil") : t("Tampilkan hanya catatan yang dicentang")}
          </button>
          {!review && <button type="button" disabled={saving || exporting || !preview.pickToken || !preview.matched || picked.size === preview.matched}
            onClick={e=>readPreview(e.currentTarget.form!,"unchecked")}>
            {t("Tampilkan hanya catatan yang belum dicentang")}
          </button>}
          {review?.unchecked && <p aria-live="polite">{positions.length} {t("catatan belum dicentang. Catatan yang Anda centang langsung keluar dari tampilan ini. Ekspor CSV pilihan tetap memuat catatan yang dicentang.")}</p>}
          {review && !review.unchecked && <p>{t("Hanya catatan yang dicentang. Nomor mengikuti urutan hasil filter. Gunakan Ekspor CSV pilihan untuk mengunduh semua centang.")}</p>}
          {!review && <button type="button" disabled={saving || exporting || !preview.pickToken || !preview.matched || preview.picks?.length === preview.matched}
            onClick={()=>setPreview({...preview,picks:Array.from({length:preview.matched ?? 0},(_,i)=>i+1)})}>
            {t("Pilih semua hasil filter di semua halaman (")}{preview.matched})
          </button>}
          <button type="button" disabled={saving || exporting || !preview.pickToken || !preview.matched}
            onClick={invertPicks}>{t("Balikkan pilihan di semua halaman hasil filter")}</button>
          {!!pagePositions.length && <>
            <button type="button" disabled={saving || exporting || !preview.pickToken || pickedHere === pagePositions.length}
              onClick={()=>updatePicks([...otherPicks,...pagePositions])}>{t("Pilih semua di halaman ini")}</button>
            <button type="button" disabled={saving || exporting || !preview.pickToken}
              onClick={()=>updatePicks([...otherPicks,...unselectedOnPage])}>
              {t("Balikkan pilihan di halaman ini")}
            </button>
            <button type="button" disabled={saving || exporting || !preview.pickToken || !pickedHere}
              onClick={()=>updatePicks(otherPicks)}>{t("Batalkan pilihan di halaman ini")}</button>
          </>}
          {!!preview.picks?.length && <button type="button" disabled={saving || exporting}
            onClick={()=>updatePicks([])}>{t("Kosongkan pilihan di semua halaman")}</button>}
          {!preview.matched && <p>{t("Tidak ada catatan yang cocok.")}</p>}
          <ol start={preview.first} aria-label={t("Catatan yang akan dihapus")} style={{maxHeight:260,overflowY:"auto"}} key={JSON.stringify([!!review,currentPage,preview.mailbox,preview.reason])}>
            {visible.map(({r,position}) => {
              const picks = preview.picks ?? [];
              return <li key={position} value={position}>
              <label><input type="checkbox" data-no-draft disabled={saving || exporting || !preview.pickToken}
                aria-label={t("Pilih catatan ")+position+" "+r.address}
                checked={picks.includes(position)} onChange={e=>updatePicks(
                  e.currentTarget.checked ? [...picks,position] : picks.filter(n=>n!==position))}/>
              <strong>{r.address} · {t(cleanupReasons[r.reason])}</strong></label><br/>
              <time dateTime={r.time}>{stamp(r.time)}</time> · {t(cleanupSources[r.source])} · {r.actor != null ? t("Akun #") + r.actor : t("Sistem")}<br/>
              {t("Audit saat itu ·")} {r.before} {t("awal ·")} {r.removed} {t("dihapus ·")} {r.remaining} {t("tersisa · Batas")} {r.limit} {t("aktivitas ·")} {r.days ? r.days + t(" hari") : t("Tanpa batas umur")}
            </li>})}
          </ol>
          {detailPages > 1 && <div>
            <button type="button" disabled={saving || exporting || currentPage === 1}
              onClick={e => changePage(e.currentTarget.form!,currentPage-1)}>{t("Rincian sebelumnya")}</button>
            <span aria-live="polite"> {t("Halaman")} {currentPage} {t("dari")} {detailPages} </span>
            <button type="button" disabled={saving || exporting || currentPage === detailPages}
              onClick={e => changePage(e.currentTarget.form!,currentPage+1)}>{t("Rincian berikutnya")}</button>
          </div>}
        </div>}
        <button type="button" disabled={saving || exporting || !preview.pickToken || !pagePositions.length}
          onClick={e => readPreview(e.currentTarget.form!,"page")}>
          {t("Ekspor CSV halaman ini (")}{pagePositions.length})
        </button>
        <button type="button" disabled={saving || exporting || !preview.pickToken || !pickedHere}
          onClick={e => readPreview(e.currentTarget.form!,"pageSelected")}>
          {t("Ekspor CSV dicentang di halaman ini (")}{pickedHere})
        </button>
        <button type="button" disabled={saving || exporting || !preview.pickToken || !unselectedOnPage.size}
          onClick={e => readPreview(e.currentTarget.form!,"pageUnselected")}>
          {t("Ekspor CSV belum dicentang di halaman ini (")}{unselectedOnPage.size})
        </button>
        <button type="button" disabled={saving || exporting || !preview.matched} onClick={e => readPreview(e.currentTarget.form!,"all")}>
          {preview.mailbox || preview.reason ? t("Ekspor CSV hasil filter") : t("Ekspor CSV seluruh pratinjau")}
        </button>
        {!!preview.picks?.length && <button type="button" disabled={saving || exporting || !preview.pickToken}
          onClick={e => readPreview(e.currentTarget.form!,"selected")}>
          {t("Ekspor CSV pilihan (")}{preview.picks.length})
        </button>}
        <button type="button" disabled={saving || exporting || !preview.pickToken || !preview.matched || picked.size >= preview.matched}
          onClick={e => readPreview(e.currentTarget.form!,"unselected")}>
          {t("Ekspor CSV belum dicentang (")}{(preview.matched ?? 0)-picked.size})
        </button>
        {preview.picks?.length ?
        <button type="button" disabled={saving || exporting || !preview.pickToken} onClick={e => cleanHistory(e.currentTarget.form!,true)}>
          {t("Bersihkan pilihan (")}{preview.picks.length})
        </button> : preview.mailbox || preview.reason ?
        <button type="button" disabled={saving || exporting || !preview.matched || !preview.selectionToken} onClick={e => cleanHistory(e.currentTarget.form!,true)}>
          {t("Bersihkan hasil filter (")}{preview.matched})
        </button> :
        <button type="button" disabled={saving || exporting || !preview.remove} onClick={e => cleanHistory(e.currentTarget.form!,true)}>
          {t("Bersihkan riwayat sekarang (")}{preview.remove})
        </button>}
        {!preview.remove && <p>{t("Tidak ada catatan riwayat yang perlu dihapus.")}</p>}
      </div>}
      <p>{t("Daftar domain memuat maksimal")} {limit} {t("catatan terbaru. Ekspor mencakup semua halaman hasil filter.")}</p>
      {message && <p role="status">{message}</p>}
    </form>}
    {error ? <p role="alert">{t("Riwayat pembersihan tidak tersedia.")}</p> :
      !rows ? <p>{t("Memuat riwayat…")}</p> :
      !rows.length ? <p>{t("Belum ada aktivitas audit yang dihapus.")}</p> : <>
        <div style={{display:"flex",flexWrap:"wrap",alignItems:"end",gap:8}}>
          <label>{t("Sumber")}<select {...field("source")}>
            <option value="">{t("Semua sumber")}</option>
            {Object.entries(cleanupSources).map(([key,label]) => <option key={key} value={key}>{t(label)}</option>)}
          </select></label>
          <label>{t("Pelaku")}<select {...field("actor")}>
            <option value="">{t("Semua pelaku")}</option>
            <option value="system">{t("Sistem")}</option>
            {[...new Set(rows.map(r=>r.actor))].map(id => id !== null && <option key={id} value={id}>{t("Akun #")}{id}</option>)}
          </select></label>
          <label>{t("Cari mailbox")}<input type="search" placeholder={t("Cari mailbox")} {...field("mailbox")}/></label>
          <label>{t("Dari tanggal")}<input type="date" placeholder="2026-01-31" {...field("from")}/></label>
          <label>{t("Sampai tanggal")}<input type="date" placeholder="2026-01-31" {...field("to")}/></label>
          <button type="button" disabled={exporting || saving} onClick={() => {setPage(1);setFilters(emptyCleanup);}}>{t("Reset filter pembersihan")}</button>
          <button type="button" disabled={exporting || saving || !filtered.length} onClick={download}>{t("Ekspor CSV pembersihan")}</button>
        </div>
        <p role="status">{filters.to && filters.from > filters.to ? t("Tanggal awal melebihi tanggal akhir.") :
          filtered.length + t(" dari ") + rows.length + t(" catatan · ") + filtered.reduce((sum,r) => sum+r.removed,0) +
          t(" aktivitas dihapus · Tanggal lokal, CSV dalam UTC")}</p>
        <div style={{display:"flex",flexWrap:"wrap",alignItems:"center",gap:8}}>
          <label>{t("Baris pembersihan per halaman")}<select value={size} onChange={event => {setSize(Number(event.target.value));setPage(1);}}>
            {[5,10,25,50].map(n => <option key={n}>{n}</option>)}
          </select></label>
          <button type="button" disabled={current===1} onClick={() => setPage(current-1)}>{t("Sebelumnya")}</button>
          <span aria-live="polite">{filtered.length ? t("Halaman ") + current + t(" dari ") + pages : t("Tidak ada hasil")}</span>
          <button type="button" disabled={current===pages} onClick={() => setPage(current+1)}>{t("Berikutnya")}</button>
        </div>
        <ol start={offset+1} aria-label={t("Riwayat pembersihan ") + domain} style={{maxHeight:280,overflowY:"auto"}}>
          {filtered.slice(offset,offset+size).map((r,i) => <li key={r.time + r.address + i}>
            <strong>{t(cleanupSources[r.source])} · {r.removed} {t("dihapus ·")} {r.remaining} {t("tersisa")}</strong><br/>
            {stamp(r.time)} · {r.actor ? t("Akun #") + r.actor : t("Sistem")} · {r.address}<br/>
            {r.before} {t("sebelum pembersihan · Batas")} {r.limit} {t("aktivitas ·")} {r.days ? r.days + t(" hari") : t("Tanpa batas umur")}
          </li>)}
        </ol>
      </>}
  </details>;
}

function AuditCleanup({domain,auditRetention,auditDays,request,save,cleaned}: {
  domain:string; auditRetention:number; auditDays:number; request:(body?:object)=>Promise<MailReply>;
  save:(data:{action:string;domain:string;limit:number;days:number;confirm:boolean})=>void; cleaned:()=>void;
}) {
  const [preview,setPreview] = useState<CleanupPreview>();
  const [busy,setBusy] = useState(false);
  const [message,setMessage] = useState("");
  function reset() { setPreview(undefined); setMessage(""); }
  async function run(form:HTMLFormElement, execute:boolean) {
    if (!form.reportValidity()) return;
    const fields = new FormData(form);
    const limit = Number(fields.get("limit")), days = Number(fields.get("days"));
    if (execute && (!preview?.remove || !window.confirm(t("Hapus permanen ") + preview.remove +
        t(" aktivitas audit di ") + domain + t("? Pengaturan retensi tersimpan tidak berubah.")))) return;
    reset();
    setBusy(true);
    try {
      const reply = await request({action:execute ? "clean_audit" : "preview_audit_cleanup",
        domain,limit,days,confirm:execute,token:execute ? preview?.token : undefined});
      if (!reply || "error" in reply) throw Error();
      if (execute && reply.removed === preview?.remove && reply.removed) {
        cleaned();
        setMessage(reply.removed + t(" aktivitas dihapus. Retensi tersimpan tidak berubah."));
      } else if (!execute && reply.preview) setPreview(reply.preview);
      else throw Error();
    } catch {
      setMessage(t("Permintaan belum terkonfirmasi. Buat pratinjau baru untuk memeriksa data terkini."));
    } finally { setBusy(false); }
  }
  return (
    <form onChange={reset} aria-label={t("Retensi audit ") + domain} onSubmit={event => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      const limit = Number(fields.get("limit"));
      const days = Number(fields.get("days"));
      const reduce = limit < auditRetention || (days > 0 && (!auditDays || days < auditDays));
      if (reduce && !window.confirm(t("Simpan maksimal ") + limit + t(" aktivitas per mailbox di ") + domain +
          (days ? t(" dengan umur kurang dari ") + days + t(" hari") : "") + t("? Catatan di luar batas dihapus permanen."))) return;
      reset();
      save({action:"audit_retention",domain,limit,days,confirm:reduce});
    }}>
      <label>{domain} {t("· Aktivitas per mailbox")}
        <input disabled={busy} type="number" placeholder="100" required min={1} max={100} name="limit" defaultValue={auditRetention}/>
      </label>
      <label>{t("Umur maksimum (hari)")}
        <input disabled={busy} type="number" placeholder="30" required min={0} max={365} name="days" defaultValue={auditDays}/>
      </label>
      <button disabled={busy}>{t("Simpan retensi audit")}</button>
      <button disabled={busy} type="button" onClick={e => run(e.currentTarget.form!,false)}>{t("Pratinjau pembersihan")}</button>
      {preview && <div>
        <p>{t("Pratinjau")} {domain} {t("· Maksimal")} {preview.limit} {t("aktivitas per mailbox ·")} {preview.days ? preview.days + t(" hari") : t("Tanpa batas umur")}</p>
        <ul style={{maxHeight:180,overflowY:"auto"}}>{preview.rows.map(item =>
          <li key={item.address}>{item.address} · {item.total} {t("aktivitas ·")} {item.remove} {t("akan dihapus ·")} {item.keep} {t("tersisa")}</li>)}</ul>
        <button type="button" disabled={busy || !preview.remove} onClick={e => run(e.currentTarget.form!,true)}>
          {t("Bersihkan sekarang (")}{preview.remove})
        </button>
        {!preview.remove && <p>{t("Tidak ada aktivitas yang perlu dihapus.")}</p>}
      </div>}
      {message && <p role="status">{message}</p>}
    </form>
  );
}

function SieveFilters({ address, request }: { address: string; request: (body?: object) => Promise<MailReply> }) {
  const [data, setData] = useState<SieveData>();
  const [rules, setRules] = useState<SieveRule[]>([]);
  const [vacation, setVacation] = useState<SieveVacation>({ enabled: false, subject: "", message: "", days: 7 });
  const [spamEnabled, setSpamEnabled] = useState(false);
  const [spamAction, setSpamAction] = useState<"junk" | "discard">("junk");
  const [spamWhitelist, setSpamWhitelist] = useState("");
  const [spamBlacklist, setSpamBlacklist] = useState("");
  const [field, setField] = useState<SieveRule["field"]>("subject");
  const [op, setOp] = useState<SieveRule["op"]>("contains");
  const [value, setValue] = useState("");
  const [action, setAction] = useState<SieveRule["action"]>("folder");
  const [target, setTarget] = useState("");
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  const [status, notify] = useState("");

  function accept(reply: MailReply) {
    if (!reply) throw Error(t("Sesi panel berakhir."));
    if ("error" in reply) throw Error(reply.error);
    const sieve = (reply as SieveReply).sieve;
    if (!sieve || !sieve.antispam || typeof sieve.antispam.enabled !== "boolean"
      || !["junk", "discard"].includes(sieve.antispam.action)
      || !Array.isArray(sieve.antispam.whitelist) || !Array.isArray(sieve.antispam.blacklist)) throw Error(t("Respons filter tidak valid."));
    setData(sieve);
    setRules(sieve.rules);
    setVacation(sieve.vacation);
    setSpamEnabled(sieve.antispam.enabled);
    setSpamAction(sieve.antispam.action);
    setSpamWhitelist(sieve.antispam.whitelist.join("\n"));
    setSpamBlacklist(sieve.antispam.blacklist.join("\n"));
  }
  async function load() {
    wait(true);
    fail("");
    try {
      accept(await request({ action: "sieve_get", address }));
    } catch (reason) {
      fail((reason as Error).message);
    } finally {
      wait(false);
    }
  }
  async function save(nextRules: SieveRule[] = rules, nextVacation: SieveVacation = vacation, clear = false) {
    wait(true);
    fail("");
    notify("");
    const splitLines = (text: string) => text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    const antispam = { enabled: spamEnabled, action: spamAction, whitelist: splitLines(spamWhitelist), blacklist: splitLines(spamBlacklist) };
    try {
      const reply = await request({ action: "sieve_save", address, rules: nextRules, vacation: nextVacation, antispam });
      accept(reply);
      if (clear) notify(t("Filter panel dikosongkan."));
      else notify(t("Filter email tersimpan."));
    } catch (reason) {
      fail((reason as Error).message);
    } finally {
      wait(false);
    }
  }
  useEffect(() => { void load(); }, [address]);

  function fieldName(item: SieveRule["field"]) {
    return item === "from" ? t("Dari") : item === "to" ? t("Kepada") : t("Subjek");
  }
  function actionName(item: SieveRule["action"]) {
    return item === "folder" ? t("Pindahkan ke folder") : t("Buang");
  }
  const clean = () => { fail(""); notify(""); };
  const validNew = value.trim() !== "" && (action === "discard" || target.trim() !== "");

  return (
    <section className="file-transfer" aria-label={t("Filter email")}>
      <h4>{t("Filter dan balasan otomatis")} · {address}</h4>
      <p>{t("Filter diproses berurutan dan berhenti pada aturan pertama yang cocok. Maksimal 20 aturan. Menyimpan filter mengaktifkan script Sieve hera-panel; script Sieve lain (misalnya dari Roundcube) tetap tersimpan tetapi tidak aktif sampai filter panel dikosongkan.")}</p>
      <p>{t("Aturan dapat memindahkan pesan ke folder atau membuangnya. Penerusan ke alamat lain belum tersedia karena kebijakan Sieve pilot menonaktifkan aksi redirect dan pengiriman keluar.")}</p>
      {!data && !busy && !error && <button type="button" onClick={() => { void load(); }}>{t("Muat filter")}</button>}
      {busy && <p role="status">{t("Memproses filter email…")}</p>}
      {error && <p role="alert">{t(error)}</p>}
      {status && <p role="status">{t(status)}</p>}
      {data && (
        <>
          <p>{data.script_active ? t("Script Sieve panel aktif.") : data.active ? t("Script Sieve aktif:") + " " + data.active : t("Belum ada script Sieve aktif.")}</p>
          {data.script_active && data.previous && <p>{t("Script sebelumnya:")} {data.previous} {t("akan dipulihkan saat filter dikosongkan.")}</p>}
          {!rules.length && <p>{t("Belum ada aturan filter.")}</p>}
          {rules.map((rule, index) => (
            <div className="fileline" key={index}>
              <span><b>{fieldName(rule.field)}</b> {rule.op === "is" ? t("sama dengan") : t("mengandung")} “{rule.value}” · {actionName(rule.action)}{rule.action === "discard" ? "" : " " + rule.target}</span>
              <button type="button" disabled={busy} onClick={() => { setRules(rules.filter((_, i) => i !== index)); clean(); }}>{t("Hapus")}</button>
            </div>
          ))}
          <div className="row">
            <label>{t("Header email")}
              <select value={field} onChange={(event) => { setField(event.target.value as SieveRule["field"]); clean(); }}>
                <option value="subject">{t("Subjek")}</option>
                <option value="from">{t("Dari")}</option>
                <option value="to">{t("Kepada")}</option>
              </select>
            </label>
            <label>{t("Kondisi")}
              <select value={op} onChange={(event) => { setOp(event.target.value as SieveRule["op"]); clean(); }}>
                <option value="contains">{t("Mengandung")}</option>
                <option value="is">{t("Sama dengan")}</option>
              </select>
            </label>
            <label>{t("Nilai")}
              <input value={value} maxLength={120} placeholder={t("promo")} onChange={(event) => { setValue(event.target.value); clean(); }} />
            </label>
            <label>{t("Tindakan")}
              <select value={action} onChange={(event) => { setAction(event.target.value as SieveRule["action"]); clean(); }}>
                <option value="folder">{t("Pindahkan ke folder")}</option>
                <option value="discard">{t("Buang")}</option>
              </select>
            </label>
            {action === "folder" && <label>{t("Tujuan")}
              <input value={target} maxLength={64} placeholder={t("Promo")} onChange={(event) => { setTarget(event.target.value); clean(); }} />
            </label>}
            <button type="button" disabled={busy || !validNew || rules.length >= 20} onClick={() => {
              setRules([...rules, { field, op, value: value.trim(), action, target: action === "discard" ? "" : target.trim() }]);
              setValue(""); setTarget(""); clean();
            }}>{t("Tambah aturan")}</button>
          </div>
          <h4>{t("Penyaringan spam mailbox")}</h4>
          <label><input type="checkbox" checked={spamEnabled} onChange={(event) => { setSpamEnabled(event.target.checked); clean(); }} /> {t("Aktifkan pemindahan spam berdasarkan header X-Spam-Flag")}</label>
          <label>{t("Tindakan spam")}
            <select value={spamAction} onChange={(event) => { setSpamAction(event.target.value as "junk" | "discard"); clean(); }}>
              <option value="junk">{t("Pindahkan ke Junk")}</option>
              <option value="discard">{t("Buang")}</option>
            </select>
          </label>
          <label>{t("Daftar putih spam mailbox")}
            <textarea rows={2} value={spamWhitelist} placeholder={t("Satu alamat atau pola per baris")} onChange={(event) => { setSpamWhitelist(event.target.value); clean(); }} />
          </label>
          <label>{t("Daftar hitam spam mailbox")}
            <textarea rows={2} value={spamBlacklist} placeholder={t("Satu alamat atau pola per baris")} onChange={(event) => { setSpamBlacklist(event.target.value); clean(); }} />
          </label>
          <p>{t("Satu alamat atau pola *@domain per baris. Daftar putih mengabaikan header X-Spam-Flag; daftar hitam selalu memakai tindakan spam. Maksimal 50 alamat per daftar.")}</p>
          <h4>{t("Balasan otomatis")}</h4>
          <p>{t("Sieve mengirim balasan paling cepat sesuai interval hari yang dipilih untuk setiap pengirim. Balasan otomatis berhenti setelah aturan filter yang cocok dengan tindakan berhenti.")}</p>
          <label><input type="checkbox" checked={vacation.enabled} onChange={(event) => { setVacation({ ...vacation, enabled: event.target.checked }); clean(); }} /> {t("Aktifkan balasan otomatis")}</label>
          <label>{t("Subjek balasan")}
            <input value={vacation.subject} placeholder={t("Subjek balasan, misalnya sedang cuti")} maxLength={120} onChange={(event) => { setVacation({ ...vacation, subject: event.target.value }); clean(); }} />
          </label>
          <label>{t("Pesan balasan")}
            <textarea rows={3} value={vacation.message} placeholder={t("Tulis pesan balasan otomatis")} maxLength={1000} onChange={(event) => { setVacation({ ...vacation, message: event.target.value }); clean(); }} />
          </label>
          <label>{t("Ulangi setelah (hari)")}
            <input type="number" min={1} max={30} value={vacation.days} placeholder="7" onChange={(event) => { setVacation({ ...vacation, days: Number(event.target.value) }); clean(); }} />
          </label>
          <div className="row">
            <button type="button" className="primary" disabled={busy} onClick={() => { void save(); }}>{t("Simpan filter")}</button>
            <button type="button" disabled={busy} onClick={() => { void save([], { enabled: false, subject: "", message: "", days: 7 }, true); }}>{t("Kosongkan filter")}</button>
          </div>
        </>
      )}
    </section>
  );
}

function AntispamSettings({ antispam, perform, busy }: { antispam: Antispam; perform: (body?: { action: string; [key: string]: unknown }) => Promise<void>; busy: boolean }) {
  const [enabled, setEnabled] = useState(antispam.enabled);
  const [score, setScore] = useState(antispam.required_score);
  const [rewrite, setRewrite] = useState(antispam.rewrite_subject);
  const [whitelist, setWhitelist] = useState(antispam.whitelist.join("\n"));
  const [blacklist, setBlacklist] = useState(antispam.blacklist.join("\n"));
  const lines = (text: string) => text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  return <section className="file-transfer" aria-label={t("Antispam")}>
    <h3>{t("Antispam")}</h3>
    <p>{t("SpamAssassin lokal memeriksa pesan masuk dan menambahkan header X-Spam. Pengaturan berlaku untuk semua domain email internal di server ini.")}</p>
    <label><input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} /> {t("Aktifkan antispam")}</label>
    <label>{t("Skor spam minimum")}<input type="number" min={1} max={20} value={score} placeholder="5" onChange={(event) => setScore(Number(event.target.value))} /></label>
    <label><input type="checkbox" checked={rewrite} onChange={(event) => setRewrite(event.target.checked)} /> {t("Tandai subjek spam")}</label>
    <label>{t("Daftar putih antispam")}<textarea rows={3} value={whitelist} placeholder={t("Satu alamat atau pola per baris")} onChange={(event) => setWhitelist(event.target.value)} /></label>
    <label>{t("Daftar hitam antispam")}<textarea rows={3} value={blacklist} placeholder={t("Satu alamat atau pola per baris")} onChange={(event) => setBlacklist(event.target.value)} /></label>
    <p>{t("Satu alamat atau pola *@domain per baris. Daftar putih mengurangi skor; daftar hitam menandai pengirim sebagai spam.")}</p>
    <button type="button" disabled={busy || !Number.isInteger(score) || score < 1 || score > 20} onClick={() => void perform({ action: "antispam_save", enabled, required_score: score, rewrite_subject: rewrite, whitelist: lines(whitelist), blacklist: lines(blacklist) })}>{t("Simpan antispam")}</button>
  </section>;
}

export function MailSettings({
  webmail, backups, setBackups, close, admin,
  request, tabId,
}: {
  webmail?: string;
  backups:BackupStatus[]; setBackups:(rows:BackupStatus[])=>void; close: () => void;
  admin: boolean;
  request: (body?: object) => Promise<MailReply>;
  tabId: string;
}) {
  const root = useRef<HTMLElement>(null);
  useFormDraft("hera.mail." + tabId, root);
  const [auditVersion,refreshAudit] = useState(0);
  const [data, setData] = useState<MailData>();
  const [mailbox, editMailbox] = useState<Mailbox>();
  const [alias, editAlias] = useState<Alias>();
  const [form, show] = useState<"mailbox" | "alias">();
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  const [status, notify] = useState("");

  const [remote, setRemote] = useState(false);
  const [history, selectHistory] = useState("");
  const [filtersFor, setFiltersFor] = useState("");
  async function perform(body?: { action: string; address?: string; [key: string]: unknown }) {
    wait(true);
    fail("");
    notify("");
    try {
      const response = await request(body);
      if (!response) throw Error(t("Sesi panel berakhir."));
      if ("error" in response) throw Error(response.error);
      if (body?.action === "test_notice") {
        notify(t("Email uji dikirim ke ") + body.recipient + t(". Pengaturan tidak berubah."));
        return;
      }
      if (body?.action === "test_s3") {
        notify(t("Uji S3 berhasil untuk ") + body.domain + t(". Daftar, tulis, baca dan hapus berhasil. Pengaturan belum disimpan."));
        return;
      }
      setBackups(response.backups);
      setData(response);
      setRemote(body?.offsite === true);
      selectHistory(body?.action === "snapshots" ? body.address ?? "" : "");
      if (body && body.action !== "snapshots") {
        show(undefined);
        notify(body.action === "domain_assign" ? t("Domain ") + body.domain + t(" ditambahkan dan ditautkan ke pelanggan. Atur DNS (MX) domain ini secara terpisah.")
          : body.action === "domain_remove" ? t("Domain ") + body.domain + t(" dihapus.")
          : body.action === "notice_recipient" ? t("Penerima notifikasi tersimpan untuk ") + body.domain + "."
          : body.action === "audit_retention" ? t("Retensi audit tersimpan untuk ") + body.domain + "."
          : body.action === "notice_retry_policy" ? t("Retry email tersimpan untuk ") + body.domain + "."
          : body.action === "retry_policy" ? t("Pengaturan retry tersimpan untuk ") + body.domain + "."
          : body.action === "cancel_retry" ? t("Retry dibatalkan untuk ") + body.address + "."
          : body.action === "retry_now" ? t("Retry berhasil untuk ") + body.address + "."
          : body.action === "offsite" ? t("Pengaturan S3 tersimpan. Koneksi diperiksa saat backup.") : body.action === "schedule" ? t("Jadwal dan retensi tersimpan untuk ") + body.domain + "."
          : body.action === "antispam_save" ? t("Pengaturan antispam tersimpan.")
          : body.action === "backup" ? t("Backup ") + (body.offsite ? "S3 " : "") + body.address + t(" tersimpan (") + response.result?.slice(0, 12) + ")."
          : body.action === "restore" ? t("Pemulihan ") + body.address + t(" selesai di ") + response.result + "."
          : t("Pengaturan email tersimpan."));
      }
    } catch (error) {
      fail((error as Error).message);
      if (body?.action === "retry_now" || body?.action === "cancel_retry" || (body?.action === "backup" && body.offsite)) {
        const latest = await request({action:"mail_status"}).catch(() => null);
        if (latest && "backups" in latest) setBackups(latest.backups);
      }
    } finally {
      wait(false);
    }
  }
  useEffect(() => {
    void perform();
  }, []);

  function startMailbox(value?: Mailbox) {
    editMailbox(value);
    show("mailbox");
  }
  function startAlias(value?: Alias) {
    editAlias(value);
    show("alias");
  }
  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form) return;
    const fields = new FormData(event.currentTarget);
    const address = String(fields.get("address"));
    if (form === "mailbox") {
      const password = String(fields.get("password"));
      const quota = Number(fields.get("quota"));
      const input = event.currentTarget.elements.namedItem("password");
      if (input instanceof HTMLInputElement) input.value = "";
      void perform({ action: form, address, quota, password: password || null });
    } else {
      void perform({ action: form, address, target: fields.get("target") });
    }
  }

  return (
    <section ref={root} className="ops workspace-card" aria-label={t("Email internal")}>
      <div className="row between">
        <h2><span className="title-icon"><Icon name="mail" /></span><span>{t("Email internal")}</span></h2>
        <button disabled={busy} onClick={close}>{t("Tutup")}</button>
      </div>
      {webmail && /^https?:\/\//.test(webmail) && <p><a href={webmail} target="_blank" rel="noreferrer">{t("Buka webmail")}</a></p>}
      {status && <p role="status">{status}</p>}
      {error && <p role="alert">{t(error)}</p>}
      {busy && <p role="status">{t("Memproses pengaturan email…")}</p>}
      {!data && !busy && <button onClick={() => perform()}>{t("Coba lagi")}</button>}
      {data && (
        <fieldset disabled={busy}>
          <p>{t("Domain internal ·")} {data.domains.join(", ")}</p>
          {admin && data.antispam && <AntispamSettings key={JSON.stringify(data.antispam)} antispam={data.antispam} perform={perform} busy={busy} />}
          {data.assignments && <details>
            <summary style={{cursor:"pointer"}}>{t("Domain email pelanggan")}</summary>
            <p>{t("Setiap pelanggan memiliki satu domain email. Domain baru langsung diterima Postfix, tetapi MX di DNS diatur terpisah. Domain hanya dapat dihapus setelah semua mailbox dan aliasnya dihapus.")}</p>
            <ul>{data.assignments.map(item =>
              <li key={item.domain}>{item.domain} · {item.owner ?? t("tanpa pemilik")}{" "}
                <button type="button" onClick={() => {
                  if (window.confirm(t("Hapus domain ") + item.domain + t(" dari server email? Data mailbox yang sudah dihapus tidak dapat dipulihkan dari panel.")))
                    void perform({action:"domain_remove",domain:item.domain});
                }}>{t("Hapus")}</button>
              </li>)}
              {!data.assignments.length && <li>{t("Belum ada domain.")}</li>}
            </ul>
            <form aria-label={t("Tambah domain email")} onSubmit={event => {
              event.preventDefault();
              const fields = new FormData(event.currentTarget);
              void perform({action:"domain_assign",domain:String(fields.get("domain")).trim().toLowerCase(),owner:Number(fields.get("owner"))});
              event.currentTarget.reset();
            }}>
              <label>{t("Domain")} <input name="domain" required maxLength={60} placeholder={t("toko.example.com")} autoComplete="off"/></label>{" "}
              <label>{t("Pelanggan")} <select name="owner" required defaultValue="">
                <option value="" disabled>{t("Pilih pelanggan")}</option>
                {(data.customers ?? []).map(customer => <option key={customer.id} value={customer.id}>{customer.name}</option>)}
              </select></label>{" "}
              <button disabled={!data.customers?.length}>{t("Tambah domain")}</button>
            </form>
          </details>}
          {backups.map(row => row.jobs?.length ? row.jobs.map(job =>
            <div key={row.address + job.kind}>
              <p role="alert" style={{color:"#b42318"}}>
                {t("Backup S3 gagal untuk")} {row.address} · {job.kind === "automatic" ? t("Harian") : t("Manual")} · {job.error}
                {job.exhausted && t(" · Batas retry otomatis tercapai")}
                {job.paused && t(" · Percobaan ulang dijeda")}
                {job.nextRetry && <> {t("· Percobaan berikutnya mulai")} {stamp(job.nextRetry)} {t("(retry")} {job.attempt} {t("dari")} {job.limit})</>}
              </p>
              <button disabled={job.paused} onClick={() => perform({action:"retry_now",address:row.address,kind:job.kind,token:job.token})}>{t("Retry sekarang")}</button>{" "}
              <button onClick={() => {
                if (window.confirm(t("Batalkan retry ") + (job.kind === "automatic" ? "harian" : "manual") + t(" untuk ") + row.address + t("? Snapshot yang ada tetap disimpan.")))
                  void perform({action:"cancel_retry",address:row.address,kind:job.kind,token:job.token});
              }}>{t("Batalkan retry")}</button>
            </div>) : row.error && <p role="alert" key={row.address}>{t("Backup S3 gagal untuk")} {row.address} · {row.error}</p>)}
          <details>
            <summary style={{cursor:"pointer"}}>{t("Retensi audit notifikasi email S3")}</summary>
            <p>{t("Simpan 1–100 aktivitas terbaru per mailbox. Umur 0 menonaktifkan batas waktu. Timer memeriksa setiap menit saat layanan berjalan dan menghapus catatan yang mencapai batas umur (1 hari = 24 jam). Kedua batas berlaku untuk seluruh domain.")}</p>
            <p>{t("Pratinjau dan pembersihan sekali pakai menggunakan batas yang lebih ketat antara isian dan pengaturan tersimpan. Gunakan Simpan retensi audit untuk mengubah aturan otomatis.")}</p>
            {data.schedules.map(({domain,auditRetention,auditDays}) =>
              <div key={domain}>
                <AuditCleanup key={[auditRetention,auditDays].join("-")} domain={domain} auditRetention={auditRetention}
                  auditDays={auditDays} request={request} save={perform} cleaned={() => refreshAudit(n => n + 1)}/>
                <CleanupHistory domain={domain} request={request} version={[auditVersion,auditRetention,auditDays].join("-")}/>
              </div>)}
          </details>
          <details>
            <summary style={{cursor:"pointer"}}>{t("Notifikasi email backup S3")}</summary>
            <p>{t("Pilih satu mailbox untuk menerima pemberitahuan batas retry dan pemulihan seluruh domain. Email uji menggunakan pilihan saat ini tanpa menyimpannya.")}</p>
            {data.schedules.map(({domain,recipient}) =>
              <form key={domain + recipient} aria-label={t("Notifikasi ") + domain} onSubmit={event => {
                event.preventDefault();
                const value = String(new FormData(event.currentTarget).get("recipient") ?? "");
                const test = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "test";
                if (test && !value) {
                  fail(t("Pilih mailbox tujuan email uji terlebih dahulu."));
                  notify("");
                  return;
                }
                void perform({action:test ? "test_notice" : "notice_recipient", domain, recipient:value});
              }}>
                <label>{t("Penerima")} {domain}
                  <select name="recipient" defaultValue={recipient}>
                    <option value="">{t("Mailbox yang terdampak (bawaan)")}</option>
                    {data.mailboxes.filter(m => m.address.endsWith("@" + domain)).map(m =>
                      <option value={m.address} key={m.address}>{m.address}</option>)}
                  </select>
                </label>
                <button>{t("Simpan penerima")}</button>{" "}
                <button value="test">{t("Kirim email uji")}</button>
              </form>)}
          </details>
          {(["retry", "noticeRetry"] as const).map(field => {
            const email = field === "noticeRetry";
            return <details key={field}>
            <summary style={{cursor:"pointer"}}>{email ? t("Retry pengiriman notifikasi email S3") : t("Pengaturan retry S3")}</summary>
            <p>{t("Jeda berlipat dua hingga maksimum. Batas tidak termasuk percobaan pertama. Isi 0 untuk mematikan retry otomatis. Perubahan berlaku untuk antrean yang masih tersimpan.")} {email && t("Kirim ulang manual tidak mengurangi jatah otomatis.")}</p>
            {data.schedules.map(({domain,[field]:retry}) =>
              <form key={domain + JSON.stringify(retry)} aria-label={(email ? t("Retry email ") : t("Retry ")) + domain} onSubmit={event => {
                event.preventDefault();
                const fields = new FormData(event.currentTarget);
                void perform({action:email ? "notice_retry_policy" : "retry_policy",domain,limit:Number(fields.get("limit")),initial:Number(fields.get("initial")),maximum:Number(fields.get("maximum"))});
              }}>
                <h3>{domain}</h3>
                <label>{t("Batas retry otomatis")}<input required type="number" name="limit" min={0} max={30} placeholder="3" defaultValue={retry.limit}/></label>
                <label>{t("Jeda awal (menit)")}<input required type="number" name="initial" min={1} max={1440} placeholder="1" defaultValue={retry.initial}/></label>
                <label>{t("Jeda maksimum (menit)")}<input required type="number" name="maximum" min={1} max={1440} placeholder="60" defaultValue={retry.maximum}/></label>
                <button>{email ? t("Simpan retry email") : t("Simpan retry")}</button>
              </form>)}
          </details>;
          })}
          {data.offsite.map(d => d.endpoint !== undefined && <details key={d.domain}>
            <summary style={{cursor:"pointer"}}>{t("Backup offsite S3 ·")} {d.domain} · {d.enabled ? t("Aktif") : t("Nonaktif")}</summary>
            <p>{t("Jadwal dan retensi mengikuti backup lokal. Gunakan bucket khusus. Kosongkan kedua kunci untuk memakai kredensial tersimpan pada endpoint yang sama.")}</p>
            <form key={JSON.stringify(d)} onSubmit={event => {
              event.preventDefault();
              const form = event.currentTarget;
              const fields = new FormData(form);
              const enabled = fields.has("enabled");
              const test = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "test";
              if (!test && !window.confirm(enabled ? t("Aktifkan pengiriman backup ") + d.domain + t(" ke bucket ini?") : t("Hentikan backup dan akses S3 tanpa menghapus snapshot?"))) return;
              void perform({action:test ? "test_s3" : "offsite",domain:d.domain,enabled,endpoint:fields.get("endpoint"),bucket:fields.get("bucket"),region:fields.get("region"),access:fields.get("access"),secret:fields.get("secret")});
              if (!test) form.querySelectorAll<HTMLInputElement>('input[type=password]').forEach(input => input.value = "");
            }}>
              <label><input type="checkbox" name="enabled" defaultChecked={d.enabled} style={{width:"auto"}}/> {t("Aktifkan S3")}</label>
              <label>{t("Endpoint HTTPS")}<input name="endpoint" defaultValue={d.endpoint} placeholder={t("https://s3.example.com")}/></label>
              <label>{t("Bucket")}<input name="bucket" defaultValue={d.bucket} placeholder={t("nama-bucket")}/></label>
              <label>{t("Region")}<input name="region" defaultValue={d.region || "us-east-1"} placeholder={"us-east-1"}/></label>
              <label>{t("Access key")}<input type="password" autoComplete="new-password" name="access" placeholder={t("Access key S3")}/></label>
              <label>{t("Secret key")}<input type="password" autoComplete="new-password" name="secret" placeholder={t("Secret key S3")}/></label>
              <button>{t("Simpan S3")}</button>{" "}
              <button value="test">{t("Uji koneksi S3")}</button>
            </form>
          </details>)}
          <details>
            <summary style={{cursor: "pointer"}}>{t("Backup otomatis dan retensi")}</summary>
            <p>{t("Jadwal harian mengikuti UTC. Rotasi hanya menghapus backup otomatis terlama setelah backup berhasil. Backup manual tetap disimpan.")}</p>
            {data.schedules.map(s => (
              <form key={JSON.stringify([s.domain,s.enabled,s.time,s.keep,s.mailbox])} aria-label={t("Jadwal ") + s.domain} onSubmit={event => {
                event.preventDefault();
                const fields = new FormData(event.currentTarget);
                const keep = Number(fields.get("keep"));
                const enabled = fields.has("enabled");
                if (enabled && !window.confirm(t("Aktifkan backup harian untuk ") + (fields.get("mailbox") || s.domain) + t("? Hanya ") + keep + t(" snapshot otomatis terbaru per mailbox yang akan disimpan."))) return;
                void perform({action:"schedule", domain:s.domain, enabled, time:fields.get("time"), keep, mailbox:fields.get("mailbox")});
              }}>
                <h3>{s.domain} · {s.enabled ? t("Aktif") : t("Nonaktif")}</h3>
                <label><input name="enabled" type="checkbox" defaultChecked={s.enabled} style={{width:"auto"}}/> {t("Aktifkan backup otomatis")}</label>
                <label>{t("Mailbox")}
                  <select name="mailbox" defaultValue={s.mailbox}>
                    <option value="">{t("Semua mailbox di domain ini")}</option>
                    {data.mailboxes.filter(m => m.address.endsWith("@"+s.domain)).map(m => <option key={m.address}>{m.address}</option>)}
                  </select>
                </label>
                <label>{t("Setiap hari (UTC)")}<input type="time" name="time" required defaultValue={s.time} placeholder="08:00"/></label>
                <label>{t("Snapshot otomatis per mailbox (1–90)")}<input type="number" name="keep" min="1" max="90" required defaultValue={s.keep} placeholder="20"/></label>
                <button className="primary">{t("Simpan jadwal")}</button>
                <p>{s.last ? t("Proses terakhir ") + stamp(s.last.time) + " · " + (s.last.total-s.last.failed) + t(" berhasil, ") + s.last.failed + t(" gagal") : t("Belum ada proses otomatis.")}</p>
              </form>
            ))}
          </details>
          {form && (
            <form key={form + (form === "mailbox" ? mailbox?.address : alias?.address)} onSubmit={submit}>
              <h3>{form === "mailbox" ? (mailbox ? t("Edit mailbox") : t("Tambah mailbox")) : (alias ? t("Edit alias") : t("Tambah alias"))}</h3>
              <label>
                {t("Alamat email")}
                <input name="address" type="email" required maxLength={80} placeholder={t("nama@contoh.id")}
                  readOnly={Boolean(form === "mailbox" ? mailbox : alias)}
                  defaultValue={form === "mailbox" ? mailbox?.address : alias?.address} />
              </label>
              {form === "mailbox" ? (
                <>
                  <label>{t("Kuota (MiB)")}
                    <input name="quota" type="number" min={1} max={1024} required defaultValue={mailbox?.quota ?? 100} placeholder="100" />
                  </label>
                  <label>{mailbox ? t("Kata sandi baru (opsional)") : t("Kata sandi")}
                    <input name="password" type="password" autoComplete="new-password" placeholder={t("Minimal 12 karakter")} required={!mailbox} minLength={12} maxLength={128} />
                  </label>
                </>
              ) : (
                <label>{t("Mailbox tujuan")}
                  <select name="target" required defaultValue={alias?.target ?? ""}>
                    <option value="" disabled>{t("Pilih mailbox")}</option>
                    {data.mailboxes.map((item) => <option key={item.address}>{item.address}</option>)}
                  </select>
                </label>
              )}
              <button type="button" onClick={() => show(undefined)}>{t("Batal")}</button>{" "}
              <button type="submit" className="primary">{t("Simpan")}</button>
            </form>
          )}
          <div className="row between"><h3>{t("Mailbox")}</h3><button onClick={() => startMailbox()}>{t("Tambah mailbox")}</button></div>
          <button onClick={() => perform()}>{t("Perbarui pemakaian")}</button>
          {data.mailboxes.map((item) => {
            const { address, quota, usedKiB } = item;
            const percent = usedKiB === null ? null : 100 * usedKiB / (quota * 1024);
            return <section key={address} style={{paddingBlock: 12, borderBottom: "1px solid #ddd"}}>
              <strong>{address}</strong>
              <div>
                {percent === null ? t("Pemakaian tidak tersedia / ") + quota + t(" MiB") : <>
                  <meter aria-label={t("Pemakaian ") + address} min={0} max={100} high={85} optimum={0} value={Math.min(percent, 100)} />{" "}
                  {usedKiB! < 1024 ? usedKiB + t(" KiB") : (usedKiB! / 1024).toFixed(2) + t(" MiB")} / {quota} {t("MiB (")}{percent.toFixed(1)}%)
                </>}
              </div>
              <button aria-label={t("Edit ") + address} onClick={() => startMailbox(item)}>{t("Edit")}</button>{" "}
              <button aria-expanded={filtersFor === address} onClick={() => setFiltersFor(filtersFor === address ? "" : address)}>{t("Filter email")}</button>{" "}
              <button onClick={() => perform({ action: "backup", address })}>Backup</button>{" "}
              <button aria-expanded={history === address && !remote} onClick={() => history === address && !remote ? selectHistory("") : perform({action: "snapshots", address})}>{t("Restore")}</button>
              {filtersFor === address && <SieveFilters address={address} request={request} />}
              {backups.filter(row => row.address === address).map(row =>
                <p key={address}>{t("Backup S3 terakhir ·")} {row.automatic ? t("Otomatis") : t("Manual")} · {stamp(row.time)} · {row.cancelled ? t("Gagal · Retry dibatalkan") : row.error
                  ? t("Gagal") + (row.lastSuccess ? t(" · Terakhir berhasil ") + stamp(row.lastSuccess) : "")
                  : t("Berhasil · ") + row.snapshot?.slice(0,12)}</p>)}
              {backups.filter(row => row.address === address).map(row =>
                <BackupHistory auditVersion={auditVersion} schedule={data.schedules.find(s => address.endsWith("@" + s.domain))} key={address} row={row} request={request}/>)}
              {data.offsite.some(d => d.enabled && address.endsWith("@" + d.domain)) && <>
                {!backups.some(row => row.address === address) && <p>{t("Belum ada catatan backup S3.")}</p>}
                <button onClick={() => perform({action:"backup", address, offsite:true})}>{t("Backup S3")}</button>
                <button aria-expanded={history === address && remote} onClick={() => history === address && remote ? selectHistory("") : perform({action:"snapshots",address,offsite:true})}>{t("Restore S3")}</button>
              </>}
              {history === address && <>
                <strong>{remote ? t("Snapshot S3") : t("Snapshot lokal")}</strong>
                <p>{data.snapshots?.length ? t("Pilih backup untuk dipulihkan ke folder terpisah. Pesan aktif tetap tersimpan.") : t("Belum ada backup.")}</p>
                {data.snapshots?.map(({id, time, automatic}) => (
                  <div className="fileline" key={id}>
                    <span>{automatic ? t("Otomatis") : t("Manual")} · {stamp(time)} · {id.slice(0,12)}</span>
                    <button onClick={() => {
                      if (window.confirm(t("Pulihkan ") + address + t(" ke folder Restore-") + id.slice(0,12) + "?"))
                        void perform({action: "restore", address, offsite:remote, snapshot: id});
                    }}>{t("Pulihkan")}</button>
                  </div>
                ))}
              </>}
            </section>;
          })}
          <div className="row between"><h3>{t("Alias")}</h3><button disabled={!data.mailboxes.length} onClick={() => startAlias()}>{t("Tambah alias")}</button></div>
          {data.aliases.length === 0 && <p>{t("Belum ada alias.")}</p>}
          {data.aliases.map((item) => (
            <div className="fileline" key={item.address}>
              <span>{item.address} → {item.target}</span>
              <button aria-label={t("Edit ") + item.address} onClick={() => startAlias(item)}>{t("Edit")}</button>
              <button aria-label={t("Hapus ") + item.address} className="danger" onClick={() => {
                if (window.confirm(t("Hapus alias ") + item.address + "?")) {
                  void perform({ action: "remove_alias", address: item.address });
                }
              }}>{t("Hapus")}</button>
            </div>
          ))}
        </fieldset>
      )}
    </section>
  );
}
