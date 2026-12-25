import React, { useState } from "react";
import { t } from "./i18n";
import { Icon } from "./icons";

type Setup = { secret: string; uri: string; expires_in: number };

/** Optional TOTP second factor for the signed-in account. Recovery codes are shown once. */
export function MfaSettings({
  enabled,
  close,
  changed,
  expired,
}: {
  enabled: boolean;
  close: () => void;
  changed: () => void;
  expired: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [setup, setSetup] = useState<Setup | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);

  async function call(body: object) {
    let response: Response;
    try {
      response = await fetch("/api/mfa", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Hera": "1" },
        body: JSON.stringify(body),
      });
    } catch {
      throw Error(t("Tidak dapat menghubungi panel."));
    }
    if (response.status === 401) {
      expired();
      return null;
    }
    if (!response.ok) {
      if (response.status === 429) throw Error(t("Terlalu banyak percobaan. Coba lagi dalam satu menit."));
      throw Error((await response.text()) || t("Permintaan gagal."));
    }
    return response.json();
  }

  async function start(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const password = String(new FormData(event.currentTarget).get("password") ?? "");
    setBusy(true);
    setError("");
    try {
      const next = await call({ action: "setup", password });
      if (next) setSetup(next as Setup);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function enable(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const code = String(new FormData(form).get("code") ?? "");
    setBusy(true);
    setError("");
    try {
      const next = await call({ action: "enable", code });
      if (next) {
        setCodes(next.recovery_codes as string[]);
        setSetup(null);
        changed();
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function disable(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const values = new FormData(form);
    const password = String(values.get("password") ?? "");
    const code = String(values.get("code") ?? "");
    form.reset();
    setBusy(true);
    setError("");
    try {
      const next = await call({ action: "disable", password, code });
      if (next) close();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (codes) {
    return (
      <section className="workspace-card editor-page" aria-labelledby="mfa-title">
        <h1 id="mfa-title"><span className="title-icon"><Icon name="shield" /></span><span>{t("Simpan kode pemulihan")}</span></h1>
        <p>{t("Kode pemulihan hanya ditampilkan sekali. Setiap kode hanya dapat dipakai satu kali jika aplikasi autentikator tidak tersedia.")}</p>
        <ul>
          {codes.map((code) => (
            <li key={code}><code>{code}</code></li>
          ))}
        </ul>
        <p role="alert">{t("Tanpa kode pemulihan, Anda tidak dapat masuk jika perangkat autentikator hilang.")}</p>
        <div className="row end">
          <button className="primary" onClick={close}>{t("Selesai")}</button>
        </div>
      </section>
    );
  }

  if (enabled) {
    return (
      <section className="workspace-card editor-page" aria-labelledby="mfa-title">
        <form onSubmit={disable}>
          <h1 id="mfa-title"><span className="title-icon"><Icon name="lock" /></span><span>{t("Verifikasi dua faktor")}</span></h1>
          <p>{t("Verifikasi dua faktor aktif. Saat masuk, Anda memasukkan kata sandi lalu kode 6 digit dari aplikasi autentikator.")}</p>
          <h2>{t("Nonaktifkan verifikasi dua faktor")}</h2>
          <p>{t("Untuk menonaktifkan, masukkan kata sandi saat ini dan kode verifikasi atau kode pemulihan yang belum dipakai.")}</p>
          <label>
            {t("Kata sandi saat ini")}
            <input type="password" name="password" placeholder={t("Masukkan kata sandi saat ini")} autoComplete="current-password" maxLength={128} required />
          </label>
          <label>
            {t("Kode verifikasi atau kode pemulihan")}
            <input name="code" placeholder={t("6 digit atau kode pemulihan")} autoComplete="one-time-code" maxLength={64} required />
          </label>
          {error && <p role="alert">{t(error)}</p>}
          <div className="row end">
            <button type="button" className="secondary" disabled={busy} onClick={close}>{t("Batal")}</button>
            <button className="danger" disabled={busy}>{busy ? t("Memproses…") : t("Nonaktifkan")}</button>
          </div>
        </form>
      </section>
    );
  }

  return (
    <section className="workspace-card editor-page" aria-labelledby="mfa-title">
      <h1 id="mfa-title"><span className="title-icon"><Icon name="lock" /></span><span>{t("Verifikasi dua faktor")}</span></h1>
      <p>{t("Tambahkan kode 6 digit dari aplikasi autentikator saat masuk. Kata sandi tetap diperlukan.")}</p>
      {!setup ? (
        <form onSubmit={start}>
          <p>{t("Masukkan kata sandi saat ini untuk mulai mendaftar. Kode 6 digit dari aplikasi autentikator tetap diperlukan saat masuk.")}</p>
          <label>
            {t("Kata sandi saat ini")}
            <input type="password" name="password" placeholder={t("Masukkan kata sandi saat ini")} autoComplete="current-password" maxLength={128} required />
          </label>
          {error && <p role="alert">{t(error)}</p>}
          <div className="row end">
            <button type="button" className="secondary" disabled={busy} onClick={close}>{t("Batal")}</button>
            <button className="primary" disabled={busy}>{busy ? t("Memproses…") : t("Aktifkan verifikasi dua faktor")}</button>
          </div>
        </form>
      ) : (
        <form onSubmit={enable}>
          <p>{t("Buka aplikasi autentikator, lalu tambahkan akun dengan kunci berikut.")}</p>
          <p><strong>{t("Kunci rahasia")}:</strong> <code>{setup.secret}</code></p>
          <p><strong>{t("Tautan otpauth")}:</strong> <code>{setup.uri}</code></p>
          <p>{t("Kunci ini hanya berlaku selama 10 menit. Jangan bagikan kepada siapa pun.")}</p>
          <label>
            {t("Kode verifikasi")}
            <input name="code" placeholder={t("Masukkan kode 6 digit")} autoComplete="one-time-code" maxLength={64} required />
          </label>
          {error && <p role="alert">{t(error)}</p>}
          <div className="row end">
            <button type="button" className="secondary" disabled={busy} onClick={close}>{t("Batal")}</button>
            <button className="primary" disabled={busy}>{busy ? t("Memproses…") : t("Aktifkan")}</button>
          </div>
        </form>
      )}
    </section>
  );
}
