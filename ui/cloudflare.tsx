import { useState } from "react";
import { t } from "./i18n";

export type DnsRecord = {
  id: string;
  type: string;
  name: string;
  content: string;
  ttl: number;
  proxied: boolean;
  priority?: number | null;
  managed: boolean;
};
type Listing = { records: DnsRecord[]; truncated: boolean; proxied: boolean };
type Form = { id?: string; type: string; name: string; content: string; priority: string; ttl: string; proxied: boolean };

const TYPES = ["A", "AAAA", "CNAME", "TXT", "MX"];

/** Admin-only: connect a site's domain to a Cloudflare zone and manage the records this panel created.
 *  The token is typed once, sent to the agent and never shown again. */
export function CloudflareDns({
  domain,
  provider,
  zone,
  proxied,
  busy,
  run,
  act,
  reload,
}: {
  domain: string;
  provider?: string;
  zone?: string;
  proxied?: boolean;
  busy: boolean;
  run: (kind: string, payload?: object) => Promise<any>;
  act: (fn: () => Promise<void>) => void;
  reload: () => Promise<void>;
}) {
  const [setup, setSetup] = useState({ zone_id: "", ipv4: "", email: "", token: "", proxied: false });
  const [listing, setListing] = useState<Listing>();
  const empty: Form = { type: "A", name: domain, content: "", priority: "10", ttl: "1", proxied: false };
  const [form, setForm] = useState<Form>(empty);
  const [note, setNote] = useState("");

  const connect = () =>
    act(async () => {
      const r = await run("dns_setup", setup);
      setSetup({ ...setup, token: "" });          // the token never stays in the page
      setNote(r.message);
      await reload();
    });
  const load = () =>
    act(async () => {
      setListing(await run("dns_list"));
    });
  const save = () =>
    act(async () => {
      const body = {
        action: form.id ? "update" : "add",
        id: form.id,
        type: form.type,
        name: form.name,
        content: form.content,
        ttl: Number(form.ttl),
        proxied: form.proxied,
        ...(form.type === "MX" ? { priority: Number(form.priority) } : {}),
      };
      const r = await run("dns_change", body);
      setListing(r);
      setNote(r.message);
      setForm(empty);
    });
  const remove = (r: DnsRecord) =>
    window.confirm(t("Hapus record {type} {name}?", { type: r.type, name: r.name })) &&
    act(async () => {
      const out = await run("dns_change", { action: "delete", id: r.id });
      setListing(out);
      setNote(out.message);
    });
  const disconnect = () =>
    window.confirm(t("Putuskan Cloudflare? Token dihapus dari server. Record DNS tidak diubah.")) &&
    act(async () => {
      const r = await run("dns_disconnect");
      setListing(undefined);
      setNote(r.message);
      await reload();
    });
  const input = (key: keyof Form, label: string, props: object = {}) => (
    <label>
      {label}{" "}
      <input
        value={String(form[key] ?? "")}
        placeholder={
          key === "name" ? t("contoh.id") :
          key === "content" ? t("203.0.113.10 atau nilai tujuan") :
          key === "priority" ? "10" :
          key === "ttl" ? "3600" : t("Masukkan nilai")
        }
        onChange={(e) => setForm({ ...form, [key]: e.target.value })}
        {...props}
      />
    </label>
  );

  if (provider && provider !== "cloudflare") return null;
  return (
    <section>
      <h4>Cloudflare</h4>
      {note && <p role="status">{t(note)}</p>}
      {provider !== "cloudflare" ? (
        <>
          <p>{t("Hubungkan zona Cloudflare. Token API cukup dengan izin DNS:Edit untuk zona ini. Token disimpan di server (root, 0600) dan tidak ditampilkan lagi.")}</p>
          <p>
            <label>{t("ID zona")} <input value={setup.zone_id} placeholder={t("ID zona Cloudflare")} maxLength={32} onChange={(e) => setSetup({ ...setup, zone_id: e.target.value.trim() })} /></label>{" "}
            <label>{t("IPv4 publik server")} <input value={setup.ipv4} placeholder="203.0.113.10" onChange={(e) => setSetup({ ...setup, ipv4: e.target.value.trim() })} /></label>
          </p>
          <p>
            <label>{t("Email ACME")} <input type="email" value={setup.email} placeholder={t("admin@contoh.id")} onChange={(e) => setSetup({ ...setup, email: e.target.value.trim() })} /></label>{" "}
            <label>{t("Token API")} <input type="password" autoComplete="off" value={setup.token} placeholder={t("Token API Cloudflare")} onChange={(e) => setSetup({ ...setup, token: e.target.value.trim() })} /></label>
          </p>
          <p>
            <label>
              <input type="checkbox" checked={setup.proxied} onChange={(e) => setSetup({ ...setup, proxied: e.target.checked })} />{" "}
              {t("Proxy Cloudflare (awan oranye). Server melihat alamat Cloudflare, bukan alamat pengunjung.")}
            </label>
          </p>
          <button disabled={busy || !setup.zone_id || !setup.token || !setup.ipv4 || !setup.email} onClick={connect}>
            {t("Hubungkan Cloudflare")}
          </button>
        </>
      ) : (
        <>
          <p>
            {t("Terhubung ke zona")} <code>{zone}</code> · {proxied ? t("Proxy aktif") : t("Hanya DNS (tanpa proxy)")}
          </p>
          <button disabled={busy} onClick={load}>{listing ? t("Muat ulang record") : t("Tampilkan record")}</button>{" "}
          <button disabled={busy} onClick={disconnect}>{t("Putuskan Cloudflare")}</button>
          {listing && (
            <>
              <div className="table-scroll">
              <table>
                <thead>
                  <tr><th>{t("Jenis")}</th><th>{t("Nama")}</th><th>{t("Isi")}</th><th>{t("Proxy")}</th><th /></tr>
                </thead>
                <tbody>
                  {listing.records.map((r) => (
                    <tr key={r.id}>
                      <td>{r.type}</td>
                      <td>{r.name}</td>
                      <td>{r.priority != null ? r.priority + " " : ""}{r.content}</td>
                      <td>{r.proxied ? t("Ya") : t("Tidak")}</td>
                      <td>
                        {r.managed ? (
                          <>
                            <button disabled={busy} onClick={() => setForm({ id: r.id, type: r.type, name: r.name, content: r.content, priority: String(r.priority ?? 10), ttl: String(r.ttl), proxied: r.proxied })}>{t("Ubah")}</button>{" "}
                            <button disabled={busy} onClick={() => remove(r)}>{t("Hapus")}</button>
                          </>
                        ) : (
                          <small>{t("Hanya baca")}</small>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
              {listing.truncated && <p role="status">{t("Hanya 100 record pertama yang ditampilkan.")}</p>}
              <p><small>{t("Record yang sudah ada di Cloudflare ditampilkan tetapi tidak bisa diubah dari sini. MX, SPF, DKIM, dan DMARC aman.")}</small></p>
              <h5>{form.id ? t("Ubah record") : t("Tambah record")}</h5>
              <p>
                <label>
                  {t("Jenis")}{" "}
                  <select value={form.type} disabled={!!form.id} onChange={(e) => setForm({ ...form, type: e.target.value, proxied: false })}>
                    {TYPES.map((x) => <option key={x}>{x}</option>)}
                  </select>
                </label>{" "}
                {input("name", t("Nama"))} {input("content", t("Isi"))}
              </p>
              <p>
                {form.type === "MX" && <>{input("priority", t("Prioritas"), { type: "number", min: 0, max: 65535 })} </>}
                {input("ttl", t("TTL (1 = otomatis)"), { type: "number", min: 1, max: 86400 })}{" "}
                {["A", "AAAA", "CNAME"].includes(form.type) && (
                  <label>
                    <input type="checkbox" checked={form.proxied} onChange={(e) => setForm({ ...form, proxied: e.target.checked })} /> {t("Proxy")}
                  </label>
                )}
              </p>
              <button disabled={busy || !form.name || !form.content} onClick={save}>{form.id ? t("Simpan perubahan") : t("Tambah")}</button>{" "}
              {form.id && <button disabled={busy} onClick={() => setForm(empty)}>{t("Batal")}</button>}
            </>
          )}
        </>
      )}
    </section>
  );
}
