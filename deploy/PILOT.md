# Hasil pilot HeraPanel di Ubuntu 24.04 WSL

Panel lab menggunakan Nginx. Rincian di bawah mengikuti [urutan penerimaan](../RANCANGAN.md#urutan-pengerjaan-dan-uji-penerimaan). Kelayakan untuk menerima kode pelanggan publik masih memerlukan audit independen.

| Tahap | Hasil yang sudah diuji | Batas hasil |
| --- | --- | --- |
| 1. Isolasi | Tiga situs hibrida lulus pemeriksaan runtime, cgroup, volume, soket dan database. SFTP lokal dan cron lulus di ketiganya. Worker dan Composer lulus di Laravel. | [Pengukuran tiga mode](../lab/BENCHMARK.md) berasal dari putaran terdahulu. Uji kali ini memakai mode hibrida. |
| 2. Panel Nginx | Tiga situs merespons, batas CPU, RAM, tugas dan volume sesuai. Uji File Manager mencakup konflik versi dan penolakan akses lintas situs. Chrome membuka Git, Backup, Volume dan DNS. | Verifikasi terkontrol setelah reboot WSL: skrip dan perbaikan agen sudah ada ([REBOOT.md](REBOOT.md)) tetapi belum dijalankan di lab. Pengumpul monitoring ([MONITORING.md](MONITORING.md)) teruji dengan sumber `/proc` dan cgroup palsu serta `/proc` host biasa, belum di lab WSL. Hapus situs permanen dan percobaan ulang instalasi ([PENGHAPUSAN.md](PENGHAPUSAN.md)) juga hanya teruji dengan aksi sistem palsu. Deploy otomatis dari GitHub ([WEBHOOK.md](WEBHOOK.md)) teruji dengan panel asli dan Git palsu, belum dengan GitHub atau mirror asli. HTTPS untuk panel ([HTTPS.md](HTTPS.md)): mode `HERA_HTTPS` teruji dengan proxy TLS buatan, Nginx gerbang, pemasang, dan peramban belum dijalankan di lab. Staging per situs ([STAGING.md](STAGING.md)): panel diuji dengan panel asli, agen dengan Nginx dan Git palsu; `nginx -t`, login Basic Auth di peramban, dan promosi dengan Git asli belum diuji di lab. Database khusus per akun ([DEDICATED-DB.md](DEDICATED-DB.md)): panel diuji dengan panel asli, agen dengan MariaDB palsu; instance kedua, batas RAM systemd, dan pemindahan data nyata belum diuji di lab. Cloudflare dari panel ([CLOUDFLARE.md](CLOUDFLARE.md)): agen diuji dengan Cloudflare palsu, belum dengan API dan zona nyata. OpenLiteSpeed ([OPENLITESPEED.md](OPENLITESPEED.md)): konfigurasi dan peralihan revisi teruji sebagai teks dengan biner palsu; belum dimuat OpenLiteSpeed asli. Module Manager ([MODULES.md](MODULES.md)): perencana diuji dengan pelari palsu; `apt`, `systemctl` dan pemasang email nyata belum dijalankan di lab. Membuka tab Git dan Backup tidak menguji seluruh siklus rilis atau pemulihan server. |
| 3. Email internal | SMTP dua arah, IMAP, Roundcube, alias, filter, balasan otomatis, kuota, pembatasan kirim, penolakan relay, isolasi, pemulihan satu mailbox, pilihan pratinjau dan CSV lulus. Pengiriman, pembacaan dan balasan tetap berjalan saat panel dihentikan dan satu situs sintetis ditangguhkan. | Pengujian menggunakan domain lab dan pengiriman lokal. |
| 4. Hybrid DNS | API admin menerbitkan A di PowerDNS sementara. Reseller dan pelanggan ditolak. Jawaban UDP dan TCP sama setelah pemulihan zona dan rotasi kunci. Uji konflik, penghentian primer, pelestarian MX dan TXT lulus. | Cloudflare dan jawaban resolver manual disimulasikan. Belum ada uji delegasi publik, secondary di host terpisah, migrasi email publik atau pemulihan penuh server. |
| 5. OpenLiteSpeed | Dua kontainer Docker terisolasi menjalankan PHP dengan UID berbeda. Uji memeriksa soket, batas proses dan memori, rute lama ketika konfigurasi salah serta pemulihan setelah restart kontainer. | Pemeriksaan alamat listener dilakukan oleh skrip uji. Validasi bawaan saja tidak mendeteksi contoh kesalahan itu. Integrasi Native, reverse proxy ke PHP-FPM, webmail dan perbandingan beban setara masih diperlukan sebelum opsi installer dibuka. |
| 6. Persiapan komersial | Dua reseller terpisah pada handler API. Akses ke antrean admin dan unduhan ditolak. Hanya satu dari dua permintaan bersamaan mendapat slot terakhir. Pencabutan sesi membatalkan pekerjaan tertunda milik sesi itu dan melepas reservasi disk. | Uji memakai SQLite sementara. Audit independen dan pengujian produksi belum dilakukan. |

## Pembaruan validasi lokal 23 Desember 2026

Validasi berikut dijalankan di WSL Ubuntu 24.04 (bukan VPS baru dan bukan audit independen):

- Rust: `cargo fmt --check`, `cargo clippy --locked --all-targets -- -D warnings` dan `cargo test --locked` lulus (27 unit test dan 6 CLI test). Termasuk regresi kunci SQLite WAL/`SQLITE_BUSY`, vektor TOTP RFC, serta perubahan logging terstruktur.
- API Node: `session` (memakai `HERA_BIND` alternatif karena panel lab menempati 8787), `login-limits`, `password`, `mfa`, `config`, `https`, `hooks`, `staging`, `dedicated`, `dns-ops` dan `modules` lulus. `tests/mfa.cjs` memeriksa atribut cookie, penolakan aksi tak dikenal, pembatalan tantangan MFA oleh perubahan sandi, verifikasi sandi saat pendaftaran, pencabutan sesi lain saat aktivasi, kode pemulihan 100-bit yang dihapus setelah dipakai, serta event audit `security.*` tanpa sandi, token, rahasia TOTP, atau kode pemulihan.
- Browser: `node tests/mfa-browser.cjs` lulus di Chrome Windows terhadap server WSL sementara (mode `HERA_URL`): penolakan sandi pendaftaran yang salah, pendaftaran, penolakan kode salah, kode pemulihan satu kali, login ulang, reload sesi, penonaktifan dan login biasa kembali. Tampilan mobile 390x844 juga diperiksa pada form login, pendaftaran, kode pemulihan, verifikasi MFA dan penonaktifan. Uji ini juga dijadwalkan di workflow nightly.
- Python: seluruh suite unit/integrasi CI yang tidak memerlukan lab lulus; `tests/dbconnect.py` memeriksa WAL/SHM, mode `0660`, `busy_timeout` dan `foreign_keys`. Uji lab WSL dijalankan ulang setelah pemasangan unit: `wsl-panel`, `wsl-ops`, `wsl-file-volume`, `wsl-restore`, `wsl-resize`, `wsl-database-move` dan `wsl-purge` (Native dan Container) lulus.
- File Manager: izin grup baca/tulis (`0660`, `0664`, `0770`, `0775`), penghapusan permanen folder berisi data tanpa mengikuti tautan, arsip `.zip` serta TAR dengan kompresi gzip/bzip2/xz (`.tar`, `.tar.gz`, `.tgz`, `.tar.bz2`, `.tbz2`, `.tar.xz`, `.txz`), dan GZIP satu berkas `.gz` diuji oleh `sitefiles-*`, `tests/sitefiles-tar.py`, `tests/sitefiles-gzip.py` (ditambahkan ke CI), `wsl-file-volume` dan `tool-directory-browser`. Audit `security.management` serta event mutasi lain (`security.operation`, `security.database`, `security.staging`, `security.modules`, `security.hook`, `security.mail`) dicatat tanpa payload sensitif.
- Pengalihan URL: aturan jalur persis dan prefiks `/*` (sampai 50 aturan, status 301/302, target relatif atau `http(s)`, query string dipertahankan; prefiks meneruskan sisa jalur dan menolak query/fragmen pada target) untuk frontend Nginx diuji oleh `tests/redirects.py` dan `tests/wsl-ops.py`; tab UI **Pengalihan** diuji di `tool-directory-browser`. Wildcard domain/subdomain dan OpenLiteSpeed belum mendukung bentuk ini.
- Cron dan keamanan situs: `tests/cron.py` dan `tests/siteguard.py` (ditambahkan ke CI) memeriksa validasi jadwal/perintah, penyimpanan root 0600, htpasswd 0640, normalisasi CIDR dan penolakan loopback probe. `tests/wsl-ops.py` memverifikasi crontab `hp_panel_3` hanya berisi pekerjaan aktif lalu terhapus, HTTP Basic 401/200 pada `/members` dan subfolder, penghapusan lokasi setelah aturan dihapus, serta `deny` Nginx menolak koneksi dari `127.0.0.2` tanpa mengganggu probe `127.0.0.1`. Peran non-admin ditolak untuk ketiga operasi. Semua terbatas pada frontend Nginx dan belum termasuk sandbox perintah cron. Tab UI **Cron**, **Keamanan situs**, dan **Pengalihan** diuji di `tool-directory-browser` dengan API tiruan, termasuk payload `cron`, `protect`, dan `ip_block`, serta lolos typecheck, build dan pemindaian i18n.
- Filter email panel: `tests/mail-sieve.py` (ditambahkan ke CI) memeriksa validasi aturan/balasan otomatis, escape Sieve, urutan `require`, serta pemulihan script sebelumnya tanpa perintah Dovecot nyata. `tests/wsl-mail-sieve.py` membuat mailbox uji unik melalui API pelanggan pemilik domain, menolak pelanggan domain lain, menolak aturan `redirect`, lalu memverifikasi pengiriman ke folder, balasan otomatis sekali per pengirim, pengosongan filter, penghapusan script `hera-panel` dan pengiriman normal kembali. UI **Filter email** diuji di `tool-directory-browser` dengan API tiruan. Penerusan/redirect eksternal dan antispam belum tersedia.
- Navigasi: `tests/tool-directory-browser.cjs` kini juga memeriksa urutan kelompok alat yang disimpan di `localStorage`, pemulihan urutan, alamat hash halaman utama, muat ulang langsung pada tab alat situs `#/site/1/4`, serta pemulihan draf editor File Manager dari `sessionStorage` setelah muat ulang dan penghapusannya saat draf dibuang.
- Log situs: `web.py` kini menulis `access_log` dan `error_log` per situs Nginx, `sitelogs.prepare()` membuat `/var/log/hera-sites` (milik `hera-nginx`) dan rotasi 5 MiB/4 arsip, dan unit `hera-sites.service` diberi `ReadWritePaths`. `tests/sitelogs.py` (ditambahkan ke CI) memeriksa ekor 64 KiB, penolakan symlink/direktori, ringkasan permintaan/byte/error dari log aktif dan arsip `.gz` dengan batas baris, serta pembersihan yang tidak menyentuh ID situs lain; `tests/wsl-ops.py` membaca log akses situs 3 beserta ringkasannya, menolak jenis log tidak dikenal dan non-admin; `tool-directory-browser` menguji tab **Log**, ringkasan, dan unduhan log. Setelah pemasangan ulang, `hera-sites`, `hera-agent` dan `hera-panel` aktif dan konfigurasi logrotate valid.
- Pengguna database situs: `tests/dbusers.py` (ditambahkan ke CI) memeriksa validasi, escaping sandi, batas 5 pengguna, SQL `CREATE/ALTER/REVOKE/GRANT`, penyalinan hash dan pembersihan; `tests/wsl-database-users.py` lulus di lab dengan MariaDB nyata untuk scoping pemilik/admin, koneksi pengguna baca/tulis, rotasi sandi, batas pengguna dan cleanup. UI **Database situs** kini memiliki halaman **Pengguna database** yang diuji di `tool-directory-browser`; penyalinan pengguna ke instance khusus diuji dengan MariaDB sementara dan unit `agent-dedicated`. Backup/restore situs tidak memuat akun pengguna.
- Konfigurasi PHP situs: `tests/phpconfig.py` (ditambahkan ke CI) memeriksa batas nilai dan penyimpanan root 0600. `tests/wsl-php-config.py` lulus di lab untuk situs Native (tulis `fpm.conf`, restart layanan) dan Container (bangun ulang image, tetap melayani HTTP), validasi Rust, serta reset ke default; tab **PHP** diuji di `tool-directory-browser`. Pemilihan versi PHP belum tersedia.
- Bandwidth situs: halaman **Bandwidth situs** menampilkan ringkasan permintaan/byte/error per situs terlihat dan totalnya dari log akses tersimpan; pelanggan hanya dapat membaca bandwidth situsnya sendiri melalui operasi `bandwidth`. Diuji di `tool-directory-browser` dan `tests/wsl-database-users.py`. Ini bukan tagihan/riwayat bulanan.
- Lab lengkap: stack email dipasang dengan `deploy/install-mail-wsl.py --install-packages`; rclone 1.76.1 dipasang di `/usr/local/bin` karena rclone 1.60 Ubuntu tidak memiliki `serve s3`. `wsl-mail`, `wsl-mail-controls`, `wsl-mail-tenants`, `wsl-mail-s3`, `wsl-mail-backoff`, `wsl-mail-notice-backoff`, `wsl-mail-notices`, `wsl-mail-retry` dan `wsl-mail-continuity` (dengan fixture `restore-<hex>.example` sementara) lulus. `wsl-dns --panel` lulus dengan paket PowerDNS diekstrak sementara. Docker 29.1.3 dipasang untuk `wsl-openlitespeed`; kedua UID uji lulus isolasi PHP, soket, batas cgroup, konfigurasi gagal dan pemulihan. Tiga skenario `wsl-reboot` lulus: reboot bersih, backup sedang berjalan, dan instalasi WordPress Native sedang berjalan (Docker dinonaktifkan sementara saat snapshot agar port containerd acak tidak ikut dihitung). Tiga tes lab lama diperbaiki agar mengikuti perilaku notice backoff, respons domain dinamis, dan modul `cfdns` tanpa melemahkan pemeriksaan.
- Izin database bersama dan unit agen dipasang ulang di lab. Direktori data setgid `2770` milik `hera-panel:hera-data`; berkas `hera.db*` buatan agen diatur ke `0660` oleh `lab/dbconnect.py` dan dapat ditulis akun `hera-panel`. Hardening agen yang dipakai adalah `ProtectClock`, `ProtectHostname`, `LockPersonality` dan `RestrictRealtime`; `ProtectSystem`/`ProtectKernel*` (mount namespace privat menyembunyikan mount situs baru) dan `NoNewPrivileges` (memblokir `newuidmap` setuid Podman rootless) tidak dipakai. Uji lab menemukan dan memverifikasi perbaikan kedua temuan tersebut.
- CI menjalankan `tests/mfa.cjs`, `tests/session.cjs` (termasuk audit `security.management`) dan `tests/dbconnect.py`; workflow nightly menjalankan uji peramban termasuk `tests/mfa-browser.cjs` dan volume ext4 terisolasi. Job lab WSL tambahan baru aktif bila variabel repositori `HERA_LAB_RUNNER=true` dan runner `hera-lab` tersedia.

Yang tetap memerlukan validasi eksternal: workflow nightly di GitHub Actions dan runner `hera-lab`, GitHub App dan Cloudflare nyata, PowerDNS publik/delegasi, integrasi OpenLiteSpeed dengan konfigurasi HeraPanel/FastCGI, pengiriman email keluar, reboot VPS, pemulihan ke host terpisah, pengujian beban produksi, dan audit independen.

## Menjalankan kembali pengujian

Setelah putaran pilot pada tabel di atas, pemindahan database juga diuji dengan dua instance MariaDB sementara pada WSL. Uji tersebut tidak menjalankan unit systemd, rute situs, atau database lab; rincian ada di [status uji database khusus](DEDICATED-DB.md#status-uji).

Gunakan root repositori untuk semua perintah. Jalankan uji panel pada lab sintetis dengan situs, akun dan layanan yang disiapkan sesuai [README](../README.md). Uji email membuat pesan dan mailbox uji. Uji operasi menulis berkas contoh. Uji kontinuitas menghentikan panel dan menangguhkan satu situs pemulihan Native selama pengujian, lalu mengaktifkan keduanya kembali.

```sh
HERA_PROVISION=1 cargo test --locked
sudo python3 -B lab/isolation.py /opt/hera/hera hybrid --verify
sudo python3 -B lab/jobs.py /opt/hera/hera hybrid sftp worker composer cron
sudo python3 -B tests/wsl-panel.py
sudo python3 -B tests/wsl-ops.py
sudo python3 -B tests/wsl-mail.py
sudo python3 -B tests/wsl-mail-tenants.py
sudo python3 -B tests/wsl-mail-controls.py
sudo python3 -B tests/wsl-mail-continuity.py
sudo python3 -B tests/wsl-mail-notice-backoff.py
```

Uji DNS menggunakan paket Ubuntu yang diekstrak di direktori sementara. PowerDNS hanya mendengarkan di loopback. Opsi `--panel` memerlukan situs lab 3 bernama `selaras.example` tanpa profil DNS. Uji ini membuat profil dan kunci sementara dengan pembuatan eksklusif lalu membersihkannya. Hilangkan opsi tersebut untuk menguji agen tanpa dashboard. Uji OpenLiteSpeed memerlukan Docker dan menarik image berdasarkan digest jika belum tersedia.

```sh
work=$(mktemp -d)
(cd "$work" && apt download pdns-server pdns-backend-sqlite3 libluajit-5.1-2 python3-dnspython &&
  for package in *.deb; do dpkg-deb -x "$package" root; done)
sudo python3 -B tests/wsl-dns.py "$work/root" --panel
sudo python3 -B tests/wsl-openlitespeed.py
```

Jalankan pemeriksaan antarmuka dengan Node di Windows, Chrome, dependensi `ui` dan Playwright Core di `.tools`.

```powershell
npm --prefix ui run check
npm --prefix ui run build
node tests/mfa.cjs
node tests/mail-audit-csv.mjs
node tests/mail-cleanup-preview.cjs
node tests/ops-browser.cjs
# Uji browser MFA: setel HERA_BIN ke binary Windows GNU, atau HERA_URL + HERA_PASSWORDS ke server sementara
node tests/mfa-browser.cjs
```
