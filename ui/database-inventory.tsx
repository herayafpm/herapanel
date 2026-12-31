import React, { useEffect, useRef, useState } from "react";
import { stamp, t } from "./i18n";
import { Icon } from "./icons";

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
type DatabaseUser = { name: string; suffix: string; privilege: "read" | "write"; extras: { suffix: string; privilege: "read" | "write" }[] };
type DatabaseExtra = { name: string; suffix: string };

/** Inventory from the already role-filtered site list; this is not a live MariaDB inspection. */
export function DatabaseInventory({ sites, admin, actorId, phpmyadmin, close, backup }: {
  sites: DatabaseSite[];
  admin: boolean;
  actorId: number;
  phpmyadmin?: string;
  close: () => void;
  backup: (site: DatabaseSite) => void;
}) {
  const [query, setQuery] = useState("");
  const [checking, setChecking] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [inspections, setInspections] = useState<Record<number, DatabaseInspection>>({});
  const [detailSite, setDetailSite] = useState<number | null>(null);
  const [objectQuery, setObjectQuery] = useState("");
  const [usersSite, setUsersSite] = useState<number | null>(null);
  const [users, setUsers] = useState<DatabaseUser[] | null>(null);
  const [userBusy, setUserBusy] = useState(false);
  const [userError, setUserError] = useState("");
  const [userStatus, setUserStatus] = useState("");
  const [editingUser, setEditingUser] = useState("");
  const [userSuffix, setUserSuffix] = useState("");
  const [userPassword, setUserPassword] = useState("");
  const [userPrivilege, setUserPrivilege] = useState<"read" | "write">("write");
  const [userExtraPrivileges, setUserExtraPrivileges] = useState<Record<string, "none" | "read" | "write">>({});
  const [extras, setExtras] = useState<DatabaseExtra[] | null>(null);
  const [extraSuffix, setExtraSuffix] = useState("");
  const [extraBusy, setExtraBusy] = useState(false);
  const [extraError, setExtraError] = useState("");
  const [extraStatus, setExtraStatus] = useState("");
  const active = useRef(true);
  const pending = useRef(false);
  useEffect(() => () => { active.current = false; }, []);

  async function operation(siteId: number, kind: string, payload: object): Promise<any | null> {
    async function post(body: object) {
      const response = await fetch("/api/ops", { method: "POST", headers: { "X-Hera": "1", "Content-Type": "application/json" }, body: JSON.stringify({ site: siteId, kind, ...body }) });
      if (!response.ok) throw Error((await response.text()) || t("Permintaan gagal."));
      return response.json();
    }
    const { job } = await post({ payload });
    const deadline = Date.now() + 288_000;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 400));
      if (!active.current) return null;
      const reply = await post({ job });
      if (reply.state === "error") throw Error(reply.result?.error || t("Permintaan gagal."));
      if (reply.state === "done") return reply.result;
    }
    throw Error(t("Waktu tunggu habis. Periksa status sebelum mengulang."));
  }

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
    try {
      const result = await operation(site.id, "database_inspect", {});
      if (!result) return;
      if (typeof result?.present !== "boolean" || !Number.isSafeInteger(result.tables) || result.tables < 0 || !Number.isSafeInteger(result.bytes) || result.bytes < 0) throw Error(t("Respons database tidak valid."));
      if (result.items !== undefined && (!Array.isArray(result.items) || result.items.length > 100 || typeof result.truncated !== "boolean" || result.items.some((item: DatabaseObject) => typeof item?.name !== "string" || !item.name || item.name.length > 256 || !["table", "view", "other"].includes(item.kind) || !Number.isSafeInteger(item.bytes) || item.bytes < 0))) throw Error(t("Respons database tidak valid."));
      if (active.current) setInspections((previous) => ({ ...previous, [site.id]: { ...result, time: Date.now() } }));
    } catch (exception) {
      if (active.current) setError((exception as Error).message);
    } finally {
      pending.current = false;
      if (active.current) setChecking(null);
    }
  }

  function parseUsers(result: any): DatabaseUser[] {
    if (!result || !Array.isArray(result.users) || result.users.length > 5 || result.users.some((user: any) =>
      !user || typeof user.name !== "string" || !/^hp_panel_[1-9][0-9]{0,11}_[a-z][a-z0-9_]{0,15}$/.test(user.name)
      || typeof user.suffix !== "string" || !/^[a-z][a-z0-9_]{0,15}$/.test(user.suffix)
      || !["read", "write"].includes(user.privilege)
      || !Array.isArray(user.extras) || user.extras.length > 5
      || user.extras.some((grant: any) => !grant || typeof grant.suffix !== "string"
        || !/^[a-z][a-z0-9_]{0,11}$/.test(grant.suffix) || !["read", "write"].includes(grant.privilege))
      || new Set(user.extras.map((grant: { suffix: string }) => grant.suffix)).size !== user.extras.length)) throw Error(t("Respons pengguna database tidak valid."));
    return result.users;
  }

  async function loadUsers(siteId: number) {
    setUserBusy(true);
    setUserError("");
    try {
      const result = await operation(siteId, "db_users", {});
      if (result && active.current) setUsers(parseUsers(result));
    } catch (exception) {
      if (active.current) setUserError((exception as Error).message);
    } finally {
      if (active.current) setUserBusy(false);
    }
  }

  async function submitUser(siteId: number) {
    if (userBusy || !userSuffix.trim()) return;
    setUserBusy(true);
    setUserError("");
    setUserStatus("");
    try {
      const extraPayload = Object.keys(userExtraPrivileges).sort()
        .filter((suffix) => userExtraPrivileges[suffix] !== "none"
          && (extras === null || extras.some((item) => item.suffix === suffix)))
        .map((suffix) => ({ suffix, privilege: userExtraPrivileges[suffix] }));
      const result = await operation(siteId, "db_user_save", { suffix: userSuffix.trim(), password: userPassword, privilege: userPrivilege, extras: extraPayload });
      if (!result) return;
      setUsers(parseUsers(result));
      if (editingUser) setUserStatus(t("Pengguna database diperbarui."));
      else setUserStatus(t("Pengguna database ditambahkan."));
      setEditingUser("");
      setUserSuffix("");
      setUserPassword("");
      setUserPrivilege("write");
      setUserExtraPrivileges({});
    } catch (exception) {
      if (active.current) setUserError((exception as Error).message);
    } finally {
      if (active.current) setUserBusy(false);
    }
  }

  async function removeUser(siteId: number, user: DatabaseUser) {
    if (userBusy || !window.confirm(t("Hapus pengguna database ini? Aplikasi yang memakai pengguna ini akan kehilangan akses."))) return;
    setUserBusy(true);
    setUserError("");
    setUserStatus("");
    try {
      const result = await operation(siteId, "db_user_delete", { suffix: user.suffix });
      if (!result) return;
      setUsers(parseUsers(result));
      setUserStatus(t("Pengguna database dihapus."));
      if (editingUser === user.suffix) {
        setEditingUser("");
        setUserSuffix("");
        setUserPassword("");
        setUserExtraPrivileges({});
      }
    } catch (exception) {
      if (active.current) setUserError((exception as Error).message);
    } finally {
      if (active.current) setUserBusy(false);
    }
  }

  function parseExtras(result: any, siteId: number): DatabaseExtra[] {
    const pattern = new RegExp("^hp_panel_" + siteId + "_[a-z][a-z0-9_]{0,11}$");
    if (!result || !Array.isArray(result.databases) || result.databases.length > 5 || result.databases.some((item: any) =>
      !item || typeof item.suffix !== "string" || !/^[a-z][a-z0-9_]{0,11}$/.test(item.suffix)
      || typeof item.name !== "string" || item.name !== "hp_panel_" + siteId + "_" + item.suffix || !pattern.test(item.name)))
      throw Error(t("Respons database tambahan tidak valid."));
    return result.databases;
  }

  async function loadExtras(siteId: number) {
    setExtraBusy(true);
    setExtraError("");
    setExtraStatus("");
    try {
      const result = await operation(siteId, "db_extras", {});
      if (result && active.current) setExtras(parseExtras(result, siteId));
    } catch (exception) {
      if (active.current) setExtraError((exception as Error).message);
    } finally {
      if (active.current) setExtraBusy(false);
    }
  }

  async function submitExtra(siteId: number) {
    if (extraBusy || !extraSuffix.trim()) return;
    setExtraBusy(true);
    setExtraError("");
    setExtraStatus("");
    try {
      const result = await operation(siteId, "db_extra_create", { suffix: extraSuffix.trim() });
      if (!result) return;
      setExtras(parseExtras(result, siteId));
      setExtraStatus(t("Database tambahan dibuat."));
      setExtraSuffix("");
    } catch (exception) {
      if (active.current) setExtraError((exception as Error).message);
    } finally {
      if (active.current) setExtraBusy(false);
    }
  }

  async function removeExtra(siteId: number, extra: DatabaseExtra) {
    if (extraBusy || !window.confirm(t("Hapus database tambahan {name}? Seluruh tabel di dalamnya akan dihapus permanen.", { name: extra.name }))) return;
    setExtraBusy(true);
    setExtraError("");
    setExtraStatus("");
    try {
      const result = await operation(siteId, "db_extra_delete", { suffix: extra.suffix });
      if (!result) return;
      setExtras(parseExtras(result, siteId));
      setUserExtraPrivileges((previous) => {
        const next = { ...previous };
        delete next[extra.suffix];
        return next;
      });
      setExtraStatus(t("Database tambahan dihapus."));
      void loadUsers(siteId);
    } catch (exception) {
      if (active.current) setExtraError((exception as Error).message);
    } finally {
      if (active.current) setExtraBusy(false);
    }
  }

  function resetUserForm() {
    setEditingUser("");
    setUserSuffix("");
    setUserPassword("");
    setUserPrivilege("write");
    setUserExtraPrivileges({});
    setUserError("");
    setUserStatus("");
  }

  function editUser(user: DatabaseUser) {
    setEditingUser(user.suffix);
    setUserSuffix(user.suffix);
    setUserPassword("");
    setUserPrivilege(user.privilege);
    setUserExtraPrivileges({
      ...Object.fromEntries((extras ?? []).map((item) => [item.suffix, "none" as const])),
      ...Object.fromEntries(user.extras.map((grant) => [grant.suffix, grant.privilege])),
    });
    setUserError("");
    setUserStatus("");
  }

  const filter = query.trim().toLowerCase();
  const rows = sites.filter((site) =>
    [site.domain, site.owner, `hp_panel_${site.id}`].some((value) => value?.toLowerCase().includes(filter)),
  );
  if (usersSite !== null) {
    const site = sites.find((item) => item.id === usersSite);
    const prefix = `hp_panel_${usersSite}_`;
    return <section className="workspace-card database-inventory" aria-labelledby="database-users-title">
      <div className="row between database-heading">
        <div><h1 id="database-users-title"><span className="title-icon"><Icon name="users" /></span><span>{t("Pengguna database")}</span></h1><p>{site?.domain || `#${usersSite}`} · <code>{`hp_panel_${usersSite}`}</code></p></div>
        <button type="button" className="icon-action" title={t("Kembali ke database")} aria-label={t("Kembali ke database")} onClick={() => { resetUserForm(); setUsersSite(null); }}><Icon name="arrow" /></button>
      </div>
      <p className="database-note">{t("Kelola pengguna MariaDB tambahan untuk database utama dan database tambahan situs yang dipilih. Maksimal 5 pengguna. Kata sandi tidak disimpan atau ditampilkan oleh panel.")}</p>
      {userError && <p className="database-error" role="alert">{t(userError)}</p>}
      {userStatus && <p role="status">{userStatus}</p>}
      <fieldset disabled={userBusy}>
        <div className="row between"><h2>{t("Daftar pengguna")}</h2><button type="button" onClick={resetUserForm}>{t("Pengguna baru")}</button></div>
        {users === null && !userError && <p className="database-empty">{t("Memuat pengguna…")}</p>}
        {users && !users.length && <p className="database-empty">{t("Belum ada pengguna database tambahan.")}</p>}
        {users && users.length > 0 && <div className="database-list">{users.map((user) => <div className="database-object" key={user.name}>
          <div><bdi>{user.name}</bdi><small>{user.privilege === "read" ? t("Hanya baca") : t("Baca dan tulis")}</small>
            {user.extras.length > 0 && <small>{t("Database tambahan")}: {user.extras.map((grant) => `${grant.suffix} (${grant.privilege === "read" ? t("Hanya baca") : t("Baca dan tulis")})`).join(", ")}</small>}</div>
          <button type="button" aria-label={t("Edit ") + user.name} onClick={() => editUser(user)}>{t("Edit")}</button>
          <button type="button" className="danger" aria-label={t("Hapus ") + user.name} onClick={() => { void removeUser(usersSite, user); }}>{t("Hapus")}</button>
        </div>)}</div>}
        <form onSubmit={(event) => { event.preventDefault(); void submitUser(usersSite); }}>
          <h2>{editingUser ? t("Edit pengguna database") : t("Tambah pengguna database")}</h2>
          <p>{t("Nama lengkap:")} <code>{prefix}{userSuffix || "…"}</code></p>
          <label>{t("Akhiran nama pengguna")}<input value={userSuffix} placeholder={t("contoh: toko")} readOnly={!!editingUser} required pattern="[a-z][a-z0-9_]{0,15}" maxLength={16} onChange={(event) => { setUserSuffix(event.target.value); setUserError(""); setUserStatus(""); }} /></label>
          <p>{t("1–16 huruf kecil, angka atau garis bawah; diawali huruf.")}</p>
          <label>{editingUser ? t("Kata sandi baru (opsional)") : t("Kata sandi")}<input type="password" placeholder={t("Minimal 12 karakter")} autoComplete="new-password" required={!editingUser} minLength={12} maxLength={128} value={userPassword} onChange={(event) => setUserPassword(event.target.value)} /></label>
          <p>{t("Minimal 12 karakter. Kosongkan saat mengedit untuk mempertahankan kata sandi.")}</p>
          <label>{t("Hak akses")}<select aria-label={t("Hak akses")} value={userPrivilege} onChange={(event) => setUserPrivilege(event.target.value as "read" | "write")}><option value="read">{t("Hanya baca")}</option><option value="write">{t("Baca dan tulis")}</option></select></label>
          {extras && extras.length > 0 && <div>
            <p><b>{t("Hak akses database tambahan")}</b></p>
            {extras.map((extra) => <label key={extra.suffix}>{t("Database tambahan")}: {extra.name}
              <select aria-label={extra.name} value={userExtraPrivileges[extra.suffix] ?? "none"} onChange={(event) => { setUserExtraPrivileges((previous) => ({ ...previous, [extra.suffix]: event.target.value as "none" | "read" | "write" })); setUserError(""); setUserStatus(""); }}>
                <option value="none">{t("Tidak diberi akses")}</option>
                <option value="read">{t("Hanya baca")}</option>
                <option value="write">{t("Baca dan tulis")}</option>
              </select>
            </label>)}
          </div>}
          {extras && extras.length === 0 && <p>{t("Tambahkan database tambahan di bawah lebih dulu untuk memberi akses.")}</p>}
          <div className="row">
            {editingUser && <button type="button" onClick={resetUserForm}>{t("Batal")}</button>}
            <button className="primary" disabled={!userSuffix.trim() || (!editingUser && !userPassword)}>{editingUser ? t("Simpan perubahan") : t("Tambah pengguna")}</button>
          </div>
        </form>
      </fieldset>
      <fieldset disabled={extraBusy}>
        <h2>{t("Database tambahan")}</h2>
        <p>{t("Buat hingga 5 database MariaDB tambahan untuk situs ini. Database dapat diakses oleh akun Linux situs melalui soket MariaDB lokal; pengguna database tambahan dapat diberi hak akses terpisah ke tiap database tambahan saat membuat atau mengedit pengguna.")}</p>
        {extraError && <p className="database-error" role="alert">{t(extraError)}</p>}
        {extraStatus && <p role="status">{extraStatus}</p>}
        {extras === null && !extraError && <p className="database-empty">{t("Memuat database tambahan…")}</p>}
        {extras && !extras.length && <p className="database-empty">{t("Belum ada database tambahan.")}</p>}
        {extras && extras.length > 0 && <div className="database-list">{extras.map((extra) => <div className="database-object" key={extra.name}>
          <div><bdi>{extra.name}</bdi><small>{t("Akun Linux situs")}</small></div>
          <button type="button" className="danger" aria-label={t("Hapus ") + extra.name} onClick={() => { void removeExtra(usersSite, extra); }}>{t("Hapus")}</button>
        </div>)}</div>}
        <form onSubmit={(event) => { event.preventDefault(); void submitExtra(usersSite); }}>
          <h2>{t("Tambah database tambahan")}</h2>
          <p>{t("Nama lengkap:")} <code>{`hp_panel_${usersSite}_`}{extraSuffix || "…"}</code></p>
          <label>{t("Akhiran database tambahan")}<input value={extraSuffix} placeholder={t("contoh: arsip")} required pattern="[a-z][a-z0-9_]{0,11}" maxLength={12} onChange={(event) => { setExtraSuffix(event.target.value); setExtraError(""); setExtraStatus(""); }} /></label>
          <p>{t("1–12 huruf kecil, angka atau garis bawah; diawali huruf.")}</p>
          <button className="primary" disabled={extraBusy || !extraSuffix.trim()}>{t("Tambah database")}</button>
        </form>
      </fieldset>
    </section>;
  }
  if (detailSite !== null) {
    const site = sites.find((item) => item.id === detailSite);
    const result = site && (admin || site.ownerId === actorId) ? inspections[site.id] : undefined;
    return <section className="workspace-card database-inventory" aria-labelledby="database-objects-title">
      <div className="row between database-heading">
        <div><h1 id="database-objects-title"><span className="title-icon"><Icon name="database" /></span><span>{t("Tabel dan view")}</span></h1><p>{site?.domain || `#${detailSite}`}</p></div>
        <button type="button" className="icon-action" title={t("Kembali ke database")} aria-label={t("Kembali ke database")} onClick={() => setDetailSite(null)}><Icon name="arrow" /></button>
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
      <div><h1 id="database-inventory-title"><span className="title-icon"><Icon name="database" /></span><span>{t("Database situs")}</span></h1><p>{t("Inventaris database bawaan berdasarkan situs yang dapat Anda lihat.")}</p></div>
      <div className="row">
        {phpmyadmin && <button type="button" className="icon-action" title={t("Buka phpMyAdmin")} aria-label={t("Buka phpMyAdmin")} onClick={() => window.open(phpmyadmin, "_blank", "noopener,noreferrer")}><Icon name="external" /></button>}
        <button type="button" className="icon-action" title={t("Kembali ke daftar")} aria-label={t("Kembali ke daftar")} onClick={close}><Icon name="arrow" /></button>
      </div>
    </div>
    <p className="database-note">{t("Nama berasal dari konfigurasi situs. Pemilik situs dan admin dapat memeriksa MariaDB serta mengelola pengguna database tambahan; membuat database baru atau phpMyAdmin belum tersedia.")}</p>
    {error && <p className="database-error" role="alert">{error === "Database tidak dapat diperiksa. Periksa layanan MariaDB." ? t("Database tidak dapat diperiksa. Periksa layanan MariaDB.") : t(error)}</p>}
    <label className="database-search">{t("Cari database atau situs")}
      <input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder={t("Nama database, domain atau pemilik")} />
    </label>
    {!rows.length && <p className="database-empty">{filter ? t("Tidak ada hasil.") : t("Belum ada situs.")}</p>}
    <div className="database-list">
      {rows.map((site) => <article className="database-item" key={site.id}>
        <div className="database-item-main">
          <h2><span className="title-icon"><Icon name="database" /></span><span>{site.domain || `#${site.id}`}</span></h2>
          <p><span>{t("Nama database yang ditetapkan")}</span> <code>{`hp_panel_${site.id}`}</code></p>
          {site.owner && <p><span>{t("Pemilik")}</span> {site.owner}</p>}
          {inspections[site.id] && <p className="database-inspection"><span>{t("Pemeriksaan MariaDB")} · {stamp(inspections[site.id].time)}</span>
            {inspections[site.id].present ? t("Ditemukan · {tables} tabel/view · perkiraan {size} MiB", { tables: inspections[site.id].tables, size: (inspections[site.id].bytes / 1048576).toFixed(2) }) : t("Database tidak ditemukan.")}</p>}
        </div>
        <div className="database-item-status">
          <small>{t("Status situs")}</small>
          <strong>{site.blocked || site.paused ? t("Ditangguhkan") : site.deletePhase ? t("Dalam penghapusan") : site.state === "ready" ? t("Siap") : site.state === "failed" ? t("Gagal") : site.state ? t("Diproses") : t("Belum diterapkan")}</strong>
          {(admin || site.ownerId === actorId) && site.state === "ready" && !site.blocked && !site.paused && !site.deletePhase && <button type="button" className="icon-action" title={t("Periksa database ") + (site.domain || `#${site.id}`)} aria-label={t("Periksa database ") + (site.domain || `#${site.id}`)} disabled={checking !== null} onClick={() => void inspect(site)}><Icon name={checking === site.id ? "refresh" : "search"} /></button>}
          {(admin || site.ownerId === actorId) && inspections[site.id]?.present && inspections[site.id]?.items && <button type="button" className="icon-action" title={t("Lihat tabel ") + (site.domain || `#${site.id}`)} aria-label={t("Lihat tabel ") + (site.domain || `#${site.id}`)} onClick={() => { setObjectQuery(""); setDetailSite(site.id); }}><Icon name="eye" /></button>}
          {(admin || site.ownerId === actorId) && site.state === "ready" && !site.blocked && !site.paused && !site.deletePhase && <button type="button" className="icon-action" title={t("Kelola pengguna database ") + (site.domain || `#${site.id}`)} aria-label={t("Kelola pengguna database ") + (site.domain || `#${site.id}`)} onClick={() => { setEditingUser(""); setUserSuffix(""); setUserPassword(""); setUserPrivilege("write"); setUserExtraPrivileges({}); setUserError(""); setUserStatus(""); setUsers(null); setUsersSite(site.id); setExtras(null); setExtraSuffix(""); setExtraError(""); setExtraStatus(""); void loadUsers(site.id); void loadExtras(site.id); }}><Icon name="users" /></button>}
          {admin && site.state === "ready" && !site.blocked && !site.paused && !site.deletePhase && <button type="button" className="icon-action" title={t("Backup situs")} aria-label={t("Backup situs")} disabled={checking !== null} onClick={() => backup(site)}><Icon name="backup" /></button>}
        </div>
      </article>)}
    </div>
  </section>;
}
