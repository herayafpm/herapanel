import { useEffect, useState } from "react";
import { t, stamp } from "./i18n";

type Run = { time: number; commit: string; outcome: string; message: string };
type Hook = { configured: boolean; repo: string | null; branch: string | null; enabled: boolean; path: string; pending: string | null; runs: Run[]; secret?: string };

const outcomes: Record<string, string> = {
  queued: "Menunggu agen",
  running: "Berjalan",
  deployed: "Diterbitkan",
  unchanged: "Tidak berubah",
  failed: "Gagal",
  skipped: "Dilewati",
  refused: "Ditolak",
  superseded: "Digantikan",
  cancelled: "Dibatalkan",
};

async function call(body: object): Promise<Hook> {
  const r = await fetch("/api/hook", {
    method: "POST",
    headers: { "X-Hera": "1", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw Error((await r.text()) || t("Sesi atau akses tidak tersedia."));
  return r.json();
}

/** Admin-only settings for deploying a site when GitHub reports a push. */
export function GitHook({ site, branch }: { site: number; branch: string }) {
  const [hook, setHook] = useState<Hook>();
  const [repo, setRepo] = useState("");
  const [name, setName] = useState(branch);
  const [enabled, setEnabled] = useState(false);
  const [secret, setSecret] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  function load(next: Hook) {
    setHook(next);
    setRepo(next.repo ?? "");
    setName(next.branch ?? branch);
    setEnabled(next.enabled);
    if (next.secret) setSecret(next.secret);
  }
  async function act(body: object) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      load(await call({ site, ...body }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    void act({ action: "get" });
    const timer = setInterval(() => {
      call({ site, action: "get" }).then(setHook).catch(() => {});
    }, 5000);
    return () => clearInterval(timer);
  }, [site]);

  return (
    <section>
      <h3>{t("Deploy otomatis dari GitHub")}</h3>
      <p>
        {t("Push ke cabang yang dipilih menerbitkan commit terbarunya. Jika situs tidak lolos pemeriksaan, rilis sebelumnya dipulihkan. Hanya admin yang dapat mengatur ini.")}
      </p>
      {error && <p role="alert">{t(error)}</p>}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center", margin: "8px 0" }}>
      <label>
        {t("Repositori (pemilik/nama)")}{" "}
        <input value={repo} placeholder="acme/shop" onChange={(e) => setRepo(e.target.value)} />
      </label>
      <label>
        {t("Cabang")}{" "}
        <input value={name} placeholder={"main"} onChange={(e) => setName(e.target.value)} />
      </label>
      <label>
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
        {t("Aktifkan deploy otomatis")}
      </label>
      <button disabled={busy || !repo || !name} onClick={() => act({ action: "save", repo, branch: name, enabled })}>
        {t("Simpan")}
      </button>
      {hook?.configured && (
        <button
          disabled={busy}
          onClick={() => {
            if (window.confirm(t("Putar rahasia? Rahasia lama berhenti berlaku dan GitHub harus diperbarui."))) void act({ action: "rotate" });
          }}
        >
          {t("Putar rahasia")}
        </button>
      )}
      </div>
      {secret && (
        <div role="status">
          <p>{t("Salin sekarang. Rahasia ini tidak ditampilkan lagi.")}</p>
          <code>{secret}</code>
          <button onClick={() => setSecret("")}>{t("Tutup")}</button>
        </div>
      )}
      {hook?.configured && (
        <p>
          {t("Di GitHub: Settings › Webhooks. Payload URL")} <code>{location.origin + hook.path}</code>
          {" · "}
          {t("Content type")} <code>application/json</code>
          {" · "}
          {t("Event")} <code>push</code>
        </p>
      )}
      {hook?.pending && <p>{t("Menunggu agen:")} <code>{hook.pending.slice(0, 12)}</code></p>}
      {hook && hook.runs.length > 0 && (
        <ul>
          {hook.runs.map((run, i) => (
            <li key={i}>
              {stamp(run.time * 1000)} · {t(outcomes[run.outcome] ?? run.outcome)} · <code>{run.commit.slice(0, 12)}</code> · {t(run.message)}
              {run.outcome === "failed" && " " + t("Rilis aktif tidak berubah atau sudah dipulihkan.")}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
