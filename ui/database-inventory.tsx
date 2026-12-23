import React, { useEffect, useRef, useState } from "react";
import { stamp, t } from "./i18n";

export type DatabaseSite = {
  id: number;
  domain?: string;
  owner?: string;
  ownerId?: number;
  state?: string;
  paused?: number;
  blocked?: number;
  deletePhase?: "waiting" | "purging" | "failed" | null;
};
type DatabaseObject = { name: string; kind: "table" | "view" | "other"; bytes: number };
type DatabaseInspection = { present: boolean; tables: number; bytes: number; time: number; items?: DatabaseObject[]; truncated?: boolean };

/** Inventory from the already role-filtered site list; this is not a live MariaDB inspection. */
export function DatabaseInventory({ sites, admin, actorId, close, backup }: {
  sites: DatabaseSite[];
  admin: boolean;
  actorId: number;
  close: () => void;
  backup: (site: DatabaseSite) => void;
}) {
  const [query, setQuery] = useState("");
  const [checking, setChecking] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [inspections, setInspections] = useState<Record<number, DatabaseInspection>>({});
  const [detailSite, setDetailSite] = useState<number | null>(null);
  const [objectQuery, setObjectQuery] = useState("");
  const active = useRef(true);
  const pending = useRef(false);
  useEffect(() => () => { active.current = false; }, []);
  async function inspect(site: DatabaseSite) {
    if (pending.current) return;
    pending.current = true;
    setChecking(site.id);
    setError("");
    setInspections((previous) => {
      const next = { ...previous };
      delete next[site.id];
      return next;
    });
    async function post(body: object) {
      const response = await fetch("/api/ops", { method: "POST", headers: { "X-Hera": "1", "Content-Type": "application/json" }, body: JSON.stringify({ site: site.id, kind: "database_inspect", ...body }) });
      if (!response.ok) throw Error((await response.text()) || t("Permintaan gagal."));
      return response.json();
    }
    try {
      const { job } = await post({ payload: {} });
      const deadline = Date.now() + 288_000;
      while (Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, 400));
        if (!active.current) return;
        const reply = await post({ job });
        if (reply.state === "error") throw Error(reply.result?.error || t("Permintaan gagal."));
        if (reply.state === "done") {
          const result = reply.result;
          if (typeof result?.present !== "boolean" || !Number.isSafeInteger(result.tables) || result.tables < 0 || !Number.isSafeInteger(result.bytes) || result.bytes < 0) throw Error(t("Respons database tidak valid."));
          if (result.items !== undefined && (!Array.isArray(result.items) || result.items.length > 100 || typeof result.truncated !== "boolean" || result.items.some((item: DatabaseObject) => typeof item?.name !== "string" || !item.name || item.name.length > 256 || !["table", "view", "other"].includes(item.kind) || !Number.isSafeInteger(item.bytes) || item.bytes < 0))) throw Error(t("Respons database tidak valid."));
          if (active.current) setInspections((previous) => ({ ...previous, [site.id]: { ...result, time: Date.now() } }));
          return;
        }
      }
      throw Error(t("Waktu tunggu habis. Periksa status sebelum mengulang."));
    } catch (exception) {
      if (active.current) setError((exception as Error).message);
    } finally {
      pending.current = false;
      if (active.current) setChecking(null);
    }
  }
  const filter = query.trim().toLowerCase();
  const rows = sites.filter((site) =>
    [site.domain, site.owner, `hp_panel_${site.id}`].some((value) => value?.toLowerCase().includes(filter)),
  );
  if (detailSite !== null) {
    const site = sites.find((item) => item.id === detailSite);
    const result = site && (admin || site.ownerId === actorId) ? inspections[site.id] : undefined;
    return <section className="workspace-card database-inventory" aria-labelledby="database-objects-title">
      <div className="row between database-heading">
        <div><h1 id="database-objects-title">{t("Tabel dan view")}</h1><p>{site?.domain || `#${detailSite}`}</p></div>
        <button type="button" className="secondary" onClick={() => setDetailSite(null)}>{t("Kembali ke database")}</button>
      </div>
      {!result?.items ? <p className="database-empty">{t("Hasil pemeriksaan tidak tersedia.")}</p> : <>
        <p className="database-note">{t("Hasil pemeriksaan pada {time}. Ukuran adalah perkiraan MariaDB; daftar ini hanya untuk melihat metadata.", { time: stamp(result.time) })}</p>
        {result.truncated && <p role="status">{t("Daftar mungkin tidak lengkap karena batas 100 objek atau perubahan saat pemeriksaan.")}</p>}
        <label className="database-search">{t("Cari tabel atau view")}
          <input type="search" value={objectQuery} onChange={(event) => setObjectQuery(event.target.value)} placeholder={t("Nama tabel atau view")} />
        </label>
        {!result.items.length && <p className="database-empty">{t("Tidak ada tabel atau view.")}</p>}
        {result.items.length > 0 && !result.items.some((item) => item.name.toLowerCase().includes(objectQuery.trim().toLowerCase())) && <p className="database-empty">{t("Tidak ada hasil.")}</p>}
        <div className="database-objects">{result.items.filter((item) => item.name.toLowerCase().includes(objectQuery.trim().toLowerCase())).map((item) => <div className="database-object" key={item.name}>
          <div><bdi>{item.name}</bdi><small>{item.kind === "table" ? t("Tabel") : item.kind === "view" ? t("View") : t("Objek lain")}</small></div>
          <span>{t("Perkiraan {size} MiB", { size: (item.bytes / 1048576).toFixed(2) })}</span>
        </div>)}</div>
      </>}
    </section>;
  }
  return <section className="workspace-card database-inventory" aria-labelledby="database-inventory-title">
    <div className="row between database-heading">
      <div><h1 id="database-inventory-title">{t("Database situs")}</h1><p>{t("Inventaris database bawaan berdasarkan situs yang dapat Anda lihat.")}</p></div>
      <button type="button" className="secondary" onClick={close}>{t("Kembali ke daftar")}</button>
    </div>
    <p className="database-note">{t("Nama berasal dari konfigurasi situs. Pemilik situs dan admin dapat memeriksa MariaDB; membuat database atau pengguna tambahan belum tersedia.")}</p>
    {error && <p className="database-error" role="alert">{error === "Database tidak dapat diperiksa. Periksa layanan MariaDB." ? t("Database tidak dapat diperiksa. Periksa layanan MariaDB.") : t(error)}</p>}
    <label className="database-search">{t("Cari database atau situs")}
      <input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder={t("Nama database, domain atau pemilik")} />
    </label>
    {!rows.length && <p className="database-empty">{filter ? t("Tidak ada hasil.") : t("Belum ada situs.")}</p>}
    <div className="database-list">
      {rows.map((site) => <article className="database-item" key={site.id}>
        <div className="database-item-main">
          <h2>{site.domain || `#${site.id}`}</h2>
          <p><span>{t("Nama database yang ditetapkan")}</span> <code>{`hp_panel_${site.id}`}</code></p>
          {site.owner && <p><span>{t("Pemilik")}</span> {site.owner}</p>}
          {inspections[site.id] && <p className="database-inspection"><span>{t("Pemeriksaan MariaDB")} · {stamp(inspections[site.id].time)}</span>
            {inspections[site.id].present ? t("Ditemukan · {tables} tabel/view · perkiraan {size} MiB", { tables: inspections[site.id].tables, size: (inspections[site.id].bytes / 1048576).toFixed(2) }) : t("Database tidak ditemukan.")}</p>}
        </div>
        <div className="database-item-status">
          <small>{t("Status situs")}</small>
          <strong>{site.blocked || site.paused ? t("Ditangguhkan") : site.deletePhase ? t("Dalam penghapusan") : site.state === "ready" ? t("Siap") : site.state === "failed" ? t("Gagal") : site.state ? t("Diproses") : t("Belum diterapkan")}</strong>
          {(admin || site.ownerId === actorId) && site.state === "ready" && !site.blocked && !site.paused && !site.deletePhase && <button type="button" disabled={checking !== null} aria-label={t("Periksa database ") + (site.domain || `#${site.id}`)} onClick={() => void inspect(site)}>{checking === site.id ? t("Memeriksa…") : t("Periksa database")}</button>}
          {(admin || site.ownerId === actorId) && inspections[site.id]?.present && inspections[site.id]?.items && <button type="button" onClick={() => { setObjectQuery(""); setDetailSite(site.id); }} aria-label={t("Lihat tabel ") + (site.domain || `#${site.id}`)}>{t("Lihat tabel")}</button>}
          {admin && site.state === "ready" && !site.blocked && !site.paused && !site.deletePhase && <button type="button" disabled={checking !== null} onClick={() => backup(site)}>{t("Backup situs")}</button>}
        </div>
      </article>)}
    </div>
  </section>;
}
