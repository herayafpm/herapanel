# HeraPanel

HeraPanel adalah panel hosting tahap pilot untuk mengelola situs, akun, paket, dan layanan pada lingkungan Linux. Dashboard memakai Rust, SQLite, dan React; agen lab Python (`lab/`) menjalankan operasi server yang diizinkan.

**[Panduan pengguna](docs/PANDUAN.md)** · **[Kontribusi](CONTRIBUTING.md)** · **[Keamanan](SECURITY.md)** · **[Lisensi Apache 2.0](LICENSE)**

[Pemetaan fitur panel hosting](docs/PERBANDINGAN-CPANEL.md) membandingkan fitur yang tersedia dan pekerjaan yang masih diperlukan berdasarkan dokumentasi publik cPanel.

> **Status:** proyek ini masih dalam tahap pilot. Jangan membuka panel ke internet atau menggunakannya untuk pelanggan produksi sebelum pengujian dan audit yang tercantum dalam [hasil pilot](deploy/PILOT.md) dan [persiapan server uji](deploy/SERVER-UJI.md) selesai. GitHub App dan Cloudflare nyata belum diuji.

![Direktori alat pada dashboard HeraPanel](docs/screenshots/dashboard.png)

*Screenshot memakai akun dan data contoh dengan API tiruan; angka dan status bukan keadaan server nyata.*

### Yang dapat dicoba

- Membuat akun, paket dan situs, serta meninjau status dan alokasi.
- Mengubah kata sandi sendiri dan mengaktifkan verifikasi dua faktor (TOTP) opsional dengan kode pemulihan.
- Mengelola file situs, pengalihan URL, cron per situs, perlindungan folder, blokir IP, log situs, bandwidth situs, pengguna database, phpMyAdmin lokal, sertifikat manual, akun SFTP, versi/konfigurasi PHP, rilis Git, backup, volume, dan DNS melalui halaman alat terpisah pada instalasi Linux yang sesuai.
- Mencoba koneksi akun GitHub dan pemilihan repositori baca saja; integrasi dengan GitHub sungguhan masih perlu divalidasi.
- Meninjau monitoring, rencana modul dan gerbang RAM, versi PHP 8.2-8.5 yang dapat dinonaktifkan, serta email internal ketika layanan terkait tersedia; pengguna dapat mengatur filter folder/buang dan balasan otomatis mailbox dari panel. Halaman Monitoring admin juga menampilkan status backup state panel terakhir (lokal dan salinan offsite) serta alert bila backup gagal, basi, atau status hilang.
- Backup/restore seluruh state panel lewat CLI operator `lab/panelstate.py`: snapshot Restic terenkripsi di `/var/backups/hera-panel` mencakup database panel, `/etc/hera`, state agen beserta image volume situs, datadir MariaDB, backup situs, mail, Git, TLS, dan berkas login root; restore memetakan ulang UID/GID lintas host termasuk isi image ext4 dan memindahkan state lama ke `pre-restore-*`. Installer memasang timer `hera-state-backup.timer` (harian 02:30 UTC + delay acak, retensi 7 snapshot) untuk backup otomatis. Jika `/etc/hera/herastate.repository` dan `/etc/hera/herastate.password` (root 0600) diisi, snapshot juga disalin ke repositori Restic kedua dan diverifikasi; `--keep N` juga memangkas snapshot offsite, dan admin dapat memicu backup manual serta mengatur jadwal harian UTC dari bagian **Backup state panel** di Monitoring (permintaan divalidasi lalu dijalankan agen root) atau CLI `panelstate.py schedule`/`trigger`. Restore menolak bila ada operasi/deployment/migrasi database aktif sebelum menghentikan layanan, memulihkan layanan lama bila penghentian gagal, dan mengembalikan state/layanan lama bila start/reapply gagal setelah penukaran. Kegagalan atau status basi memunculkan peringatan admin di Monitoring. Lihat [operasi](deploy/OPERASI.md#backup-dan-restore-seluruh-state-panel).
- Admin dan reseller membuka **Panel pelanggan** untuk memilih akun pelanggan, menambah situs sebagai admin, dan mengelola alat situs dengan kerangka tampilan yang sama seperti ringkasan admin; halaman login dan seluruh halaman alat memakai ikon dan layout terpadu.
- Tampilan responsif mobile/tablet (diuji 320-1024 px) dan PWA: manifest, ikon, service worker untuk index/app.js/chunk statis, safe-area, header dua baris, tab aktif otomatis terlihat, direktori 2-3 kolom, panel bertumpuk, tabel lebar bergulir di kartu. Diuji di Chrome nyata termasuk reload offline shell; jendela standalone terpasang juga diverifikasi visual di Chrome Windows 159 fisik (tanpa tab/address bar, `display-mode: standalone`) setelah mode tampilan standalone dipilih, serta di emulator Android 14 (Chrome 113: `WebappActivity` standalone tanpa address bar/tab).
- Bundle UI dipecah per menu (lazy-load): app.js awal sekitar 259 KB, Operations sekitar 77 KB, dan CodeMirror (sekitar 382 KB) baru dimuat saat editor berkas dibuka. State tab, folder/filter File Manager, serta draf formulir non-rahasia (editor situs/akun/paket, alat situs, Mail, Module Manager) disimpan per tab di sessionStorage.

### Untuk kontributor

Perubahan dokumentasi, perbaikan bug dan pengujian diterima. Mulai dari [CONTRIBUTING.md](CONTRIBUTING.md) untuk persiapan, pemeriksaan dan cara mengirim perubahan. Laporkan kerentanan mengikuti [SECURITY.md](SECURITY.md). Kode HeraPanel dilisensikan dengan [Apache License 2.0](LICENSE); dependensi dan aset pihak ketiga tetap mengikuti lisensi masing-masing.

## Mulai di sini

1. Baca [panduan setiap fitur](docs/PANDUAN.md) untuk mengenal menu dan alur penggunaan.
2. Untuk mencoba dashboard lokal, ikuti [Menjalankan panel lokal](#menjalankan-panel-lokal). Dashboard demo tidak otomatis memasang layanan hosting.
3. Untuk **VPS Ubuntu 24.04** baru, ikuti [Instalasi VPS Ubuntu 24.04](#vps-ubuntu-2404). Untuk lab Linux, baca [Dashboard WSL](docs/REFERENSI.md#tahap-2--dashboard-wsl), persyaratannya, dan [operasi situs](deploy/OPERASI.md) sebelum memasang agen.
4. Untuk fitur GitHub, daftarkan aplikasi dan atur akses baca sesuai [panduan GitHub App](deploy/GITHUB-APP.md). Pengujian layanan GitHub sebenarnya masih diperlukan.

### VPS Ubuntu 24.04

Bangun binary Linux (`cargo build --locked`), lalu jalankan dari root repositori sebagai root:

```sh
sudo bash deploy/install-vps.sh target/debug/hera
```

Installer memasang paket profil **Standard** (panel, Nginx, PHP 8.2-8.5 dari PPA `ondrej/php`, isolasi Native, MariaDB bersama, Restic, Git/GitHub, phpMyAdmin, monitoring), membuat akun demo awal, dan mencatat kata sandi acak hanya untuk root di `/root/hera-panel-login`. Panel, situs, dan phpMyAdmin tetap mendengarkan di loopback. Dari komputer operator:

```sh
ssh -i <private-key> -L 8787:127.0.0.1:8787 -L 19444:127.0.0.1:19444 <user>@<IP_VPS>
```

lalu buka `http://127.0.0.1:8787`. Menjalankan ulang installer mempertahankan database panel. Installer diuji pada VPS Ubuntu 24.04.5 1 vCPU/4 GB: instalasi bersih, pemasangan ulang idempoten, deploy situs Native, pindah PHP 8.2/8.3/8.4/8.5, login phpMyAdmin, reboot VPS, modul Email + Roundcube, PowerDNS manual, modul Container + Podman (situs Container siap dan HTTP 200), ACME Let's Encrypt nyata, dan HTTPS lokal. Profil RAM ringan diuji pada VPS yang sama dengan batas boot kernel `mem=1024M` (MemTotal 895 MiB, profil compact) dan `mem=2048M` (MemTotal 1902 MiB, profil light), termasuk PHP 8.3/8.4 dan batas MariaDB/FPM/OPcache/monitor tanpa OOM; deteksi batas cgroup v2/v1 juga diuji di container Docker 1024m/2048m. Instalasi profil Standard juga diuji di VPS fisik kedua 1 core/1 GB RAM/19 GB disk (MemTotal 961 MiB, profil compact, swap 2 GB): semua layanan Standard aktif dan sehat, panel/phpMyAdmin 200. Restore situs lintas host nyata (VPS utama 4 GB -> VPS kedua 1 GB) lulus lewat panel: snapshot Restic situs `hp_panel_5` dipulihkan, checksum file dan baris database sama, HTTP 200, dan kepemilikan file dipetakan ke UID situs tujuan. PWA diuji di Chrome nyata (manifest, service worker, aset cache, reload offline shell). VPS kedua kemudian di-upgrade ke RAM fisik 2 GB (MemTotal 1968 MiB) dan profil `light` diterapkan ulang (MariaDB 16 koneksi/pool 64M, FPM 2 worker, OPcache 32M/5000, monitor 20 detik). Backup/restore seluruh state panel (`lab/panelstate.py`, Restic terenkripsi, mode pemeliharaan) diuji lintas host: snapshot VPS kedua dipulihkan ke VPS utama dan lulus pemeriksaan login, akun/paket, situs Native + PHP, volume dan database MariaDB, TLS, DNS manual, redirect, alias, cron/crontab, backup lanjutan, serta pemetaan ulang UID/GID termasuk di dalam image ext4. State VPS utama yang menyertakan modul Email juga dipulihkan kembali dan layanan email serta situs Native/Container kembali siap; pada 27 Desember 2026 snapshot state lengkap VPS utama (Email + Roundcube + Container) berhasil direstore lintas host ke panel2 dengan target OpenLiteSpeed setelah instalasi bersih OLS, termasuk login IMAP/SMTP, sertifikat TLS, volume, database, dan Container (detail di `deploy/SERVER-UJI.md`). Timer systemd `hera-state-backup.timer` (harian 02:30 UTC + delay acak 5 menit, backup awal saat instalasi, `--keep 7`) terpasang dan sudah diuji memicu `hera-state-backup.service` otomatis di kedua VPS; retensi `backup --keep N`, lock operasi, rollback penukaran state, serta salinan offsite (`restic copy` + verifikasi) dan status/alert Monitoring `Backup state panel` diuji; di panel2 kegagalan konfigurasi offsite membuat backup lokal tetap tersimpan dengan kode keluar 1 dan status gagal, lalu `offsite-copy` memulihkan status. Pemasangan ulang installer terbaru di panel2 (idempoten, termasuk backup awal dan timer) serta reboot panel2 juga lulus: layanan, timer harian, status backup, situs, database, cron, dan monitoring sehat; instalasi bersih VPS baru dengan OS di-rebuild untuk pilihan Nginx belum diulang; regresi Nginx di panel2 dilakukan setelah pembersihan manual state/paket (27 Desember 2026). Restore skenario kompleks di panel2 (dua situs Native, database tambahan, akun SFTP key-only dengan login nyata, staging Basic auth), injeksi kegagalan penukaran state dengan rollback + restart layanan, kegagalan backup (lock bersamaan, inisialisasi gagal, disk penuh 512 KiB), dan alert Monitoring default 30 menit nyata (buka setelah status gagal ~30 menit, tutup setelah backup sehat) lulus; UI/Monitor terbaru juga sudah dideploy ke VPS utama. Restore kompleks lintas host dari salinan repositori offsite Restic SFTP `panel2 → VPS utama` lulus, termasuk pembuatan ulang akun Linux SFTP; state asli VPS utama kemudian dipulihkan dari backup dan diverifikasi. Retensi `pre-restore-*` otomatis (`--keep-pre N`) dan laporan `warnings` restore juga ditambahkan dan diuji di panel2. Uji lima database tambahan (slot keenam ditolak), akun SFTP berbasis sandi yang dibuat ulang terkunci lalu direset lewat panel, serta Git staging → promote → restore → rollback → promote ulang di panel2 juga lulus; backup final dan verifikasi kompleks tetap sehat. Database MariaDB khusus akun (256 MiB, unit `hera-db-4.service`, datadir, soket, tujuh skema) diuji nyata di panel2, termasuk backup/restore lokal dan restore lintas host ke VPS utama: agen membangun ulang unit khusus, status backup host tetap, Git/staging/SFTP/database tambahan utuh, lalu state asli VPS utama dipulihkan dan diverifikasi. Injeksi kegagalan setelah penukaran state (start layanan dan reapply SFTP) diuji nyata; restore otomatis mengembalikan state lama dan layanan, dengan regresi unit untuk rollback, jalur database khusus, dan peringatan akun SFTP. Retensi offsite, kontrol CLI jadwal/trigger, penolakan restore saat pekerjaan aktif, pemulihan layanan saat stop gagal, serta pembersihan redirects/TLS/mirror Git saat purge juga diuji; fixture panel2 sudah dibersihkan menyisakan situs 1/3/4. Kontrol backup manual/jadwal dari UI Monitoring (API `/api/backup` + agen), purge end-to-end, restore snapshot bersih panel2, retensi offsite SFTP lintas VPS, jalur gagal schedule/trigger, dan pembersihan artefak verifikasi root VPS utama juga sudah diuji. Klik kontrol backup di Chrome nyata terhadap panel2, regresi PWA Chrome terhadap panel2, restore dari repo offsite SFTP yang sudah dipangkas `--keep`, dan pemangkasan snapshot panel2 menjadi satu snapshot bersih juga lulus. PWA juga diuji instalasi/launch/uninstall lewat Chrome Windows nyata (CDP PWA), dan jendela standalone terpasang diverifikasi visual di Chrome Windows 159 fisik (`display-mode: standalone`, tanpa tab/address bar) setelah preferensi tampilan standalone diterapkan; Instalasi bersih Ubuntu 24.04.5 dengan pilihan OpenLiteSpeed di panel2 (27 Desember 2026) lulus end-to-end: `deploy/install-vps.sh --web-server openlitespeed` (paket OLS 1.9.6 resmi dipasang manual lebih dulu), modul OLS sehat tanpa modul webserver, situs Native + staging Basic auth + probe 18789 lulus, log tanpa error, dan port hanya loopback; perbaikan akhir pada installer (nonaktifkan Nginx port 80, webAdmin OLS ke loopback) diterapkan di panel2 dan installer final belum dijalankan ulang dari VPS kosong kedua; snapshot state lengkap VPS utama kemudian berhasil direstore ke target OLS tersebut (Email + Roundcube + Container, situs 3/4/5 HTTP 200, HTTPS/certificate sama, IMAP/SMTP login, Podman rootless aktif), lalu backup ulang (`ad181e24...`) dan reboot penuh panel2 juga lulus dengan seluruh layanan/situs/email/Container kembali sehat (lihat `deploy/SERVER-UJI.md`). Regresi 27 Desember 2026: installer final `--web-server nginx` lulus di panel2 setelah reset manual (modul Standard, situs Native + staging, phpMyAdmin, backup awal, penolakan pergantian web server), dan restore balik snapshot OpenLiteSpeed `ad181e24...` ke target Nginx lulus dengan pilihan target dipertahankan (situs 3/4/5 HTTP 200, HTTPS/sertifikat sama, IMAP/SMTP, Container rootless, PowerDNS, `REVERSE_RESTORE_TO_NGINX_VERIFY_OK`). Gerbang login staging OpenLiteSpeed juga lulus di Docker (`tests/wsl-ols-staging.py`: 401/403 Basic Auth, kredensial benar lolos ke gateway, probe listener terpisah tanpa login) termasuk ke soket PHP-FPM situs nyata (`tests/wsl-ols-staging-php.py`: login benar 200 PHP, `X-Robots-Tag: noindex`, probe listener 200 tanpa login); rotasi log `copytruncate`/kompresi/retensi dengan biner `logrotate` nyata juga lulus (`tests/wsl-logrotate.py`), backend offsite Restic `rclone:` diuji dengan `rclone serve s3` lokal (`tests/wsl-offsite-s3.py`: init, copy, retensi `--keep`, kegagalan prune target lama, restore), dan `tests/backup-control.py` sudah masuk CI. PWA standalone juga diverifikasi di emulator Android 14 (Chrome 113 di WSL2/KVM): menu **Install app** → **Install** → **Add to home screen**, peluncuran ikon membuka `WebappActivity` tanpa address bar/tab dengan `display-mode: standalone=true` dan halaman `#/home` tampil. Setelah IP publik panel2 berubah ke `203.0.113.12`, state Nginx hasil restore diuji backup ulang (snapshot `c7168c7f...` berisi `web_server=nginx`) dan reboot penuh pada 28 Desember 2026: semua layanan/situs/HTTPS/email/Container kembali sehat. Login web Roundcube nyata untuk kedua akun (token CSRF + cookie sesi; sandi salah 401) lulus, dan override `roundcube-gc.service` (PHP 8.3 + konfigurasi/akun `hera-webmail`, commit `c58dcf9`) di panel2 selesai `Result=success` dengan timer aktif. Belum dilakukan: uji lalu lintas jangka panjang/benchmark OpenLiteSpeed dibanding Nginx, state host-level PowerDNS lintas host, verifikasi PWA standalone di perangkat mobile fisik (Android/iOS), offsite cloud/S3 nyata dengan kredensial/penyedia, integrasi GitHub/Cloudflare dengan kredensial akun nyata, dan audit independen. Jangan membuka panel ke internet sebelum audit selesai.

| Fitur | Panduan |
| --- | --- |
| Situs, file, Git, backup, volume dan DNS | [Panduan pengguna](docs/PANDUAN.md) · [Operasi situs](deploy/OPERASI.md) |
| Akun, paket dan database situs | [Akun dan paket](docs/PANDUAN.md#akun-dan-paket) · [Database situs](docs/PANDUAN.md#database-khusus) · [Database khusus](deploy/DEDICATED-DB.md) |
| Keamanan akun | [Ubah kata sandi](docs/PANDUAN.md#ubah-kata-sandi-akun-sendiri) · [Verifikasi dua faktor](docs/PANDUAN.md#verifikasi-dua-faktor) |
| GitHub dan staging | [GitHub App](deploy/GITHUB-APP.md) · [Webhook](deploy/WEBHOOK.md) · [Staging](deploy/STAGING.md) |
| DNS dan HTTPS | [Cloudflare](deploy/CLOUDFLARE.md) · [HTTPS panel](deploy/HTTPS.md) |
| Layanan server | [Monitoring](deploy/MONITORING.md) · [Module Manager](deploy/MODULES.md) · [Email](deploy/EMAIL-INTERNAL.md) |
| Pengoperasian dan pengujian | [Pilot](deploy/PILOT.md) · [Reboot](deploy/REBOOT.md) · [Penghapusan](deploy/PENGHAPUSAN.md) · [Audit](deploy/AUDIT-SCOPE.md) |

## Menjalankan panel lokal

Untuk mencoba dashboard dengan data demo pada mesin pengembangan:

```sh
npm --prefix ui ci
npm --prefix ui run build
cargo build --locked
./target/debug/hera init-demo
./target/debug/hera serve
```

Buka `http://127.0.0.1:8787`. Di Windows, gunakan `.\target\debug\hera.exe` sebagai nama binary. Build Windows memerlukan target GNU dan import library SQLite lokal seperti dijelaskan di [referensi Windows](docs/REFERENSI.md#build-windows-gnu-dengan-toolchain-lokal-opsional); alternatifnya jalankan build dan uji dengan WSL. Jalankan `init-demo` sekali di direktori data baru dan simpan sandi acak yang dicetak di terminal pribadi. Dashboard demo tidak memasang atau menjalankan layanan hosting. Untuk pengaturan, variabel lingkungan dan Linux lab, baca [referensi instalasi](docs/REFERENSI.md).

## Arsitektur

| Direktori | Isi |
| --- | --- |
| `src/` | Panel dan API Rust/Axum, sesi, MFA/TOTP dan SQLite |
| `ui/` | Dashboard React/TypeScript dan bundle |
| `lab/` | Agen lab Python dan alat provisioning Linux |
| `deploy/` | Konfigurasi layanan dan panduan operasional |
| `tests/` | Pengujian unit, integrasi, agen dan browser |

Lihat [rancangan](RANCANGAN.md), [contoh konfigurasi](examples/sites.json), dan [referensi teknis](docs/REFERENSI.md). Screenshot pada dokumentasi memakai data contoh.
