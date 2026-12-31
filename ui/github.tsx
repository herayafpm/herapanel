import { useEffect, useState } from "react";
import { t } from "./i18n";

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
};

async function call(body: object): Promise<GitHubState> {
  const response = await fetch("/api/github", {
    method: "POST", headers: { "Content-Type": "application/json", "X-Hera": "1" }, body: JSON.stringify(body),
  });
  if (!response.ok) throw Error((await response.text()) || t("Permintaan gagal."));
  return response.json();
}

export function GitHubConnect({ site, admin, linked, onLinked, onBusy }: {
  site: number;
  admin: boolean;
  linked: boolean;
  onLinked: (branch: string) => Promise<void>;
  onBusy: (busy: boolean) => void;
}) {
  const [state, setState] = useState<GitHubState>();
  const [selected, select] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [clientId, setClientId] = useState("");
  const [appSlug, setAppSlug] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);

  useEffect(() => {
    if (state?.state !== "starting") return;
    const timer = setInterval(() => {
      call({ action: "status" }).then(setState).catch((e) => setError((e as Error).message));
    }, 2000);
    return () => clearInterval(timer);
  }, [state?.state]);

  useEffect(() => {
    let alive = true;
    call({ action: "status" }).then((value) => { if (alive) setState(value); }).catch((e) => { if (alive) setError((e as Error).message); });
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    if (state?.client_id !== undefined) setClientId(state.client_id);
    if (state?.app_slug !== undefined) setAppSlug(state.app_slug);
  }, [state?.client_id, state?.app_slug]);

  useEffect(() => {
    if (state?.configured === false) setSettingsOpen(true);
  }, [state?.configured]);

  useEffect(() => {
    if (state?.state !== "pending") return;
    const timer = setInterval(() => {
      call({ action: "poll" }).then((value) => setState((old) => old ? { ...old, ...value } : value))
        .catch((e) => { setError((e as Error).message); setState((old) => old ? { ...old, state: "disconnected" } : old); });
    }, Math.max(5, state.interval || 5) * 1000);
    return () => clearInterval(timer);
  }, [state?.state, state?.interval]);

  async function act(body: object): Promise<GitHubState | undefined> {
    if (busy) return undefined;
    setBusy(true); onBusy(true); setError(""); setMessage("");
    try {
      const result = await call(body);
      if (result.state === "linked") {
        setMessage(t("Repositori tersambung. Tinjau commit sebelum menerbitkan."));
        await onLinked(result.branch || "main");
      } else {
        setState((old) => old ? { ...old, ...(result.state === "disconnected" || result.state === "pending" ? { repositories: undefined, login: undefined } : {}), ...result } : result);
        if (result.state === "disconnected" || result.state === "pending") select("");
      }
      return result;
    } catch (e) { setError((e as Error).message); return undefined; }
    finally { setBusy(false); onBusy(false); }
  }

  async function saveSettings() {
    const result = await act({ action: "save_settings", client_id: clientId, app_slug: appSlug });
    if (result) setMessage(t("Pengaturan GitHub App disimpan."));
  }

  return <section className="github-connect">
    <div className="row between"><div><h3>{t("Hubungkan GitHub")}</h3><p>{t("Pilih repositori yang diizinkan GitHub App untuk situs ini.")}</p></div>
      {state?.state === "connected" && <span className="pill"><span className="dot" />{state.login}</span>}</div>
    {admin && <details className="github-settings" open={settingsOpen} onToggle={(event) => setSettingsOpen(event.currentTarget.open)}>
      <summary>{t("Pengaturan GitHub App")}</summary>
      <p>{t("Isi Client ID dan App slug dari GitHub App milik server. Device Flow dan Expire user authorization tokens harus aktif; izin cukup Contents read-only. Client secret dan private key tidak diperlukan.")}</p>
      <div className="github-settings-fields">
        <label>{t("Client ID")}<input value={clientId} autoComplete="off" maxLength={100} onChange={(event) => setClientId(event.target.value)} /></label>
        <label>{t("App slug")}<input value={appSlug} autoComplete="off" maxLength={100} placeholder={t("contoh: herapanel-github")} onChange={(event) => setAppSlug(event.target.value)} /></label>
      </div>
      <div className="row between">
        <button type="button" className="secondary" disabled={busy || !clientId.trim() || !appSlug.trim()} onClick={() => void saveSettings()}>{t("Simpan pengaturan GitHub")}</button>
        <a href="https://github.com/settings/apps/new" target="_blank" rel="noopener noreferrer">{t("Buat GitHub App di GitHub")}</a>
      </div>
    </details>}
    {error && <p role="alert">{t(error)}</p>}
    {message && <p role="status">{message}</p>}
    {state && !state.configured && <p>{t("GitHub App belum dikonfigurasi oleh administrator server.")}</p>}
    {state?.configured && state.state === "disconnected" && <button className="secondary" disabled={busy} onClick={() => void act({ action: "start" })}>{t("Hubungkan akun GitHub")}</button>}
    {state?.state === "starting" && <p role="status">{t("Menyiapkan koneksi GitHub…")}</p>}
    {state?.state === "pending" && <div className="github-code">
      <p>{t("Masukkan kode ini di GitHub untuk menyetujui koneksi:")}</p>
      <code>{state.user_code}</code>
      <a href={state.verification_uri} target="_blank" rel="noopener noreferrer">{t("Buka GitHub")}</a>
      <button disabled={busy} onClick={() => void act({ action: "disconnect" })}>{t("Batalkan")}</button>
    </div>}
    {state?.state === "connected" && <>
      <div className="github-actions">
        {state.install_url && <a href={state.install_url} target="_blank" rel="noopener noreferrer">{t("Pilih akses repositori di GitHub")}</a>}
        <button className="secondary" disabled={busy} onClick={() => void act({ action: "repositories" })}>{t("Muat repositori")}</button>
        <button disabled={busy} onClick={() => void act({ action: "disconnect" })}>{t("Putuskan sesi GitHub")}</button>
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
        <button className="primary" disabled={busy || !selected} onClick={() => void act({ action: "connect", site, repo_id: Number(selected) })}>
          {linked ? t("Perbarui mirror") : t("Hubungkan repositori")}
        </button>
      </>}
      <p>{t("Koneksi akun bersifat sementara. Untuk mengambil perubahan berikutnya, hubungkan kembali dan perbarui mirror.")}</p>
    </>}
  </section>;
}
