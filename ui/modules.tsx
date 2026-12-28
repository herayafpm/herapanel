import { useEffect, useState } from "react";
import { readTabState, writeTabState } from "./tabState";
import { t, stamp } from "./i18n";
import { Icon } from "./icons";

type Info = {
  id: string; name: string; group: string; description: string; required: boolean; requires: string[]; available: boolean; experimental?: boolean;
  availability: string; disk_mb: number; manual: string; installed: boolean; enabled: boolean; healthy: boolean; detail: string;
  min_ram_mb?: number; recommended_ram_mb?: number;
};
type PhpVersion = { version: string; enabled: boolean; sites: number };
type PhpView = { versions: PhpVersion[] };
type Step = { module: string; action: "install" | "enable" | "disable"; reason: string };
type Plan = {
  ok: boolean; blocked: { module: string; reason: string }[]; steps: Step[]; packages: string[]; manual: string[];
  disk_mb: number; ports: number[]; command: string; error?: string; warnings?: string[]; web_server?: string;
};
type ServerId = "nginx" | "openlitespeed";
type MigrationResult = { ok?: boolean; from?: string | null; to?: string | null; checkpoint?: string | null; sites?: string[]; output?: string; error?: string };
type View = {
  modules: Info[];
  collector: { state: "ok" | "stale" | "missing"; updated: number };
  plan: { id: number; state: "queued" | "done" | "error"; result: Plan } | null;
  action?: { id: number; state: "queued" | "running" | "done" | "error"; result: { ok?: boolean; checkpoint?: string | null; output?: string; error?: string } | null } | null;
  migration?: { id: number; target: ServerId; state: "queued" | "running" | "done" | "error"; result: MigrationResult | null } | null;
  web_server?: ServerId | null;
};

async function call(body: object): Promise<View> {
  const r = await fetch("/api/modules", {
    method: "POST",
    headers: { "X-Hera": "1", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw Error((await r.text()) || t("Sesi atau akses tidak tersedia."));
  return r.json();
}

async function callPhp(body: object): Promise<PhpView> {
  const r = await fetch("/api/php_versions", {
    method: "POST",
    headers: { "X-Hera": "1", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw Error((await r.text()) || t("Sesi atau akses tidak tersedia."));
  return r.json();
}

const profiles: [string, string][] = [["", "Tanpa profil"], ["minimal", "Minimal"], ["standard", "Standard (dasar)"], ["full", "Full Hosting"]];
const servers: Record<ServerId, string> = { nginx: "Nginx", openlitespeed: "OpenLiteSpeed" };
const actions = { install: "Pasang", enable: "Aktifkan", disable: "Nonaktifkan" } as const;

function status(m: Info) {
  if (!m.installed) return t("Belum terpasang");
  if (!m.enabled) return t("Terpasang, nonaktif");
  return m.healthy ? t("Aktif dan sehat") : t("Aktif, tidak sehat");
}

/** Why a step is in the plan. The agent writes "profil X" or "dependensi X"; anything else is a fixed message. */
function why(reason: string) {
  const [, kind, name] = /^(profil|dependensi) (.+)$/.exec(reason) ?? [];
  if (kind === "profil") return t("profil {name}", { name });
  if (kind === "dependensi") return t("dependensi {name}", { name });
  return t(reason);
}

type ModulesDraft = { profile: string; server: string; add: string[]; remove: string[] };
/** Admin-only. Plans module changes; applying them is a command the admin runs on the server. */
export function Modules({ close, tabId }: { close: () => void; tabId: string }) {
  const storageKey = "hera.modules." + tabId;
  const [saved] = useState(() => {
    const raw = readTabState<ModulesDraft>(storageKey);
    const profile = ["", "minimal", "standard", "full"].includes(raw.profile ?? "") ? raw.profile! : "";
    const server = ["", "nginx", "openlitespeed"].includes(raw.server ?? "") ? raw.server! : "";
    const list = (value: unknown) => Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
    return { profile, server, add: list(raw.add), remove: list(raw.remove) };
  });
  const [view, setView] = useState<View>();
  const [php, setPhp] = useState<PhpView>();
  const [phpBusy, setPhpBusy] = useState(false);
  const [phpNotice, setPhpNotice] = useState("");
  const [profile, setProfile] = useState(saved.profile);
  const [server, setServer] = useState(saved.server);
  const [add, setAdd] = useState<string[]>(saved.add);
  const [remove, setRemove] = useState<string[]>(saved.remove);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    writeTabState(storageKey, { profile, server, add, remove } satisfies ModulesDraft);
  }, [storageKey, profile, server, add, remove]);

  useEffect(() => {
    const load = () => {
      call({ action: "get" }).then((v) => { setView(v); setError(""); }, (e: Error) => setError(e.message));
      callPhp({ action: "get" }).then(setPhp, (e: Error) => setError(e.message));
    };
    void load();
    const timer = setInterval(() => void load(), 3000);
    return () => clearInterval(timer);
  }, []);

  async function togglePhp(version: string, enabled: boolean) {
    if (phpBusy) return;
    setPhpBusy(true);
    setPhpNotice("");
    try {
      setPhp(await callPhp({ action: "set", version, enabled }));
      setError("");
      setPhpNotice(enabled ? t("PHP {version} diaktifkan.", { version }) : t("PHP {version} dinonaktifkan.", { version }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPhpBusy(false);
    }
  }

  const toggle = (list: string[], set: (v: string[]) => void, id: string) =>
    set(list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);
  const waiting = view?.plan?.state === "queued";
  const empty = !profile && !server && !add.length && !remove.length;
  const name = (id: string) => view?.modules.find((m) => m.id === id)?.name ?? id;

  async function ask() {
    if (busy) return;
    setBusy(true);
    try {
      setView(await call({ action: "plan", profile: profile || undefined, web_server: server || undefined, add, remove }));
      setError("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function applyPlan() {
    if (busy || !view?.plan?.id) return;
    setBusy(true);
    try {
      setView(await call({ action: "apply", plan_id: view.plan.id }));
      setError("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const groups = [...new Set(view?.modules.map((m) => m.group))];
  const plan = view?.plan?.state === "done" ? view.plan.result : undefined;
  const migrationBusy = view?.migration?.state === "queued" || view?.migration?.state === "running";
  const targetServer: ServerId | null = view?.web_server === "nginx" ? "openlitespeed" : view?.web_server === "openlitespeed" ? "nginx" : null;

  async function migrate() {
    if (busy || migrationBusy || !targetServer) return;
    if (!window.confirm(t("Migrasi web server ke {name}? Layanan situs berhenti singkat dan checkpoint state panel dibuat terlebih dahulu.", { name: servers[targetServer] }))) return;
    setBusy(true);
    try {
      setView(await call({ action: "migrate", web_server: targetServer }));
      setError("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="ops workspace-card" aria-label={t("Module Manager")}>
      <div className="row between">
        <h2><span className="title-icon"><Icon name="box" /></span><span>{t("Module Manager")}</span></h2>
        <button onClick={close}>{t("Tutup")}</button>
      </div>
      {error && <p role="alert">{t(error)}</p>}
      {phpNotice && <p role="status">{phpNotice}</p>}
      {!view && !error && <p role="status">{t("Memuat…")}</p>}
      {view?.collector.state === "missing" && <p role="status">{t("Agen belum melaporkan modul. Pastikan agen berjalan.")}</p>}
      {view?.collector.state === "stale" && <p role="alert">{t("Laporan modul terakhir sudah lama: {time}.", { time: stamp(view.collector.updated * 1000) })}</p>}
      {php && (
        <section aria-label={t("Versi PHP")}>
          <h3>{t("Versi PHP")}</h3>
          <p>{t("Versi PHP terpasang dapat dinonaktifkan bila tidak dipakai situs mana pun. Situs yang masih memakai versi tersebut harus dipindahkan lebih dulu.")}</p>
          {php.versions.map((item) => (
            <div key={item.version} style={{ padding: "4px 0" }} className="fileline">
              <span>
                <b>PHP {item.version}</b> · {item.enabled ? t("Aktif") : t("Nonaktif")} · {t("Dipakai {count} situs", { count: item.sites })}
              </span>
              <button type="button" disabled={phpBusy || (item.enabled && item.sites > 0)}
                aria-label={(item.enabled ? t("Nonaktifkan PHP {version}", { version: item.version }) : t("Aktifkan PHP {version}", { version: item.version }))}
                onClick={() => void togglePhp(item.version, !item.enabled)}>
                {item.enabled ? t("Nonaktifkan") : t("Aktifkan")}
              </button>
            </div>
          ))}
        </section>
      )}
      {view && (
        <>
          <p>
            <label>
              {t("Profil")}{" "}
              <select value={profile} onChange={(e) => setProfile(e.target.value)}>
                {profiles.map(([id, label]) => <option key={id} value={id}>{t(label)}</option>)}
              </select>
            </label>
          </p>
          <p>
            <label>
              {t("Web server")}{" "}
              <select value={server} onChange={(e) => setServer(e.target.value)}>
                <option value="">{t("Yang sedang dipakai")}</option>
                <option value="nginx">{servers.nginx}</option>
                <option value="openlitespeed">{t("{name} (eksperimental)", { name: servers.openlitespeed })}</option>
              </select>
            </label>
            <br />
            <small>{t("Pilihan web server hanya untuk instalasi baru; gunakan bagian Migrasi web server di bawah.")}</small>
          </p>
          {groups.map((group) => (
            <fieldset key={group}>
              <legend>{t(group)}</legend>
              {view.modules.filter((m) => m.group === group).map((m) => (
                <div key={m.id} style={{ padding: "4px 0" }}>
                  <b>{m.name}</b> · <span>{status(m)}</span>
                  {m.installed && !m.healthy && m.detail && <small> ({m.detail})</small>}
                  <br />
                  <small>{t(m.description)}</small>
                  {m.min_ram_mb ? <small> · {t("RAM minimal {mb} MiB", { mb: m.min_ram_mb })}</small> : null}
                  {m.recommended_ram_mb && m.recommended_ram_mb > (m.min_ram_mb ?? 0)
                    ? <small> · {t("disarankan {mb} MiB", { mb: m.recommended_ram_mb })}</small> : null}
                  {(!m.available || m.experimental) && <small> · {t(m.availability)}</small>}
                  {m.manual && !m.installed && <small> · {t(m.manual)}</small>}
                  <br />
                  {!m.installed || !m.enabled ? (
                    <label>
                      <input type="checkbox" disabled={!m.available || waiting} checked={add.includes(m.id)} onChange={() => toggle(add, setAdd, m.id)} />{" "}
                      {m.installed ? t("Aktifkan") : t("Pasang")}
                    </label>
                  ) : (
                    <label>
                      <input type="checkbox" disabled={m.required || waiting} checked={remove.includes(m.id)} onChange={() => toggle(remove, setRemove, m.id)} />{" "}
                      {m.required ? t("Wajib") : t("Nonaktifkan")}
                    </label>
                  )}
                </div>
              ))}
            </fieldset>
          ))}
          <p>
            <button disabled={busy || waiting || empty} onClick={() => void ask()}>{t("Rencanakan")}</button>
            {waiting && <> <span role="status">{t("Menunggu agen menyusun rencana…")}</span></>}
          </p>
          {view.plan?.state === "error" && <p role="alert">{t(view.plan.result.error ?? "Permintaan tidak valid.")}</p>}
          {plan && (
            <section aria-label={t("Rencana")}>
              <h3>{t("Rencana")}</h3>
              {plan.steps.length === 0 && plan.ok && <p>{t("Tidak ada perubahan.")}</p>}
              <ol>
                {plan.steps.map((s) => (
                  <li key={s.module + s.action}>{t(actions[s.action])} <b>{name(s.module)}</b> <small>({why(s.reason)})</small></li>
                ))}
              </ol>
              {plan.warnings && plan.warnings.length > 0 && (
                <div role="status">
                  <b>{t("Peringatan:")}</b>
                  <ul>{plan.warnings.map((w, i) => <li key={i}>{t(w)}</li>)}</ul>
                </div>
              )}
              {plan.blocked.length > 0 && (
                <div role="alert">
                  <b>{t("Ditahan:")}</b>
                  <ul>{plan.blocked.map((b, i) => <li key={i}>{name(b.module)}: {t(b.reason)}</li>)}</ul>
                </div>
              )}
              {plan.manual.length > 0 && <p>{t("Perlu langkah manual lebih dulu:")} {plan.manual.map(name).join(", ")}</p>}
              {plan.packages.length > 0 && <p>{t("Paket:")} {plan.packages.join(", ")}</p>}
              {plan.disk_mb > 0 && <p>{t("Perkiraan disk:")} {plan.disk_mb} {t("MiB")}</p>}
              {plan.ports.length > 0 && <p>{t("Port:")} {plan.ports.join(", ")}</p>}
              {plan.ok && plan.command && (
                <>
                  <p>{t("Setelah meninjau, terapkan dari dashboard atau jalankan di server:")}</p>
                  <pre style={{ whiteSpace: "pre-wrap" }}><code>{plan.command}</code></pre>
                  <button type="button" disabled={busy || !view.plan || view.plan.state !== "done" || view.action?.state === "queued" || view.action?.state === "running" || migrationBusy}
                    onClick={() => void applyPlan()}>{t("Terapkan dari dashboard")}</button>
                  <small> {t("Dashboard membuat titik pulih state panel terlebih dahulu, lalu menerapkan rencana.")}</small>
                </>
              )}
              {view.action && (
                <div role="status">
                  {view.action.state === "queued" && <p>{t("Menunggu agen menerapkan rencana…")}</p>}
                  {view.action.state === "running" && <p>{t("Agen menerapkan rencana…")}</p>}
                  {view.action.state === "error" && <p role="alert">{t("Penerapan rencana gagal.")} {view.action.result?.error ?? ""}</p>}
                  {view.action.state === "done" && <p>{t("Penerapan rencana selesai.")} {view.action.result?.checkpoint ? `${t("Titik pulih:")} ${view.action.result.checkpoint.slice(0, 12)}` : ""}</p>}
                  {view.action.result?.output && <pre style={{ whiteSpace: "pre-wrap" }}><code>{view.action.result.output.slice(-1500)}</code></pre>}
                </div>
              )}
            </section>
          )}
          {view.web_server && (
            <section aria-label={t("Migrasi web server")}>
              <h3>{t("Migrasi web server")}</h3>
              <p>{t("Web server aktif: {name}. Migrasi membuat titik pulih state panel, mengganti frontend, dan memverifikasi situs. Paket {target} harus sudah terpasang di server.", { name: servers[view.web_server], target: targetServer ? servers[targetServer] : "" })}</p>
              {targetServer && (
                <button type="button" disabled={busy || migrationBusy || waiting || view.action?.state === "queued" || view.action?.state === "running"}
                  onClick={() => void migrate()}>{t("Migrasi ke {name}", { name: servers[targetServer] })}</button>
              )}
              {view.migration && (
                <div role="status">
                  {view.migration.state === "queued" && <p>{t("Menunggu agen memulai migrasi...")}</p>}
                  {view.migration.state === "running" && <p>{t("Migrasi web server sedang berjalan.")}</p>}
                  {view.migration.state === "error" && <p role="alert">{t("Migrasi web server gagal.")} {view.migration.result?.error ?? ""}</p>}
                  {view.migration.state === "done" && <p>{t("Migrasi web server selesai.")} {view.migration.result?.checkpoint ? `${t("Titik pulih:")} ${view.migration.result.checkpoint.slice(0, 12)}` : ""}</p>}
                  {view.migration.result?.output && <pre style={{ whiteSpace: "pre-wrap" }}><code>{view.migration.result.output.slice(-1500)}</code></pre>}
                </div>
              )}
            </section>
          )}
        </>
      )}
    </section>
  );
}
