import {cleanupCSV, cleanupSources, emptyCleanup, filterCleanups, type CleanupRecord, auditActions, auditResults, auditCSV, emptyFilters, filterAudit, type NoticeAudit} from "./noticeAudit";
import {cleanupReasons, previewCSV, type CleanupDetail} from "./noticeAudit";
import React, { useEffect, useRef, useState } from "react";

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
type MailData = { cleanupLimit?:number; cleanupDays?:number; cleanups?:CleanupRecord[]; preview?:CleanupPreview; removed?:number; noticeAudit?:NoticeAudit[]; notices?:Notice[]; history?:BackupStatus[]; backups:BackupStatus[]; offsite: {domain:string; enabled:boolean; endpoint?:string; bucket?:string; region?:string}[]; schedules: Schedule[]; snapshots?: { id: string; time: string; automatic: boolean }[]; result?: string; domains: string[]; mailboxes: Mailbox[]; aliases: Alias[]; assignments?: {domain:string; owner:string|null; ownerId:number|null}[]; customers?: {id:number; name:string}[] };
type MailReply = MailData | { error: string } | null;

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
        setExportError("Tidak ada aktivitas yang masih sesuai dengan filter.");
        return;
      }
    } catch {
      setExportError("Gagal memeriksa retensi. CSV tidak diunduh.");
      return;
    } finally {
      setExporting(false);
    }
    downloadCSV("audit-notifikasi-" + address,auditCSV(address,fresh));
  }
  return (
      <details>
        <summary style={{cursor:"pointer"}}>Audit notifikasi email S3 ({audit.length})</summary>
        {exportError && <p role="alert">{exportError}</p>}
        {!audit.length ? <p>Belum ada tindakan manual.</p> :
          <>
          <div style={{display:"flex",flexWrap:"wrap",gap:8,alignItems:"end"}}>
            <label>Tindakan<select {...field("action")}>
              <option value="">Semua tindakan</option>
              {Object.entries(auditActions).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
            </select></label>
            <label>Hasil<select {...field("result")}>
              <option value="">Semua hasil</option>
              {Object.entries(auditResults).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
            </select></label>
            <label>Akun<select {...field("actor")}>
              <option value="">Semua akun</option>
              {[...new Set(audit.map(item => item.actor))].map(id => <option key={id} value={id}>#{id}</option>)}
            </select></label>
            <label>Dari tanggal<input type="date" {...field("from")}/></label>
            <label>Sampai tanggal<input type="date" {...field("to")}/></label>
            <label>Penerima atau ID insiden<input type="search" {...field("query")}/></label>
            <button type="button" onClick={() => {setFilters(emptyFilters); setPage(1);}}>Reset filter</button>
            <button type="button" disabled={exporting || !filtered.length} onClick={download}>Ekspor CSV</button>
          </div>
          <p role="status">{filters.to && filters.from > filters.to ? "Tanggal awal melebihi tanggal akhir."
            : filtered.length + " dari " + audit.length + " aktivitas · Tanggal lokal, CSV dalam UTC · Ekspor mencakup semua halaman hasil filter"}</p>
          <div style={{display:"flex",alignItems:"center",gap:8,flexWrap:"wrap"}}>
            <label>Baris per halaman<select value={size} onChange={e => {setPage(1); setSize(Number(e.target.value));}}>
              {[5,10,25,50].map(n => <option key={n}>{n}</option>)}
            </select></label>
            <button type="button" disabled={current <= 1} onClick={() => setPage(current-1)}>Sebelumnya</button>
            <span aria-live="polite">{filtered.length ? "Halaman " + current + " dari " + pages : "Tidak ada hasil"}</span>
            <button type="button" disabled={current >= pages} onClick={() => setPage(current+1)}>Berikutnya</button>
          </div>
          <ol start={offset+1} aria-label="Audit notifikasi email S3" style={{maxHeight:240,overflowY:"auto"}}>
            {filtered.slice(offset,offset+size).map(entry => <li key={entry.time + entry.incident}>
              <strong>{auditActions[entry.action]} · {auditResults[entry.result]}</strong><br/>
              {new Date(entry.time).toLocaleString("id-ID")} · Akun #{entry.actor}<br/>
              {entry.recovered ? "Backup pulih" : "Batas retry tercapai"} · {entry.kind === "automatic" ? "Otomatis" : "Manual"} · {entry.recipient} · Insiden {entry.incident.slice(0,8)}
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
    if (action === "cancel_notice" && !window.confirm("Batalkan retry email ini? Pesan ini tidak dapat dikirim ulang setelah dibatalkan.")) return;
    setSending(true);
    try {
      const reply = await request({action,address:row.address,token});
      if (!reply || "error" in reply || !reply.notices) throw Error();
      setAudit(reply.noticeAudit ?? []);
      setNotices(reply.notices);
    } catch {
      fail("Perubahan belum terkonfirmasi. Perbarui riwayat untuk memeriksa status.");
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
      if (!reply || "error" in reply || !reply.history) throw Error("Riwayat tidak tersedia.");
      setItems(reply.history);
      setAudit(reply.noticeAudit ?? []);
      setNotices(reply.notices ?? []);
    }).catch(() => { if (active) fail("Gagal memuat riwayat S3."); });
    return () => {active = false;};
  }, [open, version, auditVersion, JSON.stringify(schedule?.noticeRetry), schedule?.auditRetention, schedule?.auditDays, row.address, row.time, row.cancelled, row.jobs?.length]);
  return <details onToggle={event => toggle(event.currentTarget.open)}>
    <summary style={{cursor:"pointer"}}>Riwayat backup S3</summary>
    <button type="button" disabled={sending} onClick={() => refresh(n => n + 1)}>Perbarui riwayat</button>
    {error ? <p role="alert">{error}</p> : !items ? <p>Memuat riwayat…</p> :
      <>
      <strong style={{display:"block"}}>Riwayat pengiriman notifikasi S3</strong>
      <div aria-live="polite">
        {!notices.length ? <p>Belum ada catatan pengiriman.</p> :
          <ol style={{maxHeight:240,overflowY:"auto"}}>{notices.map(item =>
            <li key={item.incident + String(item.recovered)}>
              {item.recovered ? "Backup pulih" : "Batas retry tercapai"} · {item.kind === "automatic" ? "Otomatis" : "Manual"} · {item.recipient}<br/>
              <strong>{({sent:"Terkirim",failed:"Gagal kirim",pending:"Menunggu",paused:"Dijeda",cancelled:"Dibatalkan"})[item.status]}</strong>
              {" · "}{new Date(item.cancelledAt ?? item.sentAt ?? item.lastAttempt ?? item.time).toLocaleString("id-ID")} · {item.attempts ?? 0} percobaan{" "}
              {item.status === "failed" && <div>
                Retry otomatis {item.retries ?? 0}/{item.limit} · {item.nextRetry
                  ? "Berikutnya " + new Date(item.nextRetry).toLocaleString("id-ID")
                  : item.limit === 0 ? "Nonaktif" : "Batas tercapai"}
              </div>}
              {item.status === "paused" && <div>Retry otomatis {item.retries ?? 0}/{item.limit} · Menunggu dilanjutkan</div>}
              {item.token && <div>
                {item.status === "paused"
                  ? <button type="button" disabled={sending} onClick={() => control("resume_notice",item.token!)}>Lanjutkan</button>
                  : <>
                    <button type="button" disabled={sending} onClick={() => control("resend_notice",item.token!)}>Kirim ulang</button>{" "}
                    <button type="button" disabled={sending} onClick={() => control("pause_notice",item.token!)}>Jeda</button>
                  </>}{" "}
                <button type="button" disabled={sending} onClick={() => control("cancel_notice",item.token!)}>Batalkan retry email</button>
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
      <strong>Percobaan backup S3</strong>
      <ol style={{maxHeight:240,overflowY:"auto"}}>{items.map(item =>
        <li key={item.time}>{new Date(item.time).toLocaleString("id-ID")} · {item.automatic ? "Otomatis" : "Manual"} · {item.cancelled && "Retry dibatalkan · "}Percobaan {item.attempt ?? 1} · {item.error ? "Gagal — " + item.error : "Berhasil · " + item.snapshot?.slice(0,12)}</li>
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
      setMessage(reviewing ? "Rincian tidak dapat ditampilkan. Buat pratinjau baru." : "CSV tidak diunduh. Buat pratinjau baru untuk memeriksa data terkini.");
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
      const scope = picks?.length ? "Hanya catatan yang dicentang di semua halaman: " +
        (preview?.mailbox || "Semua mailbox") + " · " + (preview?.reason ? cleanupReasons[preview.reason] : "Semua alasan") + ". " :
        filtered ? "Hanya hasil filter di semua halaman (" + (preview?.mailbox || "Semua mailbox") +
        " · " + (preview?.reason ? cleanupReasons[preview.reason] : "Semua alasan") + "). " : "";
      if (!window.confirm("Hapus permanen " + count + " catatan riwayat pembersihan di " +
          domain + "? " + scope + "Audit notifikasi dan retensi tersimpan tidak berubah.")) return;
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
        setMessage(reply.removed + " catatan riwayat dihapus. Retensi tersimpan tidak berubah.");
        form.reset();
        setPage(1);
        reload(n => n+1);
      } else throw Error();
    } catch {
      setPreview(undefined);
      setMessage("Permintaan belum terkonfirmasi. Buat pratinjau baru untuk memeriksa data terkini.");
    } finally { setSaving(false); }
  }
  async function saveLimit(event:React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = Number(new FormData(event.currentTarget).get("limit"));
    const age = Number(new FormData(event.currentTarget).get("days"));
    const reduce = value < limit || (age > 0 && (!days || age < days));
    if (reduce && !window.confirm("Hapus permanen riwayat pembersihan di luar " + value +
      " catatan terbaru per mailbox di " + domain + (age ? " atau berumur minimal " + age + " hari" : "") + "? Audit notifikasi tetap tersimpan.")) return;
    setSaving(true);
    resetPreview();
    try {
      const reply = await request({action:"cleanup_retention",domain,limit:value,days:age,confirm:reduce});
      if (!reply || "error" in reply || !reply.cleanups || reply.cleanupLimit !== value || reply.cleanupDays !== age) throw Error();
      setLimit(value);
      setDays(age);
      setRows(reply.cleanups);
      setPage(1);
      setMessage("Retensi riwayat pembersihan tersimpan.");
    } catch {
      setMessage("Penyimpanan belum terkonfirmasi. Perbarui riwayat pembersihan.");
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
    <summary style={{cursor:"pointer"}}>Riwayat pembersihan audit · {domain}</summary>
    <button type="button" disabled={exporting || saving} onClick={() => reload(n => n+1)}>Perbarui riwayat pembersihan</button>
    {rows && !error && <form aria-label={"Retensi pembersihan " + domain} onChange={resetPreview} onSubmit={saveLimit}>
      <label>Catatan pembersihan per mailbox
        <input key={limit} name="limit" type="number" required min={1} max={100} defaultValue={limit} disabled={saving || exporting}/>
      </label>
      <label>Umur riwayat pembersihan (hari)
        <input key={days} name="days" type="number" required min={0} max={365} defaultValue={days} disabled={saving || exporting}/>
      </label>
      <p>Isi 0 untuk menonaktifkan batas umur. Timer memeriksa riwayat setiap menit saat WSL aktif. Satu hari dihitung 24 jam.</p>
      <button disabled={saving || exporting}>Simpan retensi pembersihan</button>
      <button type="button" disabled={saving || exporting} onClick={e => cleanHistory(e.currentTarget.form!,false)}>Pratinjau pembersihan riwayat</button>
      {preview && <div>
        <p>{domain} · Maksimal {preview.limit} catatan per mailbox · {preview.days ? preview.days + " hari" : "Tanpa batas umur"}. Ringkasan sebelum filter.</p>
        <ul style={{maxHeight:180,overflowY:"auto"}}>{preview.rows.map(item =>
          <li key={item.address}>{item.address} · {item.total} catatan · {item.remove} akan dihapus · {item.keep} tersisa</li>)}</ul>
        {!!preview.remove && preview.details && <div role="region" aria-label="Rincian penghapusan" onChange={e=>e.stopPropagation()}>
          <label>Mailbox pratinjau<select disabled={saving || exporting} value={preview.mailbox}
            onChange={e=>cleanHistory(e.currentTarget.form!,false,1,e.currentTarget.value,preview.reason)}>
            <option value="">Semua mailbox</option>
            {preview.rows.filter(r=>r.remove).map(r=><option key={r.address} value={r.address}>{r.address}</option>)}
          </select></label>
          <label>Alasan penghapusan<select disabled={saving || exporting} value={preview.reason}
            onChange={e=>cleanHistory(e.currentTarget.form!,false,1,preview.mailbox,e.currentTarget.value)}>
            <option value="">Semua alasan</option>
            {Object.entries(cleanupReasons).map(([key,label])=><option key={key} value={key}>{label}</option>)}
          </select></label>
          <button type="button" disabled={saving || exporting || (!preview.mailbox && !preview.reason)}
            onClick={e=>cleanHistory(e.currentTarget.form!,false,1,"","")}>Reset filter pratinjau</button>
          <p aria-live="polite">{preview.matched} dari {preview.remove} catatan cocok. {preview.picks?.length || 0} dipilih di semua halaman.</p>
          <p>Centang catatan di satu atau beberapa halaman untuk mengekspor atau menghapus pilihan Anda. Mengubah filter akan mengosongkan pilihan.</p>
          <button type="button" disabled={saving || exporting || (!review && !preview.picks?.length)}
            onClick={e=>review ? setPreview({...preview,review:undefined}) : readPreview(e.currentTarget.form!,"review")}>
            {review ? "Kembali ke semua hasil" : "Tampilkan hanya catatan yang dicentang"}
          </button>
          {!review && <button type="button" disabled={saving || exporting || !preview.pickToken || !preview.matched || picked.size === preview.matched}
            onClick={e=>readPreview(e.currentTarget.form!,"unchecked")}>
            Tampilkan hanya catatan yang belum dicentang
          </button>}
          {review?.unchecked && <p aria-live="polite">{positions.length} catatan belum dicentang. Catatan yang Anda centang langsung keluar dari tampilan ini. Ekspor CSV pilihan tetap memuat catatan yang dicentang.</p>}
          {review && !review.unchecked && <p>Hanya catatan yang dicentang. Nomor mengikuti urutan hasil filter. Gunakan Ekspor CSV pilihan untuk mengunduh semua centang.</p>}
          {!review && <button type="button" disabled={saving || exporting || !preview.pickToken || !preview.matched || preview.picks?.length === preview.matched}
            onClick={()=>setPreview({...preview,picks:Array.from({length:preview.matched ?? 0},(_,i)=>i+1)})}>
            Pilih semua hasil filter di semua halaman ({preview.matched})
          </button>}
          <button type="button" disabled={saving || exporting || !preview.pickToken || !preview.matched}
            onClick={invertPicks}>Balikkan pilihan di semua halaman hasil filter</button>
          {!!pagePositions.length && <>
            <button type="button" disabled={saving || exporting || !preview.pickToken || pickedHere === pagePositions.length}
              onClick={()=>updatePicks([...otherPicks,...pagePositions])}>Pilih semua di halaman ini</button>
            <button type="button" disabled={saving || exporting || !preview.pickToken}
              onClick={()=>updatePicks([...otherPicks,...unselectedOnPage])}>
              Balikkan pilihan di halaman ini
            </button>
            <button type="button" disabled={saving || exporting || !preview.pickToken || !pickedHere}
              onClick={()=>updatePicks(otherPicks)}>Batalkan pilihan di halaman ini</button>
          </>}
          {!!preview.picks?.length && <button type="button" disabled={saving || exporting}
            onClick={()=>updatePicks([])}>Kosongkan pilihan di semua halaman</button>}
          {!preview.matched && <p>Tidak ada catatan yang cocok.</p>}
          <ol start={preview.first} aria-label="Catatan yang akan dihapus" style={{maxHeight:260,overflowY:"auto"}} key={JSON.stringify([!!review,currentPage,preview.mailbox,preview.reason])}>
            {visible.map(({r,position}) => {
              const picks = preview.picks ?? [];
              return <li key={position} value={position}>
              <label><input type="checkbox" disabled={saving || exporting || !preview.pickToken}
                aria-label={"Pilih catatan "+position+" "+r.address}
                checked={picks.includes(position)} onChange={e=>updatePicks(
                  e.currentTarget.checked ? [...picks,position] : picks.filter(n=>n!==position))}/>
              <strong>{r.address} · {cleanupReasons[r.reason]}</strong></label><br/>
              <time dateTime={r.time}>{new Date(r.time).toLocaleString("id-ID")}</time> · {cleanupSources[r.source]} · {r.actor != null ? "Akun #" + r.actor : "Sistem"}<br/>
              Audit saat itu · {r.before} awal · {r.removed} dihapus · {r.remaining} tersisa · Batas {r.limit} aktivitas · {r.days ? r.days + " hari" : "Tanpa batas umur"}
            </li>})}
          </ol>
          {detailPages > 1 && <div>
            <button type="button" disabled={saving || exporting || currentPage === 1}
              onClick={e => changePage(e.currentTarget.form!,currentPage-1)}>Rincian sebelumnya</button>
            <span aria-live="polite"> Halaman {currentPage} dari {detailPages} </span>
            <button type="button" disabled={saving || exporting || currentPage === detailPages}
              onClick={e => changePage(e.currentTarget.form!,currentPage+1)}>Rincian berikutnya</button>
          </div>}
        </div>}
        <button type="button" disabled={saving || exporting || !preview.pickToken || !pagePositions.length}
          onClick={e => readPreview(e.currentTarget.form!,"page")}>
          Ekspor CSV halaman ini ({pagePositions.length})
        </button>
        <button type="button" disabled={saving || exporting || !preview.pickToken || !pickedHere}
          onClick={e => readPreview(e.currentTarget.form!,"pageSelected")}>
          Ekspor CSV dicentang di halaman ini ({pickedHere})
        </button>
        <button type="button" disabled={saving || exporting || !preview.pickToken || !unselectedOnPage.size}
          onClick={e => readPreview(e.currentTarget.form!,"pageUnselected")}>
          Ekspor CSV belum dicentang di halaman ini ({unselectedOnPage.size})
        </button>
        <button type="button" disabled={saving || exporting || !preview.matched} onClick={e => readPreview(e.currentTarget.form!,"all")}>
          {preview.mailbox || preview.reason ? "Ekspor CSV hasil filter" : "Ekspor CSV seluruh pratinjau"}
        </button>
        {!!preview.picks?.length && <button type="button" disabled={saving || exporting || !preview.pickToken}
          onClick={e => readPreview(e.currentTarget.form!,"selected")}>
          Ekspor CSV pilihan ({preview.picks.length})
        </button>}
        <button type="button" disabled={saving || exporting || !preview.pickToken || !preview.matched || picked.size >= preview.matched}
          onClick={e => readPreview(e.currentTarget.form!,"unselected")}>
          Ekspor CSV belum dicentang ({(preview.matched ?? 0)-picked.size})
        </button>
        {preview.picks?.length ?
        <button type="button" disabled={saving || exporting || !preview.pickToken} onClick={e => cleanHistory(e.currentTarget.form!,true)}>
          Bersihkan pilihan ({preview.picks.length})
        </button> : preview.mailbox || preview.reason ?
        <button type="button" disabled={saving || exporting || !preview.matched || !preview.selectionToken} onClick={e => cleanHistory(e.currentTarget.form!,true)}>
          Bersihkan hasil filter ({preview.matched})
        </button> :
        <button type="button" disabled={saving || exporting || !preview.remove} onClick={e => cleanHistory(e.currentTarget.form!,true)}>
          Bersihkan riwayat sekarang ({preview.remove})
        </button>}
        {!preview.remove && <p>Tidak ada catatan riwayat yang perlu dihapus.</p>}
      </div>}
      <p>Daftar domain memuat maksimal {limit} catatan terbaru. Ekspor mencakup semua halaman hasil filter.</p>
      {message && <p role="status">{message}</p>}
    </form>}
    {error ? <p role="alert">Riwayat pembersihan tidak tersedia.</p> :
      !rows ? <p>Memuat riwayat…</p> :
      !rows.length ? <p>Belum ada aktivitas audit yang dihapus.</p> : <>
        <div style={{display:"flex",flexWrap:"wrap",alignItems:"end",gap:8}}>
          <label>Sumber<select {...field("source")}>
            <option value="">Semua sumber</option>
            {Object.entries(cleanupSources).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <label>Pelaku<select {...field("actor")}>
            <option value="">Semua pelaku</option>
            <option value="system">Sistem</option>
            {[...new Set(rows.map(r=>r.actor))].map(id => id !== null && <option key={id} value={id}>Akun #{id}</option>)}
          </select></label>
          <label>Cari mailbox<input type="search" {...field("mailbox")}/></label>
          <label>Dari tanggal<input type="date" {...field("from")}/></label>
          <label>Sampai tanggal<input type="date" {...field("to")}/></label>
          <button type="button" disabled={exporting || saving} onClick={() => {setPage(1);setFilters(emptyCleanup);}}>Reset filter pembersihan</button>
          <button type="button" disabled={exporting || saving || !filtered.length} onClick={download}>Ekspor CSV pembersihan</button>
        </div>
        <p role="status">{filters.to && filters.from > filters.to ? "Tanggal awal melebihi tanggal akhir." :
          filtered.length + " dari " + rows.length + " catatan · " + filtered.reduce((sum,r) => sum+r.removed,0) +
          " aktivitas dihapus · Tanggal lokal, CSV dalam UTC"}</p>
        <div style={{display:"flex",flexWrap:"wrap",alignItems:"center",gap:8}}>
          <label>Baris pembersihan per halaman<select value={size} onChange={event => {setSize(Number(event.target.value));setPage(1);}}>
            {[5,10,25,50].map(n => <option key={n}>{n}</option>)}
          </select></label>
          <button type="button" disabled={current===1} onClick={() => setPage(current-1)}>Sebelumnya</button>
          <span aria-live="polite">{filtered.length ? "Halaman " + current + " dari " + pages : "Tidak ada hasil"}</span>
          <button type="button" disabled={current===pages} onClick={() => setPage(current+1)}>Berikutnya</button>
        </div>
        <ol start={offset+1} aria-label={"Riwayat pembersihan " + domain} style={{maxHeight:280,overflowY:"auto"}}>
          {filtered.slice(offset,offset+size).map((r,i) => <li key={r.time + r.address + i}>
            <strong>{cleanupSources[r.source]} · {r.removed} dihapus · {r.remaining} tersisa</strong><br/>
            {new Date(r.time).toLocaleString("id-ID")} · {r.actor ? "Akun #" + r.actor : "Sistem"} · {r.address}<br/>
            {r.before} sebelum pembersihan · Batas {r.limit} aktivitas · {r.days ? r.days + " hari" : "Tanpa batas umur"}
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
    if (execute && (!preview?.remove || !window.confirm("Hapus permanen " + preview.remove +
        " aktivitas audit di " + domain + "? Pengaturan retensi tersimpan tidak berubah."))) return;
    reset();
    setBusy(true);
    try {
      const reply = await request({action:execute ? "clean_audit" : "preview_audit_cleanup",
        domain,limit,days,confirm:execute,token:execute ? preview?.token : undefined});
      if (!reply || "error" in reply) throw Error();
      if (execute && reply.removed === preview?.remove && reply.removed) {
        cleaned();
        setMessage(reply.removed + " aktivitas dihapus. Retensi tersimpan tidak berubah.");
      } else if (!execute && reply.preview) setPreview(reply.preview);
      else throw Error();
    } catch {
      setMessage("Permintaan belum terkonfirmasi. Buat pratinjau baru untuk memeriksa data terkini.");
    } finally { setBusy(false); }
  }
  return (
    <form onChange={reset} aria-label={"Retensi audit " + domain} onSubmit={event => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      const limit = Number(fields.get("limit"));
      const days = Number(fields.get("days"));
      const reduce = limit < auditRetention || (days > 0 && (!auditDays || days < auditDays));
      if (reduce && !window.confirm("Simpan maksimal " + limit + " aktivitas per mailbox di " + domain +
          (days ? " dengan umur kurang dari " + days + " hari" : "") + "? Catatan di luar batas dihapus permanen.")) return;
      reset();
      save({action:"audit_retention",domain,limit,days,confirm:reduce});
    }}>
      <label>{domain} · Aktivitas per mailbox
        <input disabled={busy} type="number" required min={1} max={100} name="limit" defaultValue={auditRetention}/>
      </label>
      <label>Umur maksimum (hari)
        <input disabled={busy} type="number" required min={0} max={365} name="days" defaultValue={auditDays}/>
      </label>
      <button disabled={busy}>Simpan retensi audit</button>
      <button disabled={busy} type="button" onClick={e => run(e.currentTarget.form!,false)}>Pratinjau pembersihan</button>
      {preview && <div>
        <p>Pratinjau {domain} · Maksimal {preview.limit} aktivitas per mailbox · {preview.days ? preview.days + " hari" : "Tanpa batas umur"}</p>
        <ul style={{maxHeight:180,overflowY:"auto"}}>{preview.rows.map(item =>
          <li key={item.address}>{item.address} · {item.total} aktivitas · {item.remove} akan dihapus · {item.keep} tersisa</li>)}</ul>
        <button type="button" disabled={busy || !preview.remove} onClick={e => run(e.currentTarget.form!,true)}>
          Bersihkan sekarang ({preview.remove})
        </button>
        {!preview.remove && <p>Tidak ada aktivitas yang perlu dihapus.</p>}
      </div>}
      {message && <p role="status">{message}</p>}
    </form>
  );
}

export function MailSettings({
  webmail, backups, setBackups, close,
  request,
}: {
  webmail?: string;
  backups:BackupStatus[]; setBackups:(rows:BackupStatus[])=>void; close: () => void;
  request: (body?: object) => Promise<MailReply>;
}) {
  const [auditVersion,refreshAudit] = useState(0);
  const dialog = useRef<HTMLDialogElement>(null);
  const [data, setData] = useState<MailData>();
  const [mailbox, editMailbox] = useState<Mailbox>();
  const [alias, editAlias] = useState<Alias>();
  const [form, show] = useState<"mailbox" | "alias">();
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  const [status, notify] = useState("");

  const [remote, setRemote] = useState(false);
  const [history, selectHistory] = useState("");
  async function perform(body?: { action: string; address?: string; [key: string]: unknown }) {
    wait(true);
    fail("");
    notify("");
    try {
      const response = await request(body);
      if (!response) throw Error("Sesi panel berakhir.");
      if ("error" in response) throw Error(response.error);
      if (body?.action === "test_notice") {
        notify("Email uji dikirim ke " + body.recipient + ". Pengaturan tidak berubah.");
        return;
      }
      if (body?.action === "test_s3") {
        notify("Uji S3 berhasil untuk " + body.domain + ". Daftar, tulis, baca dan hapus berhasil. Pengaturan belum disimpan.");
        return;
      }
      setBackups(response.backups);
      setData(response);
      setRemote(body?.offsite === true);
      selectHistory(body?.action === "snapshots" ? body.address ?? "" : "");
      if (body && body.action !== "snapshots") {
        show(undefined);
        notify(body.action === "domain_assign" ? "Domain " + body.domain + " ditambahkan dan ditautkan ke pelanggan. Atur DNS (MX) domain ini secara terpisah."
          : body.action === "domain_remove" ? "Domain " + body.domain + " dihapus."
          : body.action === "notice_recipient" ? "Penerima notifikasi tersimpan untuk " + body.domain + "."
          : body.action === "audit_retention" ? "Retensi audit tersimpan untuk " + body.domain + "."
          : body.action === "notice_retry_policy" ? "Retry email tersimpan untuk " + body.domain + "."
          : body.action === "retry_policy" ? "Pengaturan retry tersimpan untuk " + body.domain + "."
          : body.action === "cancel_retry" ? "Retry dibatalkan untuk " + body.address + "."
          : body.action === "retry_now" ? "Retry berhasil untuk " + body.address + "."
          : body.action === "offsite" ? "Pengaturan S3 tersimpan. Koneksi diperiksa saat backup." : body.action === "schedule" ? "Jadwal dan retensi tersimpan untuk " + body.domain + "."
          : body.action === "backup" ? "Backup " + (body.offsite ? "S3 " : "") + body.address + " tersimpan (" + response.result?.slice(0, 12) + ")."
          : body.action === "restore" ? "Pemulihan " + body.address + " selesai di " + response.result + "."
          : "Pengaturan email tersimpan.");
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
    dialog.current?.showModal();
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
    <dialog
      ref={dialog}
      className="ops"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) close();
      }}
    >
      <div className="row between">
        <h2>Email internal</h2>
        <button disabled={busy} onClick={close}>Tutup</button>
      </div>
      {webmail && /^https?:\/\//.test(webmail) && <p><a href={webmail} target="_blank" rel="noreferrer">Buka webmail</a></p>}
      {status && <p role="status">{status}</p>}
      {error && <p role="alert">{error}</p>}
      {busy && <p role="status">Memproses pengaturan email…</p>}
      {!data && !busy && <button onClick={() => perform()}>Coba lagi</button>}
      {data && (
        <fieldset disabled={busy}>
          <p>Domain internal · {data.domains.join(", ")}</p>
          {data.assignments && <details>
            <summary style={{cursor:"pointer"}}>Domain email pelanggan</summary>
            <p>Setiap pelanggan memiliki satu domain email. Domain baru langsung diterima Postfix, tetapi MX di DNS diatur terpisah. Domain hanya dapat dihapus setelah semua mailbox dan aliasnya dihapus.</p>
            <ul>{data.assignments.map(item =>
              <li key={item.domain}>{item.domain} · {item.owner ?? "tanpa pemilik"}{" "}
                <button type="button" onClick={() => {
                  if (window.confirm("Hapus domain " + item.domain + " dari server email? Data mailbox yang sudah dihapus tidak dapat dipulihkan dari panel."))
                    void perform({action:"domain_remove",domain:item.domain});
                }}>Hapus</button>
              </li>)}
              {!data.assignments.length && <li>Belum ada domain.</li>}
            </ul>
            <form aria-label="Tambah domain email" onSubmit={event => {
              event.preventDefault();
              const fields = new FormData(event.currentTarget);
              void perform({action:"domain_assign",domain:String(fields.get("domain")).trim().toLowerCase(),owner:Number(fields.get("owner"))});
              event.currentTarget.reset();
            }}>
              <label>Domain <input name="domain" required maxLength={60} placeholder="toko.example.com" autoComplete="off"/></label>{" "}
              <label>Pelanggan <select name="owner" required defaultValue="">
                <option value="" disabled>Pilih pelanggan</option>
                {(data.customers ?? []).map(customer => <option key={customer.id} value={customer.id}>{customer.name}</option>)}
              </select></label>{" "}
              <button disabled={!data.customers?.length}>Tambah domain</button>
            </form>
          </details>}
          {backups.map(row => row.jobs?.length ? row.jobs.map(job =>
            <div key={row.address + job.kind}>
              <p role="alert" style={{color:"#b42318"}}>
                Backup S3 gagal untuk {row.address} · {job.kind === "automatic" ? "Harian" : "Manual"} · {job.error}
                {job.exhausted && " · Batas retry otomatis tercapai"}
                {job.paused && " · Percobaan ulang dijeda"}
                {job.nextRetry && <> · Percobaan berikutnya mulai {new Date(job.nextRetry).toLocaleString("id-ID")} (retry {job.attempt} dari {job.limit})</>}
              </p>
              <button disabled={job.paused} onClick={() => perform({action:"retry_now",address:row.address,kind:job.kind,token:job.token})}>Retry sekarang</button>{" "}
              <button onClick={() => {
                if (window.confirm("Batalkan retry " + (job.kind === "automatic" ? "harian" : "manual") + " untuk " + row.address + "? Snapshot yang ada tetap disimpan."))
                  void perform({action:"cancel_retry",address:row.address,kind:job.kind,token:job.token});
              }}>Batalkan retry</button>
            </div>) : row.error && <p role="alert" key={row.address}>Backup S3 gagal untuk {row.address} · {row.error}</p>)}
          <details>
            <summary style={{cursor:"pointer"}}>Retensi audit notifikasi email S3</summary>
            <p>Simpan 1–100 aktivitas terbaru per mailbox. Umur 0 menonaktifkan batas waktu. Timer memeriksa setiap menit saat WSL aktif dan menghapus catatan yang mencapai batas umur (1 hari = 24 jam). Kedua batas berlaku untuk seluruh domain.</p>
            <p>Pratinjau dan pembersihan sekali pakai menggunakan batas yang lebih ketat antara isian dan pengaturan tersimpan. Gunakan Simpan retensi audit untuk mengubah aturan otomatis.</p>
            {data.schedules.map(({domain,auditRetention,auditDays}) =>
              <div key={domain}>
                <AuditCleanup key={[auditRetention,auditDays].join("-")} domain={domain} auditRetention={auditRetention}
                  auditDays={auditDays} request={request} save={perform} cleaned={() => refreshAudit(n => n + 1)}/>
                <CleanupHistory domain={domain} request={request} version={[auditVersion,auditRetention,auditDays].join("-")}/>
              </div>)}
          </details>
          <details>
            <summary style={{cursor:"pointer"}}>Notifikasi email backup S3</summary>
            <p>Pilih satu mailbox untuk menerima pemberitahuan batas retry dan pemulihan seluruh domain. Email uji menggunakan pilihan saat ini tanpa menyimpannya.</p>
            {data.schedules.map(({domain,recipient}) =>
              <form key={domain + recipient} aria-label={"Notifikasi " + domain} onSubmit={event => {
                event.preventDefault();
                const value = String(new FormData(event.currentTarget).get("recipient") ?? "");
                const test = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "test";
                if (test && !value) {
                  fail("Pilih mailbox tujuan email uji terlebih dahulu.");
                  notify("");
                  return;
                }
                void perform({action:test ? "test_notice" : "notice_recipient", domain, recipient:value});
              }}>
                <label>Penerima {domain}
                  <select name="recipient" defaultValue={recipient}>
                    <option value="">Mailbox yang terdampak (bawaan)</option>
                    {data.mailboxes.filter(m => m.address.endsWith("@" + domain)).map(m =>
                      <option value={m.address} key={m.address}>{m.address}</option>)}
                  </select>
                </label>
                <button>Simpan penerima</button>{" "}
                <button value="test">Kirim email uji</button>
              </form>)}
          </details>
          {(["retry", "noticeRetry"] as const).map(field => {
            const email = field === "noticeRetry";
            return <details key={field}>
            <summary style={{cursor:"pointer"}}>{email ? "Retry pengiriman notifikasi email S3" : "Pengaturan retry S3"}</summary>
            <p>Jeda berlipat dua hingga maksimum. Batas tidak termasuk percobaan pertama. Isi 0 untuk mematikan retry otomatis. Perubahan berlaku untuk antrean yang masih tersimpan. {email && "Kirim ulang manual tidak mengurangi jatah otomatis."}</p>
            {data.schedules.map(({domain,[field]:retry}) =>
              <form key={domain + JSON.stringify(retry)} aria-label={(email ? "Retry email " : "Retry ") + domain} onSubmit={event => {
                event.preventDefault();
                const fields = new FormData(event.currentTarget);
                void perform({action:email ? "notice_retry_policy" : "retry_policy",domain,limit:Number(fields.get("limit")),initial:Number(fields.get("initial")),maximum:Number(fields.get("maximum"))});
              }}>
                <h3>{domain}</h3>
                <label>Batas retry otomatis<input required type="number" name="limit" min={0} max={30} defaultValue={retry.limit}/></label>
                <label>Jeda awal (menit)<input required type="number" name="initial" min={1} max={1440} defaultValue={retry.initial}/></label>
                <label>Jeda maksimum (menit)<input required type="number" name="maximum" min={1} max={1440} defaultValue={retry.maximum}/></label>
                <button>{email ? "Simpan retry email" : "Simpan retry"}</button>
              </form>)}
          </details>;
          })}
          {data.offsite.map(d => d.endpoint !== undefined && <details key={d.domain}>
            <summary style={{cursor:"pointer"}}>Backup offsite S3 · {d.domain} · {d.enabled ? "Aktif" : "Nonaktif"}</summary>
            <p>Jadwal dan retensi mengikuti backup lokal. Gunakan bucket khusus. Kosongkan kedua kunci untuk memakai kredensial tersimpan pada endpoint yang sama.</p>
            <form key={JSON.stringify(d)} onSubmit={event => {
              event.preventDefault();
              const form = event.currentTarget;
              const fields = new FormData(form);
              const enabled = fields.has("enabled");
              const test = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "test";
              if (!test && !window.confirm(enabled ? "Aktifkan pengiriman backup " + d.domain + " ke bucket ini?" : "Hentikan backup dan akses S3 tanpa menghapus snapshot?")) return;
              void perform({action:test ? "test_s3" : "offsite",domain:d.domain,enabled,endpoint:fields.get("endpoint"),bucket:fields.get("bucket"),region:fields.get("region"),access:fields.get("access"),secret:fields.get("secret")});
              if (!test) form.querySelectorAll<HTMLInputElement>('input[type=password]').forEach(input => input.value = "");
            }}>
              <label><input type="checkbox" name="enabled" defaultChecked={d.enabled} style={{width:"auto"}}/> Aktifkan S3</label>
              <label>Endpoint HTTPS<input name="endpoint" defaultValue={d.endpoint} placeholder="https://s3.example.com"/></label>
              <label>Bucket<input name="bucket" defaultValue={d.bucket}/></label>
              <label>Region<input name="region" defaultValue={d.region || "us-east-1"}/></label>
              <label>Access key<input type="password" autoComplete="new-password" name="access"/></label>
              <label>Secret key<input type="password" autoComplete="new-password" name="secret"/></label>
              <button>Simpan S3</button>{" "}
              <button value="test">Uji koneksi S3</button>
            </form>
          </details>)}
          <details>
            <summary style={{cursor: "pointer"}}>Backup otomatis dan retensi</summary>
            <p>Jadwal harian mengikuti UTC. Rotasi hanya menghapus backup otomatis terlama setelah backup berhasil. Backup manual tetap disimpan.</p>
            {data.schedules.map(s => (
              <form key={JSON.stringify([s.domain,s.enabled,s.time,s.keep,s.mailbox])} aria-label={"Jadwal " + s.domain} onSubmit={event => {
                event.preventDefault();
                const fields = new FormData(event.currentTarget);
                const keep = Number(fields.get("keep"));
                const enabled = fields.has("enabled");
                if (enabled && !window.confirm("Aktifkan backup harian untuk " + (fields.get("mailbox") || s.domain) + "? Hanya " + keep + " snapshot otomatis terbaru per mailbox yang akan disimpan.")) return;
                void perform({action:"schedule", domain:s.domain, enabled, time:fields.get("time"), keep, mailbox:fields.get("mailbox")});
              }}>
                <h3>{s.domain} · {s.enabled ? "Aktif" : "Nonaktif"}</h3>
                <label><input name="enabled" type="checkbox" defaultChecked={s.enabled} style={{width:"auto"}}/> Aktifkan backup otomatis</label>
                <label>Mailbox
                  <select name="mailbox" defaultValue={s.mailbox}>
                    <option value="">Semua mailbox di domain ini</option>
                    {data.mailboxes.filter(m => m.address.endsWith("@"+s.domain)).map(m => <option key={m.address}>{m.address}</option>)}
                  </select>
                </label>
                <label>Setiap hari (UTC)<input type="time" name="time" required defaultValue={s.time}/></label>
                <label>Snapshot otomatis per mailbox (1–90)<input type="number" name="keep" min="1" max="90" required defaultValue={s.keep}/></label>
                <button className="primary">Simpan jadwal</button>
                <p>{s.last ? "Proses terakhir " + new Date(s.last.time).toLocaleString("id-ID") + " · " + (s.last.total-s.last.failed) + " berhasil, " + s.last.failed + " gagal" : "Belum ada proses otomatis."}</p>
              </form>
            ))}
          </details>
          {form && (
            <form key={form + (form === "mailbox" ? mailbox?.address : alias?.address)} onSubmit={submit}>
              <h3>{form === "mailbox" ? (mailbox ? "Edit mailbox" : "Tambah mailbox") : (alias ? "Edit alias" : "Tambah alias")}</h3>
              <label>
                Alamat email
                <input name="address" type="email" required maxLength={80}
                  readOnly={Boolean(form === "mailbox" ? mailbox : alias)}
                  defaultValue={form === "mailbox" ? mailbox?.address : alias?.address} />
              </label>
              {form === "mailbox" ? (
                <>
                  <label>Kuota (MiB)
                    <input name="quota" type="number" min={1} max={1024} required defaultValue={mailbox?.quota ?? 100} />
                  </label>
                  <label>{mailbox ? "Kata sandi baru (opsional)" : "Kata sandi"}
                    <input name="password" type="password" autoComplete="new-password" required={!mailbox} minLength={12} maxLength={128} />
                  </label>
                </>
              ) : (
                <label>Mailbox tujuan
                  <select name="target" required defaultValue={alias?.target ?? ""}>
                    <option value="" disabled>Pilih mailbox</option>
                    {data.mailboxes.map((item) => <option key={item.address}>{item.address}</option>)}
                  </select>
                </label>
              )}
              <button type="button" onClick={() => show(undefined)}>Batal</button>{" "}
              <button type="submit" className="primary">Simpan</button>
            </form>
          )}
          <div className="row between"><h3>Mailbox</h3><button onClick={() => startMailbox()}>Tambah mailbox</button></div>
          <button onClick={() => perform()}>Perbarui pemakaian</button>
          {data.mailboxes.map((item) => {
            const { address, quota, usedKiB } = item;
            const percent = usedKiB === null ? null : 100 * usedKiB / (quota * 1024);
            return <section key={address} style={{paddingBlock: 12, borderBottom: "1px solid #ddd"}}>
              <strong>{address}</strong>
              <div>
                {percent === null ? "Pemakaian tidak tersedia / " + quota + " MiB" : <>
                  <meter aria-label={"Pemakaian " + address} min={0} max={100} high={85} optimum={0} value={Math.min(percent, 100)} />{" "}
                  {usedKiB! < 1024 ? usedKiB + " KiB" : (usedKiB! / 1024).toFixed(2) + " MiB"} / {quota} MiB ({percent.toFixed(1)}%)
                </>}
              </div>
              <button aria-label={"Edit " + address} onClick={() => startMailbox(item)}>Edit</button>{" "}
              <button onClick={() => perform({ action: "backup", address })}>Backup</button>{" "}
              <button aria-expanded={history === address && !remote} onClick={() => history === address && !remote ? selectHistory("") : perform({action: "snapshots", address})}>Restore</button>
              {backups.filter(row => row.address === address).map(row =>
                <p key={address}>Backup S3 terakhir · {row.automatic ? "Otomatis" : "Manual"} · {new Date(row.time).toLocaleString("id-ID")} · {row.cancelled ? "Gagal · Retry dibatalkan" : row.error
                  ? "Gagal" + (row.lastSuccess ? " · Terakhir berhasil " + new Date(row.lastSuccess).toLocaleString("id-ID") : "")
                  : "Berhasil · " + row.snapshot?.slice(0,12)}</p>)}
              {backups.filter(row => row.address === address).map(row =>
                <BackupHistory auditVersion={auditVersion} schedule={data.schedules.find(s => address.endsWith("@" + s.domain))} key={address} row={row} request={request}/>)}
              {data.offsite.some(d => d.enabled && address.endsWith("@" + d.domain)) && <>
                {!backups.some(row => row.address === address) && <p>Belum ada catatan backup S3.</p>}
                <button onClick={() => perform({action:"backup", address, offsite:true})}>Backup S3</button>
                <button aria-expanded={history === address && remote} onClick={() => history === address && remote ? selectHistory("") : perform({action:"snapshots",address,offsite:true})}>Restore S3</button>
              </>}
              {history === address && <>
                <strong>{remote ? "Snapshot S3" : "Snapshot lokal"}</strong>
                <p>{data.snapshots?.length ? "Pilih backup untuk dipulihkan ke folder terpisah. Pesan aktif tetap tersimpan." : "Belum ada backup."}</p>
                {data.snapshots?.map(({id, time, automatic}) => (
                  <div className="fileline" key={id}>
                    <span>{automatic ? "Otomatis" : "Manual"} · {new Date(time).toLocaleString("id-ID")} · {id.slice(0,12)}</span>
                    <button onClick={() => {
                      if (window.confirm("Pulihkan " + address + " ke folder Restore-" + id.slice(0,12) + "?"))
                        void perform({action: "restore", address, offsite:remote, snapshot: id});
                    }}>Pulihkan</button>
                  </div>
                ))}
              </>}
            </section>;
          })}
          <div className="row between"><h3>Alias</h3><button disabled={!data.mailboxes.length} onClick={() => startAlias()}>Tambah alias</button></div>
          {data.aliases.length === 0 && <p>Belum ada alias.</p>}
          {data.aliases.map((item) => (
            <div className="fileline" key={item.address}>
              <span>{item.address} → {item.target}</span>
              <button aria-label={"Edit " + item.address} onClick={() => startAlias(item)}>Edit</button>
              <button aria-label={"Hapus " + item.address} className="danger" onClick={() => {
                if (window.confirm("Hapus alias " + item.address + "?")) {
                  void perform({ action: "remove_alias", address: item.address });
                }
              }}>Hapus</button>
            </div>
          ))}
        </fieldset>
      )}
    </dialog>
  );
}
