import { useEffect, useState } from "react";
import { t } from "./i18n";
import { Icon } from "./icons";

type Repo = { id: number; name: string; private: boolean; branch: string; size_kib: number };
type GitHubState = {
  state: "disconnected" | "starting" | "pending" | "connected" | "linked";
  configured?: boolean;
  client_id?: string;
  app_slug?: string;
  install_url?: string | null;
  user_code?: string;
  verification_uri?: string;
  interval?: number;
  login?: string;
  repositories?: Repo[];
  truncated?: boolean;
  branch?: string;
  repository?: string;
  account?: number;
};
type ManifestStart = { action_url: string; manifest: string };

async function call<T = GitHubState>(account: number, body: object): Promise<T> {
  const response = await fetch("/api/github", {
    method: "POST", headers: { "Content-Type": "application/json", "X-Hera": "1" }, body: JSON.stringify({ account, ...body }),
  });
  if (!response.ok) throw Error((await response.text()) || t("Permintaan gagal."));
  return response.json();
}

function manifestOutcome(): string | null {
  if (typeof window === "undefined") return null;
  const raw = window.location.hash.startsWith("#/") ? window.location.hash.slice(1) : window.location.hash;
  const [path, queryPart = ""] = raw.split("?");
  const query = new URLSearchParams(queryPart);
  const outcome = query.get("github");
  if (!outcome) return null;
  query.delete("github");
  const rest = query.toString();
  window.history.replaceState(null, "", window.location.pathname + window.location.search + "#" + path + (rest ? "?" + rest : ""));
  return outcome;
}

/** Account-level GitHub App settings, GitHub account connection, and manifest flow. */
export function AccountGitHub({ account, accountName }: { account: number; accountName: string }) {
  const [state, setState] = useState<GitHubState>();
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [clientId, setClientId] = useState("");
  const [appSlug, setAppSlug] = useState("");
  const [manifestDone, setManifestDone] = useState(false);

  useEffect(() => {
    const outcome = manifestOutcome();
    if (outcome === "manifest_ok") setManifestDone(true);
    else if (outcome === "manifest_error") setError(t("Pembuatan GitHub App gagal. Coba lagi."));
  }, []);

  useEffect(() => {
    if (state?.state !== "starting") return;
    const timer = setInterval(() => {
      call(account, { action: "status" }).then(setState).catch((e) => setError((e as Error).message));
    }, 2000);
    return () => clearInterval(timer);
  }, [account, state?.state]);

  useEffect(() => {
    let alive = true;
    call(account, { action: "status" }).then((value) => { if (alive) setState(value); }).catch((e) => { if (alive) setError((e as Error).message); });
    return () => { alive = false; };
  }, [account]);

  useEffect(() => {
    if (state?.client_id !== undefined) setClientId(state.client_id);
    if (state?.app_slug !== undefined) setAppSlug(state.app_slug);
  }, [state?.client_id, state?.app_slug]);

  useEffect(() => {
    if (state?.state !== "pending") return;
    const timer = setInterval(() => {
      call(account, { action: "poll" }).then((value) => {
        setState((old) => old ? { ...old, ...value } : value);
        if (value.state === "connected") {
          call(account, { action: "status" }).then(setState).catch(() => undefined);
        }
      }).catch((e) => {
        setError((e as Error).message);
        setState((old) => old ? { ...old, state: "disconnected", user_code: undefined, verification_uri: undefined } : old);
      });
    }, Math.max(5, state.interval || 5) * 1000);
    return () => clearInterval(timer);
  }, [account, state?.state, state?.interval]);

  async function act(body: object): Promise<GitHubState | undefined> {
    if (busy) return undefined;
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await call(account, body);
      setState((old) => old ? { ...old, ...result } : result);
      return result;
    } catch (e) {
      setError((e as Error).message);
      return undefined;
    } finally {
      setBusy(false);
    }
  }

  async function saveSettings() {
    const result = await act({ action: "save_settings", client_id: clientId, app_slug: appSlug });
    if (result) setMessage(t("Pengaturan GitHub App disimpan."));
  }

  async function createApp() {
    if (busy) return;
    if (state?.configured && !window.confirm(t("Buat GitHub App baru? Pengaturan GitHub App yang tersimpan akan diganti."))) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const start = await call<ManifestStart>(account, { action: "start_manifest" });
      try { window.sessionStorage.setItem("hera.github.manifest-account", String(account)); } catch { /* private mode */ }
      const form = document.createElement("form");
      form.method = "POST";
      form.action = start.action_url;
      form.style.display = "none";
      const field = document.createElement("input");
      field.type = "hidden";
      field.name = "manifest";
      field.value = start.manifest;
      form.appendChild(field);
      document.body.appendChild(form);
      form.submit();
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  return <section className="github-connect account-github">
    <div className="row between">
      <div>
        <h2>{t("GitHub App akun")}</h2>
        <p>{t("GitHub App dan koneksi GitHub dikelola untuk akun {name}. Situs di akun ini memakai repositori dari koneksi tersebut.", { name: accountName })}</p>
      </div>
      {state?.state === "connected" && <span className="pill"><span className="dot" />{state.login}</span>}
    </div>

    <div className="github-settings open">
      <h3>{t("Pengaturan GitHub App")}</h3>
      <p>{t("Buat GitHub App otomatis dari panel. GitHub akan membuka formulir berisi izin Contents read-only; klik Create GitHub App di GitHub. Setelah kembali, aktifkan Enable Device Flow di halaman pengaturan aplikasi. Client secret dan private key tidak diperlukan.")}</p>
      <div className="row between">
        <button type="button" className="icon-action primary" title={t("Buat GitHub App otomatis")} aria-label={t("Buat GitHub App otomatis")} disabled={busy} onClick={() => void createApp()}><Icon name="plus" /></button>
        <a className="icon-action" href="https://github.com/settings/apps/new" target="_blank" rel="noopener noreferrer" title={t("Buat manual di GitHub")} aria-label={t("Buat manual di GitHub")}><Icon name="external" /></a>
      </div>
      <p>{t("Isi Client ID dan App slug dari GitHub App milik akun ini. Device Flow dan Expire user authorization tokens harus aktif; izin cukup Contents read-only. Client secret dan private key tidak diperlukan.")}</p>
      <div className="github-settings-fields">
        <label>{t("Client ID")}<input value={clientId} autoComplete="off" maxLength={100} onChange={(event) => setClientId(event.target.value)} /></label>
        <label>{t("App slug")}<input value={appSlug} autoComplete="off" maxLength={100} placeholder={t("contoh: herapanel-github")} onChange={(event) => setAppSlug(event.target.value)} /></label>
      </div>
      <div className="row between">
        <button type="button" className="icon-action primary" title={t("Simpan pengaturan GitHub")} aria-label={t("Simpan pengaturan GitHub")} disabled={busy || !clientId.trim() || !appSlug.trim()} onClick={() => void saveSettings()}><Icon name="check" /></button>
      </div>
    </div>

    {error && <p role="alert">{t(error)}</p>}
    {message && <p role="status">{message}</p>}
    {manifestDone && state?.app_slug && <div className="github-next">
      <p role="status">{t("GitHub App berhasil dibuat dan pengaturan disimpan. Satu langkah lagi: buka pengaturan aplikasi di GitHub, aktifkan Enable Device Flow, lalu kembali ke panel.")}</p>
      <a className="icon-action" href={`https://github.com/settings/apps/${state.app_slug}`} target="_blank" rel="noopener noreferrer" title={t("Buka pengaturan aplikasi di GitHub")} aria-label={t("Buka pengaturan aplikasi di GitHub")}><Icon name="external" /></a>
    </div>}

    {state && !state.configured && <p>{t("GitHub App belum dikonfigurasi untuk akun ini.")}</p>}
    {state?.configured && state.state === "disconnected" && <button className="icon-action primary" title={t("Hubungkan akun GitHub")} aria-label={t("Hubungkan akun GitHub")} disabled={busy} onClick={() => void act({ action: "start" })}><Icon name="login" /></button>}
    {state?.configured && state.state === "disconnected" && <p>{t("Token GitHub disimpan terenkripsi di database panel untuk akun ini. Jika token kedaluwarsa, hubungkan kembali.")}</p>}
    {state?.state === "starting" && <p role="status">{t("Menyiapkan koneksi GitHub…")}</p>}
    {state?.state === "pending" && <div className="github-code">
      <p>{t("Masukkan kode ini di GitHub untuk menyetujui koneksi:")}</p>
      <code>{state.user_code}</code>
      <a className="icon-action" href={state.verification_uri} target="_blank" rel="noopener noreferrer" title={t("Buka GitHub")} aria-label={t("Buka GitHub")}><Icon name="external" /></a>
      <button className="icon-action" title={t("Batalkan")} aria-label={t("Batalkan")} disabled={busy} onClick={() => void act({ action: "disconnect" })}><Icon name="x" /></button>
    </div>}
    {state?.state === "connected" && <div className="github-actions">
      {state.install_url && <a className="icon-action" href={state.install_url} target="_blank" rel="noopener noreferrer" title={t("Pilih akses repositori di GitHub")} aria-label={t("Pilih akses repositori di GitHub")}><Icon name="external" /></a>}
      <button className="icon-action danger" title={t("Putuskan sesi GitHub")} aria-label={t("Putuskan sesi GitHub")} disabled={busy} onClick={() => void act({ action: "disconnect" })}><Icon name="logout" /></button>
    </div>}
    {state?.state === "connected" && <p>{t("Repositori dipilih saat membuka Kelola situs → Git. Koneksi GitHub berlaku untuk seluruh situs di akun ini.")}</p>}
  </section>;
}

/** Site-level GitHub repository binding; account settings and connection live in the account workspace. */
export function GitHubConnect({ account, site, linked, onLinked, onBusy, onOpenAccount }: {
  account: number;
  site: number;
  linked: boolean;
  onLinked: (branch: string) => Promise<void>;
  onBusy: (busy: boolean) => void;
  onOpenAccount?: (account: number) => void;
}) {
  const [state, setState] = useState<GitHubState>();
  const [selected, select] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    call(account, { action: "status" }).then((value) => { if (alive) setState(value); }).catch((e) => { if (alive) setError((e as Error).message); });
    return () => { alive = false; };
  }, [account]);

  async function act(body: object) {
    if (busy) return;
    setBusy(true); onBusy(true); setError(""); setMessage("");
    try {
      const result = await call(account, body);
      if (result.state === "linked") {
        setMessage(t("Repositori tersambung. Tinjau commit sebelum menerbitkan."));
        await onLinked(result.branch || "main");
      } else {
        setState((old) => old ? { ...old, ...result } : result);
      }
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); onBusy(false); }
  }

  return <section className="github-connect">
    <div className="row between">
      <div><h3>{t("Hubungkan GitHub")}</h3><p>{t("Pilih repositori milik akun yang diizinkan GitHub App untuk situs ini.")}</p></div>
      {state?.state === "connected" && <span className="pill"><span className="dot" />{state.login}</span>}
    </div>
    {error && <p role="alert">{t(error)}</p>}
    {message && <p role="status">{message}</p>}
    {!state && !error && <p role="status">{t("Memuat koneksi GitHub akun…")}</p>}
    {state && (!state.configured || state.state === "disconnected") && <>
      <p>{state.configured ? t("Hubungkan akun GitHub di workspace akun sebelum memilih repositori.") : t("GitHub App belum dikonfigurasi untuk akun pemilik situs ini.")}</p>
      {onOpenAccount && <button type="button" className="icon-action" title={t("Buka GitHub akun")} aria-label={t("Buka GitHub akun")} onClick={() => onOpenAccount(account)}><Icon name="external" /></button>}
    </>}
    {state?.state === "connected" && <>
      <div className="github-actions">
        {state.install_url && <a className="icon-action" href={state.install_url} target="_blank" rel="noopener noreferrer" title={t("Pilih akses repositori di GitHub")} aria-label={t("Pilih akses repositori di GitHub")}><Icon name="external" /></a>}
        <button className="icon-action" title={t("Muat repositori")} aria-label={t("Muat repositori")} disabled={busy} onClick={() => void act({ action: "repositories" })}><Icon name="refresh" /></button>
      </div>
      {state.repositories && <>
        <label className="github-repo-label">{t("Repositori")}
          <select aria-label={t("Repositori")} value={selected} onChange={(event) => select(event.target.value)}>
            <option value="">{t("Pilih repositori")}</option>
            {state.repositories.map((repo) => <option key={repo.id} value={repo.id}>{repo.name}{repo.private ? " · " + t("Privat") : " · " + t("Publik")}</option>)}
          </select>
        </label>
        {!state.repositories.length && <p>{t("Tidak ada repositori yang diizinkan. Periksa instalasi GitHub App.")}</p>}
        {state.truncated && <p>{t("Sebagian repositori tidak ditampilkan. Batasi akses GitHub App lalu muat ulang.")}</p>}
        <button className="icon-action primary" title={linked ? t("Perbarui mirror") : t("Hubungkan repositori")} aria-label={linked ? t("Perbarui mirror") : t("Hubungkan repositori")} disabled={busy || !selected} onClick={() => void act({ action: "connect", site, repo_id: Number(selected) })}>
          <Icon name={linked ? "refresh" : "check"} />
        </button>
      </>}
      <p>{t("Koneksi akun dikelola di workspace akun. Untuk mengambil perubahan berikutnya, muat ulang repositori lalu perbarui mirror.")}</p>
    </>}
  </section>;
}
