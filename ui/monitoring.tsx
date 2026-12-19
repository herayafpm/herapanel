import React, { useEffect, useRef, useState } from "react";
import { segments, siteStatus } from "./monitoringLogic";
import type { AlertRow, Metric, Metrics, MonitorReply, Point, SiteStatus } from "./monitoringLogic";
export type { MonitorReply } from "./monitoringLogic";

const names: Record<string, [string, string]> = {
  cpu_pct: ["CPU", "%"], mem_avail_pct: ["RAM tersedia", "%"], mem_psi: ["Tekanan memori", "%"],
  swap_used_pct: ["Swap terpakai", "%"], disk_used_pct: ["Disk terpakai", "%"], inode_used_pct: ["Inode terpakai", "%"],
  net_rx_kbps: ["Jaringan masuk", "kbps"], net_tx_kbps: ["Jaringan keluar", "kbps"],
  mem_mib: ["Memori", "MiB"], pids: ["Proses", ""], http_up: ["HTTP lokal", ""], http_ms: ["Waktu respons", "ms"],
};
const clock = (ts: number) => new Date(ts * 1000).toLocaleString("id-ID");
const number = (value: number) => (Math.abs(value) >= 100 ? value.toFixed(0) : value.toFixed(1));

function show(metric: string, entry?: Metric) {
  if (!entry) return "Belum tersedia";
  const text = metric === "http_up" ? (entry.v ? "Merespons" : "Gagal") : `${number(entry.v)} ${names[metric]?.[1] ?? ""}`.trim();
  return entry.stale ? `Kedaluwarsa (terakhir ${text}, ${clock(entry.ts)})` : text;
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
      <figcaption><b>{label}</b> <small>puncak {number(top)} {unit}</small></figcaption>
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${label}, rata-rata dan puncak, ${points.length} sampel`} style={{ width: "100%", height: 70, border: "1px solid var(--line)", borderRadius: 8 }}>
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

export function Monitoring({ close, load }: { close: () => void; load: (query: string) => Promise<MonitorReply | null> }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [data, setData] = useState<MonitorReply>();
  const [error, fail] = useState("");
  const [scope, pick] = useState<string>();
  const [range, setRange] = useState<"day" | "month">("day");
  const query = scope ? `?scope=${encodeURIComponent(scope)}&range=${range}` : "";

  useEffect(() => { dialog.current?.showModal(); }, []);
  useEffect(() => {
    let active = true;
    async function refresh() {
      try {
        const reply = await load(query);
        if (!active) return;
        if (!reply) throw Error("Sesi panel berakhir.");
        setData(reply);
        fail("");
      } catch (e) {
        if (active) fail(e instanceof Error ? e.message : "Gagal memuat monitoring.");
      }
    }
    void refresh();
    const timer = setInterval(refresh, 10000);   // one poll while this dialog is open
    return () => { active = false; clearInterval(timer); };
  }, [query]);

  const open = data?.alerts.filter((a) => a.resolved === null) ?? [];
  const collector = data?.collector;
  return (
    <dialog ref={dialog} className="ops" onCancel={(event) => { event.preventDefault(); close(); }}>
      <div className="row between">
        <h2>Monitoring</h2>
        <button onClick={close}>Tutup</button>
      </div>
      {error && <p role="alert">{error}</p>}
      {!data && !error && <p role="status">Memuat monitoring…</p>}
      {data && collector && (
        <>
          <p role="status">
            {collector.state === "ok" && `✓ Pengumpul aktif. Sampel terakhir ${clock(collector.last!)}.`}
            {collector.state === "stale" && `◌ Kedaluwarsa: pengumpul berhenti. Sampel terakhir ${clock(collector.last!)}. Nilai di bawah bukan kondisi saat ini.`}
            {collector.state === "missing" && "? Belum tersedia: pengumpul belum berjalan atau belum menulis data."}
            {collector.historyPaused && " Riwayat dijeda karena anggaran disk habis. Peringatan tetap berjalan."}
          </p>
          <h3>Peringatan aktif</h3>
          {open.length === 0 ? <p>Tidak ada peringatan aktif.</p> : (
            <ul>{open.map((a) => (
              <li key={`${a.scope}-${a.kind}`}>⚠ <b>{a.domain ?? "Server"}</b> · {a.kind} · sejak {clock(a.opened)}. {a.detail}</li>
            ))}</ul>
          )}
          {data.server && (
            <>
              <h3>Server</h3>
              <dl style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(180px,1fr))", gap: "8px 16px", margin: 0 }}>{Object.entries(data.server).sort().map(([metric, entry]) => (
                <div key={metric}><dt>{names[metric]?.[0] ?? metric}</dt><dd style={{ margin: 0 }}><b>{show(metric, entry)}</b></dd></div>
              ))}</dl>
              <button aria-pressed={scope === "server"} onClick={() => pick(scope === "server" ? undefined : "server")}>Grafik server</button>
            </>
          )}
          <h3>Situs</h3>
          {data.totals && data.sites.length > 1 && (
            <p>Total situs: CPU {number(data.totals.cpu_pct)}% dari satu inti, memori {number(data.totals.mem_mib)} MiB.</p>
          )}
          {data.sites.length === 0 ? <p>Belum ada situs yang diukur.</p> : (
            <table>
              <thead><tr><th>Situs</th><th>Status</th><th>CPU (batas)</th><th>Memori (batas)</th><th>Proses (batas)</th><th>HTTP</th><th></th></tr></thead>
              <tbody>{data.sites.map((site) => (
                <tr key={site.id}>
                  <td>{site.domain}</td>
                  <td>{siteStatus(site, data.alerts, collector)}</td>
                  <td>{show("cpu_pct", site.metrics.cpu_pct)} ({site.cpu}%)</td>
                  <td>{show("mem_mib", site.metrics.mem_mib)} ({site.ram} MiB)</td>
                  <td>{show("pids", site.metrics.pids)} ({site.tasks})</td>
                  <td>{show("http_up", site.metrics.http_up)}{site.metrics.http_ms && !site.metrics.http_ms.stale ? `, ${number(site.metrics.http_ms.v)} ms` : ""}</td>
                  <td><button aria-pressed={scope === `site:${site.id}`} onClick={() => pick(scope === `site:${site.id}` ? undefined : `site:${site.id}`)}>Grafik</button></td>
                </tr>
              ))}</tbody>
            </table>
          )}
          {scope && data.series && (
            <section>
              <div className="row between">
                <h3>Grafik {scope === "server" ? "server" : data.sites.find((s) => `site:${s.id}` === scope)?.domain}</h3>
                <span>
                  <button aria-pressed={range === "day"} onClick={() => setRange("day")}>24 jam</button>{" "}
                  <button aria-pressed={range === "month"} onClick={() => setRange("month")}>30 hari</button>
                </span>
              </div>
              {data.series.since && <p><small>Riwayat tersedia sejak {clock(data.series.since)}. Garis tebal rata-rata, garis putus-putus puncak. Celah berarti tidak ada sampel.</small></p>}
              {Object.keys(data.series.metrics).length === 0
                ? <p>Belum ada riwayat pada rentang ini.</p>
                : <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(260px,1fr))", gap: 12 }}>
                    {Object.entries(data.series.metrics).map(([metric, points]) => (
                      <Chart key={metric} metric={metric} points={points} gap={data.series!.range === "day" ? 180 : 10800} />
                    ))}
                  </div>}
            </section>
          )}
        </>
      )}
    </dialog>
  );
}
