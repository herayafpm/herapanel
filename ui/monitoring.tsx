import { t, stamp } from "./i18n";
import { Icon } from "./icons";
import React, { useEffect, useState } from "react";
import { segments, siteStatus } from "./monitoringLogic";
import type { AlertRow, BackupControl, BackupStatus, Metric, Metrics, MonitorReply, Point, SiteStatus } from "./monitoringLogic";
export type { MonitorReply } from "./monitoringLogic";

const names: Record<string, [string, string]> = {
  cpu_pct: ["CPU", "%"], mem_avail_pct: ["RAM tersedia", "%"], mem_psi: ["Tekanan memori", "%"],
  swap_used_pct: ["Swap terpakai", "%"], disk_used_pct: ["Disk terpakai", "%"], inode_used_pct: ["Inode terpakai", "%"],
  net_rx_kbps: ["Jaringan masuk", "kbps"], net_tx_kbps: ["Jaringan keluar", "kbps"],
  mem_mib: ["Memori", "MiB"], pids: ["Proses", ""], http_up: ["HTTP lokal", ""], http_ms: ["Waktu respons", "ms"],
  volume_used_pct: ["Volume terpakai", "%"], volume_inode_pct: ["Inode volume terpakai", "%"],
  volume_used_mib: ["Volume terpakai", "MiB"], volume_total_mib: ["Kapasitas filesystem", "MiB"],
};
const clock = (ts: number) => stamp(ts * 1000);
const number = (value: number) => (Math.abs(value) >= 100 ? value.toFixed(0) : value.toFixed(1));
const alertNames: Record<string, string> = { volume: "Volume situs", volume_inode: "Inode volume situs", backup: "Backup state panel" };

function show(metric: string, entry?: Metric) {
  if (!entry) return t("Belum tersedia");
  const text = metric === "http_up" ? (entry.v ? t("Merespons") : t("Gagal")) : `${number(entry.v)} ${names[metric]?.[1] ?? ""}`.trim();
  return entry.stale ? t("Kedaluwarsa (terakhir {value}, {time})", { value: text, time: clock(entry.ts) }) : text;
}

function Chart({ metric, points, gap }: { metric: string; points: Point[]; gap: number }) {
  const [label, unit] = names[metric] ?? [metric, ""];
  const width = 300, height = 70;
  const times = points.map((p) => p[0]);
  const from = Math.min(...times), to = Math.max(...times, from + 1);
  const top = Math.max(...points.map((p) => p[2]), 1);
  const x = (t: number) => ((t - from) / (to - from)) * width;
  const y = (v: number) => height - (v / top) * (height - 4) - 2;
  return (
    <figure style={{ margin: 0 }}>
      <figcaption><b>{t(label)}</b> <small>{t("puncak")} {number(top)} {unit}</small></figcaption>
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={t("{label}, rata-rata dan puncak, {count} sampel", { label, count: points.length })} style={{ width: "100%", height: 70, border: "1px solid var(--line)", borderRadius: 8 }}>
        {segments(points, gap).map((run, i) => run.length === 1
          ? <circle key={i} cx={x(run[0][0])} cy={y(run[0][1])} r="2" fill="currentColor" />
          : <g key={i}>
              <polyline fill="none" stroke="currentColor" strokeOpacity=".35" strokeDasharray="3 2" points={run.map((p) => `${x(p[0])},${y(p[2])}`).join(" ")} />
              <polyline fill="none" stroke="currentColor" strokeWidth="1.5" points={run.map((p) => `${x(p[0])},${y(p[1])}`).join(" ")} />
            </g>)}
      </svg>
      <small>{clock(from)} – {clock(to)}</small>
    </figure>
  );
}

function BackupStatusPanel({ backup, now, controlData, control, onDone }: { backup: BackupStatus; now: number; controlData?: BackupControl | null; control?: (body: object) => Promise<unknown>; onDone?: () => void }) {
  const [at, setAt] = useState("02:30");
  const [delay, setDelay] = useState(5);
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const schedule = controlData?.schedule;
  useEffect(() => {
    if (schedule) {
      setAt(schedule.at);
      setDelay(schedule.delay_minutes);
    }
  }, [schedule?.at, schedule?.delay_minutes]);
  if (backup.available === false) {
    return <section aria-label={t("Backup state panel")}><h3>{t("Backup state panel")}</h3><p role="alert">{t("Status backup state panel belum tersedia.")}</p></section>;
  }
  const failed = backup.ok !== true;
  const stale = backup.stale === true;
  const pending = controlData?.request?.state === "queued" || controlData?.request?.state === "running";
  async function submit(body: object, label: string) {
    if (!control) return;
    setBusy(label);
    setMessage("");
    setError("");
    try {
      await control(body);
      setMessage(t("Permintaan dikirim."));
      onDone?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : t("Permintaan gagal."));
    } finally {
      setBusy("");
    }
  }
  return (
    <section aria-label={t("Backup state panel")}>
      <h3>{t("Backup state panel")}</h3>
      {failed
        ? <p role="alert">{t("Backup state panel terakhir gagal: {error}", { error: backup.error ?? t("tanpa keterangan") })}</p>
        : stale
          ? <p role="alert">{t("Kedaluwarsa: backup state panel terakhir berhasil {time}, lebih dari 26 jam lalu.", { time: clock(backup.last_success ?? now) })}</p>
          : <p>{t("Backup state panel terakhir berhasil {time}.", { time: clock(backup.last_success ?? now) })}</p>}
      {failed && backup.last_success ? <p>{t("Backup sukses terakhir {time}.", { time: clock(backup.last_success) })}</p> : null}
      {!failed && !stale && backup.snapshot ? <p><small>{t("Snapshot")} {backup.snapshot.slice(0, 12)}</small></p> : null}
      <p>{backup.offsite?.configured
        ? backup.offsite.ok
          ? t("Salinan offsite berhasil {time}.", { time: clock(backup.offsite.last_success ?? backup.last_attempt ?? now) })
          : t("Salinan offsite gagal: {error}", { error: backup.offsite.error ?? t("tanpa keterangan") })
        : t("Salinan offsite belum dikonfigurasi.")}</p>
      {control && <div style={{ marginTop: 8 }}>
        <p><b>{t("Jadwal backup")}:</b> {schedule ? t("Jadwal: {at} UTC, delay acak {delay} menit", { at: schedule.at, delay: schedule.delay_minutes }) : t("Belum tersedia")}</p>
        {controlData?.request?.message && <p role="status">{t("Permintaan terakhir")}: {controlData.request.message}</p>}
        {message && <p role="status">{message}</p>}
        {error && <p role="alert">{error}</p>}
        <div className="row" style={{ flexWrap: "wrap", gap: 8, alignItems: "end" }}>
          <button type="button" disabled={!!busy || pending} onClick={() => void submit({ action: "trigger" }, "trigger")}>{t("Jalankan backup sekarang")}</button>
          <label>{t("Jadwal harian (UTC)")}{" "}<input type="time" value={at} disabled={!!busy} onChange={(e) => setAt(e.target.value)} /></label>
          <label>{t("Delay acak (menit)")}{" "}<input type="number" min={0} max={60} value={delay} disabled={!!busy} onChange={(e) => setDelay(Math.max(0, Math.min(60, Number(e.target.value) || 0)))} /></label>
          <button type="button" disabled={!!busy || pending || !/^\d{2}:\d{2}$/.test(at)} onClick={() => void submit({ action: "schedule", at, delay_minutes: delay }, "schedule")}>{t("Simpan jadwal")}</button>
          <button type="button" disabled={!!busy || pending} onClick={() => void submit({ action: "reset" }, "reset")}>{t("Reset jadwal")}</button>
        </div>
      </div>}
    </section>
  );
}

export function Monitoring({ close, load, control }: { close: () => void; load: (query: string) => Promise<MonitorReply | null>; control?: (body: object) => Promise<unknown> }) {
  const [data, setData] = useState<MonitorReply>();
  const [error, fail] = useState("");
  const [scope, pick] = useState<string>();
  const [range, setRange] = useState<"day" | "month">("day");
  const [revision, setRevision] = useState(0);
  const query = scope ? `?scope=${encodeURIComponent(scope)}&range=${range}` : "";

  useEffect(() => {
    let active = true;
    async function refresh() {
      try {
        const reply = await load(query);
        if (!active) return;
        if (!reply) throw Error(t("Sesi panel berakhir."));
        setData(reply);
        fail("");
      } catch (e) {
        if (active) fail(e instanceof Error ? e.message : t("Gagal memuat monitoring."));
      }
    }
    void refresh();
    const timer = setInterval(refresh, 10000);   // one poll while this dialog is open
    return () => { active = false; clearInterval(timer); };
  }, [query, revision]);

  const open = data?.alerts.filter((a) => a.resolved === null) ?? [];
  const collector = data?.collector;
  return (
    <section className="ops workspace-card" aria-label={t("Monitoring")}>
      <div className="row between">
        <h2><span className="title-icon"><Icon name="monitor" /></span><span>{t("Monitoring")}</span></h2>
        <button onClick={close}>{t("Kembali")}</button>
      </div>
      {error && <p role="alert">{t(error)}</p>}
      {!data && !error && <p role="status">{t("Memuat monitoring…")}</p>}
      {data && collector && (
        <>
          <p role="status">
            {collector.state === "ok" && t("✓ Pengumpul aktif. Sampel terakhir {time}.", { time: clock(collector.last!) })}
            {collector.state === "stale" && t("◌ Kedaluwarsa: pengumpul berhenti. Sampel terakhir {time}. Nilai di bawah bukan kondisi saat ini.", { time: clock(collector.last!) })}
            {collector.state === "missing" && t("? Belum tersedia: pengumpul belum berjalan atau belum menulis data.")}
            {collector.historyPaused && t(" Riwayat dijeda karena anggaran disk habis. Peringatan tetap berjalan.")}
          </p>
          {data.backup && <BackupStatusPanel backup={data.backup} now={data.now} controlData={data.backup_control} control={control} onDone={() => setRevision((value) => value + 1)} />}
          <h3>{t("Peringatan aktif")}</h3>
          {open.length === 0 ? <p>{t("Tidak ada peringatan aktif.")}</p> : (
            <ul>{open.map((a) => (
              <li key={`${a.scope}-${a.kind}`}>⚠ <b>{a.domain ?? t("Server")}</b> · {t(alertNames[a.kind] ?? a.kind)} {t("· sejak")} {clock(a.opened)}. {a.detail}</li>
            ))}</ul>
          )}
          {data.server && (
            <>
              <h3>{t("Server")}</h3>
              <dl style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(180px,1fr))", gap: "8px 16px", margin: 0 }}>{Object.entries(data.server).sort().map(([metric, entry]) => (
                <div key={metric}><dt>{t(names[metric]?.[0] ?? metric)}</dt><dd style={{ margin: 0 }}><b>{show(metric, entry)}</b></dd></div>
              ))}</dl>
              <button aria-pressed={scope === "server"} onClick={() => pick(scope === "server" ? undefined : "server")}>{t("Grafik server")}</button>
            </>
          )}
          <h3>{t("Situs")}</h3>
          {data.totals && data.sites.length > 1 && (
            <p>{t("Total situs: CPU")} {number(data.totals.cpu_pct)}{t("% dari satu inti, memori")} {number(data.totals.mem_mib)} {t("MiB.")}</p>
          )}
          {data.sites.length === 0 ? <p>{t("Belum ada situs yang diukur.")}</p> : (
            <div className="table-scroll"><table>
              <thead><tr><th>{t("Situs")}</th><th>{t("Status")}</th><th>{t("CPU (batas)")}</th><th>{t("Memori (batas)")}</th><th>{t("Proses (batas)")}</th><th>{t("Volume terpakai")}</th><th>{t("Inode volume terpakai")}</th><th>{t("HTTP")}</th><th></th></tr></thead>
              <tbody>{data.sites.map((site) => (
                <tr key={site.id}>
                  <td>{site.domain}</td>
                  <td>{t(siteStatus(site, data.alerts, collector))}</td>
                  <td>{show("cpu_pct", site.metrics.cpu_pct)} ({site.cpu}%)</td>
                  <td>{show("mem_mib", site.metrics.mem_mib)} ({site.ram} {t("MiB)")}</td>
                  <td>{show("pids", site.metrics.pids)} ({site.tasks})</td>
                  <td>{show("volume_used_pct", site.metrics.volume_used_pct)}{site.metrics.volume_used_mib && site.metrics.volume_total_mib && !site.metrics.volume_used_mib.stale && !site.metrics.volume_total_mib.stale ? t(" ({used} / {total} MiB)", { used: number(site.metrics.volume_used_mib.v), total: number(site.metrics.volume_total_mib.v) }) : ""}</td>
                  <td>{show("volume_inode_pct", site.metrics.volume_inode_pct)}</td>
                  <td>{show("http_up", site.metrics.http_up)}{site.metrics.http_ms && !site.metrics.http_ms.stale ? `, ${number(site.metrics.http_ms.v)} ms` : ""}</td>
                  <td><button aria-pressed={scope === `site:${site.id}`} onClick={() => pick(scope === `site:${site.id}` ? undefined : `site:${site.id}`)}>{t("Grafik")}</button></td>
                </tr>
              ))}</tbody>
            </table></div>
          )}
          {scope && data.series && (
            <section>
              <div className="row between">
                <h3>{t("Grafik")} {scope === "server" ? "server" : data.sites.find((s) => `site:${s.id}` === scope)?.domain}</h3>
                <span>
                  <button aria-pressed={range === "day"} onClick={() => setRange("day")}>{t("24 jam")}</button>{" "}
                  <button aria-pressed={range === "month"} onClick={() => setRange("month")}>{t("30 hari")}</button>
                </span>
              </div>
              {data.series.since && <p><small>{t("Riwayat tersedia sejak")} {clock(data.series.since)}{t(". Garis tebal rata-rata, garis putus-putus puncak. Celah berarti tidak ada sampel.")}</small></p>}
              {Object.keys(data.series.metrics).length === 0
                ? <p>{t("Belum ada riwayat pada rentang ini.")}</p>
                : <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(260px,1fr))", gap: 12 }}>
                    {Object.entries(data.series.metrics).map(([metric, points]) => (
                      <Chart key={metric} metric={metric} points={points} gap={data.series!.range === "day" ? 180 : 10800} />
                    ))}
                  </div>}
            </section>
          )}
        </>
      )}
    </section>
  );
}
