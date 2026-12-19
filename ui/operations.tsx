import React, { useEffect, useRef, useState } from "react";
import { basicSetup } from "codemirror";
import { EditorView } from "@codemirror/view";

type Site = { id: number; domain?: string; app?: string; volume?: number };
type Info = {
  public: { dns: boolean; provider?: "powerdns" | "manual" | "cloudflare"; ipv4?: string; tls: string; expires?: string };
  git: boolean;
  release: string;
  rollback: boolean;
  external: boolean;
  schedule: { hours: number; next: number; status?: string };
  snapshots: { id: string; time: string; copied: boolean }[];
};
type Entry = { name: string; size: number; folder: boolean };
const tabs = ["File Manager", "Git", "Backup", "Volume", "DNS & HTTPS"];
function encode(data: Uint8Array) {
  if (data.length > 262144) throw Error("Ukuran maksimum 256 KiB.");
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
}: {
  site: Site;
  close: () => void;
  refresh: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [tab, select] = useState(0),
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
      throw Error((await r.text()) || "Sesi atau akses tidak tersedia.");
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
    throw Error("Waktu tunggu habis. Periksa status sebelum mengulang.");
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
    !dirty || window.confirm("Buang draf yang belum disimpan?");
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
    dialog.current?.showModal();
    action(() => list(""));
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
            ? "Salinan terverifikasi di " + r.restored
            : r.snapshot
              ? "Snapshot " + r.snapshot.slice(0, 12)
              : "Rute aktif diperbarui."),
      );
      review("");
      await reload();
    });
  }
  return (
    <dialog
      ref={dialog}
      className="ops"
      onCancel={(e) => {
        e.preventDefault();
        exit();
      }}
    >
      <div className="ophead">
        <h2>{site.domain}</h2>
        <button disabled={busy} onClick={exit}>
          Tutup
        </button>
      </div>
      <div className="optabs">
        {tabs.map((t, i) => (
          <button
            key={t}
            disabled={busy}
            aria-pressed={tab === i}
            onClick={() => {
              if (i === tab || !discard()) return;
              reset();
              select(i);
              action(i === 0 ? () => list() : reload);
            }}
          >
            {t}
          </button>
        ))}
      </div>
      {busy && <p role="status">Memproses di WSL…</p>}
      {error && <p role="alert">{error}</p>}
      {msg && <p role="status">{msg}</p>}
      <fieldset disabled={busy}>
        {tab === 0 && (
          <>
            <p>
              /{path} · {(free / 1048576).toFixed(0)} MiB tersedia. Editor dan
              unduhan hingga 256 KiB. Pilih ulang berkas yang sama untuk
              melanjutkan unggahan.
            </p>
            {editor ? (
              <>
                <div className="ophead">
                  <input
                    placeholder="Nama berkas"
                    readOnly={!!version}
                    value={filename}
                    onChange={(e) => name(e.target.value)}
                  />
                  <button
                    onClick={() => {
                      if (discard()) reset();
                    }}
                  >
                    Kembali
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
                        notify("Tersimpan.");
                        await list();
                      })
                    }
                  >
                    Simpan{dirty ? " *" : ""}
                  </button>
                </div>
                <Code
                  initial={text}
                  change={(t) => {
                    edit(t);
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
                      ↑ Induk
                    </button>
                  )}
                  <input
                    placeholder="Cari di folder"
                    value={search}
                    onChange={(e) => filter(e.target.value)}
                  />
                  <button
                    onClick={() => {
                      reset();
                      open(true);
                    }}
                  >
                    Berkas baru
                  </button>
                  <button
                    onClick={() => {
                      const n = prompt("Nama folder");
                      if (n)
                        action(async () => {
                          await run("mkdir", { path: join(n) });
                          await list();
                        });
                    }}
                  >
                    Folder baru
                  </button>
                  <label>
                    Unggah{" "}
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
                                "Unggah " +
                                  Math.floor((100 * offset) / f.size) +
                                  "%",
                              );
                            }
                            await run("upload_finish", params);
                            notify("Unggah selesai.");
                            await list();
                          });
                      }}
                    />
                  </label>
                </div>
                {entries.length === 0 && <p>Folder kosong.</p>}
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
                            const t = new TextDecoder("utf-8", {
                              fatal: true,
                            }).decode(editBytes(r.content));
                            if (t.includes("\0"))
                              throw Error("Berkas biner. Gunakan Unduh.");
                            edit(t);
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
                          <small>{x.size} B</small>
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
                            Unduh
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
            <h3>Publikasi Git</h3>
            <p>Rilis aktif · {info?.release || "Bawaan"}</p>
            {!info?.git ? (
              <p>Mirror Git belum dikonfigurasi di WSL.</p>
            ) : (
              <>
                <input
                  value={branch}
                  onChange={(e) => {
                    setBranch(e.target.value);
                    review("");
                  }}
                  aria-label="Cabang"
                />
                <button onClick={() => op("git", { branch })}>
                  Tinjau commit
                </button>
                {commit && (
                  <p>
                    {commit}{" "}
                    <button onClick={() => op("publish", { branch, commit })}>
                      Terbitkan
                    </button>
                  </p>
                )}
                {info.rollback && (
                  <button onClick={() => op("rollback")}>
                    Kembali ke rilis sebelumnya
                  </button>
                )}
              </>
            )}
          </>
        )}
        {tab === 2 && (
          <>
            <h3>Restic · lokal</h3>
            <p>
              Volume situs dan dump MariaDB. Pemulihan membuat salinan terpisah
              di WSL.{" "}
              {info?.external
                ? "Penyalinan eksternal dikonfigurasi."
                : "Penyimpanan eksternal belum aktif."}
            </p>
            <button onClick={() => op("backup")}>Buat backup</button>
            {info && (
              <p>
                <label>
                  Interval backup{" "}
                  <select
                    value={info.schedule.hours}
                    onChange={(e) =>
                      op("schedule", { hours: Number(e.target.value) })
                    }
                  >
                    {[0, 1, 6, 12, 24, 168].map((h) => (
                      <option value={h} key={h}>
                        {h ? h + " jam" : "Nonaktif"}
                      </option>
                    ))}
                  </select>
                </label>{" "}
                {info.schedule.next > 0 &&
                  "Berikutnya " +
                    new Date(info.schedule.next * 1000).toLocaleString("id-ID")}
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
                <h3>Pulihkan situs aktif {site.domain}</h3>
                <p>
                  Snapshot {restoreSnapshot.id.slice(0, 12)} akan mengganti
                  file, rilis aktif, dan MariaDB. Perubahan setelah snapshot
                  akan terganti. Situs akan berhenti sementara.
                </p>
                <label>
                  Kata sandi admin{" "}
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
                  Batal
                </button>{" "}
                <button type="submit" className="danger">
                  Ganti situs dan MariaDB
                </button>
              </form>
            )}
            {info?.snapshots.map((s) => (
              <div className="fileline" key={s.id}>
                <span>
                  {new Date(s.time).toLocaleString("id-ID")} ·{" "}
                  {s.id.slice(0, 12)}
                </span>
                {info?.external &&
                  (s.copied ? (
                    <small>Tersalin</small>
                  ) : (
                    <button onClick={() => op("copy", { snapshot: s.id })}>
                      Salin eksternal
                    </button>
                  ))}
                <button onClick={() => op("restore", { snapshot: s.id })}>
                  Pulihkan situs ke salinan
                </button>
                <button onClick={() => confirmRestore(s)}>
                  Pulihkan penuh
                </button>
                <button
                  onClick={() => {
                    const path = prompt("Jalur relatif berkas dalam snapshot");
                    if (path) op("restore_file", { snapshot: s.id, path });
                  }}
                >
                  Pulihkan berkas
                </button>
              </div>
            ))}
          </>
        )}
        {tab === 3 && (
          <>
            <h3>Volume ext4 · {size} GiB</h3>
            <p>
              Backup dibuat dahulu. Volume hanya dapat diperbesar, maksimum 10
              GiB sesuai alokasi paket.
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
                    if (confirm("Perbesar volume menjadi " + target + " GiB?"))
                      op("resize", { size: target });
                  }}
                >
                  Perbesar volume
                </button>
              </>
            )}
          </>
        )}
        {tab === 4 && (
          <>
            <h3>DNS publik dan sertifikat</h3>
            <p>
              HTTPS · {info?.public.tls} {info?.public.expires}
            </p>
            {!info?.public.dns ? (
              <p>
                Admin perlu menyiapkan profil DNS manual, PowerDNS atau Cloudflare
                untuk situs ini di WSL.
              </p>
            ) : (
              <>
                <p>
                  {info.public.provider === "powerdns" ? "PowerDNS" : info.public.provider === "manual" ? "Manual" : "Cloudflare"}
                  {" · "}{site.domain} A {info.public.ipv4}
                </p>
                {info.public.provider === "manual" ? <>
                  <p>Pasang record A di penyedia DNS, lalu periksa alamat melalui resolver host.</p>
                  <button onClick={() => op("dns")}>Periksa record A</button>
                </> : <>
                <button
                  onClick={() => {
                    if (
                      confirm("Terbitkan record A untuk " + site.domain + " ke " + info.public.ipv4 + "?")
                    )
                      op("dns");
                  }}
                >
                  Terbitkan record A
                </button>
                {info.public.provider === "cloudflare" && <button onClick={() => op("https")}>
                  Aktifkan HTTPS otomatis
                </button>}
                </>}
              </>
            )}
            <p>
              Listener TLS lokal memakai port 18443. Akses internet memerlukan
              penerusan trafik dari gerbang publik.
            </p>
          </>
        )}
      </fieldset>
    </dialog>
  );
}
