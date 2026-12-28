export type Metric = { v: number; ts: number; stale: boolean };
export type Metrics = Record<string, Metric>;
export type SiteStatus = { id: number; domain: string; state: string; stopped: number; cpu: number; ram: number; tasks: number; metrics: Metrics };
export type AlertRow = { scope: string; domain: string | null; kind: string; opened: number; updated: number; resolved: number | null; detail: string };
export type Point = [number, number, number];
export type BackupStatus = {
  available?: boolean;
  ok?: boolean;
  last_attempt?: number | null;
  last_success?: number | null;
  stale?: boolean;
  error?: string | null;
  snapshot?: string | null;
  hostname?: string | null;
  offsite?: { configured: boolean; ok: boolean | null; last_success: number | null; error: string | null };
};
export type BackupControlRequest = {
  action: "trigger" | "schedule" | "reset";
  state: "queued" | "running" | "done" | "error";
  at?: string | null;
  delay_minutes?: number | null;
  message?: string;
  created?: number;
  updated?: number;
};
export type BackupControl = {
  schedule?: { at: string; delay_minutes: number };
  request?: BackupControlRequest | null;
};
export type NotifyAction = {
  state: "queued" | "running" | "done" | "error";
  result: unknown;
  created?: number;
  updated?: number;
};
export type NotifyEmail = {
  host: string; port: number; ssl: boolean; starttls: boolean;
  username: string; password_set: boolean; from: string; to: string;
};
export type NotifyConfig = {
  configured: boolean; enabled: boolean; notify_resolved: boolean;
  webhook_url: string; webhook_secret_set: boolean;
  telegram_token_set: boolean; telegram_chat: string;
  email: NotifyEmail;
  applied: boolean; sync_error: boolean; message: string; updated: number;
  action?: NotifyAction | null;
};
export type MonitorReply = {
  now: number;
  collector: { state: "ok" | "stale" | "missing"; last: number | null; historyPaused?: boolean };
  server: Metrics | null;
  sites: SiteStatus[];
  totals: { cpu_pct: number; mem_mib: number } | null;
  alerts: AlertRow[];
  backup?: BackupStatus | null;
  backup_control?: BackupControl | null;
  notify?: NotifyConfig | null;
  series?: { range: "day" | "month"; since: number | null; metrics: Record<string, Point[]> };
};

/** Complete notification channels in words; secrets are never part of this view. */
export function configuredChannels(config: NotifyConfig): string[] {
  const out: string[] = [];
  if (config.webhook_url) out.push("Webhook");
  if (config.telegram_token_set && config.telegram_chat) out.push("Telegram");
  if (config.email.host && config.email.from && config.email.to) out.push("Email");
  return out;
}


/** Status in words and a symbol, never colour alone. */
export function siteStatus(site: SiteStatus, alerts: AlertRow[], collector: MonitorReply["collector"]) {
  if (site.stopped) return "⏸ Dihentikan";
  if (site.state !== "ready") return "… Belum siap";
  if (alerts.some((a) => a.scope === `site:${site.id}` && a.resolved === null)) return "⚠ Peringatan";
  const live = Object.values(site.metrics);
  if (collector.state !== "ok" || (live.length > 0 && live.some((m) => m.stale))) return "◌ Kedaluwarsa";
  if (live.length === 0) return "? Belum tersedia";
  return "✓ Sehat";
}

/** Break the line where samples are missing: a gap is not zero. */
export function segments(points: Point[], gap: number): Point[][] {
  const out: Point[][] = [];
  for (const point of points) {
    const last = out[out.length - 1];
    if (last && point[0] - last[last.length - 1][0] <= gap) last.push(point);
    else out.push([point]);
  }
  return out;
}

