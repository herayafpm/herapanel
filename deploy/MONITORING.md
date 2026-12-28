# Monitoring lokal

Tahap pertama dari [Hybrid Monitoring](../RANCANGAN.md#hybrid-monitoring-pengumpul-pilot-python-rencana-rust). Pengumpul `lab/monitor.py` berjalan sebagai layanan `hera-monitor` terpisah dari panel dan agen provisioning. Panel hanya membaca hasilnya, jadi panel atau dashboard yang mati tidak menghentikan pengumpulan. Pengumpul berbahasa Python seperti agen lab. Pemindahan ke Rust ditunda sampai modul keluar dari pilot.

## Yang diukur

| Cakupan | Metrik | Interval |
| --- | --- | --- |
| Server | CPU, RAM tersedia, tekanan memori (PSI), swap, disk/inode, kapasitas & ruang filesystem, I/O disk baca/tulis (`/proc/diskstats`), antrean email Postfix (`postqueue -j` bila modul email terpasang), trafik jaringan | 10 detik |
| Server | Umur backup state panel dan status sehat/gagal terakhir (`backup_age_seconds`, `backup_ok`) | 10 detik |
| Situs | CPU (persen satu inti, sama dengan satuan batas paket), memori, jumlah proses dari cgroup v2 | 10 detik |
| Situs | Penggunaan volume ext4, kapasitas filesystem, dan inode terpakai (batas image ext4 adalah kuota volume situs; kuota user/project filesystem di luar image belum ada) | 10 detik |
| Situs | Ringkasan log akses tersimpan (`log_requests`, `log_bytes`, `log_errors`, maks. 6 berkas/32 MiB/200.000 baris) dan sisa masa berlaku sertifikat (`cert_days_left`) | 60 detik, bersama pemeriksaan HTTP |
| Situs | Permintaan `GET /` lewat Nginx lokal `127.0.0.1:18788` dengan Host situs, status dan waktu respons | 60 detik, maksimal 4 serentak, batas waktu 3 detik |

Laju dihitung dari selisih penghitung dan waktu nyata. Pembacaan pertama dan penghitung yang turun (restart, cgroup baru) tidak menghasilkan nilai. Sumber yang tidak terbaca berarti data tidak ada, bukan nol. Situs yang dijeda, ditangguhkan, atau belum `ready` tidak diperiksa dan tidak memicu peringatan.

Kapasitas adalah kapasitas filesystem yang terpasang, bukan alokasi paket atau ukuran berkas image. Jika volume tidak terpasang, metrik tidak diperbarui dan nilai lama akan ditandai kedaluwarsa. Tidak tersedianya metrik memutus hitungan berturut-turut, tetapi tidak menutup peringatan yang sudah terbuka.

## Riwayat dan anggaran

`metrics.db` terpisah dari `hera.db`: ringkasan per menit selama 24 jam dan per jam selama 30 hari, masing-masing dengan rata-rata dan puncak. Anggaran 256 MiB. Di atas 90% riwayat dipangkas lebih awal (6 jam dan 7 hari). Di atas 100% penulisan riwayat berhenti dan dashboard menampilkannya, sementara nilai terbaru dan peringatan tetap berjalan. Log audit tidak disentuh.

## Peringatan

| Kondisi | Dibuka | Ditutup |
| --- | --- | --- |
| Disk server di atas 85% | 60 sampel berturut-turut (10 menit) | 6 sampel normal |
| Volume atau inode situs di atas 85% | 60 sampel berturut-turut (10 menit) | 6 sampel normal |
| HTTP situs gagal (tanpa respons atau status 5xx) | 3 pemeriksaan berturut-turut | 2 pemeriksaan berhasil |

Kejadian berulang digabung dalam satu peringatan per objek dan jenis. Tahap ini hanya menampilkan peringatan di dashboard. Pengumpul tidak me-restart apa pun.

## Hak akses dan status data

`GET /api/monitor` (opsi `scope=server|site:<id>` dan `range=day|month`) memakai pemeriksaan peran yang sama dengan dashboard. Admin melihat server dan semua situs. Reseller dan pelanggan hanya melihat situs dalam cakupannya. Meminta `scope` di luar cakupan dijawab 403.

Dashboard membedakan Sehat, Peringatan, Dihentikan, Belum siap, Belum tersedia dan Kedaluwarsa dengan teks dan simbol. Nilai lebih tua dari tiga interval (30 detik, atau 180 detik untuk HTTP) ditandai Kedaluwarsa dengan waktu sampel terakhir dan tidak dihitung dalam total. Heartbeat pengumpul yang lebih tua dari 30 detik menandai seluruh tampilan Kedaluwarsa. Database yang belum ada dilaporkan sebagai Belum tersedia. Dashboard utama menampilkan ringkasan pemakaian volume aktual (total MiB terpakai/kapasitas dari metrik volume terbaru yang tidak kedaluwarsa) dan jumlah situs terukur; ringkasan diperbarui setiap 30 detik selama halaman utama terbuka dan bukan pengganti riwayat di menu Monitoring.

## Menjalankan

`deploy/install-wsl.sh` memasang `hera-monitor.service` dan direktori `/var/lib/hera-monitor` (root:hera-panel, setgid). Pengumpul berjalan sebagai root dengan hanya `CAP_DAC_READ_SEARCH` untuk membaca `hera.db`, dan hanya boleh menulis ke direktorinya sendiri. Panel membaca lewat `HERA_METRICS` (bawaan `<HERA_DATA>/metrics.db`; unit panel mengaturnya ke direktori pengumpul).

Uji tanpa root dan tanpa layanan: `python3 -B tests/monitor.py`, `node tests/monitoring-ui.mjs`, dan `cargo test` (batas peran di `management_tests.rs`).

## Notifikasi

Admin dapat mengatur notifikasi dari bagian **Notifikasi peringatan** di menu Monitoring (enabled, kirim saat selesai, webhook URL/secret, Telegram token/chat, email SMTP) dan menekan **Simpan notifikasi** lalu **Kirim tes notifikasi**. Panel memvalidasi dan menyimpan konfigurasi di tabel `monitor_notify`; agen root menulis `/var/lib/hera-monitor/notify.json` (root 0600) secara atomik saat `applied=0`, dan permintaan tes dijalankan lewat `monitor.py --notify-test` di unit transient agar hasil tiap kanal tampil di UI. Rahasia tidak dikembalikan oleh API (hanya penanda `*_set`); kolom rahasia kosong saat menyimpan mempertahankan nilai lama.

Pengumpul juga dapat memakai berkas yang sama tanpa UI; path dapat diganti dengan env `HERA_NOTIFY_CONFIG` untuk pengujian. Bila berkas tidak ada atau `enabled` bukan `true`, tidak ada notifikasi. Contoh format (semua kanal opsional; ganti nilai contoh):

```json
{
  "enabled": true,
  "notify_resolved": true,
  "webhook": {"url": "https://ops.example.test/hook", "secret": "rahasia-hmac"},
  "telegram": {"token": "123456:TOKEN_BOT", "chat_id": "12345"},
  "email": {
    "host": "smtp.example.test", "port": 587, "starttls": true, "ssl": false,
    "username": "user", "password": "sandi-smtp",
    "from": "monitor@example.test", "to": ["admin@example.test"]
  }
}
```

- **Webhook** menerima POST JSON (`event`, `scope`, `kind`, `detail`, `time`, `created`, `host`, `source`) dengan `Content-Type: application/json`; bila `secret` diisi, header `X-Hera-Signature-256: sha256=<HMAC-SHA256 body>` ikut dikirim. Hanya URL `http(s)` yang diterima.
- **Telegram** memanggil Bot API `sendMessage` ke chat/token yang diberikan; balasan harus `ok: true`.
- **Email** memakai SMTP (`ssl` atau `starttls`, keduanya tidak boleh bersamaan) dengan login opsional; `to` dapat berupa daftar atau string dipisah koma (maksimal 10 alamat).
- **Antrean dan retry:** kejadian disimpan di tabel `notifications` dan `notification_deliveries` pada `metrics.db`; setiap kanal dikirim terpisah dan dicoba ulang hingga 5 kali dengan jeda 30, 60, 120, 240 detik (status akhir `sent=2`), lalu baris dipangkas setelah 7 hari. Kegagalan hanya menyimpan pesan aman (kode HTTP/SMTP atau nama kelas error) tanpa URL, token, atau sandi. Pengiriman dijalankan setelah transaksi tick selesai agar latensi jaringan tidak menahan kunci database; pengumpul tetap tidak me-restart layanan.
- **Keamanan:** `notify.json` berisi token/sandi; simpan root 0600 dan jangan masukkan ke Git/chat. Validasi menolak JSON/kanal tidak valid tanpa mencetak rahasia.
- **Diuji 28 Desember 2026 (panel2):** `tests/monitor.py` lulus untuk validasi konfigurasi, toggle `notify_resolved`, antrean buka/tutup per peringatan, retry per kanal tanpa mengulang kanal yang sudah sukses, batas 5 percobaan, prune 7 hari, integrasi `tick()`, webhook lokal nyata + verifikasi HMAC, Telegram dengan `urlopen` tiruan, SMTP tiruan (STARTTLS/login/pesan serta error tanpa sandi), dan `notify_test` CLI. `tests/agent-notify.py` menguji penulisan `notify.json` 0600/penghapusan rahasia saat nonaktif serta aksi tes. Uji hidup panel2 dengan webhook HTTP lokal + sink SMTP lokal: pengiriman langsung 2 webhook + 2 email (4 delivery `sent=1`), layanan `hera-monitor.service` mengirim antrean ke kedua kanal, dan UI Monitoring di Chrome Windows 159 nyata (lewat tunnel) menyimpan konfigurasi webhook, menunggu agen menulis `/var/lib/hera-monitor/notify.json` 0600 root, mengirim tes dengan HMAC terverifikasi, serta tetap tersimpan setelah reload (`NOTIFY_UI_BROWSER_OK`); konfigurasi uji dihapus dan layanan dimulai ulang. Telegram hidup tidak diuji karena memerlukan token bot eksternal; Telegram diuji unit dan lewat kanal mock.

## Prometheus

Setel `HERA_PROMETHEUS_TOKEN` pada layanan panel (misalnya lewat `systemctl edit hera-panel` berisi `[Service]`/`Environment=HERA_PROMETHEUS_TOKEN=...`), lalu restart panel. Endpoint `GET /metrics` hanya menjawab `Authorization: Bearer <token>`; tanpa token terpasang endpoint mengembalikan 404, token salah 401. Host check panel tetap berlaku (scrape loopback `127.0.0.1:8787`). Metrik yang diekspor: `hera_collector_last_timestamp_seconds`, `hera_evaluated_at_timestamp_seconds`, `hera_collector_stale`, `hera_alerts_open`, seluruh metrik server `hera_server_<metric>` dan situs `hera_site_<metric>{site="<id>",domain="<domain>"}` dari `latest` (tanpa rahasia/URL/email). Diuji 28 Desember 2026 di panel2: `tests` Rust + uji hidup `HERA_PROMETHEUS_TOKEN` sementara (401 tanpa/salah token, 200 dengan token berisi 74 baris termasuk semua metrik baru dan `mail_queue_messages 0`), lalu drop-in dihapus dan endpoint kembali 404. Metrik situs secara bawaan diekspor semua untuk admin; pembatasan deret per situs belum ada.

## Belum ada

Belum dikerjakan: pemulihan otomatis worker (profil Laravel/worker permanen sudah dipensiunkan; layanan situs Native sudah memakai `Restart=on-failure` di systemd dan pengumpul tetap tidak me-restart layanan), kuota user/project filesystem di luar batas image ext4, serta pembatasan/opt-in deret metrik per situs pada ekspor Prometheus. Notifikasi email/Telegram/webhook sudah tersedia lewat berkas konfigurasi operator maupun UI Monitoring; pengujian Telegram hidup dengan token bot eksternal belum. Unit systemd, pembacaan cgroup situs Native dan Container, serta beban nyata sudah diuji di VPS panel2 (lihat SERVER-UJI.md).
