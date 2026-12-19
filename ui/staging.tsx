import { useEffect, useState } from "react";
import { t } from "./i18n";

type Linked = { site: number; domain: string; state: string; message: string; user: string; authPending: boolean };
type View =
  | { role: "production"; staging: Linked | null; password?: string }
  | { role: "staging"; production: number; productionDomain: string; password?: string };

async function call(body: object): Promise<View> {
  const r = await fetch("/api/staging", {
    method: "POST",
    headers: { "X-Hera": "1", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw Error((await r.text()) || t("Sesi atau akses tidak tersedia."));
  return r.json();
}

/** Admin-only: create the staging site of a production site, see its login, and promote its commit. */
export function Staging({
  site,
  domain,
  release,
  promote,
}: {
  site: number;
  domain: string;
  /** What the agent reports as live on the staging site (empty if nothing from Git yet). */
  release: string;
  promote: () => void;
}) {
  const [view, setView] = useState<View>();
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function act(target: number, body: object) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const next = await call({ site: target, ...body });
      setView(next);
      if (next.password) setPassword(next.password);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    void act(site, { action: "get" });
  }, [site]);

  const production = view?.role === "staging" ? view.production : site;
  const linked = view?.role === "production" ? view.staging : null;
  return (
    <section>
      <h3>{t("Staging")}</h3>
      {error && <p role="alert">{t(error)}</p>}
      {view?.role === "staging" && (
        <>
          <p>{t("Situs ini adalah staging untuk")} <b>{view.productionDomain}</b>. {t("Akses publik dilindungi login HTTP Basic dan tidak diindeks mesin pencari.")}</p>
          <button disabled={busy} onClick={() => window.confirm(t("Putar kata sandi staging? Kata sandi lama berhenti berlaku.")) && void act(production, { action: "rotate" })}>
            {t("Putar kata sandi")}
          </button>
        </>
      )}
      {view?.role === "production" && !linked && (
        <>
          <p>{t("Staging adalah situs terpisah (domain, database, dan volume sendiri) yang memakai slot situs dan alokasi disk pemilik. Datanya mulai kosong dan tidak disalin dari produksi.")}</p>
          <label>
            {t("Domain staging")}{" "}
            <input value={name} placeholder={"staging." + domain} onChange={(e) => setName(e.target.value)} />
          </label>{" "}
          <button disabled={busy} onClick={() => void act(site, { action: "create", ...(name ? { domain: name } : {}) })}>
            {t("Buat staging")}
          </button>
        </>
      )}
      {linked && (
        <>
          <p>
            <b>{linked.domain}</b> · {linked.state === "ready" ? t("Siap") : t("Sedang disiapkan")}
            {linked.message ? " · " + t(linked.message) : ""}
          </p>
          <p>
            {t("Login HTTP Basic: pengguna")} <code>{linked.user}</code>
            {linked.authPending && " · " + t("kata sandi sedang diterapkan oleh agen")}
          </p>
          <p>{t("Rilis staging:")} <code>{release ? release.slice(0, 12) : t("belum ada")}</code></p>
          <button disabled={busy} onClick={() => window.confirm(t("Putar kata sandi staging? Kata sandi lama berhenti berlaku.")) && void act(site, { action: "rotate" })}>
            {t("Putar kata sandi")}
          </button>{" "}
          <button
            disabled={busy || !release}
            onClick={() => window.confirm(t("Terbitkan commit staging ini ke produksi? Commit harus sudah ada di cabang produksi.")) && promote()}
          >
            {t("Promosikan ke produksi")}
          </button>
        </>
      )}
      {password && (
        <div role="status">
          <p>{t("Salin sekarang. Kata sandi ini tidak ditampilkan lagi.")}</p>
          <code>{password}</code>
          <button onClick={() => setPassword("")}>{t("Tutup")}</button>
        </div>
      )}
    </section>
  );
}
