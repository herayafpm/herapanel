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
  const [view, setView] = useState<View>();
  const [ram, setRam] = useState("256");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [review, setReview] = useState<{ action: "dedicate" | "shared" | "discard"; ram?: number; leftover?: "Shared" | "Dedicated" }>();
  const inFlight = useRef(false);
  const generation = useRef(0);
  const active = useRef(false);

  async function act(body: object) {
    if (inFlight.current) return;
    inFlight.current = true;
    const token = ++generation.current;
    setBusy(true);
    try {
      const result = await call({ owner: account, ...body });
      if (active.current && token === generation.current) {
        setView(result);
        setError("");
        setReview(undefined);
      }
    } catch (e) {
      if (active.current && token === generation.current) setError((e as Error).message);
    } finally {
      inFlight.current = false;
      if (active.current && token === generation.current) setBusy(false);
    }
  }
  useEffect(() => {
    active.current = true;
    void act({ action: "get" });
    const timer = setInterval(() => {
      if (inFlight.current) return;
      const token = ++generation.current;
      void call({ owner: account, action: "get" }).then((result) => {
        if (active.current && !inFlight.current && token === generation.current) setView(result);
      }, () => undefined);
    }, 4000);
    return () => { active.current = false; generation.current++; clearInterval(timer); };
  }, [account]);

  const moving = view?.state === "running";
  const pending = view && view.mode !== view.wanted;
  return (
    <section className="ops workspace-card" aria-label={t("Database")}>
      <div className="row between">
        <h2>{t("Database")} · {name}</h2>
        <button onClick={close}>{t("Tutup")}</button>
      </div>
      {error && <p role="alert">{t(error)}</p>}
      {!view && !error && <p role="status">{t("Memuat…")}</p>}
      {view && review ? (
        <form onSubmit={(event) => {
          event.preventDefault();
          void act(review.action === "dedicate" ? { action: review.action, ram: review.ram } : { action: review.action });
        }}>
          <h3>{review.action === "discard" ? t("Hapus salinan lama") : t("Tinjau pemindahan database")}</h3>
          <p>{t("Akun:")} <b>{name}</b></p>
          {review.action === "discard" ? <><p>{t("Lokasi salinan:")} {label(review.leftover ?? view.mode)}</p><p>{t("Hapus salinan lama? Ini tidak bisa dibatalkan.")}</p></> : <>
            <p>{t("Mode saat ini:")} {label(view.mode)} · {t("Tujuan:")} {review.action === "dedicate" ? t("Khusus (instance sendiri)") : t("Bersama")}</p>
            {review.action === "dedicate" && <p>{t("RAM instance (MiB)")}: {review.ram}</p>}
            <p>{t("Situs akun akan berhenti sementara selama pemindahan.")}</p>
          </>}
          <div className="row">
            <button type="button" disabled={busy} onClick={() => setReview(undefined)}>{t("Batal")}</button>
            <button type="submit" className={review.action === "discard" ? "danger" : "primary"} disabled={busy || moving || !!view.discarding || (review.action === "discard" ? !view.leftover || view.leftover !== review.leftover : view.mode !== view.wanted || (review.action === "dedicate" ? view.mode !== "Shared" : view.mode !== "Dedicated"))}>
              {review.action === "discard" ? t("Hapus salinan lama") : t("Mulai pemindahan")}
            </button>
          </div>
        </form>
      ) : view && (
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
                onClick={() => setReview({ action: "discard", leftover: view.leftover ?? undefined })}
              >
                {t("Hapus salinan lama")}
              </button>
            </p>
          )}
          {view.mode === "Shared" && view.wanted === "Shared" && (
            <p>
              <label>
                {t("RAM instance (MiB)")}{" "}
                <input type="number" min={128} max={2048} value={ram} placeholder="512" onChange={(e) => setRam(e.target.value)} />
              </label>{" "}
              <button
                onClick={() => setReview({ action: "dedicate", ram: Number(ram) })}
                disabled={busy || moving || !Number.isInteger(Number(ram)) || Number(ram) < 128 || Number(ram) > 2048}
              >
                {t("Pindah ke instance khusus")}
              </button>
            </p>
          )}
          {view.mode === "Dedicated" && view.wanted === "Dedicated" && (
            <p>
              <button
                disabled={busy || moving}
                onClick={() => setReview({ action: "shared" })}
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
    </section>
  );
}
