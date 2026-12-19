import { Operations } from "./operations";
import { MailSettings, type BackupStatus } from "./mail";
import { Monitoring } from "./monitoring";
import React, { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import { Icon, Logo } from "./icons";
type Kind = "site" | "account" | "plan";
type Page = Kind | "home";
type Item = {
  id: number;
  name?: string;
  domain?: string;
  state?: string;
  detail?: string;
  cpu?: number;
  ram?: number;
  tasks?: number;
  volume?: number;
  app?: string;
  mode?: string;
  ownerId?: number;
  owner?: string;
  role?: string;
  plan?: number;
  package?: string;
  manager?: number;
  used?: number;
  slots?: number;
  disk?: number;
  blocked?: number;
  suspended?: number;
  paused?: number;
  deleteDue?: number | null;
  deletePhase?: "waiting" | "purging" | "failed" | null;
  deleteMessage?: string | null;
  by?: string;
};
type Session = {
  linux?: boolean;
  mail?: boolean;
  webmail?: string;
  id: number;
  name: string;
  role: string;
  sites: Item[];
  accounts: Item[];
  plans: Item[];
};
type Edit = { deploy?: boolean; kind: Kind; item?: Item; remove?: boolean; now?: boolean };
const when = (ts: number) => new Date(ts * 1000).toLocaleString("id-ID");
const deleteLabel = (x: Item) =>
  x.deletePhase === "failed" ? "Pembersihan gagal"
  : x.deletePhase === "purging" ? "Menghapus data…"
  : `Dihapus ${when(x.deleteDue ?? 0)}`;
const labels = {
  home: "Ringkasan",
  site: "Situs web",
  account: "Akun hosting",
  plan: "Paket hosting",
};
const titles = { site: "situs", account: "akun", plan: "paket" };
const icons = { home: "home", site: "globe", account: "users", plan: "box" };
const api = async (path: string, body?: object) => {
  const res = await fetch(
    "/api/" + path,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Hera": "1" },
          body: JSON.stringify(body),
        }
      : {},
  );
  if (res.status === 401 && path !== "login") return null;
  if (!res.ok)
    throw Error(
      res.status === 429
        ? "Coba lagi dalam satu menit."
        : path === "login"
          ? "Nama pengguna atau sandi salah."
          : res.status === 422
            ? "Isian belum lengkap."
            : (await res.text()) || "Permintaan gagal.",
    );
  return res.status === 204 ? null : res.json();
};
function App() {
  const [me, set] = useState<Session | null>(null),
    [ready, start] = useState(false),
    [msg, error] = useState(""),
    [busy, wait] = useState(false);
  useEffect(() => {
    api("me")
      .then(set)
      .catch((e) => error(e.message))
      .finally(() => start(true));
  }, []);
  async function login(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    wait(true);
    error("");
    try {
      await api("login", Object.fromEntries(new FormData(e.currentTarget)));
      set(await api("me"));
    } catch (e) {
      error((e as Error).message);
    } finally {
      wait(false);
    }
  }
  if (!ready) return <main>Memuat…</main>;
  return me ? (
    <Dashboard me={me} set={set} />
  ) : (
    <form className="card login" onSubmit={login}>
      <Logo />
      <h1>Masuk ke panel</h1>
      <p>Lingkungan pengembangan lokal</p>
      <label>
        Nama pengguna
        <input required name="name" autoComplete="username" />
      </label>
      <label>
        Kata sandi
        <input
          required
          type="password"
          name="password"
          autoComplete="current-password"
        />
      </label>
      {msg && <div role="alert">{msg}</div>}
      <button className="primary" disabled={busy}>
        {busy ? "Memeriksa…" : "Masuk"}
      </button>
    </form>
  );
}
function Dashboard({
  me,
  set,
}: {
  me: Session;
  set: (v: Session | null) => void;
}) {
  const [tools,manageSite] = useState<Item|null>(null);
  const [mail, showMail] = useState(false);
  const [monitoring, showMonitoring] = useState(false);
  const [backups, setBackups] = useState<BackupStatus[]>([]);
  useEffect(() => {
    if (!me.mail) return;
    let active = true;
    async function refresh() {
      try {
        const reply = await api("mail", {action:"mail_status"});
        if (active && reply?.backups) setBackups(reply.backups);
      } catch { /* Keep the last known failures during a connection outage. */ }
    }
    void refresh();
    const timer = setInterval(refresh, 30000);
    return () => { active = false; clearInterval(timer); };
  }, [me.mail, me.id, mail]);
  const failures = backups.filter(row => row.error || row.pendingError).length;
  const [page, jump] = useState<Page>("home"),
    [filter, search] = useState(""),
    [edit, open] = useState<Edit | null>(null);
  const [error, fail] = useState(""),
    [busy, wait] = useState(false),
    [done, notify] = useState("");
  const field = useRef<HTMLInputElement>(null),
    seq = useRef(0);
  const customer = me.role === "customer",
    admin = me.role === "admin",
    own = me.accounts.find((x) => x.id === me.id);
  const kinds: Kind[] = customer ? ["site"] : ["site", "account", "plan"];
  const lists = {
    site: me.sites,
    account: me.accounts.filter((a) => a.id !== me.id),
    plan: me.plans,
  };
  const menu: Page[] = ["home", ...kinds];
  const homeTitle = customer
    ? "Alat hosting"
    : admin
      ? "Ringkasan server"
      : "Ringkasan reseller";
  function nav(p: Page) {
    jump(p);
    search("");
    notify("");
    fail("");
    document.body.classList.remove("open");
    scrollTo(0, 0);
  }
  function form(v: Edit | null) {
    open(v);
    fail("");
    notify("");
  }
  async function request(path: string, data?: object) {
    const n = ++seq.current;
    if (data) {
      wait(true);
      fail("");
      notify("");
    }
    try {
      const next = await api(path, data);
      if (seq.current !== n) return;
      if (next && next.id !== me.id) {
        set(null);
        return;
      }
      set(next);
      if (data) {
        open(null);
        search("");
        notify("Perubahan tersimpan di panel lokal.");
      }
    } catch (e) {
      if (seq.current === n) fail((e as Error).message);
    } finally {
      if (data) wait(false);
    }
  }
  useEffect(() => {
    const keyboard = (e: KeyboardEvent) => {
      if (e.key === "Escape") document.body.classList.remove("open");
      if (
        !edit &&
        ((e.key === "/" && e.target !== field.current) ||
          ((e.ctrlKey || e.metaKey) && e.key === "k"))
      ) {
        e.preventDefault();
        field.current?.focus();
      }
    };
    document.addEventListener("keydown", keyboard);
    const timer = setInterval(() => {
      if (!busy && !edit) request("me");
    }, me.linux ? 4000 : 60000);
    return () => {
      clearInterval(timer);
      document.removeEventListener("keydown", keyboard);
      document.body.classList.remove("open", "slim");
    };
  }, [busy, edit, me.linux]);
  const add = (k: Kind) => form({ kind: k });
  const quick = (name: string, ico: string, fn: () => void) => (
    <button key={name} className="card" onClick={fn}>
      <span className="tile">
        <Icon name={ico} />
      </span>
      {name}
    </button>
  );
  const heading = page === "home" ? homeTitle : labels[page];
  const q = filter.trim().toLowerCase();
  const show = (k: Kind) => {
    const rows = lists[k].filter((x) =>
      [x.name, x.domain, x.app, x.mode, x.package, x.owner, x.by].some((s) =>
        s?.toLowerCase().includes(q),
      ),
    );
    const cols = {
      site: ["Domain", "Aplikasi", "Isolasi", "Status"],
      account: ["Akun", "Paket", "Situs", "Status"],
      plan: ["Paket", "Batas situs", "Disk", "Akun"],
    }[k];
    return (
      <section className="list card" key={k}>
        <div className="row between content">
          <h2>
            {labels[k]} · {rows.length}
          </h2>
          {page === "home" && (
            <button className="link" onClick={() => nav(k)}>
              Lihat semua <Icon name="arrow" />
            </button>
          )}
        </div>
        <div className="columns">
          {cols.map((s) => (
            <span key={s}>{s}</span>
          ))}
          <span>Tindakan</span>
        </div>
        {!rows.length && (
          <p className="content">
            {q ? "Tidak ada hasil." : "Belum ada data."}
          </p>
        )}
        {rows.map((x) => {
          const paused = k === "account" ? x.suspended : x.paused;
          const off = x.blocked || paused;
          const deleting = k === "site" && !!x.deletePhase;
          return (
            <article key={x.id}>
              <div>
                <b>{x.domain || x.name}</b>
                <small>{x.owner || x.role || x.by}</small>
                {x.state && <small>CPU {x.cpu}% · {x.ram} MiB · {x.volume} GiB · {x.tasks} tugas</small>}
                {x.detail && !deleting && <small>{x.detail}</small>}
                {deleting && (
                  <small role={x.deletePhase === "failed" ? "alert" : "status"}>
                    {x.deletePhase === "waiting" && `Situs dihentikan. Data dihapus permanen pada ${when(x.deleteDue ?? 0)}. Backup akhir dibuat lebih dulu; domain email dan DNS tidak ikut dihapus. Masih bisa dibatalkan.`}
                    {x.deletePhase === "purging" && "Pembersihan sedang berjalan dan tidak bisa dibatalkan."}
                    {x.deletePhase === "failed" && (x.deleteMessage || "Pembersihan gagal.")}
                  </small>
                )}
              </div>
              {k === "plan" ? (
                <>
                  <span>{x.slots} situs</span>
                  <span>{x.disk} GB</span>
                  <span>{x.used} akun</span>
                </>
              ) : (
                <>
                  <span>{x.app || x.package}</span>
                  <span>{x.mode || x.used + " / " + x.slots}</span>
                  <span className={"pill " + (off || deleting ? "warn" : "")}>
                    <span className="dot" />
                    {deleting
                      ? deleteLabel(x)
                      : off
                      ? "Ditangguhkan"
                      : k === "site"
                        ? (x.state === "ready" ? "Berjalan" : x.state === "failed" ? "Gagal" : x.state === "stopped" ? "Berhenti" : x.state ? "Diproses" : "Terdaftar")
                        : "Aktif"}
                  </span>
                </>
              )}
              <div className="tools">
                {admin && me.linux && k === "site" && x.state === "ready" && !off && !deleting && <button onClick={()=>manageSite(x)}>Kelola</button>}
                {admin && me.linux && k === "site" && <button disabled={busy || !!off || deleting || ["queued","running"].includes(x.state || "")}
                  onClick={() => form({kind:k,item:x,deploy:true})}>{x.state ? "Kuota" : "Terapkan di WSL"}</button>}
                {!x.state && <button onClick={() => form({ kind: k, item: x })}>Edit</button>}
                {deleting && x.deletePhase === "waiting" && (
                  <button disabled={busy} onClick={() => request("manage", { action: "CancelDelete", id: x.id })}>Batalkan penghapusan</button>
                )}
                {deleting && x.deletePhase === "waiting" && admin && (
                  <button className="danger" disabled={busy} onClick={() => form({ kind: k, item: x, remove: true, now: true })}>Hapus sekarang</button>
                )}
                {deleting && x.deletePhase === "failed" && admin && (
                  <button disabled={busy} onClick={() => request("manage", { action: "RetryDelete", id: x.id })}>Ulangi pembersihan</button>
                )}
                {!customer && k !== "plan" && !deleting && (
                  <button
                    disabled={busy}
                    onClick={() =>
                      request("manage", {
                        action: k === "site" ? "Pause" : "Suspend",
                        id: x.id,
                        value: !paused,
                      })
                    }
                  >
                    {paused ? "Aktifkan" : "Tangguhkan"}
                  </button>
                )}
                {!deleting && <button
                  className="danger"
                  aria-label={"Hapus " + (x.name || x.domain)}
                  onClick={() => form({ kind: k, item: x, remove: true })}
                >
                  <Icon name="x" />
                </button>}
              </div>
            </article>
          );
        })}
      </section>
    );
  };
  return (
    <div className={customer ? "customer" : ""}>
      <button
        className="shade"
        aria-label="Tutup"
        onClick={() => document.body.classList.remove("open")}
      />
      <aside>
        <Logo />
        <nav>
          <div className="heading">Menu utama</div>
          {menu.map((k) => (
            <button
              key={k}
              className={k === page ? "on" : ""}
              title={labels[k]}
              onClick={() => nav(k)}
            >
              <Icon name={icons[k]} />
              <span>{customer && k === "home" ? "Alat" : labels[k]}</span>
            </button>
          ))}
          <button title="Monitoring" onClick={() => {
            document.body.classList.remove("open");
            showMonitoring(true);
          }}>
            <Icon name="monitor" />
            <span>Monitoring</span>
          </button>
          {me.mail && (
            <button title="Email internal" onClick={() => {
              document.body.classList.remove("open");
              showMail(true);
            }}>
              <Icon name="globe" />
              <span>Email internal{failures > 0 && <strong role="alert" style={{display:"block",color:"#ffae80"}}>{failures} backup S3 gagal</strong>}</span>
            </button>
          )}
        </nav>
        <div className="profile">
          <span className="av">{me.name.slice(0, 2).toUpperCase()}</span>
          <div>
            <b>{me.name}</b>
            <small>{me.role}</small>
          </div>
        </div>
      </aside>
      <main>
        <header>
          <button className="secondary" onClick={() => request("logout", {})}>
            Keluar
          </button>
          <button
            className="icon"
            aria-label="Menu"
            onClick={() =>
              document.body.classList.toggle(
                innerWidth <= 860 ? "open" : "slim",
              )
            }
          >
            <Icon name="menu" />
          </button>
          <label className="search">
            <Icon name="search" />
            <input
              type="search"
              aria-label="Cari"
              ref={field}
              placeholder={customer ? "Cari domain" : "Cari situs, akun, paket"}
              value={filter}
              onChange={(e) => {
                search(e.target.value);
                if (page !== "home") jump("home");
              }}
            />
            <kbd>Ctrl K</kbd>
          </label>
          <span className="demo">Lokal</span>
          <button
            className="icon"
            aria-label="Tema"
            onClick={() => document.documentElement.classList.toggle("dark")}
          >
            <Icon name="moon" />
          </button>
        </header>
        <div className="wrap">
          <div className="row between title">
            <div>
              <h1>{heading}</h1>
              <p>
                {me.name} · {me.role} · Konfigurasi lokal
              </p>
            </div>
            <button
              className="primary"
              onClick={() => add(page === "home" ? "site" : page)}
            >
              + Tambah {titles[page === "home" ? "site" : page]}
            </button>
          </div>
          {done && (
            <div className="feedback" role="status">
              {done}
            </div>
          )}
          {!edit && error && <div role="alert">{error}</div>}
          {page === "home" &&
            !q &&
            (customer ? (
              <div className="account">
                <div>
                  <details open className="card">
                    <summary>Domain dan situs</summary>
                    <div className="quick">
                      {quick("Domain", "globe", () => nav("site"))}
                      {quick("Tambah situs", "home", () => add("site"))}
                      {quick("Paket saya", "box", () =>
                        document.getElementById("usage")?.scrollIntoView(),
                      )}
                    </div>
                  </details>
                  <details open className="card">
                    <summary>Perangkat lunak</summary>
                    <div className="quick">
                      {["WordPress", "Laravel", "PHP"].map((x) =>
                        quick(x, "code", () => search(x)),
                      )}
                    </div>
                  </details>
                </div>
                <div className="card content" id="usage">
                  <h2>Informasi umum</h2>
                  <p>Pengguna · {me.name}</p>
                  <p>Paket · {own?.package}</p>
                  <p>Alokasi disk · {own?.disk} GB</p>
                  <p>
                    Situs · {own?.used} / {own?.slots}
                  </p>
                  <progress max={own?.slots} value={own?.used} />
                </div>
              </div>
            ) : (
              <>
                <div className="metrics">
                  {kinds.map((k) => (
                    <button className="card" key={k} onClick={() => nav(k)}>
                      <span className="tile">
                        <Icon name={icons[k]} />
                      </span>
                      <span>
                        <b>{lists[k].length}</b>
                        <small>{labels[k]}</small>
                      </span>
                    </button>
                  ))}
                </div>
                {own && (
                  <div className="card content section">
                    <h2>Alokasi reseller · {own.package}</h2>
                    <p>
                      {lists.account.reduce((n, a) => n + a.slots!, 0)} /{" "}
                      {own.slots} slot situs ·{" "}
                      {lists.account.reduce((n, a) => n + a.disk!, 0)} /{" "}
                      {own.disk} GB
                    </p>
                  </div>
                )}
                <div className="distribution">
                  {(["app", "mode"] as const).map((key) => {
                    const buckets = (
                      key === "app"
                        ? ["WordPress", "Laravel", "PHP"]
                        : ["Native", "Container"]
                    ).map((name, n) => ({
                      name,
                      count: me.sites.filter((s) => s[key] === name).length,
                      color: ["var(--blue)", "#12aa91", "#a483ef"][n],
                    }));
                    return (
                      <div className="card content" key={key}>
                        <h2>
                          {key === "app" ? "Aplikasi situs" : "Profil isolasi"}
                        </h2>
                        <div className="bars">
                          {buckets.map((b) => (
                            <span
                              key={b.name}
                              style={{
                                background: b.color,
                                width:
                                  (100 * b.count) / (me.sites.length || 1) +
                                  "%",
                              }}
                            />
                          ))}
                        </div>
                        {buckets.map((b) => (
                          <button
                            key={b.name}
                            onClick={() => {
                              jump("site");
                              search(b.name);
                            }}
                          >
                            <span>
                              <i style={{ background: b.color }} />
                              {b.name}
                            </span>
                            <b>{b.count}</b>
                          </button>
                        ))}
                      </div>
                    );
                  })}
                </div>
                <h2>Akses cepat</h2>
                <div className="quick">
                  {kinds.map((k) =>
                    quick("Tambah " + titles[k], icons[k], () => add(k)),
                  )}
                </div>
              </>
            ))}
          {(page === "home" ? (q ? kinds : (["site"] as Kind[])) : [page]).map(
            show,
          )}
          <p>
            {me.linux ? "WSL aktif · Pilih Kelola pada situs berjalan untuk membuka alat situs." : "Data disimpan di SQLite. Agen Linux tidak aktif."}
          </p>
        </div>
      </main>
      {tools && <Operations site={tools} close={()=>{manageSite(null);request("me")}} refresh={()=>request("me")}/>}
      {monitoring && <Monitoring close={() => showMonitoring(false)} load={(query) => api("monitor" + query)} />}
      {mail && me.mail && <MailSettings webmail={me.webmail} backups={backups} setBackups={setBackups} close={() => showMail(false)} request={(body) => api("mail", body)} />}
      {edit && (
        <Editor
          key={edit.kind}
          edit={edit}
          me={me}
          busy={busy}
          error={error}
          close={() => form(null)}
          submit={(data) => request("manage", data)}
        />
      )}
    </div>
  );
}
function Editor({
  edit,
  me,
  busy,
  error,
  close,
  submit,
}: {
  edit: Edit;
  me: Session;
  busy: boolean;
  error: string;
  close: () => void;
  submit: (data: object) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  const { kind, item: x, remove } = edit;
  const plans = me.plans.filter((p) => p.manager === (x?.manager ?? me.id));
  const owners = me.accounts.filter(
    (a) => a.role === "customer" && (!a.blocked || a.id === x?.ownerId),
  );
  const missing =
    !remove &&
    ((kind === "account" && !plans.length) ||
      (kind === "site" && !owners.length));
  const [owner, choose] = useState(x?.ownerId ?? owners[0]?.id);
  function send(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy) return;
    const d = Object.fromEntries(new FormData(e.currentTarget));
    const id = x?.id;
    if (edit.deploy) return submit({action:"Deploy",id,cpu:Number(d.cpu),ram:Number(d.ram),disk:Number(d.disk),tasks:Number(d.tasks)});
    if (remove)
      return submit(
        kind === "site"
          ? { action: "Delete", kind, id, confirm: d.confirm, password: d.password, now: !!edit.now }
          : { action: "Delete", kind, id },
      );
    if (kind === "account")
      submit({
        action: "Account",
        id,
        name: d.name,
        plan: Number(d.plan),
        role: x?.role ?? d.role ?? "customer",
        password: d.password || null,
      });
    if (kind === "plan")
      submit({
        action: "Plan",
        id,
        name: d.name,
        slots: Number(d.slots),
        disk: Number(d.disk),
      });
    if (kind === "site")
      submit({
        action: "Site",
        id,
        owner,
        domain: d.domain,
        mode: d.mode ?? x?.mode ?? "Container",
        app: d.app,
      });
  }
  const active = owners.find((a) => a.id === owner);
  return (
    <dialog
      ref={dialog}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) close();
      }}
    >
      <form onSubmit={send}>
        <h2>
          {edit.deploy ? "Terapkan" : remove ? "Hapus" : x ? "Edit" : "Tambah"} {titles[kind]}
        </h2>
        {edit.deploy ? (<>
          <p>{x?.domain} · {x?.app} · {x?.mode}</p>
          <label>CPU (%)<input type="number" name="cpu" min="10" max="200" defaultValue={x?.cpu ?? 50} required /></label>
          <label>RAM (MiB)<input type="number" name="ram" min="256" max="2048" defaultValue={x?.ram ?? 512} required /></label>
          <label>Disk awal (GiB, perbesar di Kelola)<input type="number" name="disk" min="1" max="10" readOnly={!!x?.state} defaultValue={x?.volume ?? 1} required /></label>
          <label>Batas tugas<input type="number" name="tasks" min="32" max="512" defaultValue={x?.tasks ?? 128} required /></label>
          <p>Hanya untuk situs internal. Penerapan membuat layanan Linux lokal atau memulai ulang layanan situs ini. Domain, aplikasi dan mode dikunci setelah penerapan.</p>
        </>) : remove && kind === "site" ? (<>
          <p>
            Hapus <b>{x?.domain}</b>?{" "}
            {!x?.state
              ? "Situs belum dipasang, jadi langsung dihapus dari panel."
              : edit.now
                ? "Data situs, database, akun Linux dan volume dihapus permanen segera setelah backup akhir selesai."
                : "Situs dihentikan sekarang. Data, database dan volume dihapus permanen setelah 7 hari. Dalam masa itu penghapusan bisa dibatalkan. Backup akhir dibuat lebih dulu."}{" "}
            Domain email dan zona DNS tidak ikut dihapus. Backup lama tetap tersimpan.
          </p>
          <label>Ketik <b>{x?.domain}</b> untuk melanjutkan<input name="confirm" autoComplete="off" required /></label>
          <label>Kata sandi Anda<input type="password" name="password" autoComplete="current-password" required /></label>
        </>) : remove ? (
          <p>
            Hapus <b>{x?.name || x?.domain}</b> dari panel lokal? Tindakan ini
            tidak dapat dibatalkan.
          </p>
        ) : missing ? (
          <p>
            {kind === "site"
              ? "Buat atau aktifkan akun pelanggan dahulu."
              : "Buat paket hosting terlebih dahulu."}
          </p>
        ) : kind === "site" ? (
          <>
            <label>
              Domain
              <input
                name="domain"
                defaultValue={x?.domain}
                required
                placeholder="contoh.id"
                maxLength={253}
              />
            </label>
            <label>
              Pemilik
              <select
                name="owner"
                value={owner}
                disabled={!!x}
                onChange={(e) => choose(+e.target.value)}
              >
                {owners.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.name}
                  </option>
                ))}
              </select>
            </label>
            <p>
              {active?.package} · {active?.used} dari {active?.slots} situs
            </p>
            <label>
              Aplikasi
              <select name="app" defaultValue={x?.app}>
                {["WordPress", "PHP", "Laravel"].map((a) => (
                  <option key={a}>{a}</option>
                ))}
              </select>
            </label>
            <label>
              Isolasi
              <select
                name="mode"
                defaultValue={x?.mode}
                disabled={me.role !== "admin"}
              >
                <option>Container</option>
                <option>Native</option>
              </select>
            </label>
            <p>Native hanya untuk aplikasi internal yang disetujui admin.</p>
          </>
        ) : kind === "plan" ? (
          <>
            <label>
              Nama paket
              <input
                name="name"
                required
                maxLength={48}
                defaultValue={x?.name}
              />
            </label>
            <label>
              Batas situs
              <input
                name="slots"
                type="number"
                min="1"
                max="100000"
                defaultValue={x?.slots ?? 5}
                required
              />
            </label>
            <label>
              Alokasi disk (GB)
              <input
                name="disk"
                type="number"
                min="1"
                max="1000000"
                defaultValue={x?.disk ?? 20}
                required
              />
            </label>
            {x && <p>Perubahan berlaku untuk {x.used} akun.</p>}
          </>
        ) : (
          <>
            <label>
              Nama pengguna
              <input
                name="name"
                required
                pattern="[a-z0-9_]{3,24}"
                defaultValue={x?.name}
              />
            </label>
            <p>3–24 huruf kecil, angka atau garis bawah.</p>
            {me.role === "admin" && (
              <label>
                Peran
                <select name="role" defaultValue={x?.role} disabled={!!x}>
                  <option value="customer">Customer</option>
                  <option value="reseller">Reseller</option>
                </select>
              </label>
            )}
            <label>
              Paket
              <select name="plan" defaultValue={x?.plan}>
                {plans.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} · {p.slots} situs · {p.disk} GB
                  </option>
                ))}
              </select>
            </label>
            <label>
              {x ? "Sandi baru (opsional)" : "Kata sandi"}
              <input
                name="password"
                type="password"
                autoComplete="new-password"
                required={!x}
                minLength={12}
                maxLength={128}
              />
            </label>
            <p>Minimal 12 karakter. Mengubah sandi mengakhiri sesi akun.</p>
          </>
        )}
        {error && <div role="alert">{error}</div>}
        <div className="row end">
          <button
            type="button"
            disabled={busy}
            className="secondary"
            onClick={close}
          >
            Batal
          </button>
          {!missing && (
            <button className="primary" disabled={busy}>
              {busy ? "Memproses…" : remove ? "Hapus" : "Simpan"}
            </button>
          )}
        </div>
      </form>
    </dialog>
  );
}
createRoot(document.querySelector("#root")!).render(<App />);
