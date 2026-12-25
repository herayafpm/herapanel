import React, { useEffect, useRef, useState } from "react";
import { t } from "./i18n";
import { Icon } from "./icons";

type BandwidthSite = { id: number; domain?: string; state?: string; blocked?: number; paused?: number; deletePhase?: string | null };
type Month = { month: string; requests: number; bytes: number; errors: number };
type Summary = { requests: number; bytes: number; errors: number; truncated: boolean; history: Month[] };
type Entry = Summary | "loading" | { error: string };

function isMonth(value: any): value is Month {
  return !!value && typeof value.month === "string" && /^[0-9]{4}-(0[1-9]|1[0-2])$/.test(value.month)
    && Number.isSafeInteger(value.requests) && value.requests >= 0
    && Number.isSafeInteger(value.bytes) && value.bytes >= 0
    && Number.isSafeInteger(value.errors) && value.errors >= 0;
}

function isSummary(value: any): value is Summary {
  return !!value && Number.isSafeInteger(value.requests) && value.requests >= 0
    && Number.isSafeInteger(value.bytes) && value.bytes >= 0
    && Number.isSafeInteger(value.errors) && value.errors >= 0 && typeof value.truncated === "boolean"
    && Array.isArray(value.history) && value.history.length <= 18 && value.history.every(isMonth);
}

export function Bandwidth({ sites, close }: { sites: BandwidthSite[]; close: () => void }) {
  const visible = sites.filter((site) => site.state === "ready" && !site.blocked && !site.paused && !site.deletePhase);
  const [results, setResults] = useState<Record<number, Entry>>({});
  const [busy, setBusy] = useState(false);
  const active = useRef(true);
  useEffect(() => () => { active.current = false; }, []);

  async function operation(siteId: number): Promise<Summary> {
    async function post(body: object) {
      const response = await fetch("/api/ops", { method: "POST", headers: { "X-Hera": "1", "Content-Type": "application/json" }, body: JSON.stringify({ site: siteId, kind: "bandwidth", ...body }) });
      if (!response.ok) throw Error((await response.text()) || t("Permintaan gagal."));
      return response.json();
    }
    const { job } = await post({ payload: {} });
    const deadline = Date.now() + 288_000;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 400));
      if (!active.current) throw Error(t("Sesi panel berakhir."));
      const reply = await post({ job });
      if (reply.state === "error") throw Error(reply.result?.error || t("Permintaan gagal."));
      if (reply.state === "done") {
        if (!isSummary(reply.result)) throw Error(t("Respons bandwidth tidak valid."));
        return reply.result;
      }
    }
    throw Error(t("Waktu tunggu habis. Periksa status sebelum mengulang."));
  }

  async function load() {
    if (busy) return;
    setBusy(true);
    setResults(Object.fromEntries(visible.map((site) => [site.id, "loading"])));
    await Promise.all(visible.map(async (site) => {
      try {
        const summary = await operation(site.id);
        if (active.current) setResults((previous) => ({ ...previous, [site.id]: summary }));
      } catch (reason) {
        if (active.current) setResults((previous) => ({ ...previous, [site.id]: { error: (reason as Error).message } }));
      }
    }));
    if (active.current) setBusy(false);
  }

  useEffect(() => { void load(); }, [sites.map((site) => site.id).join(",")]);
  const loaded = visible.map((site) => results[site.id]).filter((entry): entry is Summary => isSummary(entry));
  const total = loaded.reduce((sum, entry) => ({ requests: sum.requests + entry.requests, bytes: sum.bytes + entry.bytes, errors: sum.errors + entry.errors }), { requests: 0, bytes: 0, errors: 0 });
  const amount = (bytes: number) => bytes >= 1073741824
    ? (bytes / 1073741824).toFixed(2) + " " + t("GiB")
    : (bytes / 1048576).toFixed(2) + " " + t("MiB");

  return <section className="workspace-card database-inventory" aria-labelledby="bandwidth-title">
    <div className="row between database-heading">
      <div><h1 id="bandwidth-title"><span className="title-icon"><Icon name="monitor" /></span><span>{t("Bandwidth situs")}</span></h1><p>{t("Ringkasan dari log akses Nginx dan OpenLiteSpeed yang masih tersimpan.")}</p></div>
      <button type="button" className="secondary" onClick={close}>{t("Kembali ke daftar")}</button>
    </div>
    <p className="database-note">{t("Jumlah permintaan, byte terkirim, dan respons 4xx/5xx dihitung dari log akses yang masih tersimpan (maksimal enam berkas per situs). Angka ini bukan tagihan bandwidth; riwayat bulanan menyimpan nilai tertinggi dari pemindaian berkala dan dapat terpengaruh rotasi log.")}</p>
    <div className="row">
      <p role="status">{t("Total")} {total.requests} {t("permintaan")} · {amount(total.bytes)} · {total.errors} {t("error")}</p>
      <button type="button" disabled={busy} onClick={() => { void load(); }}>{busy ? t("Memuat…") : t("Muat ulang bandwidth")}</button>
    </div>
    {!visible.length && <p className="database-empty">{t("Belum ada situs siap.")}</p>}
    <div className="database-list">{visible.map((site) => {
      const entry = results[site.id];
      const months = entry && entry !== "loading" && !("error" in entry) ? entry.history.slice(-6) : [];
      const peak = Math.max(1, ...months.map((item) => item.bytes));
      return <article className="database-item" key={site.id}>
        <div>
          <h2>{site.domain || `#${site.id}`}</h2>
          {(!entry || entry === "loading") ? <p>{t("Memuat ringkasan…")}</p>
            : "error" in entry ? <p role="alert">{t(entry.error)}</p>
            : <p>{t("Permintaan:")} {entry.requests} · {t("Terkirim:")} {amount(entry.bytes)} · {t("Error 4xx/5xx:")} {entry.errors}{entry.truncated ? " · " + t("dibatasi") : ""}</p>}
          {entry && entry !== "loading" && !("error" in entry) && (months.length === 0
            ? <p>{t("Belum ada riwayat bandwidth bulanan.")}</p>
            : <>
              <svg role="img" aria-label={t("Grafik bandwidth bulanan")} viewBox="0 0 240 60" width="240" height="60" style={{ display: "block", color: "var(--blue)", maxWidth: "100%" }}>
                {months.map((item, index) => {
                  const slot = 240 / months.length;
                  const height = Math.max(2, Math.round(48 * item.bytes / peak));
                  return <rect key={item.month} x={Math.round(index * slot) + 2} y={54 - height} width={Math.max(2, Math.round(slot) - 4)} height={height} fill="currentColor" rx="2"><title>{item.month + " · " + amount(item.bytes)}</title></rect>;
                })}
              </svg>
              <p>{t("Riwayat bulanan:")} {months.map((item) => `${item.month} ${item.requests} ${t("permintaan")} · ${amount(item.bytes)} · ${item.errors} ${t("error")}`).join(" | ")}</p>
            </>)}
        </div>
      </article>;
    })}</div>
  </section>;
}
