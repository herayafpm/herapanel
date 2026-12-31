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
  onSection, onClose, onOpenSite, onAddSite, onEditSite, onDeleteSite, onToggleSite,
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
  onClose: () => void;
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
    { id: "overview", label: t("Ringkasan akun"), icon: "panel" },
    { id: "sites", label: t("Situs web"), icon: "globe" },
    ...(canGitHub ? [{ id: "github" as const, label: t("GitHub"), icon: "code" }] : []),
    ...(linux ? [{ id: "database" as const, label: t("Database"), icon: "database" }] : []),
    ...(canMail ? [{ id: "email" as const, label: t("Email internal"), icon: "mail" }] : []),
    { id: "backup", label: t("Backup"), icon: "backup" },
    { id: "quota", label: t("Paket & kuota"), icon: "box" },
    { id: "users", label: t("Pengguna"), icon: "users" },
  ];
  const active = sections.find((item) => item.id === section)?.id ?? "overview";
  const suspended = !!account.suspended || !!account.blocked;
  const dbMode = account.dbMode === "Dedicated" ? t("Khusus (instance sendiri)") : t("Bersama");

  return <section className="ops workspace-card account-workspace" aria-label={account.name}>
    <div className="ops-header">
      <div className="ops-site">
        <span className="ops-site-icon"><Icon name="users" /></span>
        <div>
          <span className="eyebrow">{t("Akun hosting")}</span>
          <h2>{account.name}</h2>
        </div>
      </div>
      <button className="secondary back-button" disabled={busy} onClick={onClose}>
        <span className="back-icon"><Icon name="arrow" /></span>
        <span>{t("Tutup")}</span>
      </button>
    </div>
    <div className="optabs" role="navigation" aria-label={t("Bagian akun")}>
      {sections.map((item) => <button key={item.id} type="button" aria-pressed={active === item.id} onClick={() => onSection(item.id)}>
        <Icon name={item.icon} /><span>{item.label}</span>
      </button>)}
    </div>

    {active === "overview" && <section className="account-overview" aria-label={t("Ringkasan akun")}>
      <div className="card content">
        <h2>{t("Informasi akun")}</h2>
        <dl>
          <div><dt>{t("Pengguna")}</dt><dd>{account.name}</dd></div>
          <div><dt>{t("Peran")}</dt><dd>{account.role === "reseller" ? t("Reseller") : t("Customer")}</dd></div>
          <div><dt>{t("Status")}</dt><dd>{suspended ? t("Ditangguhkan") : t("Aktif")}</dd></div>
          <div><dt>{t("Paket")}</dt><dd>{account.package}</dd></div>
          <div><dt>{t("Situs web")}</dt><dd>{account.used ?? sites.length} / {account.slots}</dd></div>
          <div><dt>{t("Alokasi disk")}</dt><dd>{account.disk} {t("GB")}</dd></div>
          <div><dt>{t("Domain email")}</dt><dd>{account.mailDomain || t("Belum ada domain email.")}</dd></div>
          <div><dt>{t("Mode database")}</dt><dd>{dbMode}</dd></div>
        </dl>
        <progress aria-label={t("Penggunaan slot situs")} max={account.slots || 1} value={account.used ?? sites.length} />
      </div>
      <div className="row account-shortcuts">
        <button type="button" className="primary" onClick={() => onSection("sites")}><Icon name="globe" /><span>{t("Kelola situs")}</span></button>
        {canGitHub && <button type="button" onClick={() => onSection("github")}><Icon name="code" /><span>{t("GitHub")}</span></button>}
        {linux && <button type="button" onClick={() => onSection("database")}><Icon name="database" /><span>{t("Database")}</span></button>}
        <button type="button" onClick={() => onSection("quota")}><Icon name="box" /><span>{t("Paket & kuota")}</span></button>
      </div>
    </section>}

    {active === "sites" && <section className="account-section" aria-label={t("Situs web")}>
      <div className="row between">
        <div><h3>{t("Situs web")}</h3><p>{t("Situs yang dikelola oleh akun ini.")}</p></div>
        {(admin || account.id === actorId) && <button type="button" className="primary" onClick={onAddSite}><Icon name="plus" /><span>{t("Tambah situs")}</span></button>}
      </div>
      {!sites.length && <p className="database-empty">{t("Belum ada situs.")}</p>}
      <div className="account-site-list">
        {sites.map((site) => {
          const off = !!site.blocked || !!site.paused;
          const deleting = !!site.deletePhase;
          const ready = site.state === "ready" && !off && !deleting;
          return <article className="account-site-row" key={site.id} aria-label={site.domain}>
            <div>
              <b>{site.domain}</b>
              <small>{site.mode}{site.owner ? " · " + site.owner : ""}</small>
              <small>CPU {site.cpu}% · {site.ram} {t("MiB")} · {site.volume} {t("GiB")} · {site.tasks} {t("tugas")}</small>
              {site.detail && !deleting && <small>{site.detail}</small>}
              {deleting && <small role={site.deletePhase === "failed" ? "alert" : "status"}>
                {site.deletePhase === "waiting" && t("Situs dihentikan. Data dihapus permanen pada {time}. Backup akhir dibuat lebih dulu; domain email dan DNS tidak ikut dihapus. Masih bisa dibatalkan.", { time: when(site.deleteDue ?? 0) })}
                {site.deletePhase === "purging" && t("Pembersihan sedang berjalan dan tidak bisa dibatalkan.")}
                {site.deletePhase === "failed" && (site.deleteMessage || t("Pembersihan gagal."))}
              </small>}
            </div>
            <div className="tools">
              {ready && <button type="button" onClick={() => onOpenSite(site.id, admin ? 0 : 1)}>{t("Kelola situs")}</button>}
              {(admin || account.id === actorId) && !site.state && <button type="button" onClick={() => onEditSite(site)}>{t("Edit")}</button>}
              {admin && !deleting && <button type="button" disabled={busy} onClick={() => onToggleSite(site)}>{off ? t("Aktifkan") : t("Tangguhkan")}</button>}
              {admin && !deleting && <button type="button" className="danger" onClick={() => onDeleteSite(site)}>{t("Hapus")}</button>}
            </div>
          </article>;
        })}
      </div>
    </section>}

    {active === "github" && <AccountGitHub account={account.id} accountName={account.name ?? ""} />}

    {active === "database" && <section className="account-section" aria-label={t("Database")}>
      {admin && <div className="row between account-db-mode">
        <div><h3>{t("Mode database akun")}</h3><p>{dbMode}{account.dbState === "running" ? " · " + t("Sedang dipindahkan") : ""}</p></div>
        <button type="button" className="secondary" onClick={() => setDedicatedOpen(!dedicatedOpen)}>{dedicatedOpen ? t("Tutup") : t("Pengaturan database khusus")}</button>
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
      <div><h3>{t("Backup situs")}</h3><p>{t("Buka backup situs untuk membuat, memulihkan, atau memeriksa snapshot situs di akun ini.")}</p></div>
      {!sites.length && <p className="database-empty">{t("Belum ada situs.")}</p>}
      <div className="account-site-list">
        {sites.map((site) => <article className="account-site-row" key={site.id}>
          <div><b>{site.domain}</b><small>{site.state === "ready" ? t("Siap") : site.state || t("Belum diterapkan")}</small></div>
          <div className="tools">
            <button type="button" disabled={site.state !== "ready" || !!site.blocked || !!site.paused || !!site.deletePhase} onClick={() => onOpenSite(site.id, 2)}><Icon name="backup" /><span>{t("Buka backup situs")}</span></button>
          </div>
        </article>)}
      </div>
    </section>}

    {active === "quota" && <section className="account-section" aria-label={t("Paket & kuota")}>
      <div className="card content">
        <h2>{t("Paket & kuota")}</h2>
        <dl>
          <div><dt>{t("Paket")}</dt><dd>{account.package}</dd></div>
          <div><dt>{t("Batas situs")}</dt><dd>{account.used ?? sites.length} / {account.slots}</dd></div>
          <div><dt>{t("Alokasi disk")}</dt><dd>{account.disk} {t("GB")}</dd></div>
          <div><dt>{t("Pemakaian situs")}</dt><dd>{sites.length} {t("situs")}</dd></div>
        </dl>
        <progress aria-label={t("Penggunaan slot situs")} max={account.slots || 1} value={account.used ?? sites.length} />
        {admin && <div className="row"><button type="button" className="secondary" onClick={onEditAccount}>{t("Ubah paket & akun")}</button></div>}
      </div>
    </section>}

    {active === "users" && <section className="account-section" aria-label={t("Pengguna")}>
      <div className="card content">
        <h2>{t("Pengguna akun")}</h2>
        <dl>
          <div><dt>{t("Pengguna")}</dt><dd>{account.name}</dd></div>
          <div><dt>{t("Peran")}</dt><dd>{account.role === "reseller" ? t("Reseller") : t("Customer")}</dd></div>
          <div><dt>{t("Status")}</dt><dd>{suspended ? t("Ditangguhkan") : t("Aktif")}</dd></div>
        </dl>
        {account.id === actorId && <div className="row">
          <button type="button" className="secondary" onClick={onOpenPassword}>{t("Ubah kata sandi")}</button>
          <button type="button" className="secondary" onClick={onOpenMfa}>{t("Verifikasi dua faktor")}</button>
        </div>}
        {admin && <div className="row account-admin-actions">
          <button type="button" className="secondary" onClick={onEditAccount}>{t("Edit akun")}</button>
          <button type="button" className="secondary" disabled={busy} onClick={onToggleAccount}>{suspended ? t("Aktifkan") : t("Tangguhkan")}</button>
          <button type="button" className="danger" disabled={busy} onClick={onDeleteAccount}>{t("Hapus akun")}</button>
        </div>}
      </div>
    </section>}
  </section>;
}
