import { t, stamp, useI18n } from "./i18n";
import { Preferences } from "./preferences";
import { siteTabs } from "./siteTabs";
import type { BackupStatus } from "./mail";
import React, { Suspense, lazy, useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import { Icon, Logo } from "./icons";
import { useEditorDraft } from "./editorDraft";
import { clearTabState } from "./tabState";
const nativeFetch = window.fetch.bind(window);
function loginAsToken(): string {
  try { return window.sessionStorage.getItem("hera.as") || ""; } catch { return ""; }
}
window.fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
  const token = loginAsToken();
  if (!token) return nativeFetch(input, init);
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  const path = new URL(url, window.location.origin).pathname;
  if (!path.startsWith("/api/")) return nativeFetch(input, init);
  const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined));
  headers.set("X-Hera-Session", token);
  return nativeFetch(input, { ...init, headers });
}) as typeof window.fetch;

const Operations = lazy(() => import("./operations").then((m) => ({ default: m.Operations })));
const AccountWorkspace = lazy(() => import("./account").then((m) => ({ default: m.AccountWorkspace })));
const MailSettings = lazy(() => import("./mail").then((m) => ({ default: m.MailSettings })));
const Monitoring = lazy(() => import("./monitoring").then((m) => ({ default: m.Monitoring })));
const Modules = lazy(() => import("./modules").then((m) => ({ default: m.Modules })));
const DedicatedDb = lazy(() => import("./dedicated").then((m) => ({ default: m.DedicatedDb })));
const DatabaseInventory = lazy(() => import("./database-inventory").then((m) => ({ default: m.DatabaseInventory })));
const Bandwidth = lazy(() => import("./bandwidth").then((m) => ({ default: m.Bandwidth })));
const PasswordSettings = lazy(() => import("./password").then((m) => ({ default: m.PasswordSettings })));
const MfaSettings = lazy(() => import("./mfa").then((m) => ({ default: m.MfaSettings })));
type Kind = "site" | "account" | "plan";
type Page = Kind | "home" | "panel";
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
  stagingOf?: number | null;
  dbMode?: "Shared" | "Dedicated";
  mailDomain?: string | null;
  deleteDue?: number | null;
  deletePhase?: "waiting" | "purging" | "failed" | null;
  deleteMessage?: string | null;
  by?: string;
};
type Session = {
  linux?: boolean;
  mail?: boolean;
  mfa?: boolean;
  webmail?: string;
  phpmyadmin?: string;
  id: number;
  name: string;
  role: string;
  sites: Item[];
  accounts: Item[];
  plans: Item[];
};
type Edit = { deploy?: boolean; kind: Kind; item?: Item; remove?: boolean; now?: boolean; owner?: number };
const when = (ts: number) => stamp(ts * 1000);
const deleteLabel = (x: Item) =>
  x.deletePhase === "failed" ? t("Pembersihan gagal")
  : x.deletePhase === "purging" ? t("Menghapus data…")
  : t("Dihapus {time}", { time: when(x.deleteDue ?? 0) });
const labels = {
  home: "Ringkasan",
  panel: "Panel pelanggan",
  site: "Situs web",
  account: "Akun hosting",
  plan: "Paket hosting",
};
const titles = { site: "situs", account: "akun", plan: "paket" };
const icons = { home: "home", panel: "panel", site: "globe", account: "users", plan: "box" };
type ViewName = "home" | "panel" | Kind | "account-workspace" | "tools" | "database" | "bandwidth" | "db-account" | "modules" | "monitoring" | "mail" | "password" | "mfa" | "picker" | "edit";
type Route = {
  name: ViewName;
  site?: number;
  tab?: number;
  account?: number;
  section?: string;
  panel?: number;
  from?: Page;
  kind?: Kind;
  id?: number;
  deploy?: boolean;
  remove?: boolean;
  now?: boolean;
  owner?: number;
};
type ToolItem = { name: string; icon: string; run: () => void };
function isPage(value: string | null | undefined): value is Page {
  return value === "home" || value === "panel" || value === "site" || value === "account" || value === "plan";
}
function routeFromHash(hash: string): Route {
  const raw = (hash || "").replace(/^#\/?/, "");
  const [pathPart, queryPart = ""] = raw.split("?");
  const parts = pathPart.split("/").filter(Boolean);
  const q = new URLSearchParams(queryPart);
  const num = (v?: string | null) => v && /^[1-9][0-9]{0,11}$/.test(v) ? Number(v) : undefined;
  const tab = (v?: string | null) => v && /^[0-9]$/.test(v) ? Math.min(Number(v), siteTabs.length - 1) : 0;
  const section = (v?: string | null) => v && /^[a-z-]{1,24}$/.test(v) ? v : undefined;
  const panel = num(q.get("panel"));
  const fromRaw = q.get("from");
  const from = isPage(fromRaw) ? fromRaw : undefined;
  const base: Pick<Route, "panel" | "from"> = {};
  if (panel) base.panel = panel;
  if (from) base.from = from;
  switch (parts[0]) {
    case "home": return { name: "home", ...base };
    case "panel": return { name: "panel", account: num(parts[1]), ...base };
    case "site":
      if (num(parts[1]) !== undefined) return { name: "tools", site: num(parts[1])!, tab: tab(parts[2]), ...base };
      return { name: "site", ...base };
    case "account":
      if (num(parts[1]) !== undefined) return { name: "account-workspace", account: num(parts[1])!, section: section(parts[2]), ...base };
      return { name: "account", ...base };
    case "plan": return { name: "plan", ...base };
    case "database":
      if (parts[1] === "account" && num(parts[2]) !== undefined) return { name: "db-account", account: num(parts[2])!, ...base };
      return { name: "database", ...base };
    case "bandwidth": return { name: "bandwidth", ...base };
    case "picker": return { name: "picker", tab: tab(parts[1]), ...base };
    case "edit": {
      const kind = parts[1] === "site" || parts[1] === "account" || parts[1] === "plan" ? parts[1] : undefined;
      if (!kind) return { name: "home" };
      return { name: "edit", kind, id: num(parts[2]), deploy: q.get("mode") === "deploy", remove: q.get("remove") === "1", now: q.get("now") === "1", owner: num(q.get("owner")), ...base };
    }
    case "modules": return { name: "modules", ...base };
    case "monitoring": return { name: "monitoring", ...base };
    case "mail": return { name: "mail", ...base };
    case "password": return { name: "password", ...base };
    case "mfa": return { name: "mfa", ...base };
    default: return { name: "home" };
  }
}
function hashForRoute(route: Route): string {
  const query = new URLSearchParams();
  if (route.panel) query.set("panel", String(route.panel));
  if (route.from && route.from !== "home" && route.from !== "panel") query.set("from", route.from);
  const suffix = () => query.toString() ? "?" + query.toString() : "";
  switch (route.name) {
    case "home": return "#/home";
    case "panel": return "#/panel" + (route.account ? "/" + route.account : "");
    case "site": case "account": case "plan": return "#/" + route.name;
    case "account-workspace": return "#/account/" + route.account + (route.section && route.section !== "overview" ? "/" + route.section : "") + suffix();
    case "tools": return "#/site/" + route.site + "/" + (route.tab ?? 0) + suffix();
    case "database": case "bandwidth": case "modules": case "monitoring": case "mail": case "password": case "mfa":
      return "#/" + route.name + suffix();
    case "db-account": return "#/database/account/" + route.account + suffix();
    case "picker": return "#/picker/" + (route.tab ?? 0) + suffix();
    case "edit": {
      if (route.deploy) query.set("mode", "deploy");
      if (route.remove) query.set("remove", "1");
      if (route.now) query.set("now", "1");
      if (route.owner) query.set("owner", String(route.owner));
      return "#/edit/" + route.kind + (route.id ? "/" + route.id : "") + suffix();
    }
    default: return "#/home";
  }
}
function routeDepth(route: Route): number {
  if (route.name === "edit") return 3;
  if (route.name === "account-workspace") return 1;
  if (route.name === "tools") return 2;
  if (route.name === "database" || route.name === "bandwidth" || route.name === "db-account" || route.name === "modules" || route.name === "monitoring" || route.name === "mail" || route.name === "password" || route.name === "mfa" || route.name === "picker") return 1;
  return 0;
}
function routePage(page: Page, customer: boolean): Page {
  return customer && (page === "account" || page === "plan" || page === "panel") ? "home" : page;
}
type MenuTab = { id: string; hash: string };
type TabSnapshot = {
  page: Page;
  panelAccount: number | null;
  workspaceAccountId: number | null;
  workspaceSection: string;
  toolsId: number | null;
  toolTab: number;
  pickTab: number | null;
  dbAccountId: number | null;
  databaseInventory: boolean;
  bandwidthOpen: boolean;
  modulesOpen: boolean;
  monitoring: boolean;
  mail: boolean;
  passwordOpen: boolean;
  mfaOpen: boolean;
  edit: Edit | null;
};
const MAX_TABS = 20;
function routeAllowed(route: Route, me: Session): boolean {
  if (route.name === "account-workspace") return me.role === "customer" && route.account === me.id;
  if (route.name === "site" || route.name === "panel") return false;
  if (me.role === "customer" && (route.name === "account" || route.name === "plan" || route.name === "modules" || route.name === "db-account" || (route.name === "edit" && (route.kind === "account" || route.kind === "plan")))) return false;
  if (route.name === "mail" && !me.mail) return false;
  if (route.name === "modules" && !(me.role === "admin" && me.linux)) return false;
  if (route.name === "tools" && !me.linux) return false;
  return true;
}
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
  if (res.status === 401 && !path.startsWith("login")) return null;
  if (!res.ok) {
    if (res.status === 429) throw Error(t("Coba lagi dalam satu menit."));
    if (path === "login") throw Error(t("Nama pengguna atau sandi salah."));
    if (path === "login/mfa")
      throw Error(
        res.status === 403
          ? t("Kode verifikasi dua faktor salah.")
          : res.status === 401
            ? t("Sesi verifikasi dua faktor berakhir. Silakan masuk kembali.")
            : t("Permintaan gagal."),
      );
    throw Error(
      res.status === 422
        ? t("Isian belum lengkap.")
        : (await res.text()) || t("Permintaan gagal."),
    );
  }
  return res.status === 204 ? null : res.json();
};
function App() {
  useI18n();
  const [me, set] = useState<Session | null>(null),
    [ready, start] = useState(false),
    [msg, error] = useState(""),
    [notice, setNotice] = useState(""),
    [mfa, needMfa] = useState(false),
    [showPassword, setShowPassword] = useState(false),
    [busy, wait] = useState(false),
    [githubCallback, setGithubCallback] = useState(false),
    [loginAs, setLoginAs] = useState(false);
  useEffect(() => {
    let alive = true;
    async function boot() {
      const params = new URLSearchParams(window.location.search);
      const link = params.get("login_as");
      if (link) {
        try {
          const response = await nativeFetch("/api/login/as/exchange", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Hera": "1" },
            body: JSON.stringify({ token: link }),
          });
          if (!response.ok) throw Error();
          const data = await response.json();
          if (typeof data?.token !== "string" || data.token.length !== 40) throw Error();
          window.sessionStorage.setItem("hera.as", data.token);
          if (alive) setLoginAs(true);
        } catch {
          if (alive) error(t("Tautan login sebagai tidak valid atau kedaluwarsa."));
        }
        window.history.replaceState(null, "", "/#/home");
      } else if (loginAsToken()) {
        setLoginAs(true);
      }
      try {
        const current = await api("me");
        if (alive) set(current);
      } catch (e) {
        if (alive) error((e as Error).message);
      } finally {
        if (alive) start(true);
      }
    }
    void boot();
    return () => { alive = false; };
  }, []);
  useEffect(() => {
    if (!ready || !me || githubCallback || typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const code = params.get("code");
    const state = params.get("state");
    if (!code || !state) return;
    let savedAccount = "";
    try {
      savedAccount = window.sessionStorage.getItem("hera.github.manifest-account") || "";
      window.sessionStorage.removeItem("hera.github.manifest-account");
    } catch { /* private mode */ }
    const fallback = /^[1-9][0-9]{0,11}$/.test(savedAccount) ? savedAccount : "";
    setGithubCallback(true);
    fetch("/api/github", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Hera": "1" },
      body: JSON.stringify({ action: "finish_manifest", account: Number(fallback) || 0, code, state }),
    }).then(async (response) => {
      if (!response.ok) throw new Error("manifest");
      const result = await response.json();
      const account = Number(result?.account);
      return Number.isSafeInteger(account) && account > 0 ? String(account) : fallback;
    }).then((account) => {
      window.location.replace(account ? "/#/account/" + account + "/github?github=manifest_ok" : "/#/home");
    }).catch(() => {
      window.location.replace(fallback ? "/#/account/" + fallback + "/github?github=manifest_error" : "/#/home");
    });
  }, [ready, me, githubCallback]);
  async function login(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    wait(true);
    error("");
    setNotice("");
    try {
      const result = await api("login", Object.fromEntries(new FormData(e.currentTarget)));
      if (result?.mfa) {
        needMfa(true);
        return;
      }
      set(await api("me"));
    } catch (e) {
      error((e as Error).message);
    } finally {
      wait(false);
    }
  }
  async function verify(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    wait(true);
    error("");
    try {
      await api("login/mfa", Object.fromEntries(new FormData(event.currentTarget)));
      needMfa(false);
      set(await api("me"));
    } catch (e) {
      error((e as Error).message);
    } finally {
      wait(false);
    }
  }
  if (!ready) return (
    <div className="splash" role="status" aria-live="polite">
      <div className="splash-inner">
        <div className="splash-mark"><Logo compact /></div>
        <div className="splash-wordmark">HeraPanel</div>
        <div className="splash-bar" aria-hidden="true"><i /></div>
        <span className="splash-text">{t("Memuat…")}</span>
        <small>{t("Menyiapkan panel dan data akun.")}</small>
      </div>
    </div>
  );
  const intro = (
    <section className="auth-intro">
      <Logo />
      <span className="auth-kicker">{t("Panel hosting")}</span>
      <h2>{t("Kelola hosting dengan mudah")}</h2>
      <p>{t("Panel ringan untuk situs, database, email, dan backup.")}</p>
      <ul className="auth-points">
        <li><span className="auth-point-icon"><Icon name="globe" /></span><span>{t("Situs dan domain")}</span></li>
        <li><span className="auth-point-icon"><Icon name="database" /></span><span>{t("Database dan backup")}</span></li>
        <li><span className="auth-point-icon"><Icon name="shield" /></span><span>{t("Aman dengan verifikasi dua faktor")}</span></li>
      </ul>
    </section>
  );
  return me ? (
    <Dashboard me={me} set={set} loginAs={loginAs} passwordExit={(success) => { set(null); error(""); setNotice(success ? t("Kata sandi diperbarui. Silakan masuk kembali.") : t("Sesi panel berakhir.")); }} />
  ) : (
    <div className="auth-page">
      <div className="auth-glow" aria-hidden="true" />
      <div className="auth-layout">
        {intro}
        {mfa ? (
          <form className="card login auth-card" onSubmit={verify}>
            <div className="auth-card-top"><Preferences /></div>
            <span className="auth-icon"><Icon name="shield" /></span>
            <h1>{t("Verifikasi dua faktor")}</h1>
            <p>{t("Masukkan kode 6 digit dari aplikasi autentikator atau salah satu kode pemulihan.")}</p>
            <div className="auth-field">
              <label htmlFor="mfa-code">{t("Kode verifikasi")}</label>
              <span className="input-shell"><Icon name="key" /><input id="mfa-code" required name="code" placeholder={t("Masukkan kode 6 digit")} autoComplete="one-time-code" autoFocus /></span>
            </div>
            {msg && <div role="alert">{t(msg)}</div>}
            <button className="primary" disabled={busy}>
              <Icon name="check" /><span>{busy ? t("Memproses…") : t("Verifikasi")}</span>
            </button>
            <button type="button" className="secondary auth-secondary" disabled={busy} onClick={() => { needMfa(false); error(""); }}>
              {t("Kembali")}
            </button>
          </form>
        ) : (
          <form className="card login auth-card" onSubmit={login}>
            <div className="auth-card-top"><Preferences /></div>
            <span className="auth-icon"><Icon name="lock" /></span>
            <h1>{t("Masuk ke panel")}</h1>
            <p>{t("Masuk untuk mengelola hosting.")}</p>
            {notice && <p role="status">{notice}</p>}
            <div className="auth-field">
              <label htmlFor="login-name">{t("Nama pengguna")}</label>
              <span className="input-shell"><Icon name="user" /><input id="login-name" required name="name" placeholder={t("Masukkan nama pengguna")} autoComplete="username" /></span>
            </div>
            <div className="auth-field">
              <label htmlFor="login-password">{t("Kata sandi")}</label>
              <span className="input-shell"><Icon name="lock" />
                <input id="login-password" required type={showPassword ? "text" : "password"} name="password" placeholder={t("Masukkan kata sandi")} autoComplete="current-password" />
                <button type="button" className="reveal" aria-label={showPassword ? t("Sembunyikan kata sandi") : t("Tampilkan kata sandi")} onClick={() => setShowPassword(!showPassword)}>
                  <Icon name={showPassword ? "eyeoff" : "eye"} />
                </button>
              </span>
            </div>
            {msg && <div role="alert">{t(msg)}</div>}
            <button className="primary" disabled={busy}>
              <Icon name="login" /><span>{busy ? t("Memeriksa…") : t("Masuk")}</span>
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
function Dashboard({
  me,
  set,
  passwordExit,
  loginAs,
}: {
  me: Session;
  set: (v: Session | null) => void;
  passwordExit: (success: boolean) => void;
  loginAs: boolean;
}) {
  const initialRoute = useRef(routeFromHash(typeof window === "undefined" ? "" : window.location.hash)).current;
  function editFromRoute(route: Route): Edit | null {
    if (route.name !== "edit" || !route.kind) return null;
    const kind = route.kind;
    const source = kind === "site" ? me.sites : kind === "account" ? me.accounts : me.plans;
    const item = route.id ? source.find((x) => x.id === route.id) : undefined;
    if (route.id && !item) return null;
    if (route.deploy && (!item || me.role !== "admin")) return null;
    if (route.remove && !item) return null;
    if (me.role === "customer" && (kind === "account" || kind === "plan")) return null;
    return { kind, item, deploy: route.deploy, remove: route.remove, now: route.now, owner: route.owner };
  }
  const initialSite = initialRoute.name === "tools" && me.linux
    ? me.sites.find((site) => site.id === initialRoute.site && site.state === "ready" && !site.blocked && !site.paused && !site.deletePhase) ?? null
    : null;
  const initialAccount = initialRoute.name === "db-account" ? me.accounts.find((a) => a.id === initialRoute.account) ?? null : null;
  const ownAccount = me.accounts.find((a) => a.id === me.id) ?? null;
  const initialWorkspace = initialRoute.name === "account-workspace" && initialRoute.account === me.id
    ? ownAccount
    : (me.role === "customer" && (initialRoute.name === "home" || initialRoute.name === "site") ? ownAccount : null);
  const initialEdit = editFromRoute(initialRoute);
  const initialPage: Page = (() => {
    const roleCustomer = me.role === "customer";
    const n = initialRoute.name;
    if (n === "panel") return "home";
    if (n === "site") return roleCustomer ? "home" : "account";
    if (n === "account" || n === "plan") return routePage(n, roleCustomer);
    if (initialRoute.panel) return roleCustomer ? "home" : "panel";
    if (initialRoute.from) return routePage(initialRoute.from, roleCustomer);
    if (n === "tools") return initialSite ? "home" : "home";
    return "home";
  })();
  const [tools, manageSite] = useState<Item | null>(initialSite);
  const [toolTab, setToolTab] = useState(initialRoute.name === "tools" && initialSite ? initialRoute.tab ?? 0 : 0);
  const [ordering, setOrdering] = useState(false);
  const [groupOrder, setGroupOrder] = useState<string[]>(() => {
    try {
      const stored = JSON.parse(localStorage.getItem("hera.groups.order") || "[]");
      return Array.isArray(stored) ? stored.filter((id): id is string => typeof id === "string") : [];
    } catch {
      return [];
    }
  });
  const [pickTab, setPickTab] = useState<number | null>(initialRoute.name === "picker" ? initialRoute.tab ?? 0 : null);
  const [workspaceAccount, openWorkspace] = useState<Item | null>(initialWorkspace);
  const [workspaceSection, setWorkspaceSection] = useState(initialRoute.name === "account-workspace" ? initialRoute.section ?? "overview" : "overview");
  const [dbAccount,openDb] = useState<Item|null>(initialAccount);
  const [databaseInventory, showDatabaseInventory] = useState(initialRoute.name === "database");
  const [bandwidthOpen, showBandwidth] = useState(initialRoute.name === "bandwidth");
  const [mail, showMail] = useState(initialRoute.name === "mail" && !!me.mail);
  const [monitoring, showMonitoring] = useState(initialRoute.name === "monitoring");
  const [modulesOpen, showModules] = useState(initialRoute.name === "modules" && me.role === "admin" && !!me.linux);
  const [passwordOpen, showPassword] = useState(initialRoute.name === "password");
  const [mfaOpen, showMfa] = useState(initialRoute.name === "mfa");
  const [panelAccount, setPanelAccount] = useState<number | null>(initialRoute.name === "panel" ? initialRoute.account ?? null : initialRoute.panel ?? null);
  const tabInit = useRef<{ tabs: MenuTab[]; active: string } | null>(null);
  if (!tabInit.current) {
    const rawHash = typeof window === "undefined" ? "#/home" : window.location.hash.startsWith("#/") ? window.location.hash : "#/home";
    let stored: MenuTab[] = [];
    try {
      const parsed = JSON.parse(sessionStorage.getItem("hera.menu.tabs." + me.id) || "[]");
      if (Array.isArray(parsed)) stored = parsed.filter((item): item is MenuTab => !!item && typeof item.id === "string" && typeof item.hash === "string" && item.hash.startsWith("#/") && routeAllowed(routeFromHash(item.hash), me)).slice(0, MAX_TABS);
    } catch { stored = []; }
    let active = stored.find((tab) => tab.hash === rawHash);
    if (!stored.length) {
      const id = "tab-" + Date.now().toString(36);
      active = { id, hash: rawHash };
      stored = [active];
    } else if (!active) {
      active = { id: "tab-" + Date.now().toString(36), hash: rawHash };
      stored = [...stored, active].slice(-MAX_TABS);
    }
    tabInit.current = { tabs: stored, active: active.id };
  }
  const [tabs, setTabs] = useState<MenuTab[]>(tabInit.current.tabs);
  const [activeTabId, setActiveTabId] = useState<string>(tabInit.current.active);
  const tabSnapshots = useRef(new Map<string, TabSnapshot>());
  const pushNextHistory = useRef(false);
  const tabScroller = useRef<HTMLDivElement>(null);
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
  const [page, jump] = useState<Page>(initialPage),
    [filter, search] = useState(""),
    [edit, open] = useState<Edit | null>(initialEdit);
  const [usage, setUsage] = useState<{ usedMiB: number; totalMiB: number; measured: number; sites: number } | null>(null);
  useEffect(() => {
    if (page !== "home") return;
    let active = true;
    async function refreshUsage() {
      try {
        const reply = await api("monitor");
        if (!active || !reply || !Array.isArray(reply.sites)) return;
        let usedMiB = 0, totalMiB = 0, measured = 0;
        for (const site of reply.sites) {
          const metrics = site?.metrics;
          const used = metrics?.volume_used_mib, total = metrics?.volume_total_mib;
          if (used && total && !used.stale && !total.stale && Number.isFinite(used.v) && Number.isFinite(total.v)
            && used.v >= 0 && total.v >= 0) {
            usedMiB += used.v;
            totalMiB += total.v;
            measured += 1;
          }
        }
        if (active) setUsage({ usedMiB, totalMiB, measured, sites: reply.sites.length });
      } catch { /* Keep the last known usage summary during a connection or collector outage. */ }
    }
    void refreshUsage();
    const timer = setInterval(refreshUsage, 30000);
    return () => { active = false; clearInterval(timer); };
  }, [me.id, page]);
  const [error, fail] = useState(""),
    [busy, wait] = useState(false),
    [done, notify] = useState("");
  const field = useRef<HTMLInputElement>(null),
    seq = useRef(0);
  const customer = me.role === "customer",
    admin = me.role === "admin",
    own = me.accounts.find((x) => x.id === me.id);
  const panelAccounts = me.accounts.filter((a) => a.role === "customer");
  const panelOwner = panelAccounts.find((a) => a.id === panelAccount) ?? panelAccounts[0];
  const panelSites = panelOwner ? me.sites.filter((s) => s.ownerId === panelOwner.id) : [];
  const panelMode = false;
  const contextSites = panelMode ? panelSites : me.sites;
  const activeWorkspace = workspaceAccount ?? (
    customer && page === "home" && !tools && !dbAccount && !databaseInventory && !bandwidthOpen &&
    !modulesOpen && !monitoring && !mail && !passwordOpen && !mfaOpen && !edit && pickTab === null
      ? own ?? null
      : null
  );
  const kinds: Kind[] = customer ? ["site"] : ["account", "plan"];
  const lists = {
    site: me.sites,
    account: me.accounts.filter((a) => a.id !== me.id),
    plan: me.plans,
  };
  const homeTitle = customer
    ? t("Alat hosting")
    : admin
      ? t("Ringkasan server")
      : t("Ringkasan reseller");
  function resetViews() {
    manageSite(null);
    setToolTab(0);
    setPickTab(null);
    openWorkspace(null);
    setWorkspaceSection("overview");
    openDb(null);
    showDatabaseInventory(false);
    showBandwidth(false);
    showModules(false);
    showMonitoring(false);
    showMail(false);
    showPassword(false);
    showMfa(false);
    open(null);
  }
  function currentRoute(): Route {
    const onPanel = page === "panel" && !customer && !!panelOwner;
    const panel = onPanel ? panelOwner.id : undefined;
    const from = page !== "home" && page !== "panel" ? page : undefined;
    if (tools) return { name: "tools", site: tools.id, tab: toolTab, ...(panel ? { panel } : {}) };
    const base: Route = { name: "home", ...(panel ? { panel } : {}), ...(from ? { from } : {}) };
    if (activeWorkspace) return { name: "account-workspace", account: activeWorkspace.id, section: workspaceSection };
    if (databaseInventory) return { ...base, name: "database" };
    if (bandwidthOpen) return { ...base, name: "bandwidth" };
    if (dbAccount) return { ...base, name: "db-account", account: dbAccount.id };
    if (modulesOpen) return { ...base, name: "modules" };
    if (monitoring) return { ...base, name: "monitoring" };
    if (mail && me.mail) return { ...base, name: "mail" };
    if (mfaOpen) return { ...base, name: "mfa" };
    if (passwordOpen) return { ...base, name: "password" };
    if (edit) return { ...base, name: "edit", kind: edit.kind, id: edit.item?.id, deploy: edit.deploy, remove: edit.remove, now: edit.now, owner: edit.owner };
    if (pickTab !== null) return { ...base, name: "picker", tab: pickTab };
    if (page === "panel" && !customer) return { name: "panel", account: panelOwner?.id };
    if (page === "site" || page === "account" || page === "plan") return { name: page };
    return { name: "home" };
  }
  function applyRoute(route: Route) {
    const roleCustomer = me.role === "customer";
    resetViews();
    let basePage: Page = "home";
    if (route.name === "panel") basePage = "home";
    else if (route.name === "site") basePage = roleCustomer ? "home" : "account";
    else if (route.name === "account" || route.name === "plan") basePage = routePage(route.name, roleCustomer);
    else if (route.panel) basePage = routePage("panel", roleCustomer);
    else if (route.from) basePage = routePage(route.from, roleCustomer);
    else if (route.name === "tools") basePage = "home";
    jump(basePage);
    setPanelAccount(route.panel ?? (route.name === "panel" ? route.account ?? null : null));
    if (route.name === "tools") {
      const site = me.sites.find((item) => item.id === route.site && item.state === "ready" && !item.blocked && !item.paused && !item.deletePhase);
      if (site) { setToolTab(route.tab ?? 0); manageSite(site); } else jump("home");
    } else if (route.name === "account-workspace") {
      if (roleCustomer && route.account === me.id && ownAccount) {
        openWorkspace(ownAccount);
        setWorkspaceSection(route.section ?? "overview");
      } else {
        jump("home");
      }
    } else if (route.name === "database") showDatabaseInventory(true);
    else if (route.name === "bandwidth") showBandwidth(true);
    else if (route.name === "db-account") {
      const account = me.accounts.find((a) => a.id === route.account);
      if (account) openDb(account); else jump("home");
    } else if (route.name === "modules") {
      if (me.role === "admin" && me.linux) showModules(true); else jump("home");
    } else if (route.name === "monitoring") showMonitoring(true);
    else if (route.name === "mail") { if (me.mail) showMail(true); else jump("home"); }
    else if (route.name === "password") showPassword(true);
    else if (route.name === "mfa") showMfa(true);
    else if (route.name === "picker") setPickTab(route.tab ?? 0);
    else if (route.name === "edit") {
      const value = editFromRoute(route);
      if (value) open(value); else jump("home");
    }
    search("");
    notify("");
    fail("");
    scrollTo(0, 0);
  }
  function captureTabState(): TabSnapshot {
    return {
      page, panelAccount, workspaceAccountId: workspaceAccount?.id ?? null, workspaceSection, toolsId: tools?.id ?? null, toolTab, pickTab, dbAccountId: dbAccount?.id ?? null,
      databaseInventory, bandwidthOpen, modulesOpen, monitoring, mail, passwordOpen, mfaOpen, edit,
    };
  }
  function restoreTabState(snapshot: TabSnapshot) {
    manageSite(snapshot.toolsId ? me.sites.find((item) => item.id === snapshot.toolsId) ?? null : null);
    setToolTab(snapshot.toolTab);
    setPickTab(snapshot.pickTab);
    openWorkspace(snapshot.workspaceAccountId ? me.accounts.find((item) => item.id === snapshot.workspaceAccountId) ?? null : null);
    setWorkspaceSection(snapshot.workspaceSection || "overview");
    openDb(snapshot.dbAccountId ? me.accounts.find((item) => item.id === snapshot.dbAccountId) ?? null : null);
    showDatabaseInventory(snapshot.databaseInventory);
    showBandwidth(snapshot.bandwidthOpen);
    showModules(snapshot.modulesOpen);
    showMonitoring(snapshot.monitoring);
    showMail(snapshot.mail && !!me.mail);
    showPassword(snapshot.passwordOpen);
    showMfa(snapshot.mfaOpen);
    open(snapshot.edit);
    setPanelAccount(snapshot.panelAccount);
    jump(snapshot.page);
  }
  function tabId() {
    return "tab-" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  }
  function activateTab(id: string) {
    if (id === activeTabId) return;
    const target = tabs.find((tab) => tab.id === id);
    if (!target) return;
    tabSnapshots.current.set(activeTabId, captureTabState());
    pushNextHistory.current = true;
    setActiveTabId(id);
    const snapshot = tabSnapshots.current.get(id);
    if (snapshot) restoreTabState(snapshot);
    else applyRoute(routeFromHash(target.hash));
    search("");
    notify("");
    fail("");
    scrollTo(0, 0);
  }
  function openInTab(route: Route) {
    const hash = hashForRoute(route);
    if (hash === activeHash) return;
    const existing = tabs.find((tab) => tab.hash === hash);
    if (existing) { activateTab(existing.id); return; }
    tabSnapshots.current.set(activeTabId, captureTabState());
    pushNextHistory.current = true;
    const id = tabId();
    let next = [...tabs, { id, hash }];
    if (next.length > MAX_TABS) {
      const dropIndex = next.findIndex((tab) => tab.id !== activeTabId);
      if (dropIndex >= 0) {
        tabSnapshots.current.delete(next[dropIndex].id);
        next = next.filter((_, index) => index !== dropIndex);
      }
    }
    setTabs(next);
    setActiveTabId(id);
    applyRoute(route);
    search("");
    notify("");
    fail("");
    scrollTo(0, 0);
  }
  function newTab() {
    tabSnapshots.current.set(activeTabId, captureTabState());
    pushNextHistory.current = true;
    const id = tabId();
    const next = [...tabs, { id, hash: "#/home" }].slice(-MAX_TABS);
    setTabs(next);
    setActiveTabId(id);
    applyRoute({ name: "home" });
    search("");
    notify("");
    fail("");
    scrollTo(0, 0);
  }
  function closeTab(id: string) {
    const index = tabs.findIndex((tab) => tab.id === id);
    if (index < 0) return;
    const remaining = tabs.filter((tab) => tab.id !== id);
    tabSnapshots.current.delete(id);
    if (id !== activeTabId) { setTabs(remaining); return; }
    pushNextHistory.current = true;
    if (!remaining.length) {
      const fresh = { id: tabId(), hash: "#/home" };
      setTabs([fresh]);
      setActiveTabId(fresh.id);
      applyRoute({ name: "home" });
      search("");
      notify("");
      fail("");
      scrollTo(0, 0);
      return;
    }
    const neighbor = remaining[Math.max(0, Math.min(index - 1, remaining.length - 1))];
    setTabs(remaining);
    setActiveTabId(neighbor.id);
    const snapshot = tabSnapshots.current.get(neighbor.id);
    if (snapshot) restoreTabState(snapshot);
    else applyRoute(routeFromHash(neighbor.hash));
    search("");
    notify("");
    fail("");
    scrollTo(0, 0);
  }
  function nav(p: Page) {
    const targetPage = routePage(p, customer);
    const route: Route = targetPage === "panel"
      ? { name: "panel", account: panelOwner?.id }
      : targetPage === "home" || targetPage === "site" || targetPage === "account" || targetPage === "plan"
        ? { name: targetPage }
        : { name: "home" };
    openInTab(route);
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
        clearTabState("hera.editor." + activeTabId);
        open(null);
        search("");
        notify(t("Perubahan tersimpan di panel lokal."));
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
      const target = e.target;
      const editing = target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement ||
        target instanceof HTMLSelectElement || (target instanceof HTMLElement && target.isContentEditable);
      if (
        !edit &&
        field.current &&
        ((e.key === "/" && !editing) ||
          ((e.ctrlKey || e.metaKey) && e.key === "k"))
      ) {
        e.preventDefault();
        field.current?.focus();
      }
    };
    document.addEventListener("keydown", keyboard);
    const timer = setInterval(() => {
      if (!busy && !edit && !passwordOpen && !mfaOpen) request("me");
    }, me.linux ? 4000 : 60000);
    return () => {
      clearInterval(timer);
      document.removeEventListener("keydown", keyboard);
      document.body.classList.remove("open", "slim");
    };
  }, [busy, edit, me.linux, passwordOpen, mfaOpen]);
  const activeHash = hashForRoute(currentRoute());
  const firstSync = useRef(true);
  useEffect(() => {
    const route = currentRoute();
    const target = hashForRoute(route);
    const current = window.location.hash;
    if (current !== target) {
      const previous = routeFromHash(current);
      const normalized = hashForRoute(previous) !== current;
      if (firstSync.current || normalized) window.history.replaceState(null, "", target);
      else if (pushNextHistory.current || routeDepth(route) >= routeDepth(previous)) window.history.pushState(null, "", target);
      else window.history.replaceState(null, "", target);
    }
    firstSync.current = false;
    pushNextHistory.current = false;
    setTabs((previous) => {
      let changed = false;
      const next = previous.map((tab) => {
        if (tab.id === activeTabId && tab.hash !== target) { changed = true; return { ...tab, hash: target }; }
        return tab;
      });
      return changed ? next : previous;
    });
  }, [page, tools, toolTab, databaseInventory, bandwidthOpen, dbAccount, modulesOpen, monitoring, mail, mfaOpen, passwordOpen, edit, pickTab, panelAccount, workspaceAccount?.id, workspaceSection, activeTabId, me.id, me.mail]);
  useEffect(() => {
    try { sessionStorage.setItem("hera.menu.tabs." + me.id, JSON.stringify(tabs)); } catch { /* ignore */ }
  }, [tabs, me.id]);
  useEffect(() => {
    const ensureVisible = () => {
      const box = tabScroller.current;
      const active = box?.querySelector<HTMLElement>(".menu-tab.on");
      if (!box || !active) return;
      const left = active.offsetLeft;
      const right = left + active.offsetWidth;
      if (left < box.scrollLeft + 4) box.scrollTo({ left: Math.max(0, left - 8) });
      else if (right > box.scrollLeft + box.clientWidth - 4) box.scrollTo({ left: right - box.clientWidth + 8 });
    };
    ensureVisible();
    window.addEventListener("resize", ensureVisible);
    return () => window.removeEventListener("resize", ensureVisible);
  }, [activeTabId, tabs]);
  useEffect(() => {
    const allowed = tabs.filter((tab) => routeAllowed(routeFromHash(tab.hash), me));
    if (allowed.length === tabs.length) return;
    const next = allowed.length ? allowed : [{ id: tabId(), hash: activeHash }];
    for (const tab of tabs) if (!next.some((item) => item.id === tab.id)) tabSnapshots.current.delete(tab.id);
    setTabs(next);
    if (!next.some((tab) => tab.id === activeTabId)) {
      setActiveTabId(next[0].id);
      const snapshot = tabSnapshots.current.get(next[0].id);
      if (snapshot) restoreTabState(snapshot); else applyRoute(routeFromHash(next[0].hash));
    }
  }, [me.role, me.mail, me.linux]);
  useEffect(() => {
    const onLocation = () => {
      if (window.location.hash.startsWith("#tools-")) return;
      const hash = window.location.hash || "#/home";
      const match = tabs.find((tab) => tab.hash === hash);
      if (match && match.id !== activeTabId) {
        tabSnapshots.current.set(activeTabId, captureTabState());
        setActiveTabId(match.id);
        const snapshot = tabSnapshots.current.get(match.id);
        if (snapshot) restoreTabState(snapshot);
        else applyRoute(routeFromHash(match.hash));
        scrollTo(0, 0);
        return;
      }
      applyRoute(routeFromHash(hash));
    };
    window.addEventListener("popstate", onLocation);
    window.addEventListener("hashchange", onLocation);
    return () => {
      window.removeEventListener("popstate", onLocation);
      window.removeEventListener("hashchange", onLocation);
    };
  }, [me, tabs, activeTabId]);
  const add = (k: Kind) => {
    const preset: Edit = { kind: k };
    if (k === "site" && panelMode && panelOwner) preset.owner = panelOwner.id;
    form(preset);
  };
  const heading = page === "home" ? homeTitle : page === "panel" ? t("Panel pelanggan") : t(labels[page]);
  const q = filter.trim().toLowerCase();
  const panelCtx = panelMode && panelOwner ? { panel: panelOwner.id } : {};
  const readySites = contextSites.filter((site) => site.state === "ready" && !site.blocked && !site.paused && !site.deletePhase);
  function openSiteTool(tab: number) {
    if (!readySites.length) {
      fail(t("Belum ada situs yang siap dikelola."));
    } else if (readySites.length === 1) {
      openInTab({ name: "tools", site: readySites[0].id, tab, ...panelCtx });
    } else {
      openInTab({ name: "picker", tab, ...panelCtx });
    }
  }
  function openAccountWorkspace(account: { id: number }, section = "overview") {
    openInTab({ name: "account-workspace", account: account.id, section });
  }
  async function openPanelAs(accountId: number) {
    const tab = window.open("about:blank", "_blank");
    try {
      const response = await fetch("/api/login/as", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Hera": "1" },
        body: JSON.stringify({ account: accountId }),
      });
      if (!response.ok) throw Error(t("Panel pelanggan tidak dapat dibuka."));
      const result = await response.json();
      if (typeof result?.url !== "string" || !result.url.startsWith("/?login_as=")) throw Error(t("Panel pelanggan tidak dapat dibuka."));
      if (tab) tab.location.replace(result.url);
      else window.location.assign(result.url);
    } catch (e) {
      if (tab) tab.close();
      fail(e instanceof Error && e.message ? e.message : t("Panel pelanggan tidak dapat dibuka."));
    }
  }
  async function exitLoginAs() {
    try {
      await fetch("/api/logout", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Hera": "1" },
        body: JSON.stringify({}),
      });
    } catch { /* ignore */ }
    try { window.sessionStorage.removeItem("hera.as"); } catch { /* private mode */ }
    window.location.replace("/");
  }
  const siteItems: ToolItem[] = [
    { name: t("Situs web"), icon: "globe", run: () => nav("site") },
    { name: t("Tambah situs"), icon: "plus", run: () => add("site") },
    ...(me.linux ? [{ name: t("Routing & scan"), icon: "search", run: () => openSiteTool(11) }] : []),
    ...(admin && me.linux ? [{ name: t("DNS & HTTPS"), icon: "dns", run: () => openSiteTool(4) }, { name: t("Pengalihan"), icon: "arrow", run: () => openSiteTool(5) },
      { name: t("Cron"), icon: "clock", run: () => openSiteTool(6) }, { name: t("Keamanan situs"), icon: "shield", run: () => openSiteTool(7) }] : []),
  ];
  const fileItems: ToolItem[] = admin && me.linux ? [
    { name: t("File Manager"), icon: "file", run: () => openSiteTool(0) },
    { name: t("Git"), icon: "code", run: () => openSiteTool(1) },
    { name: t("Backup"), icon: "backup", run: () => openSiteTool(2) },
    { name: t("Volume"), icon: "box", run: () => openSiteTool(3) },
  ] : [];
  const serviceItems: ToolItem[] = [
    ...(me.linux ? [{ name: t("Database situs"), icon: "database", run: () => openInTab({ name: "database", ...panelCtx }) },
      { name: t("Bandwidth situs"), icon: "monitor", run: () => openInTab({ name: "bandwidth", ...panelCtx }) }] : []),
    ...(admin && me.linux ? [{ name: t("PHP"), icon: "settings", run: () => openSiteTool(9) },
      { name: t("SFTP"), icon: "key", run: () => openSiteTool(10) },
      { name: t("Log"), icon: "monitor", run: () => openSiteTool(8) }] : []),
    { name: t("Monitoring"), icon: "monitor", run: () => openInTab({ name: "monitoring", ...panelCtx }) },
    ...(admin && me.linux ? [{ name: t("Module Manager"), icon: "box", run: () => openInTab({ name: "modules", ...panelCtx }) }] : []),
    ...(me.mail ? [{ name: t("Email internal"), icon: "mail", run: () => openInTab({ name: "mail", ...panelCtx }) }] : []),
  ];
  const serverItems: ToolItem[] = [
    { name: t("Monitoring"), icon: "monitor", run: () => openInTab({ name: "monitoring", ...panelCtx }) },
    ...(admin && me.linux ? [{ name: t("Module Manager"), icon: "box", run: () => openInTab({ name: "modules", ...panelCtx }) }] : []),
    ...(me.mail ? [{ name: t("Email internal"), icon: "mail", run: () => openInTab({ name: "mail", ...panelCtx }) }] : []),
  ];
  const baseGroups = customer ? [
    { id: "sites", icon: "globe", name: t("Situs dan domain"), items: siteItems },
    ...(own ? [{ id: "accounts", icon: "users", name: t("Akun dan paket"), items: [
      { name: t("Akun saya"), icon: "panel", run: () => openAccountWorkspace(own) },
    ] }] : []),
    { id: "services", icon: "server", name: t("Server dan layanan"), items: serviceItems },
    { id: "preferences", icon: "shield", name: t("Preferensi akun"), items: [
      { name: t("Ubah kata sandi"), icon: "shield", run: () => openInTab({ name: "password", ...panelCtx }) },
      { name: t("Verifikasi dua faktor"), icon: "shield", run: () => openInTab({ name: "mfa", ...panelCtx }) },
    ] },
  ] : [
    { id: "accounts", icon: "users", name: t("Akun dan paket"), items: [
      { name: t("Akun hosting"), icon: "users", run: () => nav("account") },
      { name: t("Paket hosting"), icon: "box", run: () => nav("plan") },
    ] },
    { id: "services", icon: "server", name: t("Server dan layanan"), items: serverItems },
    { id: "preferences", icon: "shield", name: t("Preferensi akun"), items: [
      { name: t("Ubah kata sandi"), icon: "shield", run: () => openInTab({ name: "password", ...panelCtx }) },
      { name: t("Verifikasi dua faktor"), icon: "shield", run: () => openInTab({ name: "mfa", ...panelCtx }) },
    ] },
  ];
  const panelGroups = [
    { id: "sites", icon: "globe", name: t("Situs dan domain"), items: [
      { name: t("Situs web"), icon: "globe", run: () => { document.getElementById("panel-sites")?.scrollIntoView({ behavior: "smooth", block: "start" }); } },
      ...siteItems.filter((item) => item.name !== t("Situs web")),
    ] },
    ...(fileItems.length ? [{ id: "files", icon: "file", name: t("File dan deployment"), items: fileItems }] : []),
    { id: "services", icon: "server", name: t("Server dan layanan"), items: serviceItems.filter((item) => item.name !== t("Module Manager")) },
  ];
  const groups = (panelMode ? panelGroups : baseGroups)
    .map((group) => ({ ...group, items: group.items.filter((item) => !q || group.name.toLowerCase().includes(q) || item.name.toLowerCase().includes(q)) }))
    .filter((group) => group.items.length > 0)
    .sort((a, b) => {
      const left = groupOrder.indexOf(a.id), right = groupOrder.indexOf(b.id);
      return (left < 0 ? Number.MAX_SAFE_INTEGER : left) - (right < 0 ? Number.MAX_SAFE_INTEGER : right);
    });
  function moveGroup(id: string, delta: number) {
    const ids = groups.map((group) => group.id);
    const index = ids.indexOf(id), target = index + delta;
    if (index < 0 || target < 0 || target >= ids.length) return;
    [ids[index], ids[target]] = [ids[target], ids[index]];
    setGroupOrder(ids);
    localStorage.setItem("hera.groups.order", JSON.stringify(ids));
  }
  const show = (k: Kind) => {
    const rows = (panelMode && k === "site" ? panelSites : lists[k]).filter((x) =>
      [x.name, x.domain, x.mode, x.package, x.owner, x.by].some((s) =>
        s?.toLowerCase().includes(q),
      ),
    );
    const cols = {
      site: [t("Domain"), t("Isolasi"), t("Status")],
      account: [t("Akun"), t("Paket"), t("Situs"), t("Status")],
      plan: [t("Paket"), t("Batas situs"), t("Disk"), t("Akun")],
    }[k];
    return (
      <section className="list card" key={k} id={panelMode && k === "site" ? "panel-sites" : undefined}>
        <div className="row between content">
          <h2>
            <span className="title-icon"><Icon name={icons[k]} /></span>
            <span>{panelMode && k === "site" ? t("Situs pelanggan") : t(labels[k])} · {rows.length}</span>
          </h2>
          {page === "home" && (
            <button className="link" onClick={() => nav(k)}>
              {t("Lihat semua")} <Icon name="arrow" />
            </button>
          )}
        </div>
        <div className="columns">
          {cols.map((s) => (
            <span key={s}>{s}</span>
          ))}
          <span>{t("Tindakan")}</span>
        </div>
        {!rows.length && (
          <p className="content">
            {q ? t("Tidak ada hasil.") : t("Belum ada data.")}
          </p>
        )}
        {rows.map((x) => {
          const paused = k === "account" ? x.suspended : x.paused;
          const off = x.blocked || paused;
          const deleting = k === "site" && !!x.deletePhase;
          return (
            <article key={x.id}>
              <div>
                <b>{x.domain || x.name}</b>{x.stagingOf ? <small>{t("Staging")}</small> : null}
                <small>{x.owner || x.role || x.by}</small>
                {x.state && <small>CPU {x.cpu}% · {x.ram} {t("MiB ·")} {x.volume} {t("GiB ·")} {x.tasks} {t("tugas")}</small>}
                {x.detail && !deleting && <small>{x.detail}</small>}
                {deleting && (
                  <small role={x.deletePhase === "failed" ? "alert" : "status"}>
                    {x.deletePhase === "waiting" && t("Situs dihentikan. Data dihapus permanen pada {time}. Backup akhir dibuat lebih dulu; domain email dan DNS tidak ikut dihapus. Masih bisa dibatalkan.", { time: when(x.deleteDue ?? 0) })}
                    {x.deletePhase === "purging" && t("Pembersihan sedang berjalan dan tidak bisa dibatalkan.")}
                    {x.deletePhase === "failed" && (x.deleteMessage || t("Pembersihan gagal."))}
                  </small>
                )}
              </div>
              {k === "plan" ? (
                <>
                  <span>{x.slots} {t("situs")}</span>
                  <span>{x.disk} {t("GB")}</span>
                  <span>{x.used} {t("akun")}</span>
                </>
              ) : (
                <>
                  {k === "account" ? (
                    <>
                      <span>{x.package}</span>
                      <span>{x.used + " / " + x.slots}</span>
                    </>
                  ) : (
                    <span>{x.mode}</span>
                  )}
                  <span className={"pill " + (off || deleting ? "warn" : "")}>
                    <span className="dot" />
                    {deleting
                      ? deleteLabel(x)
                      : off
                      ? t("Ditangguhkan")
                      : k === "site"
                        ? (x.state === "ready" ? t("Berjalan") : x.state === "failed" ? t("Gagal") : x.state === "stopped" ? t("Berhenti") : x.state ? t("Diproses") : t("Terdaftar"))
                        : t("Aktif")}
                  </span>
                </>
              )}
              <div className="tools">
                {k === "account" && !customer && <button className="icon-action" title={t("Buka panel pelanggan")} aria-label={t("Buka panel pelanggan")} disabled={busy} onClick={() => void openPanelAs(x.id)}><Icon name="external" /></button>}
                {admin && me.linux && k === "site" && <button className="icon-action" title={x.state ? t("Kuota") : t("Terapkan di server")} aria-label={x.state ? t("Kuota") : t("Terapkan di server")} disabled={busy || !!off || deleting || ["queued","running"].includes(x.state || "")}
                  onClick={() => form({kind:k,item:x,deploy:true})}><Icon name="settings" /></button>}
                {!x.state && <button className="icon-action" title={t("Edit")} aria-label={t("Edit")} onClick={() => form({ kind: k, item: x })}><Icon name="edit" /></button>}
                {deleting && x.deletePhase === "waiting" && (
                  <button className="icon-action" title={t("Batalkan penghapusan")} aria-label={t("Batalkan penghapusan")} disabled={busy} onClick={() => request("manage", { action: "CancelDelete", id: x.id })}><Icon name="x" /></button>
                )}
                {deleting && x.deletePhase === "waiting" && admin && (
                  <button className="icon-action danger" title={t("Hapus sekarang")} aria-label={t("Hapus sekarang")} disabled={busy} onClick={() => form({ kind: k, item: x, remove: true, now: true })}><Icon name="trash" /></button>
                )}
                {deleting && x.deletePhase === "failed" && admin && (
                  <button className="icon-action" title={t("Ulangi pembersihan")} aria-label={t("Ulangi pembersihan")} disabled={busy} onClick={() => request("manage", { action: "RetryDelete", id: x.id })}><Icon name="refresh" /></button>
                )}
                {!customer && k !== "plan" && !deleting && (
                  <button
                    className="icon-action"
                    title={paused ? t("Aktifkan") : t("Tangguhkan")}
                    aria-label={paused ? t("Aktifkan") : t("Tangguhkan")}
                    disabled={busy}
                    onClick={() =>
                      request("manage", {
                        action: k === "site" ? "Pause" : "Suspend",
                        id: x.id,
                        value: !paused,
                      })
                    }
                  >
                    <Icon name={paused ? "check" : "lock"} />
                  </button>
                )}
                {!deleting && <button
                  className="icon-action danger"
                  title={t("Hapus ") + (x.name || x.domain)}
                  aria-label={t("Hapus ") + (x.name || x.domain)}
                  onClick={() => form({ kind: k, item: x, remove: true })}
                >
                  <Icon name="trash" />
                </button>}
              </div>
            </article>
          );
        })}
      </section>
    );
  };
  let subpage: React.ReactNode = null;
  if (activeWorkspace) subpage = <AccountWorkspace
    account={activeWorkspace}
    sites={me.sites.filter((site) => site.ownerId === activeWorkspace.id)}
    actorId={me.id}
    admin={admin}
    linux={!!me.linux}
    mail={!!me.mail}
    webmail={me.webmail}
    phpmyadmin={me.phpmyadmin}
    section={workspaceSection}
    tabId={activeTabId}
    busy={busy}
    onSection={(section) => setWorkspaceSection(section)}
    onOpenSite={(site, tab) => openInTab({ name: "tools", site, tab: tab ?? 0 })}
    onAddSite={() => form({ kind: "site", owner: activeWorkspace.id })}
    onEditSite={(site) => form({ kind: "site", item: site })}
    onDeleteSite={(site) => form({ kind: "site", item: site, remove: true })}
    onToggleSite={(site) => void request("manage", { action: "Pause", id: site.id, value: !site.paused })}
    onEditAccount={() => form({ kind: "account", item: activeWorkspace })}
    onDeleteAccount={() => form({ kind: "account", item: activeWorkspace, remove: true })}
    onToggleAccount={() => void request("manage", { action: "Suspend", id: activeWorkspace.id, value: !activeWorkspace.suspended })}
    onOpenPassword={() => openInTab({ name: "password" })}
    onOpenMfa={() => openInTab({ name: "mfa" })}
  />;
  else if (databaseInventory && me.linux) subpage = <DatabaseInventory sites={contextSites} admin={admin} actorId={me.id} phpmyadmin={me.phpmyadmin} close={() => showDatabaseInventory(false)} backup={(site) => openInTab({ name: "tools", site: site.id, tab: 2, ...panelCtx })} />;
  else if (bandwidthOpen && me.linux) subpage = <Bandwidth sites={contextSites} close={() => showBandwidth(false)} />;
  else if (dbAccount) subpage = <DedicatedDb account={dbAccount.id} name={dbAccount.name ?? ""} close={() => { openDb(null); request("me"); }} />;
  else if (tools) subpage = <Operations key={activeTabId} tabId={activeTabId} site={tools} admin={admin} initialTab={toolTab} onTabChange={setToolTab} openAccount={(account) => openInTab({ name: "account-workspace", account, section: "github" })} close={() => { manageSite(null); setToolTab(0); if (customer && own) { openWorkspace(own); setWorkspaceSection("overview"); } request("me"); }} refresh={() => request("me")} />;
  else if (pickTab !== null) subpage = <SitePicker sites={readySites} close={() => setPickTab(null)} choose={(site) => { setToolTab(pickTab); setPickTab(null); manageSite(site); }} />;
  else if (modulesOpen) subpage = <Modules tabId={activeTabId} close={() => showModules(false)} />;
  else if (monitoring) subpage = <Monitoring close={() => showMonitoring(false)} load={(query) => api("monitor" + query)} control={(body) => api("backup", body)} notify={(body) => api("notify", body)} />;
  else if (mail && me.mail) subpage = <MailSettings tabId={activeTabId} admin={admin} webmail={me.webmail} backups={backups} setBackups={setBackups} close={() => showMail(false)} request={(body) => api("mail", body)} />;
  else if (mfaOpen) subpage = <MfaSettings enabled={!!me.mfa} close={() => { showMfa(false); request("me"); }} changed={() => request("me")} expired={() => { seq.current++; showMfa(false); passwordExit(false); }} />;
  else if (passwordOpen) subpage = <PasswordSettings close={() => showPassword(false)} complete={() => { seq.current++; passwordExit(true); }} expired={() => { seq.current++; passwordExit(false); }} />;
  else if (edit) subpage = <Editor key={activeTabId + ":" + editorDraftContext(edit)} edit={edit} me={me} busy={busy} error={error} draftKey={"hera.editor." + activeTabId} draftContext={editorDraftContext(edit)} close={() => { clearTabState("hera.editor." + activeTabId); form(null); }} submit={(data) => request("manage", data)} />;
  function routeMeta(route: Route): { label: string; icon: string } {
    switch (route.name) {
      case "home": return { label: t("Ringkasan"), icon: "home" };
      case "panel": {
        const owner = route.account ? me.accounts.find((a) => a.id === route.account) : undefined;
        return { label: owner ? `${t("Panel pelanggan")} · ${owner.name}` : t("Panel pelanggan"), icon: "panel" };
      }
      case "account-workspace": {
        const account = me.accounts.find((item) => item.id === route.account);
        return { label: (account?.name ? account.name + " · " : "") + t("Panel pelanggan"), icon: "users" };
      }
      case "site": case "account": case "plan":
        return { label: t(labels[route.name]), icon: icons[route.name] };
      case "tools": {
        const site = me.sites.find((item) => item.id === route.site);
        const tabName = siteTabs[route.tab ?? 0] ?? "";
        return { label: (site?.domain ?? t("Situs web")) + (tabName ? " · " + t(tabName) : ""), icon: "globe" };
      }
      case "database": return { label: t("Database situs"), icon: "database" };
      case "bandwidth": return { label: t("Bandwidth situs"), icon: "monitor" };
      case "db-account": {
        const account = me.accounts.find((a) => a.id === route.account);
        return { label: `${t("Database")} · ${account?.name ?? "#" + route.account}`, icon: "database" };
      }
      case "modules": return { label: t("Module Manager"), icon: "box" };
      case "monitoring": return { label: t("Monitoring"), icon: "monitor" };
      case "mail": return { label: t("Email internal"), icon: "mail" };
      case "password": return { label: t("Ubah kata sandi"), icon: "key" };
      case "mfa": return { label: t("Verifikasi dua faktor"), icon: "lock" };
      case "picker": return { label: t("Pilih situs"), icon: "globe" };
      case "edit": {
        const kind = route.kind ?? "site";
        const action = route.deploy ? t("Terapkan") : route.remove ? (route.now ? t("Hapus sekarang") : t("Hapus")) : route.id ? t("Edit") : t("Tambah");
        return { label: `${action} ${t(titles[kind])}`, icon: route.remove ? "trash" : route.deploy ? "settings" : route.id ? "edit" : "plus" };
      }
    }
    return { label: t("Ringkasan"), icon: "home" };
  }
  return (
    <div className="app-shell">
      <div className="app-main">
        {loginAs && <div className="impersonation-bar" aria-label={t("Panel pelanggan")}>
          <span className="pill"><span className="dot" />{t("Login sebagai pelanggan:")} <b>{me.name}</b></span>
          <button type="button" className="secondary" onClick={() => void exitLoginAs()}>{t("Kembali ke panel utama")}</button>
        </div>}
        <header>
          <button type="button" className="brand-button" title={t("Ringkasan")} onClick={() => nav("home")}>
            <Logo />
          </button>
          <label className="search">
            <Icon name="search" />
            <input
              type="search"
              aria-label={t("Cari")}
              ref={field}
              placeholder={t("Cari alat atau situs")}
              value={filter}
              onChange={(e) => {
                const value = e.target.value;
                if (page !== "home" || subpage) {
                  openInTab({ name: "home" });
                  search(value);
                } else {
                  search(value);
                }
              }}
            />
            <kbd>{t("Ctrl K")}</kbd>
          </label>
          <div className="header-actions">
            <div className="header-user">
              <span className="av">{(panelMode && panelOwner ? panelOwner.name ?? me.name : me.name).slice(0, 2).toUpperCase()}</span>
              <div>
                <b>{panelMode && panelOwner ? panelOwner.name : me.name}</b>
                <small>{panelMode && panelOwner ? t("Customer") : admin ? t("Administrator") : me.role === "reseller" ? t("Reseller") : t("Customer")}</small>
              </div>
            </div>
            <span className="demo">{t("Lokal")}</span>
            <Preferences />
            {me.mail && failures > 0 && (
              <button type="button" className="secondary header-alert" title={t("Email internal")} onClick={() => openInTab({ name: "mail", ...panelCtx })}>
                <Icon name="mail" /><span>{failures} {t("backup S3 gagal")}</span>
              </button>
            )}
            {!loginAs && <button className="icon-action logout-btn" title={t("Keluar")} aria-label={t("Keluar")} onClick={() => request("logout", {})}>
              <Icon name="logout" />
            </button>}
          </div>
        </header>
        <div className="tab-bar" role="tablist" aria-label={t("Tab menu")}>
          <div className="tab-scroll" ref={tabScroller}>
            {tabs.map((tab) => {
              const meta = routeMeta(routeFromHash(tab.hash));
              const active = tab.id === activeTabId;
              return (
                <div key={tab.id} className={"menu-tab" + (active ? " on" : "")}>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={active}
                    tabIndex={active ? 0 : -1}
                    className="tab-main"
                    title={meta.label}
                    onClick={() => activateTab(tab.id)}
                  >
                    <Icon name={meta.icon} />
                    <span>{meta.label}</span>
                  </button>
                  <button
                    type="button"
                    className="tab-close"
                    title={t("Tutup")}
                    aria-label={t("Tutup") + " " + meta.label}
                    onClick={() => closeTab(tab.id)}
                  >
                    <Icon name="x" />
                  </button>
                </div>
              );
            })}
          </div>
          <button type="button" className="tab-add" aria-label={t("Tab baru")} title={t("Tab baru")} onClick={newTab}>
            <Icon name="plus" />
          </button>
        </div>
        {subpage ? (
          <main className="workspace"><div className="workspace-inner">
            <Suspense fallback={<div className="workspace-loading" role="status">{t("Memuat panel.")}</div>}>{subpage}</Suspense>
          </div></main>
        ) : (
        <main>
        <div className="wrap">
          <div className="row between title">
            <div>
              <h1>{heading}</h1>
              <p>
                {panelMode && panelOwner
                  ? `${panelOwner.name} · ${panelOwner.package ?? ""} · ${t("Panel pelanggan")}`
                  : `${me.name} · ${me.role} · ${t("· Konfigurasi lokal")}`}
              </p>
            </div>
            {!(panelMode && !panelOwner) && (
              <button
                className="primary"
                onClick={() => add(page === "home" || page === "panel" ? "site" : page)}
              >
                <Icon name="plus" />
                <span>{t("+ Tambah")} {t(titles[page === "home" || page === "panel" ? "site" : page])}</span>
              </button>
            )}
          </div>
          {panelMode && (
            <section className="card content panel-bar">
              <div className="row between wrap panel-bar-row">
                <div className="row panel-owner">
                  <span className="tile"><Icon name="user" /></span>
                  <div>
                    <label htmlFor="panel-account">{t("Akun pelanggan")}</label>
                    {panelOwner ? (
                      <select id="panel-account" value={panelOwner.id} onChange={(e) => setPanelAccount(Number(e.target.value))}>
                        {panelAccounts.map((account) => (
                          <option key={account.id} value={account.id}>{account.name} · {account.package}</option>
                        ))}
                      </select>
                    ) : <b>{t("Belum ada akun pelanggan.")}</b>}
                  </div>
                </div>
                {panelOwner && (
                  <div className="panel-quota">
                    <div><span>{t("Paket")}</span><b>{panelOwner.package}</b></div>
                    <div><span>{t("Situs web")}</span><b>{panelOwner.used} / {panelOwner.slots}</b></div>
                    <div><span>{t("Alokasi disk")}</span><b>{panelOwner.disk} {t("GB")}</b></div>
                  </div>
                )}
              </div>
            </section>
          )}
          {done && (
            <div className="feedback" role="status">
              {done}
            </div>
          )}
          {!edit && error && <div role="alert">{t(error)}</div>}
          {(page === "home" || panelMode) && (
            <div className="directory-layout">
              <div className="tool-directory">
                <div className="directory-heading">
                  <div className="row between">
                    <div><h2>{t("Semua alat")}</h2><p>{panelMode ? t("Kelola situs, file, database, dan layanan untuk akun pelanggan.") : t("Temukan dan buka alat yang tersedia untuk akun Anda.")}</p></div>
                    {!q && <button type="button" className="secondary" onClick={() => setOrdering(!ordering)}>{ordering ? t("Selesai mengatur urutan") : t("Atur urutan kelompok")}</button>}
                  </div>
                  {ordering && !q && <p>{t("Gunakan tombol Naik dan Turun untuk mengubah urutan kelompok alat. Urutan disimpan di peramban ini.")}</p>}
                </div>
                {!q && <div className="category-shortcuts" aria-label={t("Kategori alat")}>
                  {groups.map((group) => <a key={group.id} href={`#tools-${group.id}`} onClick={(e) => { e.preventDefault(); document.getElementById(`tools-${group.id}`)?.scrollIntoView({ behavior: "smooth", block: "start" }); }}>{group.name}</a>)}
                </div>}
                {groups.map((group, groupIndex) => (
                  <section id={`tools-${group.id}`} className="tool-group card" key={group.id}>
                    <h3><span className="tool-group-title"><span className="group-icon"><Icon name={group.icon} /></span><span>{group.name}</span></span><small>{group.items.length} {t("alat")}</small>
                      {ordering && !q && <span className="row" style={{ display: "inline-flex", gap: 4, marginLeft: 8 }}>
                        <button type="button" disabled={groupIndex === 0} onClick={() => moveGroup(group.id, -1)}>{t("Naik")}</button>
                        <button type="button" disabled={groupIndex === groups.length - 1} onClick={() => moveGroup(group.id, 1)}>{t("Turun")}</button>
                      </span>}
                    </h3>
                    <div className="tool-grid">
                      {group.items.map((item) => (
                        <button key={item.name} className="tool-item" onClick={item.run}>
                          <span className="tool-icon"><Icon name={item.icon} /></span>
                          <span>{item.name}</span>
                        </button>
                      ))}
                    </div>
                  </section>
                ))}
                {q && groups.length === 0 && <p className="content card">{t("Tidak ada alat yang cocok.")}</p>}
              </div>
              {panelMode ? (
                <section className="account-summary card content">
                  <h2>{t("Informasi umum")}</h2>
                  {panelOwner ? (
                    <>
                      <dl>
                        <div><dt>{t("Pengguna")}</dt><dd>{panelOwner.name}</dd></div>
                        <div><dt>{t("Peran")}</dt><dd>{t("Customer")}</dd></div>
                        <div><dt>{t("Paket")}</dt><dd>{panelOwner.package}</dd></div>
                        <div><dt>{t("Alokasi disk")}</dt><dd>{panelOwner.disk} {t("GB")}</dd></div>
                        <div><dt>{t("Situs web")}</dt><dd>{panelOwner.used} / {panelOwner.slots}</dd></div>
                      </dl>
                      <progress aria-label={t("Penggunaan slot situs")} max={panelOwner.slots} value={panelOwner.used} />
                    </>
                  ) : <p>{t("Belum ada akun pelanggan.")}</p>}
                </section>
              ) : !q && (
                <section className="account-summary card content" id="usage">
                  <h2>{t("Informasi umum")}</h2>
                  <dl>
                    <div><dt>{t("Pengguna")}</dt><dd>{me.name}</dd></div>
                    <div><dt>{t("Peran")}</dt><dd>{admin ? t("Administrator") : me.role === "reseller" ? t("Reseller") : t("Customer")}</dd></div>
                    {own && <><div><dt>{t("Paket")}</dt><dd>{own.package}</dd></div>
                    <div><dt>{t("Alokasi disk")}</dt><dd>{own.disk} {t("GB")}</dd></div></>}
                    <div><dt>{t("Situs web")}</dt><dd>{customer && own ? `${own.used} / ${own.slots}` : lists.site.length}</dd></div>
                    {usage && usage.sites > 0 && <>
                      <div><dt>{t("Pemakaian volume aktual")}</dt><dd>{usage.measured ? t("{used} / {total} MiB", { used: usage.usedMiB.toFixed(1), total: usage.totalMiB.toFixed(1) }) : t("Belum tersedia")}</dd></div>
                      <div><dt>{t("Situs terukur")}</dt><dd>{usage.measured} / {usage.sites}</dd></div>
                    </>}
                    {!customer && <><div><dt>{t("Akun hosting")}</dt><dd>{lists.account.length}</dd></div>
                    <div><dt>{t("Paket hosting")}</dt><dd>{lists.plan.length}</dd></div></>}
                  </dl>
                  {customer && own && <progress aria-label={t("Penggunaan slot situs")} max={own.slots} value={own.used} />}
                </section>
              )}
            </div>
          )}
          {page === "home" && !q && !customer && (
              <>
                <div className="metrics">
                  {kinds.map((k) => (
                    <button className="card" key={k} onClick={() => nav(k)}>
                      <span className="tile">
                        <Icon name={icons[k]} />
                      </span>
                      <span>
                        <b>{lists[k].length}</b>
                        <small>{t(labels[k])}</small>
                      </span>
                    </button>
                  ))}
                </div>
                {own && (
                  <div className="card content section">
                    <h2>{t("Alokasi reseller ·")} {own.package}</h2>
                    <p>
                      {lists.account.reduce((n, a) => n + a.slots!, 0)} /{" "}
                      {own.slots} {t("slot situs ·")}{" "}
                      {lists.account.reduce((n, a) => n + a.disk!, 0)} /{" "}
                      {own.disk} {t("GB")}
                    </p>
                  </div>
                )}
                <div className="distribution">
                  {(["mode"] as const).map((key) => {
                    const buckets = ["Native", "Container"]
                    .map((name, n) => ({
                      name,
                      count: me.sites.filter((s) => s[key] === name).length,
                      color: ["var(--blue)", "#12aa91"][n],
                    }));
                    return (
                      <div className="card content" key={key}>
                        <h2>
                          {t("Profil isolasi")}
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
              </>
            )}
          {(page === "home" ? (q ? kinds : ((customer ? ["site"] : ["account"]) as Kind[])) : panelMode ? (["site"] as Kind[]) : ([page] as Kind[])).map(
            show,
          )}
          <p>
            {me.linux ? (customer ? t("Pengelolaan Linux diaktifkan · Pilih Kelola situs pada situs berjalan untuk membuka alat situs.") : t("Pengelolaan Linux diaktifkan · Kelola situs melalui Panel pelanggan atau workspace akun.")) : t("Data disimpan di SQLite. Pengelolaan Linux tidak diaktifkan.")}
          </p>
        </div>
        </main>
        )}
      </div>
    </div>
  );
}
function SitePicker({ sites, close, choose }: { sites: Item[]; close: () => void; choose: (site: Item) => void }) {
  return (
    <section className="site-picker workspace-card" aria-labelledby="site-picker-title">
      <div className="row between"><h2 id="site-picker-title"><span className="title-icon"><Icon name="globe" /></span><span>{t("Pilih situs")}</span></h2><button className="icon" onClick={close} aria-label={t("Tutup")}><Icon name="x" /></button></div>
      <p>{t("Pilih situs yang ingin dikelola.")}</p>
      <div className="site-picker-list">
        {sites.map((site) => <button key={site.id} onClick={() => choose(site)}><span><b>{site.domain}</b><small>{site.mode}</small></span><Icon name="chev" /></button>)}
      </div>
    </section>
  );
}
function editorDraftContext(edit: Edit) {
  return [edit.kind, edit.item?.id ?? "new", edit.deploy ? "deploy" : edit.remove ? (edit.now ? "remove-now" : "remove") : "save", edit.owner ?? ""].join(":");
}
function Editor({
  edit,
  me,
  busy,
  error,
  close,
  submit,
  draftKey,
  draftContext,
}: {
  edit: Edit;
  me: Session;
  busy: boolean;
  error: string;
  close: () => void;
  submit: (data: object) => void;
  draftKey: string;
  draftContext: string;
}) {
  const { kind, item: x, remove } = edit;
  const plans = me.plans.filter((p) => p.manager === (x?.manager ?? me.id));
  const owners = me.accounts.filter(
    (a) => a.role === "customer" && (!a.blocked || a.id === x?.ownerId),
  );
  const missing =
    !remove &&
    ((kind === "account" && !plans.length) ||
      (kind === "site" && !owners.length));
  const initialOwner = x?.ownerId ?? edit.owner ?? owners[0]?.id;
  const draft = useEditorDraft(draftKey, draftContext, initialOwner);
  const owner = owners.some((item) => item.id === draft.owner) ? draft.owner : initialOwner;
  const choose = draft.choose;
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
      });
  }
  const active = owners.find((a) => a.id === owner);
  return (
    <section className="workspace-card editor-page">
      <form ref={draft.form} onSubmit={send}>
        <h2>
          <span className="title-icon"><Icon name={edit.deploy ? "settings" : remove ? "x" : icons[kind]} /></span>
          <span>{edit.deploy ? t("Terapkan") : remove ? t("Hapus") : x ? t("Edit") : t("Tambah")} {t(titles[kind])}</span>
        </h2>
        {edit.deploy ? (<>
          <p>{x?.domain} · {x?.mode}</p>
          <label>{t("CPU (%)")}<input type="number" name="cpu" min="10" max="200" placeholder="50" defaultValue={draft.value("cpu", String(x?.cpu ?? 50))} required /></label>
          <label>{t("RAM (MiB)")}<input type="number" name="ram" min="256" max="2048" placeholder="512" defaultValue={draft.value("ram", String(x?.ram ?? 512))} required /></label>
          <label>{t("Disk awal (GiB, perbesar di Kelola)")}<input type="number" name="disk" min="1" max="10" placeholder="1" readOnly={!!x?.state} defaultValue={draft.value("disk", String(x?.volume ?? 1))} required /></label>
          <label>{t("Batas tugas")}<input type="number" name="tasks" min="32" max="512" placeholder="128" defaultValue={draft.value("tasks", String(x?.tasks ?? 128))} required /></label>
          <p>{t("Hanya untuk situs internal. Penerapan membuat layanan Linux lokal atau memulai ulang layanan situs ini. Domain dan mode dikunci setelah penerapan.")}</p>
        </>) : remove && kind === "site" ? (<>
          <p>
            {t("Hapus")} <b>{x?.domain}</b>?{" "}
            {!x?.state
              ? t("Situs belum dipasang, jadi langsung dihapus dari panel.")
              : edit.now
                ? t("Data situs, database, akun Linux dan volume dihapus permanen segera setelah backup akhir selesai.")
                : t("Situs dihentikan sekarang. Data, database dan volume dihapus permanen setelah 7 hari. Dalam masa itu penghapusan bisa dibatalkan. Backup akhir dibuat lebih dulu.")}{" "}
            {t("Domain email dan zona DNS tidak ikut dihapus. Backup lama tetap tersimpan.")}
          </p>
          <label>{t("Ketik")} <b>{x?.domain}</b> {t("untuk melanjutkan")}<input name="confirm" placeholder={t("Ketik ulang domain")} autoComplete="off" required /></label>
          <label>{t("Kata sandi Anda")}<input type="password" name="password" placeholder={t("Masukkan kata sandi saat ini")} autoComplete="current-password" required /></label>
        </>) : remove ? (
          <p>
            {t("Hapus")} <b>{x?.name || x?.domain}</b> {t("dari panel lokal? Tindakan ini tidak dapat dibatalkan.")}
          </p>
        ) : missing ? (
          <p>
            {kind === "site"
              ? t("Buat atau aktifkan akun pelanggan dahulu.")
              : t("Buat paket hosting terlebih dahulu.")}
          </p>
        ) : kind === "site" ? (
          <>
            <label>
              {t("Domain")}
              <input
                name="domain"
                defaultValue={draft.value("domain", x?.domain)}
                required
                placeholder={t("contoh.id")}
                maxLength={253}
              />
            </label>
            <label>
              {t("Pemilik")}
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
              {active?.package} · {active?.used} {t("dari")} {active?.slots} {t("situs")}
            </p>
            <label>
              {t("Isolasi")}
              <select
                name="mode"
                defaultValue={([draft.value("mode"), "Native", "Container"].includes(draft.value("mode") ?? "") ? draft.value("mode") : undefined) ?? x?.mode ?? (me.role === "admin" ? "Native" : "Container")}
                disabled={me.role !== "admin"}
              >
                <option>Container</option>
                <option>Native</option>
              </select>
            </label>
            <p>{t("Native hanya untuk situs internal yang disetujui admin.")}</p>
          </>
        ) : kind === "plan" ? (
          <>
            <label>
              {t("Nama paket")}
              <input
                name="name"
                placeholder={t("Nama paket, misalnya Basic")}
                required
                maxLength={48}
                defaultValue={draft.value("name", x?.name)}
              />
            </label>
            <label>
              {t("Batas situs")}
              <input
                name="slots"
                type="number"
                min="1"
                max="100000"
                placeholder="5"
                defaultValue={draft.value("slots", String(x?.slots ?? 5))}
                required
              />
            </label>
            <label>
              {t("Alokasi disk (GB)")}
              <input
                name="disk"
                type="number"
                min="1"
                max="1000000"
                placeholder="20"
                defaultValue={draft.value("disk", String(x?.disk ?? 20))}
                required
              />
            </label>
            {x && <p>{t("Perubahan berlaku untuk")} {x.used} {t("akun.")}</p>}
          </>
        ) : (
          <>
            <label>
              {t("Nama pengguna")}
              <input
                name="name"
                placeholder={t("Nama akun, misalnya toko")}
                required
                pattern="[a-z0-9_]{3,24}"
                defaultValue={draft.value("name", x?.name)}
              />
            </label>
            <p>{t("3–24 huruf kecil, angka atau garis bawah.")}</p>
            {me.role === "admin" && (
              <label>
                {t("Peran")}
                <select name="role" defaultValue={draft.value("role", x?.role)} disabled={!!x}>
                  <option value="customer">{t("Customer")}</option>
                  <option value="reseller">{t("Reseller")}</option>
                </select>
              </label>
            )}
            <label>
              {t("Paket")}
              <select name="plan" defaultValue={draft.value("plan", x?.plan == null ? undefined : String(x.plan))}>
                {plans.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} · {p.slots} {t("situs ·")} {p.disk} {t("GB")}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {x ? t("Sandi baru (opsional)") : t("Kata sandi")}
              <input
                name="password"
                type="password"
                placeholder={t("Minimal 12 karakter")}
                autoComplete="new-password"
                required={!x}
                minLength={12}
                maxLength={128}
              />
            </label>
            <p>{t("Minimal 12 karakter. Mengubah sandi mengakhiri sesi akun.")}</p>
          </>
        )}
        {error && <div role="alert">{t(error)}</div>}
        <div className="row end">
          <button
            type="button"
            disabled={busy}
            className="secondary"
            onClick={close}
          >
            {t("Batal")}
          </button>
          {!missing && (
            <button className="primary" disabled={busy}>
              {busy ? t("Memproses…") : remove ? t("Hapus") : t("Simpan")}
            </button>
          )}
        </div>
      </form>
    </section>
  );
}
if (typeof navigator !== "undefined" && navigator.serviceWorker && window.isSecureContext) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => { /* Service worker is optional; the panel still works without it. */ });
  });
}
createRoot(document.querySelector("#root")!).render(<App />);
