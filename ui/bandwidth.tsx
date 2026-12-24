import React, { useEffect, useRef, useState } from "react";
import { t } from "./i18n";

type BandwidthSite = { id: number; domain?: string; state?: string; blocked?: number; paused?: number; deletePhase?: string | null };
type Summary = { requests: number; bytes: number; errors: number; truncated: boolean };
type Entry = Summary | "loading" | { error: string };

function isSummary(value: any): value is Summary {
  return !!value && Number.isSafeInteger(value.requests) && value.requests >= 0
    && Number.isSafeInteger(value.bytes) && value.bytes >= 0
    && Number.isSafeInteger(value.errors) && value.errors >= 0 && typeof value.truncated === "boolean";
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
      <div><h1 id="bandwidth-title">{t("Bandwidth situs")}</h1><p>{t("Ringkasan dari log akses Nginx yang masih tersimpan.")}</p></div>
      <button type="button" className="secondary" onClick={close}>{t("Kembali ke daftar")}</button>
    </div>
    <p className="database-note">{t("Jumlah permintaan, byte terkirim, dan respons 4xx/5xx dihitung dari log akses yang masih tersimpan (maksimal enam berkas per situs). Angka ini bukan tagihan bandwidth; situs OpenLiteSpeed belum memiliki log akses.")}</p>
    <div className="row">
      <p role="status">{t("Total")} {total.requests} {t("permintaan")} · {amount(total.bytes)} · {total.errors} {t("error")}</p>
      <button type="button" disabled={busy} onClick={() => { void load(); }}>{busy ? t("Memuat…") : t("Muat ulang bandwidth")}</button>
    </div>
    {!visible.length && <p className="database-empty">{t("Belum ada situs siap.")}</p>}
    <div className="database-list">{visible.map((site) => {
      const entry = results[site.id];
      return <article className="database-item" key={site.id}>
        <div>
          <h2>{site.domain || `#${site.id}`}</h2>
          {(!entry || entry === "loading") ? <p>{t("Memuat ringkasan…")}</p>
            : "error" in entry ? <p role="alert">{t(entry.error)}</p>
            : <p>{t("Permintaan:")} {entry.requests} · {t("Terkirim:")} {amount(entry.bytes)} · {t("Error 4xx/5xx:")} {entry.errors}{entry.truncated ? " · " + t("dibatasi") : ""}</p>}
        </div>
      </article>;
    })}</div>
  </section>;
}
