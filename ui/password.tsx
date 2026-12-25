import React, { useState } from "react";
import { t } from "./i18n";
import { Icon } from "./icons";

export function PasswordSettings({ close, complete, expired }: { close: () => void; complete: () => void; expired: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const values = new FormData(form);
    const current = String(values.get("current_password") ?? "");
    const next = String(values.get("new_password") ?? "");
    const confirmation = String(values.get("confirmation") ?? "");
    const length = new TextEncoder().encode(next).length;
    if (length < 12 || length > 128) { setError(t("Sandi baru harus berukuran 12–128 byte UTF-8.")); return; }
    if (next !== confirmation) { setError(t("Konfirmasi sandi baru tidak cocok.")); return; }
    form.reset();
    setBusy(true); setError("");
    try {
      const response = await fetch("/api/password", {
        method: "POST", headers: { "Content-Type": "application/json", "X-Hera": "1" },
        body: JSON.stringify({ current_password: current, new_password: next }),
      });
      if (response.status === 401) { expired(); return; }
      if (response.status === 403) throw Error(t("Kata sandi saat ini salah."));
      if (response.status === 429) throw Error(t("Terlalu banyak percobaan. Coba lagi dalam satu menit."));
      if (!response.ok) throw Error(t("Perubahan kata sandi gagal."));
      complete();
    } catch (e) {
      setError(e instanceof TypeError ? t("Tidak dapat menghubungi panel.") : (e as Error).message);
    } finally { setBusy(false); }
  }

  return <section className="workspace-card editor-page" aria-labelledby="password-title">
    <form onSubmit={submit}>
      <h1 id="password-title"><span className="title-icon"><Icon name="key" /></span><span>{t("Ubah kata sandi")}</span></h1>
      <p>{t("Masukkan sandi saat ini. Setelah berhasil, semua sesi akun ini berakhir dan Anda perlu masuk kembali.")}</p>
      <label>{t("Kata sandi saat ini")}<input type="password" name="current_password" placeholder={t("Masukkan kata sandi saat ini")} autoComplete="current-password" maxLength={128} required /></label>
      <label>{t("Kata sandi baru")}<input type="password" name="new_password" placeholder={t("Minimal 12 karakter")} autoComplete="new-password" maxLength={128} required /></label>
      <label>{t("Konfirmasi kata sandi baru")}<input type="password" name="confirmation" placeholder={t("Ulangi kata sandi baru")} autoComplete="new-password" maxLength={128} required /></label>
      <p>{t("Sandi baru harus berukuran 12–128 byte UTF-8.")}</p>
      {error && <p role="alert">{error}</p>}
      <div className="row end"><button type="button" className="secondary" disabled={busy} onClick={close}>{t("Batal")}</button>
        <button className="primary" disabled={busy}>{busy ? t("Memproses…") : t("Simpan")}</button></div>
    </form>
  </section>;
}
