import { t, stamp } from "./i18n";
import { GitHook } from "./webhook";
import { GitHubConnect } from "./github";
import { Staging } from "./staging";
import { CloudflareDns } from "./cloudflare";
import React, { useEffect, useRef, useState } from "react";
import { basicSetup } from "codemirror";
import { EditorView } from "@codemirror/view";

type Site = { id: number; domain?: string; app?: string; volume?: number; stagingOf?: number | null };
type Info = {
  public: { dns: boolean; provider?: "powerdns" | "manual" | "cloudflare"; ipv4?: string; zone?: string; proxied?: boolean; tls: string; expires?: string };
  git: boolean;
  git_fetch?: boolean;
  staging?: { site: number; domain: string; release: string } | null;
  release: string;
  rollback: boolean;
  external: boolean;
  schedule: { hours: number; next: number; status?: string };
  snapshots: { id: string; time: string; copied: boolean }[];
};
type Entry = { name: string; size: number; folder: boolean };
const tabs = ["File Manager", "Git", "Backup", "Volume", "DNS & HTTPS"];
function encode(data: Uint8Array) {
  if (data.length > 262144) throw Error(t("Ukuran maksimum 256 KiB."));
  let raw = "";
  for (const b of data) raw += String.fromCharCode(b);
  return btoa(raw);
}
function editBytes(raw: string) {
  return Uint8Array.from(atob(raw), (c) => c.charCodeAt(0));
}
function Code({
  initial,
  change,
}: {
  initial: string;
  change: (text: string) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const editor = new EditorView({
      parent: ref.current!,
      doc: initial,
      extensions: [
        basicSetup,
        EditorView.lineWrapping,
        EditorView.updateListener.of((v) => {
          if (v.docChanged) change(v.state.doc.toString());
        }),
      ],
    });
    return () => editor.destroy();
  }, []);
  return <div ref={ref} className="codebox" />;
}
export function Operations({
  site,
  close,
  refresh,
  initialTab = 0,
}: {
  site: Site;
  close: () => void;
  refresh: () => void;
  initialTab?: number;
}) {
  const [tab, select] = useState(initialTab),
    [busy, wait] = useState(false),
    [msg, notify] = useState(""),
    [error, fail] = useState(""),
    [info, setInfo] = useState<Info>(),
    [restoreSnapshot, confirmRestore] = useState<Info["snapshots"][number]>(),
    [path, cd] = useState(""),
    [entries, show] = useState<Entry[]>([]),
    [free, available] = useState(0),
    [search, filter] = useState(""),
    [filename, name] = useState(""),
    [text, edit] = useState(""),
    [version, revision] = useState(""),
    [dirty, mark] = useState(false),
    [editor, open] = useState(false),
    [branch, setBranch] = useState("main"),
    [commit, review] = useState(""),
    [size, setSize] = useState(site.volume || 1),
    [target, grow] = useState((site.volume || 1) + 1);
  const join = (n: string) => (path ? path + "/" + n : n);
  async function post(body: object) {
    const r = await fetch("/api/ops", {
      method: "POST",
      headers: { "X-Hera": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ site: site.id, ...body }),
    });
    if (!r.ok)
      throw Error((await r.text()) || t("Sesi atau akses tidak tersedia."));
    return r.json();
  }
  async function run(kind: string, payload: object = {}, password?: string) {
    const { job } = await post({ kind, payload, password });
    const restore = kind === "restore_full";
    const deadline = Date.now() + (restore ? 30 * 60_000 : 288_000);
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, restore ? 1000 : 400));
      const data = await post({ kind, job });
      if (data.state === "error") throw Error(data.result.error);
      if (data.state === "done") return data.result;
    }
    throw Error(t("Waktu tunggu habis. Periksa status sebelum mengulang."));
  }
  async function action(fn: () => Promise<void>) {
    if (busy) return;
    wait(true);
    fail("");
    notify("");
    try {
      await fn();
    } catch (e) {
      fail((e as Error).message);
    } finally {
      wait(false);
    }
  }
  async function list(p = path) {
    const r = await run("list", { path: p });
    show(r.entries);
    available(r.free);
    cd(p);
    filter("");
  }
  const discard = () =>
    !dirty || window.confirm(t("Buang draf yang belum disimpan?"));
  function reset() {
    open(false);
    mark(false);
    revision("");
    edit("");
    name("");
  }
  function exit() {
    if (!busy && discard()) close();
  }
  useEffect(() => {
    action(initialTab === 0 ? () => list("") : reload);
  }, []);
  async function reload() {
    setInfo(await run("info"));
  }
  function op(kind: string, payload: object = {}) {
    action(async () => {
      const r = await run(kind, payload);
      if (kind === "git") {
        review(r.commit);
        return;
      }
      if (kind === "resize") {
        setSize(r.size);
        grow(r.size + 1);
        refresh();
      }
      notify(
        r.message ||
          (r.restored
            ? t("Salinan terverifikasi di ") + r.restored
            : r.snapshot
              ? t("Snapshot ") + r.snapshot.slice(0, 12)
              : t("Rute aktif diperbarui.")),
      );
      review("");
      await reload();
    });
  }
  return (
    <section className="ops workspace-card" aria-label={site.domain}>
      <div className="ophead">
        <h2>{site.domain}</h2>
        <button disabled={busy} onClick={exit}>
          {t("Kembali ke daftar")}
        </button>
      </div>
      <div className="site-layout">
      <nav className="site-tools" aria-label={t("Alat situs")}>
        {tabs.map((name, i) => (
          <button
            key={name}
            disabled={busy}
            aria-current={tab === i ? "page" : undefined}
            onClick={() => {
              if (i === tab || !discard()) return;
              reset();
              select(i);
              action(i === 0 ? () => list() : reload);
            }}
          >
            {t(name)}
          </button>
        ))}
      </nav>
      <div className="site-content">
      <h1 className="tool-title">{t(tabs[tab])}</h1>
      {busy && <p role="status">{t("Memproses di WSL…")}</p>}
      {error && <p role="alert">{t(error)}</p>}
      {msg && <p role="status">{t(msg)}</p>}
      <fieldset disabled={busy}>
        {tab === 0 && (
          <>
            <p>
              /{path} · {(free / 1048576).toFixed(0)} {t("MiB tersedia. Editor dan unduhan hingga 256 KiB. Pilih ulang berkas yang sama untuk melanjutkan unggahan.")}
            </p>
            {editor ? (
              <>
                <div className="ophead">
                  <input
                    placeholder={t("Nama berkas")}
                    readOnly={!!version}
                    value={filename}
                    onChange={(e) => name(e.target.value)}
                  />
                  <button
                    onClick={() => {
                      if (discard()) reset();
                    }}
                  >
                    {t("Kembali")}
                  </button>
                  <button
                    className="primary"
                    disabled={!filename}
                    onClick={() =>
                      action(async () => {
                        const r = await run("write", {
                          path: join(filename),
                          content: encode(new TextEncoder().encode(text)),
                          version,
                        });
                        revision(r.version);
                        mark(false);
                        notify(t("Tersimpan."));
                        await list();
                      })
                    }
                  >
                    {t("Simpan")}{dirty ? " *" : ""}
                  </button>
                </div>
                <Code
                  initial={text}
                  change={(value) => {
                    edit(value);
                    mark(true);
                  }}
                />
              </>
            ) : (
              <>
                <div className="ophead">
                  {path && (
                    <button
                      onClick={() =>
                        action(() =>
                          list(path.split("/").slice(0, -1).join("/")),
                        )
                      }
                    >
                      {t("↑ Induk")}
                    </button>
                  )}
                  <input
                    placeholder={t("Cari di folder")}
                    value={search}
                    onChange={(e) => filter(e.target.value)}
                  />
                  <button
                    onClick={() => {
                      reset();
                      open(true);
                    }}
                  >
                    {t("Berkas baru")}
                  </button>
                  <button
                    onClick={() => {
                      const n = prompt(t("Nama folder"));
                      if (n)
                        action(async () => {
                          await run("mkdir", { path: join(n) });
                          await list();
                        });
                    }}
                  >
                    {t("Folder baru")}
                  </button>
                  <label>
                    {t("Unggah")}{" "}
                    <input
                      type="file"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        e.target.value = "";
                        if (f)
                          action(async () => {
                            const hash = await crypto.subtle.digest(
                              "SHA-256",
                              new TextEncoder().encode(
                                JSON.stringify([
                                  f.name,
                                  f.size,
                                  f.lastModified,
                                ]),
                              ),
                            );
                            const upload = Array.from(
                              new Uint8Array(hash),
                              (x) => x.toString(16).padStart(2, "0"),
                            ).join("");
                            const params = {
                              path: join(f.name),
                              upload,
                              size: f.size,
                            };
                            let { offset } = await run("upload_start", params);
                            while (offset < f.size) {
                              const chunk = await f
                                .slice(offset, offset + 262144)
                                .arrayBuffer();
                              ({ offset } = await run("upload_chunk", {
                                ...params,
                                offset,
                                content: encode(new Uint8Array(chunk)),
                              }));
                              notify(
                                t("Unggah ") +
                                  Math.floor((100 * offset) / f.size) +
                                  "%",
                              );
                            }
                            await run("upload_finish", params);
                            notify(t("Unggah selesai."));
                            await list();
                          });
                      }}
                    />
                  </label>
                </div>
                {entries.length === 0 && <p>{t("Folder kosong.")}</p>}
                {entries
                  .filter((x) =>
                    x.name.toLowerCase().includes(search.toLowerCase()),
                  )
                  .map((x) => (
                    <div className="fileline" key={x.name}>
                      <button
                        onClick={() =>
                          action(async () => {
                            if (x.folder) return list(join(x.name));
                            const r = await run("read", { path: join(x.name) });
                            const text = new TextDecoder("utf-8", {
                              fatal: true,
                            }).decode(editBytes(r.content));
                            if (text.includes("\0"))
                              throw Error(t("Berkas biner. Gunakan Unduh."));
                            edit(text);
                            name(x.name);
                            revision(r.version);
                            open(true);
                          })
                        }
                      >
                        {x.folder ? "▸ " : ""}
                        {x.name}
                      </button>
                      {!x.folder && (
                        <>
                          <small>{x.size} {t("B")}</small>
                          <a
                            href={
                              "/api/download?" +
                              new URLSearchParams({
                                site: String(site.id),
                                path: join(x.name),
                              })
                            }
                            download={x.name}
                          >
                            {t("Unduh")}
                          </a>
                        </>
                      )}
                    </div>
                  ))}
              </>
            )}
          </>
        )}
        {tab === 1 && (
          <>
            <h3>{t("Publikasi Git")}</h3>
            <p>{t("Rilis aktif ·")} {info?.release || t("Bawaan")}</p>
            <GitHubConnect site={site.id} linked={!!info?.git} onBusy={wait} onLinked={async (name) => { setBranch(name); review(""); await reload(); }} />
            {!info?.git ? (
              <p>{t("Mirror Git belum dikonfigurasi di WSL.")}</p>
            ) : (
              <>
                <input
                  value={branch}
                  onChange={(e) => {
                    setBranch(e.target.value);
                    review("");
                  }}
                  aria-label={t("Cabang")}
                />
                <button onClick={() => op("git", { branch })}>
                  {t("Tinjau commit")}
                </button>
                {commit && (
                  <p>
                    {commit}{" "}
                    <button onClick={() => op("publish", { branch, commit })}>
                      {t("Terbitkan")}
                    </button>
                  </p>
                )}
                {info.rollback && (
                  <button onClick={() => op("rollback")}>
                    {t("Kembali ke rilis sebelumnya")}
                  </button>
                )}
                {info.git_fetch ? <GitHook site={site.id} branch={branch} /> :
                  <p>{t("Deploy otomatis belum tersedia untuk mirror ini. Perbarui mirror melalui GitHub sebelum meninjau commit.")}</p>}
              </>
            )}
            <Staging
              site={site.id}
              domain={site.domain ?? ""}
              release={info?.staging?.release ?? ""}
              promote={() => op("promote", { branch })}
            />
          </>
        )}
        {tab === 2 && (
          <>
            <h3>{t("Restic · lokal")}</h3>
            <p>
              {t("Volume situs dan dump MariaDB. Pemulihan membuat salinan terpisah di WSL.")}{" "}
              {info?.external
                ? t("Penyalinan eksternal dikonfigurasi.")
                : t("Penyimpanan eksternal belum aktif.")}
            </p>
            <button onClick={() => op("backup")}>{t("Buat backup")}</button>
            {info && (
              <p>
                <label>
                  {t("Interval backup")}{" "}
                  <select
                    value={info.schedule.hours}
                    onChange={(e) =>
                      op("schedule", { hours: Number(e.target.value) })
                    }
                  >
                    {[0, 1, 6, 12, 24, 168].map((h) => (
                      <option value={h} key={h}>
                        {h ? h + t(" jam") : t("Nonaktif")}
                      </option>
                    ))}
                  </select>
                </label>{" "}
                {info.schedule.next > 0 &&
                  t("Berikutnya ") +
                    stamp(info.schedule.next * 1000)}
                {info.schedule.status && (
                  <small> · {info.schedule.status}</small>
                )}
              </p>
            )}
            {restoreSnapshot && (
              <form
                key={restoreSnapshot.id}
                onSubmit={(event) => {
                  event.preventDefault();
                  const form = event.currentTarget;
                  const password = String(new FormData(form).get("password"));
                  form.reset();
                  action(async () => {
                    const result = await run(
                      "restore_full",
                      { snapshot: restoreSnapshot.id },
                      password,
                    );
                    confirmRestore(undefined);
                    reset();
                    cd("");
                    show([]);
                    notify(result.message);
                    refresh();
                    await reload();
                  });
                }}
              >
                <h3>{t("Pulihkan situs aktif")} {site.domain}</h3>
                <p>
                  {t("Snapshot")} {restoreSnapshot.id.slice(0, 12)} {t("akan mengganti file, rilis aktif, dan MariaDB. Perubahan setelah snapshot akan terganti. Situs akan berhenti sementara.")}
                </p>
                <label>
                  {t("Kata sandi admin")}{" "}
                  <input
                    name="password"
                    type="password"
                    autoComplete="current-password"
                    maxLength={128}
                    autoFocus
                    required
                  />
                </label>{" "}
                <button type="button" onClick={() => confirmRestore(undefined)}>
                  {t("Batal")}
                </button>{" "}
                <button type="submit" className="danger">
                  {t("Ganti situs dan MariaDB")}
                </button>
              </form>
            )}
            {info?.snapshots.map((s) => (
              <div className="fileline" key={s.id}>
                <span>
                  {stamp(s.time)} ·{" "}
                  {s.id.slice(0, 12)}
                </span>
                {info?.external &&
                  (s.copied ? (
                    <small>{t("Tersalin")}</small>
                  ) : (
                    <button onClick={() => op("copy", { snapshot: s.id })}>
                      {t("Salin eksternal")}
                    </button>
                  ))}
                <button onClick={() => op("restore", { snapshot: s.id })}>
                  {t("Pulihkan situs ke salinan")}
                </button>
                <button onClick={() => confirmRestore(s)}>
                  {t("Pulihkan penuh")}
                </button>
                <button
                  onClick={() => {
                    const path = prompt(t("Jalur relatif berkas dalam snapshot"));
                    if (path) op("restore_file", { snapshot: s.id, path });
                  }}
                >
                  {t("Pulihkan berkas")}
                </button>
              </div>
            ))}
          </>
        )}
        {tab === 3 && (
          <>
            <h3>{t("Volume ext4 ·")} {size} GiB</h3>
            <p>
              {t("Backup dibuat dahulu. Volume hanya dapat diperbesar, maksimum 10 GiB sesuai alokasi paket.")}
            </p>
            {size < 10 && (
              <>
                <input
                  type="number"
                  min={size + 1}
                  max={10}
                  value={target}
                  onChange={(e) => grow(+e.target.value)}
                />
                <button
                  disabled={
                    !Number.isInteger(target) || target <= size || target > 10
                  }
                  onClick={() => {
                    if (confirm(t("Perbesar volume menjadi ") + target + t(" GiB?")))
                      op("resize", { size: target });
                  }}
                >
                  {t("Perbesar volume")}
                </button>
              </>
            )}
          </>
        )}
        {tab === 4 && (
          <>
            <h3>{t("DNS publik dan sertifikat")}</h3>
            <p>
              {t("HTTPS ·")} {info?.public.tls} {info?.public.expires}
            </p>
            {!info?.public.dns ? (
              <p>
                {t("Admin perlu menyiapkan profil DNS manual atau PowerDNS di WSL, atau menghubungkan Cloudflare di bawah.")}
              </p>
            ) : (
              <>
                <p>
                  {info.public.provider === "powerdns" ? "PowerDNS" : info.public.provider === "manual" ? t("Manual") : "Cloudflare"}
                  {" · "}{site.domain} {t("A")} {info.public.ipv4}
                </p>
                {info.public.provider === "manual" ? <>
                  <p>{t("Pasang record A di penyedia DNS, lalu periksa alamat melalui resolver host.")}</p>
                  <button onClick={() => op("dns")}>{t("Periksa record A")}</button>
                </> : <>
                <button
                  onClick={() => {
                    if (
                      confirm(t("Terbitkan record A untuk ") + site.domain + " ke " + info.public.ipv4 + "?")
                    )
                      op("dns");
                  }}
                >
                  {t("Terbitkan record A")}
                </button>
                {info.public.provider === "cloudflare" && <button onClick={() => op("https")}>
                  {t("Aktifkan HTTPS otomatis")}
                </button>}
                </>}
              </>
            )}
            <CloudflareDns
              domain={site.domain ?? ""}
              provider={info?.public.provider}
              zone={info?.public.zone}
              proxied={info?.public.proxied}
              busy={busy}
              run={run}
              act={action}
              reload={reload}
            />
            <p>
              {t("Listener TLS lokal memakai port 18443. Akses internet memerlukan penerusan trafik dari gerbang publik.")}
            </p>
          </>
        )}
      </fieldset>
      </div>
      </div>
    </section>
  );
}
