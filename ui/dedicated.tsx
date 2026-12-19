import { useEffect, useRef, useState } from "react";
import { t } from "./i18n";

type View = {
  mode: "Shared" | "Dedicated";
  wanted: "Shared" | "Dedicated";
  ram?: number;
  state: "idle" | "running" | "failed";
  message?: string;
  leftover?: "Shared" | "Dedicated" | null;
  discarding?: boolean;
  budget: { budget: number; reserved: number };
};

async function call(body: object): Promise<View> {
  const r = await fetch("/api/database", {
    method: "POST",
    headers: { "X-Hera": "1", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw Error((await r.text()) || t("Sesi atau akses tidak tersedia."));
  return r.json();
}

const label = (mode: string) => (mode === "Dedicated" ? t("Khusus (instance sendiri)") : t("Bersama"));

/** Admin-only: choose the MariaDB mode of a hosting account. The agent does the move and reports progress. */
export function DedicatedDb({ account, name, close }: { account: number; name: string; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [view, setView] = useState<View>();
  const [ram, setRam] = useState("256");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function act(body: object) {
    if (busy) return;
    setBusy(true);
    try {
      setView(await call({ owner: account, ...body }));
      setError("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  useEffect(() => {
    void act({ action: "get" });
    // The agent moves the data in the background: follow it while this dialog is open.
    const timer = setInterval(() => void call({ owner: account, action: "get" }).then(setView, () => undefined), 4000);
    return () => clearInterval(timer);
  }, [account]);

  const moving = view?.state === "running";
  const pending = view && view.mode !== view.wanted;
  return (
    <dialog ref={dialog} className="ops" onCancel={(event) => { event.preventDefault(); close(); }}>
      <div className="row between">
        <h2>{t("Database")} · {name}</h2>
        <button onClick={close}>{t("Tutup")}</button>
      </div>
      {error && <p role="alert">{t(error)}</p>}
      {!view && !error && <p role="status">{t("Memuat…")}</p>}
      {view && (
        <>
          <p>
            {t("Mode saat ini:")} <b>{label(view.mode)}</b>
            {view.mode === "Dedicated" && view.ram ? ` · ${view.ram} ${t("MiB RAM")}` : ""}
          </p>
          <p>{t("Anggaran RAM database khusus server:")} {view.budget.reserved} / {view.budget.budget} {t("MiB")}</p>
          {moving && <p role="status">{t("Data sedang dipindahkan. Situs akun ini berhenti sebentar dan kembali otomatis.")}</p>}
          {!moving && pending && view.state !== "failed" && <p role="status">{t("Menunggu agen memulai pemindahan ke:")} <b>{label(view.wanted)}</b></p>}
          {view.state === "failed" && view.message && <p role="alert">{t(view.message)}</p>}
          {view.leftover && (
            <p>
              {view.leftover === "Shared"
                ? t("Salinan lama masih ada di instance bersama (akun dikunci).")
                : t("Salinan lama masih ada di instance khusus yang dihentikan.")}{" "}
              <button
                disabled={busy || moving || view.discarding}
                onClick={() => window.confirm(t("Hapus salinan lama? Ini tidak bisa dibatalkan.")) && void act({ action: "discard" })}
              >
                {t("Hapus salinan lama")}
              </button>
            </p>
          )}
          {view.mode === "Shared" && view.wanted === "Shared" && (
            <p>
              <label>
                {t("RAM instance (MiB)")}{" "}
                <input type="number" min={128} max={2048} value={ram} onChange={(e) => setRam(e.target.value)} />
              </label>{" "}
              <button
                disabled={busy || moving}
                onClick={() => window.confirm(t("Pindahkan semua database akun ini ke instance khusus? Situs akun berhenti sebentar.")) && void act({ action: "dedicate", ram: Number(ram) })}
              >
                {t("Pindah ke instance khusus")}
              </button>
            </p>
          )}
          {view.mode === "Dedicated" && view.wanted === "Dedicated" && (
            <p>
              <button
                disabled={busy || moving}
                onClick={() => window.confirm(t("Kembalikan semua database akun ini ke instance bersama? Situs akun berhenti sebentar.")) && void act({ action: "shared" })}
              >
                {t("Kembali ke instance bersama")}
              </button>
            </p>
          )}
          {!moving && pending && (
            <p>
              {view.state === "failed" && (
                <>
                  <button disabled={busy} onClick={() => void act(view.wanted === "Dedicated" ? { action: "dedicate", ram: view.ram } : { action: "shared" })}>
                    {t("Coba lagi")}
                  </button>{" "}
                </>
              )}
              <button disabled={busy} onClick={() => void act({ action: view.wanted === "Dedicated" ? "shared" : "dedicate" })}>
                {t("Batalkan permintaan")}
              </button>
            </p>
          )}
        </>
      )}
    </dialog>
  );
}
