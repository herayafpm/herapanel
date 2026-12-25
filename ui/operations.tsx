import { t, stamp } from "./i18n";
import { Icon } from "./icons";
import { GitHook } from "./webhook";
import { GitHubConnect } from "./github";
import { Staging } from "./staging";
import { CloudflareDns } from "./cloudflare";
import { readTabState, writeTabState } from "./tabState";
import { siteTabs as tabs } from "./siteTabs";
import React, { useEffect, useRef, useState } from "react";
import { basicSetup } from "codemirror";
import { EditorView } from "@codemirror/view";

type Site = { id: number; domain?: string; volume?: number; stagingOf?: number | null };
type Info = {
  public: { dns: boolean; provider?: "powerdns" | "manual" | "cloudflare"; ipv4?: string; zone?: string; proxied?: boolean; tls: string; expires?: string };
  git: boolean;
  git_fetch?: boolean;
  staging?: { site: number; domain: string; release: string } | null;
  release: string;
  rollback: boolean;
  external: boolean;
  schedule: { hours: number; next: number; keep: number; status?: string };
  snapshots: { id: string; time: string; copied: boolean }[];
  snapshot_total?: number;
  snapshot_offset?: number;
  redirects?: RedirectRule[];
  aliases?: string[];
  cron?: CronJob[];
  protect?: { paths: string[]; users: string[] };
  ips?: string[];
  php?: PhpConfig;
  php_versions?: string[];
  routing?: string;
};
type RedirectRule = { from: string; to: string; status: number };
type CronJob = { schedule: string; command: string; enabled: boolean };
type ProtectUser = { name: string; password: string; existing: boolean };
type Entry = { name: string; size: number; folder: boolean; mode?: number; modified?: number };
const validModified = (value?: number): value is number => typeof value === "number" && Number.isFinite(value) && Math.abs(value) <= 8640000000000000;
type TrashEntry = { id: string; path: string; size: number; deleted: number; folder?: boolean; empty?: boolean };
type DiskUsage = { entries: { name: string; bytes: number; folder: boolean }[]; bytes: number; scanned: number; skipped: number; truncated: boolean };
type FileSearch = { entries: { path: string; folder: boolean }[]; scanned: number; skipped: number; truncated: boolean };
type UploadProgress = { name: string; offset: number; size: number; phase: "uploading" | "stopping" | "finishing" };
type TransferKind = "file_copy" | "file_move" | "file_zip" | "file_unzip";
type LogKind = "access" | "error" | "php";
type LogData = { kind: LogKind; text: string; size: number; truncated: boolean; summary?: { requests: number; bytes: number; errors: number; truncated: boolean } };
type PhpConfig = { version: string; memory_limit: number; upload_max_filesize: number; post_max_size: number; max_execution_time: number };
type SftpKey = { fingerprint: string; type: string; comment: string };
type SftpHostKey = { fingerprint: string; type: string; comment: string };
type SftpAccount = { username: string; suffix: string; password: boolean; read_only: boolean; keys: SftpKey[] };
type AppFinding = { id: string; label: string; category: string; language: string | null; version: string | null; evidence: string[] };
type AppScan = { findings: AppFinding[]; scanned: number; skipped: number; entries: number; truncated: boolean; time: number };
function transferLabel(kind: TransferKind, folder?: boolean) {
  if (kind === "file_zip") return t("Buat arsip");
  if (kind === "file_unzip") return t("Ekstrak arsip");
  if (kind === "file_copy") return folder ? t("Salin folder") : t("Salin berkas");
  return folder ? t("Pindahkan folder") : t("Pindahkan berkas");
}
function isArchive(name: string) {
  const lower = name.toLowerCase();
  return [".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz", ".gz"].some((suffix) => lower.endsWith(suffix));
}
function isGzipArchive(name: string) {
  const lower = name.toLowerCase();
  return lower.endsWith(".gz") && !lower.endsWith(".tar.gz");
}
const tabIcons = ["file", "code", "backup", "box", "dns", "arrow", "clock", "shield", "monitor", "settings", "key", "search"];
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
type OpsDraft = {
  path: string;
  search: string;
  showhidden: boolean;
  filekind: "all" | "folder" | "file";
  fileorder: "name-asc" | "name-desc" | "size-asc" | "size-desc" | "modified-asc" | "modified-desc";
  searchquery: string;
  searchhidden: boolean;
  redirectfrom: string;
  redirectto: string;
  redirectstatus: number;
  aliasinput: string;
  certpem: string;
  cronschedule: string;
  croncommand: string;
  protectpath: string;
  protectuser: string;
  blockip: string;
  sftpsuffix: string;
};
const DEFAULT_OPS_DRAFT: OpsDraft = {
  path: "", search: "", showhidden: true, filekind: "all", fileorder: "name-asc",
  searchquery: "", searchhidden: true, redirectfrom: "", redirectto: "", redirectstatus: 301,
  aliasinput: "", certpem: "", cronschedule: "", croncommand: "",
  protectpath: "", protectuser: "", blockip: "", sftpsuffix: "",
};
function readOpsDraft(key: string): OpsDraft {
  const raw = readTabState<OpsDraft>(key);
  const text = (name: keyof OpsDraft, max = 512) => typeof raw[name] === "string" ? raw[name] : "";
  const flag = (name: keyof OpsDraft, fallback: boolean) => typeof raw[name] === "boolean" ? raw[name] : fallback;
  const kind = raw.filekind === "folder" || raw.filekind === "file" ? raw.filekind : "all";
  const order = ["name-asc", "name-desc", "size-asc", "size-desc", "modified-asc", "modified-desc"].includes(raw.fileorder ?? "") ? raw.fileorder! : "name-asc";
  const status = Number(raw.redirectstatus);
  return {
    path: text("path").slice(0, 512), search: text("search").slice(0, 255), showhidden: flag("showhidden", true),
    filekind: kind, fileorder: order, searchquery: text("searchquery").slice(0, 255),
    searchhidden: flag("searchhidden", true), redirectfrom: text("redirectfrom"), redirectto: text("redirectto"),
    redirectstatus: Number.isInteger(status) && status >= 300 && status <= 399 ? status : 301,
    aliasinput: text("aliasinput"), certpem: text("certpem", 70000), cronschedule: text("cronschedule"),
    croncommand: text("croncommand", 1024), protectpath: text("protectpath"), protectuser: text("protectuser"),
    blockip: text("blockip"), sftpsuffix: text("sftpsuffix"),
  };
}
export function Operations({
  site,
  admin,
  close,
  refresh,
  initialTab = 0,
  onTabChange,
  tabId,
}: {
  site: Site;
  admin: boolean;
  close: () => void;
  refresh: () => void;
  initialTab?: number;
  onTabChange?: (tab: number) => void;
  tabId: string;
}) {
  const storageKey = "hera.ops." + tabId + "." + site.id;
  const [saved] = useState(() => readOpsDraft(storageKey));
  const [tab, select] = useState(initialTab),
    [busy, wait] = useState(false),
    [msg, notify] = useState(""),
    [error, fail] = useState(""),
    [info, setInfo] = useState<Info>(),
    [snapshotOffset, setSnapshotOffset] = useState(0),
    [restoreSnapshot, confirmRestore] = useState<Info["snapshots"][number]>(),
    [restoreFileSnapshot, selectRestoreFile] = useState<Info["snapshots"][number]>(),
    [restoreCopySnapshot, selectRestoreCopy] = useState<Info["snapshots"][number]>(),
    [restoreFilePath, setRestoreFilePath] = useState(""),
    [path, cd] = useState(saved.path),
    [entries, show] = useState<Entry[]>([]),
    [trash, showTrash] = useState<TrashEntry[] | null>(null),
    [trashReview, setTrashReview] = useState<{ kind: "folder"; name: string } | { kind: "permanent"; entry: TrashEntry } | null>(null),
    [usage, showUsage] = useState<DiskUsage | null>(null),
    [searchingFiles, setSearchingFiles] = useState(false),
    [searchQuery, setSearchQuery] = useState(saved.searchquery),
    [searchHidden, setSearchHidden] = useState(saved.searchhidden),
    [searchResult, setSearchResult] = useState<FileSearch | null>(null),
    [free, available] = useState(0),
    [search, filter] = useState(saved.search),
    [fileKind, setFileKind] = useState<"all" | "folder" | "file">(saved.filekind),
    [showHidden, setShowHidden] = useState(saved.showhidden),
    [fileOrder, setFileOrder] = useState<"name-asc" | "name-desc" | "size-asc" | "size-desc" | "modified-asc" | "modified-desc">(saved.fileorder),
    [filename, name] = useState(""),
    [text, edit] = useState(""),
    [version, revision] = useState(""),
    [dirty, mark] = useState(false),
    [editor, open] = useState(false),
    [creatingFolder, setCreatingFolder] = useState(false),
    [folderName, setFolderName] = useState(""),
    [transfer, setTransfer] = useState<{kind: TransferKind; name: string; folder?: boolean} | null>(null),
    [permission, setPermission] = useState<{name: string; folder: boolean; mode: string} | null>(null),
    [destination, setDestination] = useState(""),
    [branch, setBranch] = useState("main"),
    [commit, review] = useState(""),
    [redirectFrom, setRedirectFrom] = useState(saved.redirectfrom),
    [redirectTo, setRedirectTo] = useState(saved.redirectto),
    [redirectStatus, setRedirectStatus] = useState(saved.redirectstatus),
    [aliases, setAliases] = useState<string[]>([]),
    [aliasInput, setAliasInput] = useState(saved.aliasinput),
    [certPem, setCertPem] = useState(saved.certpem),
    [keyPem, setKeyPem] = useState(""),
    [cronJobs, setCronJobs] = useState<CronJob[]>([]),
    [cronSchedule, setCronSchedule] = useState(saved.cronschedule),
    [cronCommand, setCronCommand] = useState(saved.croncommand),
    [protectPaths, setProtectPaths] = useState<string[]>([]),
    [protectUsers, setProtectUsers] = useState<ProtectUser[]>([]),
    [protectPath, setProtectPath] = useState(saved.protectpath),
    [protectUser, setProtectUser] = useState(saved.protectuser),
    [protectPassword, setProtectPassword] = useState(""),
    [blockedIps, setBlockedIps] = useState<string[]>([]),
    [blockIp, setBlockIp] = useState(saved.blockip),
    [logKind, setLogKind] = useState<LogKind>("access"),
    [logData, setLogData] = useState<LogData | null>(null),
    [phpVersion, setPhpVersion] = useState<string>("8.3"),
    [phpVersions, setPhpVersions] = useState<string[]>(["8.2", "8.3", "8.4", "8.5"]),
    [phpMemory, setPhpMemory] = useState(64),
    [phpUpload, setPhpUpload] = useState(8),
    [phpPost, setPhpPost] = useState(8),
    [phpMax, setPhpMax] = useState(30),
    [sftpAccounts, setSftpAccounts] = useState<SftpAccount[] | null>(null),
    [sftpEditing, setSftpEditing] = useState(""),
    [sftpSuffix, setSftpSuffix] = useState(saved.sftpsuffix),
    [sftpPassword, setSftpPassword] = useState(""),
    [sftpKey, setSftpKey] = useState(""),
    [sftpKeyOnly, setSftpKeyOnly] = useState(false),
    [sftpPasswordDisabled, setSftpPasswordDisabled] = useState(false),
    [sftpReadOnly, setSftpReadOnly] = useState(false),
    [sftpHostKey, setSftpHostKey] = useState<SftpHostKey | null>(null),
    [appScan, setAppScan] = useState<AppScan | null>(null),
    [fallback, setFallback] = useState("index.php"),
    [size, setSize] = useState(site.volume || 1),
    [target, grow] = useState((site.volume || 1) + 1),
    [uploadProgress, setUploadProgress] = useState<UploadProgress | null>(null);
  const uploadStop = useRef<"pause" | "cancel" | null>(null);
  const uploadPhase = useRef<"idle" | "uploading" | "finishing">("idle");
  const draftBase = useRef("");
  useEffect(() => {
    writeTabState(storageKey, {
      path, search, showhidden: showHidden, filekind: fileKind, fileorder: fileOrder,
      searchquery: searchQuery, searchhidden: searchHidden,
      redirectfrom: redirectFrom, redirectto: redirectTo, redirectstatus: redirectStatus,
      aliasinput: aliasInput, certpem: certPem, cronschedule: cronSchedule, croncommand: cronCommand,
      protectpath: protectPath, protectuser: protectUser, blockip: blockIp, sftpsuffix: sftpSuffix,
    } satisfies OpsDraft);
  }, [storageKey, path, search, showHidden, fileKind, fileOrder, searchQuery, searchHidden,
    redirectFrom, redirectTo, redirectStatus, aliasInput, certPem, cronSchedule, cronCommand,
    protectPath, protectUser, blockIp, sftpSuffix]);
  useEffect(() => {
    if (transfer || permission || creatingFolder || trashReview || searchingFiles) { notify(""); fail(""); }
  }, [transfer, permission, creatingFolder, trashReview, searchingFiles]);
  useEffect(() => {
    if (!dirty && !uploadProgress) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty, uploadProgress]);
  const visibleEntries = entries.filter((entry) =>
    entry.name.toLowerCase().includes(search.toLowerCase()) &&
    (showHidden || !entry.name.startsWith(".")) &&
    (fileKind === "all" || entry.folder === (fileKind === "folder")),
  ).sort((a, b) => {
    if (a.folder !== b.folder) return a.folder ? -1 : 1;
    const byName = a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" }) || a.name.localeCompare(b.name);
    if (fileOrder.startsWith("modified")) {
      const am = validModified(a.modified) ? a.modified : null, bm = validModified(b.modified) ? b.modified : null;
      if (am === null || bm === null) return am === bm ? byName : am === null ? 1 : -1;
      return (fileOrder === "modified-desc" ? bm - am : am - bm) || byName;
    }
    if (a.folder || fileOrder.startsWith("name")) return fileOrder === "name-desc" ? -byName : byName;
    const bySize = a.size - b.size;
    return (fileOrder === "size-desc" ? -bySize : bySize) || byName;
  });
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
    if (p !== path) filter("");
    setTransfer(null);
    setDestination("");
    setPermission(null);
    showTrash(null);
    setTrashReview(null);
    setSearchingFiles(false);
    setSearchResult(null);
    showUsage(null);
  }
  async function listTrash() {
    const result = await run("trash_list");
    showTrash(result.entries);
  }
  async function loadUsage(p = path) {
    const result = await run("disk_usage", { path: p });
    cd(p);
    showUsage(result);
  }
  function requestUploadStop(choice: "pause" | "cancel") {
    if (uploadPhase.current !== "uploading" || uploadStop.current) return;
    uploadStop.current = choice;
    setUploadProgress((previous) => previous ? { ...previous, phase: "stopping" } : previous);
  }
  async function uploadFile(file: File) {
    let started = false;
    let published = false;
    let finishing = false;
    try {
      const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(JSON.stringify([file.name, file.size, file.lastModified])));
      const upload = Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, "0")).join("");
      const params = { path: join(file.name), upload, size: file.size };
      if (uploadStop.current === "pause") {
        notify(t("Unggahan dijeda. Pilih kembali berkas yang sama untuk melanjutkan."));
        return;
      }
      let { offset } = await run("upload_start", params);
      started = true;
      if (!Number.isSafeInteger(offset) || offset < 0 || offset > file.size) throw Error(t("Respons unggahan tidak valid."));
      setUploadProgress((previous) => previous ? { ...previous, offset } : previous);
      async function stopIfRequested() {
        if (!uploadStop.current) return false;
        if (uploadStop.current === "cancel") {
          await run("upload_cancel", params);
          notify(t("Unggahan dibatalkan dan data sementara dihapus."));
        } else {
          notify(t("Unggahan dijeda. Pilih kembali berkas yang sama untuk melanjutkan."));
        }
        return true;
      }
      if (await stopIfRequested()) return;
      while (offset < file.size) {
        const chunk = await file.slice(offset, offset + 262144).arrayBuffer();
        if (await stopIfRequested()) return;
        const expected = offset + chunk.byteLength;
        ({ offset } = await run("upload_chunk", { ...params, offset, content: encode(new Uint8Array(chunk)) }));
        if (!Number.isSafeInteger(offset) || offset !== expected) throw Error(t("Respons unggahan tidak valid."));
        setUploadProgress((previous) => previous ? { ...previous, offset } : previous);
        if (await stopIfRequested()) return;
      }
      uploadPhase.current = "finishing";
      finishing = true;
      setUploadProgress((previous) => previous ? { ...previous, phase: "finishing" } : previous);
      await run("upload_finish", params);
      published = true;
      await list();
      notify(t("Unggah selesai."));
    } catch (error) {
      if (published) notify(t("Unggahan selesai, tetapi daftar tidak dapat dimuat ulang."));
      else if (finishing) notify(t("Status akhir unggahan belum pasti. Muat ulang daftar, hapus pencarian atau filter, lalu periksa berkas sebelum mengulang."));
      else if (started) notify(t("Unggahan terhenti. Pilih kembali berkas asli untuk melanjutkan atau membatalkan."));
      throw error;
    } finally {
      uploadPhase.current = "idle";
      uploadStop.current = null;
      setUploadProgress(null);
    }
  }
  const discard = () =>
    !dirty || window.confirm(t("Buang draf yang belum disimpan?"));
  const draftKey = "hera.file-draft." + site.id;
  function clearDraft() {
    try {
      sessionStorage.removeItem(draftKey);
    } catch { /* Storage can be unavailable in private browsing; the in-memory editor still works. */ }
  }
  function readDraft() {
    try {
      const raw = sessionStorage.getItem(draftKey);
      if (!raw) return null;
      const draft = JSON.parse(raw);
      if (!draft || typeof draft.base !== "string" || draft.base.length > 512 || /[\0\r\n]/.test(draft.base)
        || typeof draft.filename !== "string" || draft.filename.length > 255 || /[\0\r\n]/.test(draft.filename)
        || typeof draft.text !== "string" || draft.text.length > 400000
        || typeof draft.version !== "string" || draft.version.length > 100) {
        clearDraft();
        return null;
      }
      return draft as { base: string; filename: string; text: string; version: string };
    } catch {
      return null;
    }
  }
  function saveDraft(base: string, draftName: string, draftText: string, draftVersion: string) {
    try {
      sessionStorage.setItem(draftKey, JSON.stringify({ base, filename: draftName, text: draftText, version: draftVersion }));
    } catch { /* Ignore quota or disabled storage; the explicit unsaved-changes warning still applies. */ }
  }
  function reset() {
    clearDraft();
    confirmRestore(undefined);
    selectRestoreFile(undefined);
    selectRestoreCopy(undefined);
    setRestoreFilePath("");
    open(false);
    setCreatingFolder(false);
    setFolderName("");
    mark(false);
    revision("");
    edit("");
    name("");
    setTransfer(null);
    setDestination("");
    setPermission(null);
    showTrash(null);
    setTrashReview(null);
    setSearchingFiles(false);
    setSearchResult(null);
    showUsage(null);
    setCronSchedule("");
    setCronCommand("");
    setProtectPath("");
    setProtectUser("");
    setProtectPassword("");
    setBlockIp("");
    setLogKind("access");
    setLogData(null);
    setCertPem("");
    setKeyPem("");
    setSftpAccounts(null);
    setSftpEditing("");
    setSftpSuffix("");
    setSftpPassword("");
  }
  function exit() {
    if (!busy && discard()) close();
  }
  async function restoreOrList() {
    const draft = readDraft();
    if (!draft) {
      const targetPath = readOpsDraft(storageKey).path;
      if (targetPath) {
        try {
          await list(targetPath);
          return;
        } catch {
          filter("");
        }
      }
      await list("");
      return;
    }
    try {
      await list(draft.base);
      draftBase.current = draft.base;
    } catch {
      await list("");
      draftBase.current = "";
    }
    edit(draft.text);
    name(draft.filename);
    revision(draft.version);
    mark(true);
    open(true);
    notify(t("Draf yang belum disimpan dipulihkan."));
  }
  useEffect(() => {
    action(initialTab === 0 ? () => restoreOrList() : initialTab === 8 ? () => loadLog("access") : initialTab === 10 ? () => loadSftp() : reload);
  }, []);
  useEffect(() => {
    if (initialTab === tab) return;
    reset();
    select(initialTab);
    action(initialTab === 0 ? () => restoreOrList() : initialTab === 8 ? () => loadLog("access") : initialTab === 10 ? () => loadSftp() : reload);
  }, [initialTab]);
  const editingSftp = sftpEditing ? (sftpAccounts ?? []).find((account) => account.suffix === sftpEditing) : undefined;
  function resetSftpForm() {
    setSftpEditing("");
    setSftpSuffix("");
    setSftpPassword("");
    setSftpKey("");
    setSftpKeyOnly(false);
    setSftpPasswordDisabled(false);
    setSftpReadOnly(false);
  }
  function parseSftp(result: any): { accounts: SftpAccount[]; hostKey: SftpHostKey | null } {
    if (!result || !Array.isArray(result.accounts) || result.accounts.length > 5 || result.accounts.some((account: any) =>
      !account || typeof account.suffix !== "string" || !/^[a-z][a-z0-9_]{0,11}$/.test(account.suffix)
      || typeof account.username !== "string" || account.username !== "hs_" + site.id + "_" + account.suffix
      || typeof account.password !== "boolean" || typeof account.read_only !== "boolean"
      || !Array.isArray(account.keys) || account.keys.length > 5 || account.keys.some((key: any) =>
        !key || typeof key.fingerprint !== "string" || !/^SHA256:[A-Za-z0-9+/]{43}$/.test(key.fingerprint)
        || typeof key.type !== "string" || !key.type || typeof key.comment !== "string")))
      throw Error(t("Respons akun SFTP tidak valid."));
    let hostKey: SftpHostKey | null = null;
    if (result.host_key !== null && result.host_key !== undefined) {
      const key = result.host_key;
      if (!key || typeof key.fingerprint !== "string" || !/^SHA256:[A-Za-z0-9+/]{43}$/.test(key.fingerprint)
        || typeof key.type !== "string" || !key.type || typeof key.comment !== "string")
        throw Error(t("Respons akun SFTP tidak valid."));
      hostKey = { fingerprint: key.fingerprint, type: key.type, comment: key.comment };
    }
    return { accounts: result.accounts, hostKey };
  }
  function applySftp(result: any) {
    const parsed = parseSftp(result);
    setSftpAccounts(parsed.accounts);
    setSftpHostKey(parsed.hostKey);
  }
  function parseAppScan(result: any): AppScan {
    if (!result || !Array.isArray(result.findings) || result.findings.length > 10
      || result.findings.some((item: any) => !item || typeof item.id !== "string" || !item.id
        || typeof item.label !== "string" || !item.label || typeof item.category !== "string" || !item.category
        || (item.language !== null && typeof item.language !== "string")
        || (item.version !== null && (typeof item.version !== "string" || item.version.length > 64))
        || !Array.isArray(item.evidence) || item.evidence.length > 8
        || item.evidence.some((path: any) => typeof path !== "string" || !path || path.length > 512))
      || !Number.isSafeInteger(result.scanned) || result.scanned < 0
      || !Number.isSafeInteger(result.skipped) || result.skipped < 0
      || !Number.isSafeInteger(result.entries) || result.entries < 0
      || typeof result.truncated !== "boolean" || !Number.isSafeInteger(result.time))
      throw Error(t("Respons scan aplikasi tidak valid."));
    return result;
  }
  function scanApp() {
    action(async () => {
      const result = await run("app_scan", {});
      setAppScan(parseAppScan(result));
      notify(t("Scan aplikasi selesai."));
    });
  }
  function saveRouting() {
    action(async () => {
      const result = await run("routing", { fallback: fallback.trim() });
      setFallback(result.routing ?? "index.php");
      notify(t("Fallback routing tersimpan."));
      await reload();
    });
  }
  async function loadSftp() {
    const result = await run("sftp_accounts", {});
    applySftp(result);
  }
  function saveSftp() {
    action(async () => {
      const payload: Record<string, any> = { suffix: sftpSuffix, password: sftpPassword, read_only: sftpReadOnly };
      if (sftpEditing && (sftpPasswordDisabled || !editingSftp?.password)) {
        payload.password = sftpPasswordDisabled ? "" : sftpPassword;
        payload.password_disabled = sftpPasswordDisabled;
      } else if (!sftpEditing && sftpKeyOnly) {
        payload.password = "";
        payload.password_disabled = true;
        payload.key = sftpKey;
      }
      const result = await run("sftp_save", payload);
      applySftp(result);
      if (sftpEditing) notify(t("Akun SFTP diperbarui."));
      else notify(t("Akun SFTP ditambahkan."));
      resetSftpForm();
    });
  }
  function deleteSftp(account: SftpAccount) {
    if (!window.confirm(t("Hapus akun SFTP ini? Sesi SFTP yang aktif akan terputus."))) return;
    action(async () => {
      const result = await run("sftp_delete", { suffix: account.suffix });
      applySftp(result);
      if (sftpEditing === account.suffix) resetSftpForm();
      notify(t("Akun SFTP dihapus."));
    });
  }
  function addSftpKey() {
    if (!sftpEditing) return;
    action(async () => {
      const result = await run("sftp_key_add", { suffix: sftpEditing, key: sftpKey });
      applySftp(result);
      setSftpKey("");
      notify(t("Kunci SSH ditambahkan."));
    });
  }
  function deleteSftpKey(fingerprint: string) {
    if (!sftpEditing) return;
    if (!window.confirm(t("Hapus kunci SSH ini? Akses dengan kunci tersebut akan ditolak."))) return;
    action(async () => {
      const result = await run("sftp_key_delete", { suffix: sftpEditing, fingerprint });
      applySftp(result);
      notify(t("Kunci SSH dihapus."));
    });
  }
  function rotateSftpHostKey() {
    if (!window.confirm(t("Rotasi kunci host SSH SFTP? Semua klien harus menerima fingerprint baru."))) return;
    action(async () => {
      const result = await run("sftp_host_rotate", {});
      applySftp(result);
      notify(t("Kunci host SFTP dirotasi."));
    });
  }
  const sftpPasswordVisible = sftpEditing ? !sftpPasswordDisabled : !sftpKeyOnly;
  const sftpPasswordRequired = sftpEditing ? !editingSftp?.password && !sftpPasswordDisabled : !sftpKeyOnly;
  const sftpSubmitDisabled = !sftpSuffix.trim()
    || (sftpPasswordVisible && sftpPasswordRequired && !sftpPassword)
    || (!sftpEditing && sftpKeyOnly && !sftpKey.trim());

  async function loadLog(kind: LogKind = "access") {
    const result: LogData = await run("logs", { log: kind });
    setLogKind(kind);
    setLogData(result);
  }
  function downloadLog() {
    if (!logData) return;
    const blob = new Blob([logData.text], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = (site.domain || "situs") + "-" + logKind + ".log";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  async function reload(offset = snapshotOffset) {
    const next: Info = await run("info", { snapshot_offset: offset });
    setInfo(next);
    setSnapshotOffset(next.snapshot_offset ?? 0);
    setAliases(next.aliases ?? []);
    setCronJobs(next.cron ?? []);
    setProtectPaths(next.protect?.paths ?? []);
    setProtectUsers((next.protect?.users ?? []).map((name) => ({ name, password: "", existing: true })));
    setBlockedIps(next.ips ?? []);
    setFallback(next.routing ?? "index.php");
    const php = next.php ?? { version: "8.3", memory_limit: 64, upload_max_filesize: 8, post_max_size: 8, max_execution_time: 30 };
    setPhpVersion(php.version);
    setPhpVersions(Array.from(new Set([...(next.php_versions ?? ["8.2", "8.3", "8.4", "8.5"]), php.version])));
    setPhpMemory(php.memory_limit);
    setPhpUpload(php.upload_max_filesize);
    setPhpPost(php.post_max_size);
    setPhpMax(php.max_execution_time);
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
  function saveAliases(next: string[], clearInput = false) {
    action(async () => {
      const result = await run("aliases", { aliases: next });
      setAliases(result.aliases);
      if (clearInput) setAliasInput("");
      notify(t("Alias domain tersimpan."));
    });
  }
  function addAlias() {
    const value = aliasInput.trim().toLowerCase();
    if (!value) return;
    saveAliases([...aliases, value], true);
  }
  function saveRedirects(rules: RedirectRule[], clear = false) {
    action(async () => {
      await run("redirect", { rules });
      notify(t("Aturan pengalihan tersimpan."));
      if (clear) {
        setRedirectFrom("");
        setRedirectTo("");
        setRedirectStatus(301);
      }
      await reload();
    });
  }
  function saveCertificate() {
    action(async () => {
      await run("cert_upload", { certificate: certPem, private_key: keyPem });
      notify(t("Sertifikat manual terpasang."));
      setCertPem("");
      setKeyPem("");
      await reload();
    });
  }
  function saveCron() {
    action(async () => {
      const result = await run("cron", { jobs: cronJobs });
      notify(t("Jadwal cron tersimpan."));
      await reload();
    });
  }
  function saveProtect() {
    action(async () => {
      await run("protect", {
        paths: protectPaths,
        users: protectUsers.map((user) => user.password ? { name: user.name, password: user.password } : { name: user.name }),
      });
      notify(t("Perlindungan folder tersimpan."));
      await reload();
    });
  }
  function saveIps(next: string[]) {
    action(async () => {
      await run("ip_block", { ips: next });
      notify(t("Aturan alamat IP tersimpan."));
      await reload();
    });
  }
  function savePhp() {
    action(async () => {
      await run("php_config", {
        version: phpVersion,
        memory_limit: phpMemory,
        upload_max_filesize: phpUpload,
        post_max_size: phpPost,
        max_execution_time: phpMax,
      });
      notify(t("Konfigurasi PHP tersimpan."));
      await reload();
    });
  }
  return (
    <section className="ops workspace-card" aria-label={site.domain}>
      <div className="ops-header">
        <div className="ops-site">
          <span className="ops-site-icon"><Icon name="globe" /></span>
          <div>
            <span className="eyebrow">{t("Alat situs")}</span>
            <h2>{site.domain}</h2>
          </div>
        </div>
        <button className="secondary back-button" disabled={busy} onClick={exit}>
          <span className="back-icon"><Icon name="arrow" /></span>
          <span>{t("Kembali ke daftar")}</span>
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
              onTabChange?.(i);
              action(i === 0 ? () => list() : i === 8 ? () => loadLog("access") : i === 10 ? () => loadSftp() : reload);
            }}
          >
            <Icon name={tabIcons[i]} />
            <span>{t(name)}</span>
          </button>
        ))}
      </nav>
      <div className="site-content">
      <h1 className="tool-title"><span className="title-icon"><Icon name={tabIcons[tab]} /></span><span>{t(tabs[tab])}</span></h1>
      {busy && <p role="status">{t("Memproses di server…")}</p>}
      {error && <p role="alert">{t(error)}</p>}
      {msg && <p role="status">{t(msg)}</p>}
      {uploadProgress && <section className="upload-progress" aria-label={t("Unggahan berlangsung")}>
        <p role="status">{uploadProgress.name} · {uploadProgress.size ? Math.floor(100 * uploadProgress.offset / uploadProgress.size) : 0}%</p>
        <progress aria-label={t("Kemajuan unggahan")} value={uploadProgress.offset} max={uploadProgress.size || 1} />
        <p>{t("Kelanjutan memakai nama, ukuran dan waktu modifikasi; isi berkas tidak diverifikasi otomatis. Pilih berkas asli yang sama.")}</p>
        {uploadProgress.phase === "uploading" && <div className="row">
          <button type="button" onClick={() => requestUploadStop("pause")}>{t("Jeda unggahan")}</button>
          <button type="button" onClick={() => requestUploadStop("cancel")}>{t("Batalkan unggahan")}</button>
        </div>}
        {uploadProgress.phase === "stopping" && <p>{t("Menunggu potongan aktif selesai…")}</p>}
        {uploadProgress.phase === "finishing" && <p>{t("Menyelesaikan unggahan…")}</p>}
      </section>}
      <fieldset disabled={busy}>
        {tab === 0 && (
          <>
            <p>
              /{path} · {(free / 1048576).toFixed(0)} {t("MiB tersedia. Editor mendukung hingga 256 KiB. Pilih ulang berkas yang sama untuk melanjutkan unggahan.")}
            </p>
            {editor ? (
              <>
                <div className="ophead">
                  <input
                    placeholder={t("Nama berkas")}
                    readOnly={!!version}
                    value={filename}
                    onChange={(e) => {
                      name(e.target.value);
                      if (dirty) saveDraft(draftBase.current, e.target.value, text, version);
                    }}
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
                        clearDraft();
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
                    saveDraft(draftBase.current, filename, value, version);
                  }}
                />
              </>
            ) : creatingFolder ? (
              <form className="file-transfer" onSubmit={(event) => {
                event.preventDefault();
                action(async () => {
                  await run("mkdir", { path: join(folderName) });
                  setCreatingFolder(false);
                  setFolderName("");
                  await list();
                  notify(t("Folder berhasil dibuat."));
                });
              }}>
                <h3>{t("Folder baru")}</h3>
                <p>{t("Folder akan dibuat di lokasi saat ini:")} /{path}</p>
                <label>{t("Nama folder")}
                  <input autoFocus value={folderName} placeholder={t("Nama folder, misalnya assets")} onChange={(event) => setFolderName(event.target.value)} maxLength={180} required />
                </label>
                <div className="row"><button type="button" onClick={() => { setCreatingFolder(false); setFolderName(""); }}>{t("Batal")}</button>
                  <button type="submit" className="primary" disabled={!folderName.trim() || /[\\/]/.test(folderName) || folderName === "." || folderName === ".."}>{t("Buat folder")}</button></div>
              </form>
            ) : trashReview ? (
              <form className="file-transfer" onSubmit={(event) => {
                event.preventDefault();
                action(async () => {
                  if (trashReview.kind === "folder") {
                    await run("file_trash", { path: join(trashReview.name) });
                    setTrashReview(null);
                    await list();
                    notify(t("Folder dipindahkan ke tempat sampah."));
                  } else {
                    await run("trash_delete", { id: trashReview.entry.id });
                    setTrashReview(null);
                    await listTrash();
                    notify(trashReview.entry.folder ? t("Folder dihapus permanen.") : t("Berkas dihapus permanen."));
                  }
                });
              }}>
                <h3>{trashReview.kind === "folder" ? t("Tinjau folder yang akan dibuang") : t("Tinjau penghapusan permanen")}</h3>
                <p>{t("Lokasi:")} /{trashReview.kind === "folder" ? join(trashReview.name) : trashReview.entry.path}</p>
                <p>{trashReview.kind === "folder" ? t("Pindahkan folder dan seluruh isinya ke tempat sampah? Situs dapat terganggu.") : trashReview.entry.folder ? t("Hapus permanen folder ini beserta seluruh isinya? Tindakan ini tidak dapat dibatalkan.") : t("Hapus permanen berkas ini? Tindakan ini tidak dapat dibatalkan.")}</p>
                {trashReview.kind === "permanent" && <p>{t("Snapshot backup lama dapat tetap menyimpan salinan.")}</p>}
                <div className="row"><button type="button" onClick={() => { setTrashReview(null); fail(""); }}>{t("Batal")}</button>
                  <button type="submit" className="danger">{trashReview.kind === "folder" ? t("Pindahkan ke tempat sampah") : t("Hapus permanen")}</button></div>
              </form>
            ) : searchingFiles ? (
              <section className="file-search" aria-label={t("Cari di subfolder")}>
                <form className="file-transfer" onSubmit={(event) => {
                  event.preventDefault();
                  const query = searchQuery.trim();
                  if (!query || /[\\/]/.test(query)) return;
                  action(async () => setSearchResult(await run("file_search", { path, query, hidden: searchHidden })));
                }}>
                  <h3>{t("Cari di subfolder")}</h3>
                  <p>{t("Cari nama berkas dan folder mulai dari:")} /{path}</p>
                  <p>{t("Pencarian melewati nama terlindungi, tautan dan perangkat lain. Hasil dibatasi hingga 200 item, 10.000 entri, 16 tingkat atau 5 detik.")}</p>
                  <label>{t("Nama yang dicari")}<input autoFocus value={searchQuery} placeholder={t("Cari nama berkas atau folder")} onChange={(event) => { setSearchQuery(event.target.value); setSearchResult(null); }} maxLength={180} required /></label>
                  <label className="search-hidden"><span><input type="checkbox" checked={searchHidden} onChange={(event) => { setSearchHidden(event.target.checked); setSearchResult(null); }} /> {t("Sertakan nama tersembunyi")}</span></label>
                  <div className="row"><button type="button" onClick={() => { setSearchingFiles(false); setSearchResult(null); fail(""); }}>{t("Kembali ke berkas")}</button>
                    <button type="submit" className="primary" disabled={!searchQuery.trim() || /[\\/]/.test(searchQuery)}>{t("Cari")}</button></div>
                </form>
                {searchResult && <div className="search-results">
                  <h3>{t("Hasil pencarian")}</h3>
                  <p>{t("Diperiksa:")} {searchResult.scanned} · {t("Dilewati:")} {searchResult.skipped}</p>
                  {(searchResult.truncated || searchResult.skipped > 0) && <p role="status">{t("Hasil tidak lengkap karena batas pemeriksaan atau item yang dilewati.")}</p>}
                  {!searchResult.entries.length && <p>{t("Tidak ada hasil.")}</p>}
                  {searchResult.entries.map((item) => <div className="search-result" key={item.path}>
                    <div><b>{item.path}</b><small>{item.folder ? t("Folder") : t("Berkas")}</small></div>
                    <button onClick={() => { if (item.path.split("/").some((part) => part.startsWith("."))) setShowHidden(true); action(() => list(item.folder ? item.path : item.path.split("/").slice(0, -1).join("/"))); }}>{item.folder ? t("Buka folder") : t("Buka folder induk")}</button>
                  </div>)}
                </div>}
              </section>
            ) : trash !== null ? (
              <section className="trash-list" aria-label={t("Tempat sampah")}>
                <div className="ophead"><h3>{t("Tempat sampah")}</h3><button onClick={() => action(() => list())}>{t("Kembali ke berkas")}</button></div>
                <p>{t("Berkas dan folder disimpan sampai dipulihkan atau dihapus permanen. Pemulihan tidak menimpa nama yang sudah ada.")}</p>
                {!trash.length && <p>{t("Tempat sampah kosong.")}</p>}
                {trash.map((entry) => <div className="fileline" key={entry.id}>
                  <span><b>{entry.path}</b><small> · {entry.folder ? t("Folder") : `${entry.size} ${t("B")}`} · {stamp(entry.deleted * 1000)}</small>
                    {entry.folder && !entry.empty && <small> · {t("Folder berisi data akan dihapus permanen beserta seluruh isinya.")}</small>}</span>
                  <button aria-label={t("Pulihkan ") + entry.path} onClick={() => action(async () => {
                    await run("trash_restore", { id: entry.id }); await listTrash(); notify(entry.folder ? t("Folder dipulihkan.") : t("Berkas dipulihkan."));
                  })}>{t("Pulihkan")}</button>
                  <button className="danger" aria-label={t("Hapus permanen ") + entry.path} onClick={() => setTrashReview({ kind: "permanent", entry })}>{t("Hapus permanen")}</button>
                </div>)}
              </section>
            ) : usage !== null ? (
              <section className="disk-usage" aria-label={t("Pemakaian disk")}>
                <div className="ophead"><h3>{t("Pemakaian disk")} · /{path}</h3><button onClick={() => action(() => list())}>{t("Kembali ke berkas")}</button></div>
                <p>{t("Perkiraan hanya untuk item yang terlihat. Nama terlindungi, tempat sampah, tautan dan perangkat lain tidak dihitung; ini bukan total kuota volume.")}</p>
                <p><b>{t("Terhitung:")} {(usage.bytes / 1024).toFixed(1)}{t(" KiB")}</b> · {t("Diperiksa:")} {usage.scanned} · {t("Dilewati:")} {usage.skipped}</p>
                {(usage.truncated || usage.skipped > 0) && <p role="status">{t("Hasil tidak lengkap karena batas pemeriksaan atau item yang dilewati.")}</p>}
                {path && <button onClick={() => action(() => loadUsage(path.split("/").slice(0, -1).join("/")))}>{t("↑ Induk")}</button>}
                {!usage.entries.length && <p>{t("Tidak ada data yang dapat dihitung.")}</p>}
                {usage.entries.map((item) => <div className="fileline" key={item.name}>
                  {item.folder ? <button onClick={() => action(() => loadUsage(join(item.name)))}>{item.name}</button> : <span>{item.name}</span>}
                  <small>{(item.bytes / 1024).toFixed(1)}{t(" KiB")}</small>
                </div>)}
              </section>
            ) : (
              <>
                {!transfer && !permission && <nav className="file-breadcrumb" aria-label={t("Lokasi folder")}>
                  <button disabled={!path} onClick={() => action(() => list(""))}>{t("Direktori utama")}</button>
                  {path.split("/").filter(Boolean).map((part, index, parts) => (
                    <React.Fragment key={parts.slice(0, index + 1).join("/")}>
                      <span aria-hidden="true">/</span>
                      <button disabled={index === parts.length - 1} onClick={() => action(() => list(parts.slice(0, index + 1).join("/")))}>{part}</button>
                    </React.Fragment>
                  ))}
                </nav>}
                {transfer && <form className="file-transfer" onSubmit={(event) => {
                  event.preventDefault();
                  if (!destination.trim()) return;
                  action(async () => {
                    await run(transfer.kind, { path: join(transfer.name), target: destination.trim() });
                    setTransfer(null); setDestination("");
                    await list();
                    notify(transfer.kind === "file_zip" ? t("Arsip berhasil dibuat.") : transfer.kind === "file_unzip" ? t("Arsip berhasil diekstrak.") : transfer.folder ? (transfer.kind === "file_copy" ? t("Folder berhasil disalin.") : t("Folder berhasil dipindahkan.")) : t("Berkas berhasil diproses."));
                  });
                }}>
                  <h3>{transferLabel(transfer.kind, transfer.folder)} · {transfer.name}</h3>
                  <p>{t("Sumber:")} /{join(transfer.name)}</p>
                  <p>{t("Masukkan jalur tujuan relatif terhadap direktori utama. Nama yang sudah ada tidak akan ditimpa.")}</p>
                  {transfer.folder && transfer.kind === "file_move" && <p>{t("Seluruh isi folder ikut dipindahkan, termasuk berkas tersembunyi. Pemindahan folder aplikasi dapat menghentikan situs.")}</p>}
                  {transfer.folder && transfer.kind === "file_copy" && <p>{t("Salinan dibatasi 64 MiB, 2.000 entri dan 16 tingkat. Tautan, berkas khusus dan nama terlindungi ditolak. Izin salinan menjadi privat.")}</p>}
                  {transfer.kind === "file_zip" && <p>{t("Tujuan harus berakhiran .zip, .tar, .tar.gz, .tgz, .tar.bz2, .tbz2, .tar.xz, .txz, atau .gz (satu berkas biasa). Batas 64 MiB, 2.000 entri dan 16 tingkat. Tautan, berkas khusus dan nama terlindungi ditolak.")}</p>}
                  {transfer.kind === "file_zip" && transfer.folder && <p>{t("Simpan arsip di luar folder sumber.")}</p>}
                  {transfer.kind === "file_unzip" && (isGzipArchive(transfer.name)
                    ? <p>{t("Tujuan harus berupa nama berkas baru di folder yang sudah ada; berkas hasil memakai izin privat. Arsip GZIP tunggal dibatasi 64 MiB. Tautan dan nama terlindungi ditolak.")}</p>
                    : <p>{t("Tujuan harus berupa folder baru. Arsip tanpa enkripsi dibatasi 64 MiB, 2.000 entri dan 16 tingkat. Tautan, berkas khusus, sparse, ZIP64 dan multi-disk tidak didukung. Izin hasil menjadi privat.")}</p>)}
                  {(transfer.kind === "file_zip" || transfer.kind === "file_unzip") && <p>{t("Jeda perubahan pada sumber selama proses; operasi ini bukan snapshot.")}</p>}
                  <label>{t("Jalur tujuan")}
                    <input value={destination} onChange={(event) => setDestination(event.target.value)} placeholder={transfer.kind === "file_zip" ? t("contoh/arsip.zip") : transfer.kind === "file_unzip" ? (isGzipArchive(transfer.name) ? t("contoh/berkas.txt") : t("contoh/folder-hasil")) : t("contoh/foto.jpg")} />
                  </label>
                  <div className="row">
                    <button type="button" onClick={() => { setTransfer(null); setDestination(""); fail(""); }}>{t("Batal")}</button>
                    <button type="submit" className="primary" disabled={!destination.trim()}>{transferLabel(transfer.kind, transfer.folder)}</button>
                  </div>
                  {transfer.kind === "file_copy" && !transfer.folder && <p>{t("Ukuran salinan maksimum 64 MiB.")}</p>}
                </form>}
                {permission && <form className="file-transfer" onSubmit={(event) => {
                  event.preventDefault();
                  if (!permission.mode) return;
                  action(async () => {
                    await run("file_chmod", { path: join(permission.name), mode: permission.mode });
                    await list(); notify(t("Izin berhasil diubah."));
                  });
                }}>
                  <h3>{t("Ubah izin")} · {permission.name}</h3>
                  <p>{t("Lokasi:")} /{join(permission.name)}</p>
                  <p>{t("Izin grup dan pengguna lain dapat memberi akses kepada pengguna lain di server. Pilih sesuai kebutuhan situs.")}</p>
                  <label>{t("Izin")}
                    <select aria-label={t("Izin")} value={permission.mode} onChange={(event) => setPermission({ ...permission, mode: event.target.value })}>
                      <option value="">{t("Pilih izin")}</option>
                      {!permission.folder && <><option value="0600">{t("0600 · pemilik baca/tulis")}</option><option value="0640">{t("0640 · grup dapat membaca")}</option><option value="0644">{t("0644 · semua dapat membaca")}</option><option value="0660">{t("0660 · pemilik dan grup baca/tulis")}</option><option value="0664">{t("0664 · pemilik dan grup baca/tulis, lainnya baca")}</option></>}
                      <option value="0700">{t("0700 · hanya pemilik mengakses")}</option>
                      <option value="0750">{t("0750 · grup dapat membaca dan menjalankan")}</option>
                      <option value="0755">{t("0755 · semua dapat membaca dan menjalankan")}</option>
                      <option value="0770">{t("0770 · pemilik dan grup baca/tulis/jalankan")}</option>
                      <option value="0775">{t("0775 · pemilik dan grup baca/tulis/jalankan, lainnya baca/jalankan")}</option>
                      {permission.folder ? <>
                        <option value="1777">{t("1777 · sticky, semua dapat menulis")}</option>
                        <option value="2770">{t("2770 · setgid, grup mewarisi grup folder")}</option>
                        <option value="2775">{t("2775 · setgid, grup mewarisi grup folder dan semua membaca")}</option>
                      </> : <>
                        <option value="2640">{t("2640 · setgid, grup dapat membaca")}</option>
                        <option value="2644">{t("2644 · setgid, semua dapat membaca")}</option>
                        <option value="2755">{t("2755 · setgid, semua dapat membaca dan menjalankan")}</option>
                      </>}
                    </select>
                  </label>
                  <div className="row"><button type="button" onClick={() => { setPermission(null); fail(""); }}>{t("Batal")}</button>
                    <button type="submit" className="primary" disabled={!permission.mode}>{t("Simpan izin")}</button></div>
                </form>}
                {!transfer && !permission && <>
                <div className="ophead toolbar">
                  {path && (
                    <button
                      onClick={() =>
                        action(() =>
                          list(path.split("/").slice(0, -1).join("/")),
                        )
                      }
                    >
                      <Icon name="folder" />
                      <span>{t("↑ Induk")}</span>
                    </button>
                  )}
                  <input
                    placeholder={t("Cari di folder")}
                    aria-label={t("Cari di folder")}
                    value={search}
                    onChange={(e) => filter(e.target.value)}
                  />
                  <label>{t("Jenis")}{" "}<select aria-label={t("Jenis berkas")} value={fileKind} onChange={(e) => setFileKind(e.target.value as typeof fileKind)}>
                    <option value="all">{t("Semua")}</option>
                    <option value="folder">{t("Folder")}</option>
                    <option value="file">{t("Berkas")}</option>
                  </select></label>
                  <label><input type="checkbox" checked={showHidden} onChange={(e) => setShowHidden(e.target.checked)} /> {t("Tampilkan berkas tersembunyi")}</label>
                  <label>{t("Urutkan")}{" "}<select aria-label={t("Urutkan berkas")} value={fileOrder} onChange={(e) => setFileOrder(e.target.value as typeof fileOrder)}>
                    <option value="name-asc">{t("Nama A–Z")}</option>
                    <option value="name-desc">{t("Nama Z–A")}</option>
                    <option value="size-asc">{t("Ukuran terkecil")}</option>
                    <option value="size-desc">{t("Ukuran terbesar")}</option>
                    <option value="modified-desc">{t("Diubah terbaru")}</option>
                    <option value="modified-asc">{t("Diubah terlama")}</option>
                  </select></label>
                  <button onClick={() => action(() => list())}><Icon name="refresh" /><span>{t("Muat ulang berkas")}</span></button>
                  <button onClick={() => { setSearchQuery(""); setSearchResult(null); setSearchHidden(showHidden); setSearchingFiles(true); }}><Icon name="search" /><span>{t("Cari di subfolder")}</span></button>
                  <button
                    className="secondary"
                    onClick={() => {
                      reset();
                      draftBase.current = path;
                      open(true);
                    }}
                  >
                    <Icon name="plus" /><span>{t("Berkas baru")}</span>
                  </button>
                  <button
                    className="primary"
                    onClick={() => { setFolderName(""); setCreatingFolder(true); }}
                  >
                    <Icon name="folder" /><span>{t("Folder baru")}</span>
                  </button>
                  <button onClick={() => action(listTrash)}><Icon name="trash" /><span>{t("Tempat sampah")}</span></button>
                  <button onClick={() => action(() => loadUsage())}><Icon name="monitor" /><span>{t("Pemakaian disk")}</span></button>
                  <label className="upload-button">
                    <Icon name="upload" />
                    <span>{t("Unggah")}</span>
                    <input
                      type="file"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        e.target.value = "";
                        if (f && !busy) {
                          uploadStop.current = null;
                          uploadPhase.current = "uploading";
                          setUploadProgress({ name: f.name, offset: 0, size: f.size, phase: "uploading" });
                          void action(() => uploadFile(f));
                        }
                      }}
                    />
                  </label>
                </div>
                {entries.length === 0 && <p>{t("Folder kosong.")}</p>}
                {entries.length > 0 && visibleEntries.length === 0 && <p>{t("Tidak ada hasil.")}</p>}
                {visibleEntries
                  .map((x) => (
                    <div className="file-entry" key={x.name}>
                      <div className="file-identity">
                      <button
                        className="file-name"
                        onClick={() =>
                          action(async () => {
                            if (x.folder) return list(join(x.name));
                            const r = await run("read", { path: join(x.name) });
                            const text = new TextDecoder("utf-8", {
                              fatal: true,
                            }).decode(editBytes(r.content));
                            if (text.includes("\0"))
                              throw Error(t("Berkas biner. Gunakan Unduh."));
                            clearDraft();
                            draftBase.current = path;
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
                      <div className="file-meta"><small>{typeof x.mode === "number" ? x.mode.toString(8).padStart(4, "0") : "—"}</small>
                        {!x.folder && <small>{x.size} {t("B")}</small>}
                        <small>{t("Diubah:")} {validModified(x.modified) ? stamp(x.modified) : "—"}</small></div>
                      </div>
                      <div className="file-actions">
                      <button aria-label={t("Arsipkan ") + x.name} onClick={() => { setPermission(null); setTransfer({kind: "file_zip", name: x.name, folder: x.folder}); setDestination(""); }}>{t("Arsipkan")}</button>
                      {!x.folder && isArchive(x.name) && <button aria-label={t("Ekstrak ") + x.name} onClick={() => { setPermission(null); setTransfer({kind: "file_unzip", name: x.name}); setDestination(""); }}>{t("Ekstrak")}</button>}
                      <button aria-label={t("Ubah izin ") + x.name} onClick={() => {
                        notify(""); fail("");
                        const current = typeof x.mode === "number" ? x.mode.toString(8).padStart(4, "0") : "";
                        const choices = x.folder ? ["0700", "0750", "0755", "0770", "0775"] : ["0600", "0640", "0644", "0660", "0664", "0700", "0750", "0755", "0770", "0775"];
                        setTransfer(null); setPermission({ name: x.name, folder: x.folder, mode: choices.includes(current) ? current : "" });
                      }}>{t("Izin")}</button>
                      {x.folder && <><button aria-label={t("Salin folder ") + x.name} onClick={() => { setPermission(null); setTransfer({kind: "file_copy", name: x.name, folder: true}); setDestination(""); }}>{t("Salin")}</button>
                        <button aria-label={t("Pindahkan folder ") + x.name} onClick={() => { setPermission(null); setTransfer({kind: "file_move", name: x.name, folder: true}); setDestination(""); }}>{t("Pindahkan")}</button>
                        <button className="danger" aria-label={t("Buang folder ") + x.name} onClick={() => setTrashReview({ kind: "folder", name: x.name })}>{t("Buang")}</button></>}
                      {!x.folder && (
                        <>
                          <button onClick={() => { setPermission(null); setTransfer({kind: "file_copy", name: x.name}); setDestination(""); }}>{t("Salin")}</button>
                          <button onClick={() => { setPermission(null); setTransfer({kind: "file_move", name: x.name}); setDestination(""); }}>{t("Pindahkan")}</button>
                          <button className="danger" aria-label={t("Buang ") + x.name} onClick={() => action(async () => {
                            await run("file_trash", { path: join(x.name) }); await list(); notify(t("Berkas dipindahkan ke tempat sampah."));
                          })}>{t("Buang")}</button>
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
                    </div>
                  ))}
                </>}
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
              <p>{t("Mirror Git belum dikonfigurasi di server.")}</p>
            ) : (
              <>
                <input
                  value={branch}
                  placeholder={t("Nama cabang, misalnya main")}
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
            {restoreFileSnapshot ? (
              <form onSubmit={(event) => {
                event.preventDefault();
                const selected = restoreFileSnapshot;
                const requestedPath = restoreFilePath;
                action(async () => {
                  const result = await run("restore_file", { snapshot: selected.id, path: requestedPath });
                  selectRestoreFile(undefined);
                  setRestoreFilePath("");
                  notify(t("Berkas dipulihkan ke ") + result.restored);
                  await reload();
                });
              }}>
                <h3>{t("Pulihkan satu berkas")}</h3>
                <p>{t("Snapshot")} {restoreFileSnapshot.id.slice(0, 12)} · {stamp(restoreFileSnapshot.time)}</p>
                <p>{t("Masukkan jalur berkas relatif dari direktori utama situs. Hasil disimpan di folder yang sama dengan akhiran .restore-acak; berkas asli tidak ditimpa.")}</p>
                <label>{t("Jalur relatif berkas dalam snapshot")}{" "}
                  <input value={restoreFilePath} onChange={(event) => setRestoreFilePath(event.target.value)} maxLength={512} required placeholder={t("Contoh: www/index.php")} />
                </label>
                <div className="row">
                  <button type="button" onClick={() => { selectRestoreFile(undefined); setRestoreFilePath(""); }}>{t("Batal")}</button>
                  <button type="submit" className="primary">{t("Pulihkan berkas")}</button>
                </div>
              </form>
            ) : restoreCopySnapshot ? (
              <form onSubmit={(event) => {
                event.preventDefault();
                const selected = restoreCopySnapshot;
                action(async () => {
                  const result = await run("restore", { snapshot: selected.id });
                  selectRestoreCopy(undefined);
                  notify(t("Salinan terverifikasi di ") + result.restored);
                  await reload();
                });
              }}>
                <h3>{t("Pulihkan ke salinan terpisah")}</h3>
                <p>{t("Snapshot")} {restoreCopySnapshot.id.slice(0, 12)} · {stamp(restoreCopySnapshot.time)} · {site.domain}</p>
                <p>{t("Restic memulihkan dan memverifikasi data ke direktori privat di server. Situs aktif tidak diganti dan salinan tidak otomatis menjadi situs baru.")}</p>
                <p>{t("Sediakan ruang host yang cukup. Proses yang gagal dapat meninggalkan direktori pemulihan untuk diperiksa operator.")}</p>
                <div className="row">
                  <button type="button" onClick={() => selectRestoreCopy(undefined)}>{t("Batal")}</button>
                  <button type="submit" className="primary">{t("Buat salinan pemulihan")}</button>
                </div>
              </form>
            ) : <>
            {!restoreSnapshot && <>
            <h3>{t("Restic · lokal")}</h3>
            <p>
              {t("Volume situs dan dump MariaDB. Pemulihan membuat salinan terpisah di server.")}{" "}
              {info?.external
                ? t("Penyalinan eksternal dikonfigurasi.")
                : t("Penyimpanan eksternal belum aktif.")}
            </p>
            <p>{t("Snapshot berasal dari repositori lokal; setiap halaman menampilkan hingga 20 snapshot.")}</p>
            <button className="primary" onClick={() => op("backup")}><Icon name="backup" /><span>{t("Buat backup")}</span></button>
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
            {info && (
              <p>
                <label>
                  {t("Retensi backup")}{" "}
                  <select
                    aria-label={t("Retensi backup")}
                    value={info.schedule.keep}
                    onChange={(e) => op("schedule", { keep: Number(e.target.value) })}
                  >
                    {[0, 1, 3, 5, 10, 20].map((k) => (
                      <option value={k} key={k}>
                        {k === 0 ? t("Semua") : `${k} ${t("snapshot")}`}
                      </option>
                    ))}
                  </select>
                </label>{" "}
                {info.schedule.keep > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      if (window.confirm(t("Hapus snapshot lokal lama di luar batas retensi? Tindakan ini tidak dapat dibatalkan.")))
                        op("prune_snapshots");
                    }}
                  >
                    {t("Hapus snapshot lama sekarang")}
                  </button>
                )}
              </p>
            )}
            </>}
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
                  {t("Snapshot")} {restoreSnapshot.id.slice(0, 12)} · {stamp(restoreSnapshot.time)} {t("akan mengganti file, rilis aktif, dan MariaDB. Perubahan setelah snapshot akan terganti. Situs akan berhenti sementara.")}
                </p>
                <label>
                  {t("Kata sandi admin")}{" "}
                  <input
                    name="password"
                    type="password"
                    placeholder={t("Masukkan kata sandi admin")}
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
            {!restoreSnapshot && info?.snapshots.length === 0 && <p>{t("Belum ada snapshot untuk situs ini.")}</p>}
            {!restoreSnapshot && info?.snapshots.map((s) => (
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
                <button onClick={() => selectRestoreCopy(s)}>
                  {t("Pulihkan situs ke salinan")}
                </button>
                <button onClick={() => confirmRestore(s)}>
                  {t("Pulihkan penuh")}
                </button>
                <button
                  onClick={() => {
                    confirmRestore(undefined);
                    setRestoreFilePath("");
                    selectRestoreFile(s);
                  }}
                >
                  {t("Pulihkan berkas")}
                </button>
              </div>
            ))}
            {!restoreSnapshot && typeof info?.snapshot_total === "number" && info.snapshot_total > 20 && <div className="row">
              <button disabled={snapshotOffset === 0} onClick={() => action(() => reload(Math.max(0, snapshotOffset - 20)))}>{t("Snapshot lebih baru")}</button>
              <span>{t("Menampilkan {start}–{end} dari {total}", { start: snapshotOffset + 1, end: Math.min(snapshotOffset + info.snapshots.length, info.snapshot_total), total: info.snapshot_total })}</span>
              <button disabled={snapshotOffset + info.snapshots.length >= info.snapshot_total} onClick={() => action(() => reload(snapshotOffset + 20))}>{t("Snapshot lebih lama")}</button>
            </div>}
            </>}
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
                  placeholder={String(size + 1)}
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
                {t("Admin perlu menyiapkan profil DNS manual atau PowerDNS di server, atau menghubungkan Cloudflare di bawah.")}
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
            <h3>{t("Subdomain dan alias")}</h3>
            <p>{t("Tambahkan hingga 10 subdomain di bawah domain situs (misalnya www atau blog). Alias dirender pada Nginx dan OpenLiteSpeed; record DNS dan sertifikat HTTPS yang mencakup nama tersebut harus diatur terpisah.")}</p>
            {!aliases.length && <p>{t("Belum ada subdomain atau alias.")}</p>}
            {aliases.map((alias) => (
              <div className="fileline" key={alias}>
                <span><code>{alias}</code></span>
                <button type="button" onClick={() => saveAliases(aliases.filter((item) => item !== alias))}>{t("Hapus")}</button>
              </div>
            ))}
            <label>{t("Subdomain")}<input value={aliasInput} placeholder={t("www atau blog")} maxLength={253} onChange={(event) => setAliasInput(event.target.value)} /></label>
            <button type="button" disabled={busy || !aliasInput.trim()} onClick={addAlias}>{t("Tambah subdomain")}</button>
            <h3>{t("Pasang sertifikat manual")}</h3>
            <p>{t("Tempel rantai sertifikat PEM dan kunci privat yang cocok untuk domain situs dan semua alias. Sertifikat harus mencakup setiap domain/alias dan belum kedaluwarsa. Menyimpan mengganti sertifikat aktif situs ini; kunci privat dikirim ke agen melalui antrean lokal, dihapus saat pekerjaan diambil, dan tidak dicatat di audit.")}</p>
            <label>{t("Sertifikat (PEM)")}
              <textarea rows={4} spellCheck={false} value={certPem} placeholder={t("-----BEGIN CERTIFICATE-----")} onChange={(event) => setCertPem(event.target.value)} />
            </label>
            <label>{t("Kunci privat (PEM)")}
              <textarea rows={4} spellCheck={false} value={keyPem} placeholder={t("-----BEGIN PRIVATE KEY-----")} onChange={(event) => setKeyPem(event.target.value)} />
            </label>
            <button type="button" disabled={!certPem.trim() || !keyPem.trim()} onClick={saveCertificate}>{t("Pasang sertifikat")}</button>
            <p>
              {t("Listener TLS lokal memakai port 18443. Akses internet memerlukan penerusan trafik dari gerbang publik.")}
            </p>
          </>
        )}
        {tab === 5 && (
          <>
            <h3>{t("Pengalihan URL")}</h3>
            <p>{t("Alihkan jalur persis atau prefiks (/lama/*) ke jalur lain atau URL http(s). Jalur sumber diawali '/' dan tidak boleh berupa '/' atau memuat query. Tujuan prefiks tanpa query atau fragmen; sisa jalur diteruskan setelah tujuan dan query string permintaan dipertahankan. Tujuan relatif diawali '/'.")}</p>
            {!(info?.redirects ?? []).length && <p>{t("Belum ada aturan pengalihan.")}</p>}
            {(info?.redirects ?? []).map((rule) => (
              <div className="row" key={rule.from}>
                <span><b>{rule.from}</b> → {rule.to} ({rule.status})</span>
                <button type="button" onClick={() => saveRedirects((info?.redirects ?? []).filter((item) => item.from !== rule.from))}>{t("Hapus")}</button>
              </div>
            ))}
            <label>{t("Jalur sumber")}
              <input value={redirectFrom} placeholder={t("/promo")} onChange={(event) => setRedirectFrom(event.target.value)} />
            </label>
            <label>{t("Tujuan")}
              <input value={redirectTo} placeholder={t("https://contoh.id/promo")} onChange={(event) => setRedirectTo(event.target.value)} />
            </label>
            <label>{t("Status HTTP")}
              <select value={redirectStatus} onChange={(event) => setRedirectStatus(Number(event.target.value))}>
                <option value={301}>301</option>
                <option value={302}>302</option>
              </select>
            </label>
            <button type="button" disabled={!redirectFrom.trim() || !redirectTo.trim()} onClick={() => saveRedirects([...(info?.redirects ?? []), { from: redirectFrom.trim(), to: redirectTo.trim(), status: redirectStatus }], true)}>{t("Tambah pengalihan")}</button>
          </>
        )}
        {tab === 6 && (
          <>
            <h3>{t("Cron situs")}</h3>
            <p>{t("Jadwalkan perintah shell sebagai akun Linux situs. Perintah berjalan di host sebagai pengguna situs dan tidak berada di dalam sandbox PHP, jadi gunakan hanya perintah yang tepercaya. Cron memakai zona waktu server.")}</p>
            <p>{t("Gunakan lima kolom cron (menit jam tanggal bulan hari) atau makro @hourly, @daily, @weekly, @monthly, atau @yearly. Maksimal 20 pekerjaan. Baris baru dan tanda % ditolak.")}</p>
            {!cronJobs.length && <p>{t("Belum ada pekerjaan cron.")}</p>}
            {cronJobs.map((job, index) => (
              <div className="fileline" key={index}>
                <span><b>{job.schedule}</b> · <code>{job.command}</code></span>
                <label><input type="checkbox" checked={job.enabled} onChange={(event) => setCronJobs(cronJobs.map((item, i) => i === index ? { ...item, enabled: event.target.checked } : item))} /> {t("Aktif")}</label>
                <button type="button" onClick={() => setCronJobs(cronJobs.filter((_, i) => i !== index))}>{t("Hapus")}</button>
              </div>
            ))}
            <div className="row">
              <label>{t("Jadwal")}
                <input value={cronSchedule} placeholder="*/15 * * * *" maxLength={100} onChange={(event) => setCronSchedule(event.target.value)} />
              </label>
              <label>{t("Perintah")}
                <input value={cronCommand} placeholder={t("php /data/www/artisan schedule:run")} maxLength={500} onChange={(event) => setCronCommand(event.target.value)} />
              </label>
              <button type="button" disabled={!cronSchedule.trim() || !cronCommand.trim() || cronJobs.length >= 20} onClick={() => {
                setCronJobs([...cronJobs, { schedule: cronSchedule.trim(), command: cronCommand.trim(), enabled: true }]);
                setCronSchedule("");
                setCronCommand("");
              }}>{t("Tambah pekerjaan")}</button>
            </div>
            <button type="button" className="primary" onClick={saveCron}>{t("Simpan cron")}</button>
          </>
        )}
        {tab === 7 && (
          <>
            <h3>{t("Perlindungan folder")}</h3>
            <p>{t("Minta nama pengguna dan kata sandi sebelum mengakses folder atau seluruh situs. Dirender pada frontend Nginx dan OpenLiteSpeed; situs staging belum mendukung.")}</p>
            {!protectPaths.length && <p>{t("Belum ada folder terlindungi.")}</p>}
            {protectPaths.map((item) => (
              <div className="row" key={item}>
                <span><b>{item}</b></span>
                <button type="button" onClick={() => setProtectPaths(protectPaths.filter((path) => path !== item))}>{t("Hapus")}</button>
              </div>
            ))}
            <form onSubmit={(event) => {
              event.preventDefault();
              const value = protectPath.trim();
              if (!value) return;
              setProtectPaths((current) => current.includes(value) ? current : [...current, value]);
              setProtectPath("");
            }}>
              <label>{t("Jalur folder")}
                <input value={protectPath} placeholder={t("/anggota")} maxLength={200} onChange={(event) => setProtectPath(event.target.value)} />
              </label>
              <button type="submit" disabled={!protectPath.trim()}>{t("Tambah folder")}</button>
            </form>
            <h4>{t("Pengguna perlindungan folder")}</h4>
            {!protectUsers.length && <p>{t("Belum ada pengguna.")}</p>}
            {protectUsers.map((user, index) => (
              <div className="fileline" key={user.name}>
                <span><b>{user.name}</b> {user.existing ? t("(kata sandi tersimpan)") : t("(baru)")}</span>
                <label>{user.existing ? t("Kata sandi baru (opsional)") : t("Kata sandi")}
                  <input type="password" autoComplete="new-password" maxLength={128} value={user.password} placeholder={user.existing ? t("Kosongkan untuk mempertahankan") : ""} onChange={(event) => setProtectUsers(protectUsers.map((item, i) => i === index ? { ...item, password: event.target.value } : item))} />
                </label>
                <button type="button" onClick={() => setProtectUsers(protectUsers.filter((_, i) => i !== index))}>{t("Hapus")}</button>
              </div>
            ))}
            <form onSubmit={(event) => {
              event.preventDefault();
              const name = protectUser.trim();
              if (!name || !protectPassword || protectUsers.some((user) => user.name === name)) return;
              setProtectUsers([...protectUsers, { name, password: protectPassword, existing: false }]);
              setProtectUser("");
              setProtectPassword("");
            }}>
              <label>{t("Nama pengguna")}
                <input value={protectUser} maxLength={32} placeholder={t("anggota")} onChange={(event) => setProtectUser(event.target.value)} />
              </label>
              <label>{t("Kata sandi")}
                <input type="password" autoComplete="new-password" placeholder={t("Minimal 12 karakter")} maxLength={128} value={protectPassword} onChange={(event) => setProtectPassword(event.target.value)} />
              </label>
              <button type="submit" disabled={!protectUser.trim() || !protectPassword || protectUsers.some((user) => user.name === protectUser.trim())}>{t("Tambah pengguna")}</button>
            </form>
            <button type="button" className="primary" disabled={protectUsers.some((user) => !user.existing && !user.password)} onClick={saveProtect}>{t("Simpan perlindungan folder")}</button>
            <h3>{t("Blokir alamat IP")}</h3>
            <p>{t("Tolak akses ke situs dari alamat IP atau rentang CIDR (IPv4/IPv6). Maksimal 50 aturan dan dirender pada frontend Nginx dan OpenLiteSpeed.")}</p>
            {!blockedIps.length && <p>{t("Belum ada alamat IP yang diblokir.")}</p>}
            {blockedIps.map((item) => (
              <div className="row" key={item}>
                <span><b>{item}</b></span>
                <button type="button" onClick={() => saveIps(blockedIps.filter((ip) => ip !== item))}>{t("Hapus")}</button>
              </div>
            ))}
            <label>{t("Alamat IP atau CIDR")}
              <input value={blockIp} placeholder="203.0.113.10" maxLength={64} onChange={(event) => setBlockIp(event.target.value)} />
            </label>
            <button type="button" disabled={!blockIp.trim()} onClick={() => saveIps([...blockedIps, blockIp.trim()])}>{t("Tambahkan blokir")}</button>
          </>
        )}
        {tab === 8 && (
          <>
            <h3>{t("Log situs")}</h3>
            <p>{t("Tampilkan bagian akhir log akses, log error Nginx, atau log error PHP situs. Setiap tampilan dibatasi 64 KiB terakhir. Log akses dan error Nginx diputar otomatis pada 5 MiB dengan empat arsip terkompresi.")}</p>
            <div className="row">
              <label>{t("Jenis log")}
                <select aria-label={t("Jenis log")} value={logKind} onChange={(event) => { void action(() => loadLog(event.target.value as LogKind)); }}>
                  <option value="access">{t("Log akses")}</option>
                  <option value="error">{t("Log error Nginx")}</option>
                  <option value="php">{t("Log error PHP")}</option>
                </select>
              </label>
              <button type="button" onClick={() => { void action(() => loadLog(logKind)); }}>{t("Muat ulang log")}</button>
              <button type="button" disabled={!logData} onClick={downloadLog}>{t("Unduh log")}</button>
            </div>
            {logData && (
              <>
                <p>{t("Ukuran berkas:")} {logData.size} {t("B")} · {logData.truncated ? t("Menampilkan bagian akhir log (maksimal 64 KiB).") : t("Seluruh berkas ditampilkan.")}</p>
                {logData.summary && <>
                  <p>{t("Ringkasan log akses tersimpan:")} {logData.summary.requests} · {(logData.summary.bytes / 1048576).toFixed(2)} {t("MiB ·")} {logData.summary.errors} {t("error 4xx/5xx")}{logData.summary.truncated ? " · " + t("dibatasi") : ""}</p>
                  <p>{t("Ringkasan dihitung dari log akses yang masih tersimpan, bukan tagihan bandwidth.")}</p>
                </>}
                <pre className="log-view">{logData.text || t("Belum ada isi log.")}</pre>
              </>
            )}
          </>
        )}
        {tab === 9 && (
          <>
            <h3>{t("Konfigurasi PHP")}</h3>
            <p>{t("Nilai diterapkan ke pool PHP-FPM situs. Menyimpan memulai ulang layanan atau container situs sesaat; versi 8.2, 8.3, 8.4, dan 8.5 dapat dipilih.")}</p>
            <div className="row">
              <label>{t("Versi PHP")}
                <select aria-label={t("Versi PHP")} value={phpVersion} onChange={(event) => setPhpVersion(event.target.value)}>
                  {phpVersions.map((version) => (
                    <option key={version} value={version}>{version}</option>
                  ))}
                </select>
              </label>
              <label>{t("memory_limit (MiB)")}
                <input type="number" min={32} max={1024} value={phpMemory} placeholder="64" onChange={(event) => setPhpMemory(Number(event.target.value))} />
              </label>
              <label>{t("upload_max_filesize (MiB)")}
                <input type="number" min={1} max={512} value={phpUpload} placeholder="8" onChange={(event) => setPhpUpload(Number(event.target.value))} />
              </label>
              <label>{t("post_max_size (MiB)")}
                <input type="number" min={1} max={512} value={phpPost} placeholder="8" onChange={(event) => setPhpPost(Number(event.target.value))} />
              </label>
              <label>{t("max_execution_time (detik)")}
                <input type="number" min={10} max={300} value={phpMax} placeholder="30" onChange={(event) => setPhpMax(Number(event.target.value))} />
              </label>
            </div>
            <p>{t("post_max_size harus sama atau lebih besar dari upload_max_filesize.")}</p>
            <button type="button" className="primary" onClick={savePhp}>{t("Simpan konfigurasi PHP")}</button>
          </>
        )}
        {tab === 10 && (
          <>
            <h3>{t("Akun SFTP")}</h3>
            <p>{t("Akun SFTP tambahan memakai UID situs yang sama, dibatasi chroot ke folder situs, dan hanya dapat memakai SFTP tanpa shell. Layanan OpenSSH SFTP lokal harus aktif; maksimal 5 akun per situs. Kata sandi minimal 12 karakter dan tidak ditampilkan setelah disimpan. Kunci publik SSH dapat ditambahkan ke akun untuk masuk tanpa sandi; akun dapat dibuat atau diubah menjadi tanpa sandi bila memiliki kunci SSH. Akun hanya baca dapat membaca dan mengunduh berkas, tetapi tidak dapat mengunggah, mengubah, menghapus, atau mengganti nama.")}</p>
            <div className="row between">
              <p>{t("Kunci host SSH SFTP:")} {sftpHostKey ? <><code>{sftpHostKey.type}</code> · <code>{sftpHostKey.fingerprint}</code></> : t("Belum tersedia.")}</p>
              {admin && <button type="button" onClick={rotateSftpHostKey} disabled={busy}>{t("Rotasi kunci host")}</button>}
            </div>
            {sftpAccounts === null && <p>{t("Memuat akun SFTP…")}</p>}
            {sftpAccounts && !sftpAccounts.length && <p>{t("Belum ada akun SFTP tambahan.")}</p>}
            {(sftpAccounts ?? []).map((account) => (
              <div className="fileline" key={account.username}>
                <span><b>{account.username}</b> · {t("Hanya SFTP")}{!account.password ? " · " + t("Tanpa sandi") : ""}{account.read_only ? " · " + t("Hanya baca") : ""}</span>
                <button type="button" aria-label={t("Edit ") + account.username} onClick={() => { setSftpEditing(account.suffix); setSftpSuffix(account.suffix); setSftpPassword(""); setSftpKey(""); setSftpKeyOnly(false); setSftpPasswordDisabled(!account.password); setSftpReadOnly(account.read_only); fail(""); notify(""); }}>{t("Edit")}</button>
                <button type="button" className="danger" aria-label={t("Hapus ") + account.username} onClick={() => deleteSftp(account)}>{t("Hapus")}</button>
              </div>
            ))}
            <form onSubmit={(event) => { event.preventDefault(); saveSftp(); }}>
              <h4>{sftpEditing ? t("Edit akun SFTP") : t("Tambah akun SFTP")}</h4>
              <p>{t("Nama pengguna:")} <code>{"hs_" + site.id + "_" + (sftpSuffix || "…")}</code></p>
              <label>{t("Akhiran akun SFTP")}<input value={sftpSuffix} placeholder={t("contoh: app")} readOnly={!!sftpEditing} required pattern="[a-z][a-z0-9_]{0,11}" maxLength={12} onChange={(event) => { setSftpSuffix(event.target.value); fail(""); notify(""); }} /></label>
              <p>{t("1–12 huruf kecil, angka atau garis bawah; diawali huruf.")}</p>
              <label>
                <input type="checkbox" checked={sftpEditing ? sftpPasswordDisabled : sftpKeyOnly} disabled={!!sftpEditing && !editingSftp?.keys.length} onChange={(event) => {
                  if (sftpEditing) {
                    setSftpPasswordDisabled(event.target.checked);
                    if (event.target.checked) setSftpPassword("");
                  } else {
                    setSftpKeyOnly(event.target.checked);
                    if (event.target.checked) setSftpPassword("");
                  }
                }} /> {sftpEditing ? t("Nonaktifkan autentikasi kata sandi (wajib memiliki kunci SSH)") : t("Buat akun tanpa kata sandi (gunakan kunci SSH)")}
              </label>
              <label>
                <input type="checkbox" checked={sftpReadOnly} onChange={(event) => setSftpReadOnly(event.target.checked)} /> {t("Akun hanya baca (tanpa unggah, ubah, hapus, atau ganti nama)")}
              </label>
              {sftpPasswordVisible && <>
                <label>{sftpEditing ? t("Kata sandi baru (opsional)") : t("Kata sandi")}<input type="password" autoComplete="new-password" placeholder={t("Minimal 12 karakter")} required={sftpPasswordRequired} minLength={12} maxLength={128} value={sftpPassword} onChange={(event) => setSftpPassword(event.target.value)} /></label>
                <p>{t("Minimal 12 karakter. Kosongkan saat mengedit untuk mempertahankan kata sandi.")}</p>
              </>}
              {!sftpEditing && sftpKeyOnly && (
                <>
                  <label>{t("Kunci publik SSH")}<textarea rows={3} maxLength={4096} placeholder={t("ssh-ed25519 AAAA...")} required value={sftpKey} onChange={(event) => setSftpKey(event.target.value)} /></label>
                  <p>{t("Tempel satu kunci publik OpenSSH untuk akun baru tanpa sandi.")}</p>
                </>
              )}
              {sftpEditing && (
                <>
                  <h4>{t("Kunci publik SSH")}</h4>
                  <p>{t("Tempel satu kunci publik OpenSSH untuk akun SFTP ini agar dapat masuk tanpa sandi. Maksimal 5 kunci per akun; kunci publik tidak bersifat rahasia.")}</p>
                  {!editingSftp?.keys.length && <p>{t("Belum ada kunci SSH.")}</p>}
                  {(editingSftp?.keys ?? []).map((key) => (
                    <div className="fileline" key={key.fingerprint}>
                      <span><code>{key.type}</code>{key.comment ? " · " + key.comment : ""} · <code>{key.fingerprint}</code></span>
                      <button type="button" className="danger" aria-label={t("Hapus kunci SSH") + " " + key.fingerprint} onClick={() => deleteSftpKey(key.fingerprint)}>{t("Hapus")}</button>
                    </div>
                  ))}
                  <label>{t("Kunci publik SSH")}<textarea rows={3} maxLength={4096} placeholder={t("ssh-ed25519 AAAA...")} value={sftpKey} onChange={(event) => setSftpKey(event.target.value)} /></label>
                  <button type="button" onClick={addSftpKey} disabled={busy || !sftpKey.trim()}>{t("Tambah kunci SSH")}</button>
                </>
              )}
              <div className="row">
                {sftpEditing && <button type="button" onClick={resetSftpForm}>{t("Batal")}</button>}
                <button type="submit" className="primary" disabled={sftpSubmitDisabled}>{sftpEditing ? t("Simpan perubahan") : t("Tambah akun SFTP")}</button>
              </div>
            </form>
          </>
        )}
        {tab === 11 && (
          <>
            <h3>{t("Routing PHP")}</h3>
            <p>{t("Fallback dipakai bila berkas atau folder yang diminta tidak ditemukan di folder www. Berkas yang ada tetap dilayani langsung: skrip PHP dijalankan dan berkas statis dikirim apa adanya. Isi 404 untuk menonaktifkan fallback, atau jalur relatif .php seperti public/index.php.")}</p>
            <label>{t("Fallback routing")}<input value={fallback} placeholder={t("index.php atau 404")} maxLength={200} onChange={(event) => setFallback(event.target.value)} /></label>
            <button type="button" className="primary" onClick={saveRouting} disabled={busy}>{t("Simpan fallback")}</button>
            <h3>{t("Scan jenis aplikasi")}</h3>
            <p>{t("Scan hanya membaca nama dan metadata berkas di folder www; tidak menjalankan kode dan tidak mengubah berkas. Hasil deteksi bersifat informasi.")}</p>
            <button type="button" onClick={scanApp} disabled={busy}>{t("Scan jenis aplikasi")}</button>
            {appScan && (
              <div>
                <h4>{t("Jenis terdeteksi:")}</h4>
                {appScan.findings.map((finding) => (
                  <div className="fileline" key={finding.id}>
                    <span>
                      <b>{t(finding.label)}</b>
                      {finding.version ? ` · ${t("Versi:")} ${finding.version}` : ""}
                      {finding.evidence.length > 0 ? ` · ${t("Bukti:")} ${finding.evidence.join(", ")}` : ""}
                    </span>
                  </div>
                ))}
                <p><small>{t("Dipindai {scanned} entri; dilewati {skipped}.", { scanned: appScan.scanned, skipped: appScan.skipped })}{appScan.truncated ? " " + t("Hasil dipotong karena batas scan.") : ""}</small></p>
              </div>
            )}
          </>
        )}
      </fieldset>
      </div>
      </div>
    </section>
  );
}
