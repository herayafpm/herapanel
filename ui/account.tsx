import { useState } from "react";
import { t } from "./i18n";
import { Icon } from "./icons";
import { AccountGitHub } from "./github";
import { DatabaseInventory } from "./database-inventory";
import { DedicatedDb } from "./dedicated";
import { MailSettings, type BackupStatus } from "./mail";

export type AccountItem = {
  id: number;
  name?: string;
  role?: string;
  manager?: number;
  plan?: number;
  package?: string;
  slots?: number;
  disk?: number;
  used?: number;
  suspended?: number;
  blocked?: number;
  dbMode?: "Shared" | "Dedicated";
  dbWanted?: "Shared" | "Dedicated";
  dbState?: string;
  dbMessage?: string;
  dbRam?: number;
  dbLeftover?: "Shared" | "Dedicated" | null;
  mailDomain?: string | null;
};

export type WorkspaceSite = {
  id: number;
  domain?: string;
  owner?: string;
  ownerId?: number;
  mode?: string;
  state?: string;
  detail?: string;
  cpu?: number;
  ram?: number;
  tasks?: number;
  volume?: number;
  paused?: number;
  blocked?: number;
  deleteDue?: number | null;
  deletePhase?: "waiting" | "purging" | "failed" | null;
  deleteMessage?: string | null;
  stagingOf?: number | null;
};

type Section = "overview" | "sites" | "github" | "database" | "email" | "backup" | "quota" | "users";

function when(timestamp: number) {
  try { return new Date(timestamp * 1000).toLocaleString(); } catch { return String(timestamp); }
}

function AccountMail({ account, tabId, webmail, close }: { account: number; tabId: string; webmail?: string; close: () => void }) {
  const [backups, setBackups] = useState<BackupStatus[]>([]);
  async function request(body?: object) {
    const response = await fetch("/api/mail", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Hera": "1" },
      body: JSON.stringify({ account, ...(body || { action: "list" }) }),
    });
    if (!response.ok) throw Error((await response.text()) || t("Permintaan gagal."));
    return response.json();
  }
  return <MailSettings
    webmail={webmail}
    backups={backups}
    setBackups={setBackups}
    close={close}
    admin={false}
    request={request}
    tabId={tabId + "-" + account}
  />;
}

export function AccountWorkspace({
  account, sites, actorId, admin, linux, mail, webmail, phpmyadmin, section, tabId,
  onSection, onOpenSite, onAddSite, onEditSite, onDeleteSite, onToggleSite,
  onEditAccount, onDeleteAccount, onToggleAccount, onOpenPassword, onOpenMfa, busy,
}: {
  account: AccountItem;
  sites: WorkspaceSite[];
  actorId: number;
  admin: boolean;
  linux: boolean;
  mail: boolean;
  webmail?: string;
  phpmyadmin?: string;
  section: string;
  tabId: string;
  onSection: (section: Section) => void;
  onOpenSite: (siteId: number, tab?: number) => void;
  onAddSite: () => void;
  onEditSite: (site: WorkspaceSite) => void;
  onDeleteSite: (site: WorkspaceSite) => void;
  onToggleSite: (site: WorkspaceSite) => void;
  onEditAccount: () => void;
  onDeleteAccount: () => void;
  onToggleAccount: () => void;
  onOpenPassword: () => void;
  onOpenMfa: () => void;
  busy: boolean;
}) {
  const [dedicatedOpen, setDedicatedOpen] = useState(false);
  const canGitHub = linux && (admin || account.id === actorId);
  const canMail = !!account.mailDomain && mail && linux;
  const sections: { id: Section; label: string; icon: string }[] = [
    { id: "overview", label: t("Ringkasan akun"), icon: "home" },
    { id: "sites", label: t("Situs web"), icon: "globe" },
    ...(canGitHub ? [{ id: "github" as const, label: t("GitHub"), icon: "code" }] : []),
    ...(linux ? [{ id: "database" as const, label: t("Database"), icon: "database" }] : []),
    ...(canMail ? [{ id: "email" as const, label: t("Email internal"), icon: "mail" }] : []),
    { id: "backup", label: t("Backup"), icon: "backup" },
    { id: "quota", label: t("Paket & kuota"), icon: "box" },
    { id: "users", label: t("Pengguna"), icon: "user" },
  ];
  const active = sections.find((item) => item.id === section)?.id ?? "overview";
  const activeMeta = sections.find((item) => item.id === active) ?? sections[0];
  const suspended = !!account.suspended || !!account.blocked;
  const dbMode = account.dbMode === "Dedicated" ? t("Khusus (instance sendiri)") : t("Bersama");

  return <section className="ops workspace-card account-workspace" aria-label={account.name}>
    <div className="account-hero">
      <span className="account-hero-icon"><Icon name="users" /></span>
      <div className="account-hero-main">
        <span className="eyebrow">{t("Panel pelanggan")}</span>
        <h2>{account.name}</h2>
        <div className="account-hero-meta">
          <span className={"pill " + (suspended ? "warn" : "")}><span className="dot" />{suspended ? t("Ditangguhkan") : t("Aktif")}</span>
          <span><Icon name="box" />{account.package}</span>
          <span><Icon name="globe" />{account.used ?? sites.length} / {account.slots}</span>
          <span><Icon name="database" />{dbMode}</span>
          {account.mailDomain && <span><Icon name="mail" />{account.mailDomain}</span>}
        </div>
      </div>
    </div>

    <nav className="account-nav" aria-label={t("Bagian akun")}>
      {sections.map((item) => <button
        key={item.id}
        type="button"
        title={item.label}
        aria-label={item.label}
        aria-pressed={active === item.id}
        onClick={() => onSection(item.id)}
      >
        <Icon name={item.icon} />
      </button>)}
    </nav>

    {active === "overview" && <section className="account-home" aria-label={t("Ringkasan akun")}>
      <div className="account-stats">
        <div className="account-stat"><span className="account-stat-icon"><Icon name="box" /></span><span><small>{t("Paket")}</small><b>{account.package}</b></span></div>
        <div className="account-stat"><span className="account-stat-icon"><Icon name="globe" /></span><span><small>{t("Situs web")}</small><b>{account.used ?? sites.length} / {account.slots}</b></span></div>
        <div className="account-stat"><span className="account-stat-icon"><Icon name="backup" /></span><span><small>{t("Alokasi disk")}</small><b>{account.disk} {t("GB")}</b></span></div>
        <div className="account-stat"><span className="account-stat-icon"><Icon name="mail" /></span><span><small>{t("Domain email")}</small><b>{account.mailDomain || "—"}</b></span></div>
      </div>
      <div className="account-tiles">
        {sections.filter((item) => item.id !== "overview").map((item) => <button
          key={item.id}
          type="button"
          className="account-tile"
          onClick={() => onSection(item.id)}
        >
          <span className="account-tile-icon"><Icon name={item.icon} /></span>
          <span>{item.label}</span>
          {item.id === "sites" && <small>{sites.length}</small>}
        </button>)}
      </div>
    </section>}

    {active === "sites" && <section className="account-section" aria-label={t("Situs web")}>
      <div className="account-section-head">
        <div><h3><span className="title-icon"><Icon name={activeMeta.icon} /></span><span>{t("Situs web")}</span></h3><p>{t("Situs yang dikelola oleh akun ini.")}</p></div>
        {(admin || account.id === actorId) && <button type="button" className="icon-action primary" title={t("Tambah situs")} aria-label={t("Tambah situs")} onClick={onAddSite}><Icon name="plus" /></button>}
      </div>
      {!sites.length && <p className="database-empty">{t("Belum ada situs.")}</p>}
      <div className="account-site-list">
        {sites.map((site) => {
          const off = !!site.blocked || !!site.paused;
          const deleting = !!site.deletePhase;
          const ready = site.state === "ready" && !off && !deleting;
          return <article className="account-site-row" key={site.id} aria-label={site.domain}>
            <div>
              <b><Icon name="globe" /> {site.domain}</b>
              <small>{site.mode}{site.owner ? " · " + site.owner : ""}</small>
              {site.cpu !== undefined && <small><Icon name="monitor" /> CPU {site.cpu}% · {site.ram} {t("MiB")} · {site.volume} {t("GiB")} · {site.tasks} {t("tugas")}</small>}
              {site.detail && !deleting && <small>{site.detail}</small>}
              {deleting && <small role={site.deletePhase === "failed" ? "alert" : "status"}>
                {site.deletePhase === "waiting" && t("Situs dihentikan. Data dihapus permanen pada {time}. Backup akhir dibuat lebih dulu; domain email dan DNS tidak ikut dihapus. Masih bisa dibatalkan.", { time: when(site.deleteDue ?? 0) })}
                {site.deletePhase === "purging" && t("Pembersihan sedang berjalan dan tidak bisa dibatalkan.")}
                {site.deletePhase === "failed" && (site.deleteMessage || t("Pembersihan gagal."))}
              </small>}
            </div>
            <div className="tools">
              {ready && <button type="button" className="icon-action" title={t("Kelola situs")} aria-label={t("Kelola situs")} onClick={() => onOpenSite(site.id, admin ? 0 : 1)}><Icon name="arrow" /></button>}
              {(admin || account.id === actorId) && !site.state && <button type="button" className="icon-action" title={t("Edit")} aria-label={t("Edit")} onClick={() => onEditSite(site)}><Icon name="edit" /></button>}
              {admin && !deleting && <button type="button" className="icon-action" title={off ? t("Aktifkan") : t("Tangguhkan")} aria-label={off ? t("Aktifkan") : t("Tangguhkan")} disabled={busy} onClick={() => onToggleSite(site)}><Icon name={off ? "check" : "lock"} /></button>}
              {admin && !deleting && <button type="button" className="icon-action danger" title={t("Hapus")} aria-label={t("Hapus")} onClick={() => onDeleteSite(site)}><Icon name="trash" /></button>}
            </div>
          </article>;
        })}
      </div>
    </section>}

    {active === "github" && <AccountGitHub account={account.id} accountName={account.name ?? ""} />}

    {active === "database" && <section className="account-section" aria-label={t("Database")}>
      {admin && <div className="account-section-head">
        <div><h3><span className="title-icon"><Icon name="database" /></span><span>{t("Mode database akun")}</span></h3><p>{dbMode}{account.dbState === "running" ? " · " + t("Sedang dipindahkan") : ""}</p></div>
        <button type="button" className="icon-action" title={dedicatedOpen ? t("Tutup") : t("Pengaturan database khusus")} aria-label={dedicatedOpen ? t("Tutup") : t("Pengaturan database khusus")} onClick={() => setDedicatedOpen(!dedicatedOpen)}><Icon name="settings" /></button>
      </div>}
      {admin && dedicatedOpen && <DedicatedDb account={account.id} name={account.name ?? ""} close={() => setDedicatedOpen(false)} />}
      <DatabaseInventory
        sites={sites}
        admin={admin}
        actorId={actorId}
        phpmyadmin={phpmyadmin}
        close={() => onSection("overview")}
        backup={(site) => onOpenSite(site.id, 2)}
      />
    </section>}

    {active === "email" && <section className="account-section" aria-label={t("Email internal")}>
      <AccountMail account={account.id} tabId={tabId} webmail={webmail} close={() => onSection("overview")} />
    </section>}

    {active === "backup" && <section className="account-section" aria-label={t("Backup")}>
      <div className="account-section-head">
        <div><h3><span className="title-icon"><Icon name="backup" /></span><span>{t("Backup situs")}</span></h3><p>{t("Buka backup situs untuk membuat, memulihkan, atau memeriksa snapshot situs di akun ini.")}</p></div>
      </div>
      {!sites.length && <p className="database-empty">{t("Belum ada situs.")}</p>}
      <div className="account-site-list">
        {sites.map((site) => <article className="account-site-row" key={site.id}>
          <div><b><Icon name="globe" /> {site.domain}</b><small>{site.state === "ready" ? t("Siap") : site.state || t("Belum diterapkan")}</small></div>
          <div className="tools">
            <button type="button" className="icon-action" title={t("Buka backup situs")} aria-label={t("Buka backup situs")} disabled={site.state !== "ready" || !!site.blocked || !!site.paused || !!site.deletePhase} onClick={() => onOpenSite(site.id, 2)}><Icon name="backup" /></button>
          </div>
        </article>)}
      </div>
    </section>}

    {active === "quota" && <section className="account-section" aria-label={t("Paket & kuota")}>
      <div className="card content account-plain-card">
        <h2><span className="title-icon"><Icon name="box" /></span><span>{t("Paket & kuota")}</span></h2>
        <dl>
          <div><dt>{t("Paket")}</dt><dd>{account.package}</dd></div>
          <div><dt>{t("Batas situs")}</dt><dd>{account.used ?? sites.length} / {account.slots}</dd></div>
          <div><dt>{t("Alokasi disk")}</dt><dd>{account.disk} {t("GB")}</dd></div>
          <div><dt>{t("Pemakaian situs")}</dt><dd>{sites.length} {t("situs")}</dd></div>
        </dl>
        <progress aria-label={t("Penggunaan slot situs")} max={account.slots || 1} value={account.used ?? sites.length} />
        {admin && <div className="row"><button type="button" className="icon-action" title={t("Ubah paket & akun")} aria-label={t("Ubah paket & akun")} onClick={onEditAccount}><Icon name="edit" /></button></div>}
      </div>
    </section>}

    {active === "users" && <section className="account-section" aria-label={t("Pengguna")}>
      <div className="card content account-plain-card">
        <h2><span className="title-icon"><Icon name="user" /></span><span>{t("Pengguna akun")}</span></h2>
        <dl>
          <div><dt>{t("Pengguna")}</dt><dd>{account.name}</dd></div>
          <div><dt>{t("Peran")}</dt><dd>{account.role === "reseller" ? t("Reseller") : t("Customer")}</dd></div>
          <div><dt>{t("Status")}</dt><dd>{suspended ? t("Ditangguhkan") : t("Aktif")}</dd></div>
        </dl>
        {account.id === actorId && <div className="row">
          <button type="button" className="icon-action" title={t("Ubah kata sandi")} aria-label={t("Ubah kata sandi")} onClick={onOpenPassword}><Icon name="key" /></button>
          <button type="button" className="icon-action" title={t("Verifikasi dua faktor")} aria-label={t("Verifikasi dua faktor")} onClick={onOpenMfa}><Icon name="shield" /></button>
        </div>}
        {admin && <div className="row account-admin-actions">
          <button type="button" className="icon-action" title={t("Edit akun")} aria-label={t("Edit akun")} onClick={onEditAccount}><Icon name="edit" /></button>
          <button type="button" className="icon-action" title={suspended ? t("Aktifkan") : t("Tangguhkan")} aria-label={suspended ? t("Aktifkan") : t("Tangguhkan")} disabled={busy} onClick={onToggleAccount}><Icon name={suspended ? "check" : "lock"} /></button>
          <button type="button" className="icon-action danger" title={t("Hapus akun")} aria-label={t("Hapus akun")} disabled={busy} onClick={onDeleteAccount}><Icon name="trash" /></button>
        </div>}
      </div>
    </section>}
  </section>;
}
