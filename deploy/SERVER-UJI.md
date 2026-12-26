# Persiapan server uji terpisah

Gunakan VM atau VPS Ubuntu 24.04 khusus dengan data sintetis dan akses operator yang sah. Jangan memakai server pelanggan atau database produksi. Jangan membuka panel ke internet: pilot panel dan situs uji hanya untuk lingkungan internal sebagaimana dijelaskan di README.

## Hasil VPS uji 21 Desember 2026

VPS Ubuntu 24.04 x86-64, 1 vCPU dan 4 GB RAM berhasil menjalankan lab dengan cgroup v2 dan AppArmor aktif. Source yang diuji berasal dari commit `9c03ef3` ditambah perubahan working tree, termasuk perbaikan ID situs. Sebanyak 26 tes Rust lulus. Tiga situs demo lulus pemeriksaan HTTP, isolasi, kuota dan volume; uji operasi file serta penghapusan dan pembatalan Native/Container juga lulus. Satu permintaan awal penjadwalan hapus menghasilkan HTTP 500; permintaan ulang dan rangkaian fixture baru lulus, tetapi penyebab awal belum diketahui.

Panel dan frontend situs mendengarkan di loopback; panel berhasil diakses melalui SSH tunnel. Setelah pengujian, sudo tanpa sandi sementara dicabut. Pada pemeriksaan sesaat sistem memiliki sekitar 3,1 GiB RAM tersedia dan 43 GiB disk bebas; ini bukan pengukuran kapasitas atau beban produksi. Backup fixture penghapusan dipertahankan di server. VPS reboot, pemulihan ke host terpisah, integrasi penyedia nyata dan audit independen belum diuji.

## Hasil VPS Ubuntu 24.04 profil Standard 25 Desember 2026

VPS Ubuntu 24.04.5 x86-64, 1 vCPU, RAM 3915 MiB, swap 0, disk 48 GB, systemd dan cgroup v2 (KVM) diuji dengan `deploy/install-vps.sh` dari commit `6d2a516` ditambah perubahan installer. Instalasi bersih memasang PPA `ondrej/php`, PHP 8.3.37 dan 8.4.28, Nginx, MariaDB bersama, Restic, Certbot, Git, phpMyAdmin, serta sembilan modul profil Standard; semuanya tercatat sehat. `modules.py apply --profile standard` tidak mengubah modul setelah deteksi; penanda `/var/lib/hera-agent` perlu mode `0711` agar tautan phpMyAdmin terlihat oleh pengguna panel. Pemasangan ulang idempoten lulus dan mempertahankan database.

Smoke test API dan layanan nyata lulus: login admin, `/api/php_versions` (8.3 dan 8.4 aktif), modul Standard sehat tanpa Container/Mail/PowerDNS terpasang, deploy situs Native `selaras.example` (loop ext4, unit systemd, soket PHP-FPM) sampai `ready` dan HTTP 200, pindah PHP 8.3→8.4 lalu kembali, serta login phpMyAdmin lewat cookie dengan pengguna database situs. Toggle modul `apply --remove phpmyadmin` lalu `--add phpmyadmin` menghentikan layanan, menghapus penanda, dan memulihkan layanan. Setelah satu situs berjalan, RAM terpakai sekitar 562 MiB dari 3915 MiB (sekitar 3352 MiB tersedia); ini pengukuran sesaat, bukan uji beban. Reboot VPS, profil RAM 1–2 GB, modul email/Container/PowerDNS, TLS nyata, dan restore host terpisah belum diuji pada VPS ini. Sudo tanpa sandi sementara hanya untuk pengujian.

## Hasil VPS 26 Desember 2026 (lanjutan)

VPS uji yang sama (Ubuntu 24.04.5, RAM 3915 MiB) dipakai untuk validasi lanjutan:

- **PHP 8.2-8.5**: paket PPA 8.2 dan 8.5 dipasang, migrasi panel menambah baris `php_versions`, dan situs uji `hera.203.0.113.10.nip.io` dipindah lewat API `/api/ops` `php_config` ke PHP 8.5.13, 8.2.36, lalu kembali ke 8.3.37; probe HTTP mengembalikan versi yang sesuai.
- **Module Manager Email + Roundcube**: `modules.py apply --add mail --add roundcube` awalnya gagal karena `spamass-milter` dikonfigurasi sebelum pengguna `postfix` ada dan proses yatim tertinggal. Installer diperbaiki agar memasang `postfix` lebih dulu, proses yatim dibersihkan, lalu pemasangan ulang berhasil; layanan `hera-mail-postfix`, `hera-mail-dovecot`, `hera-webmail`, `hera-mail-admin`, `spamd`, dan `spamass-milter` aktif dan modul tercatat sehat.
- **Container/Podman**: gate katalog disesuaikan menjadi minimum 3584 MiB dengan saran 4096 MiB agar VPS 4 GB yang terbaca 3915 MiB lolos dengan peringatan (bukan kegagalan). `modules.py apply --add container` memasang Podman + uidmap, modul sehat; situs `bumi.example` (Container) berhasil di-deploy sampai `ready`, HTTP 200, dan berada pada cgroup user dengan `memory.max=256 MiB`.
- **Docker**: container `python:3.12-slim` dengan `--memory=1024m` dan `--memory=2048m` melaporkan `sysinfo.memory_mb()` 1024/2048 serta profil `compact`/`light` dan batas runtime yang sesuai setelah `sysinfo` membaca cgroup v2.
- **PWA di Chrome**: `tests/pwa-browser.cjs` lulus di Chrome headless terhadap server Rust nyata: service worker aktif, cache memuat `/`, `/app.js`, `/manifest.webmanifest`, dan chunk lazy `/assets/chunks/`; `Page.getInstallabilityErrors` hanya melaporkan `in-incognito` (sesi uji), dan reload offline menampilkan shell aplikasi dari cache.
- **PowerDNS**: katalog menandai PowerDNS sebagai langkah manual. Paket `pdns-server` + backend SQLite dipasang manual, API 127.0.0.1:8081 diaktifkan dengan kunci root-only, lalu `modules.py detect` mencatat modul sehat. Ini bukan pemasangan otomatis dari Module Manager.
- **ACME/TLS nyata**: sertifikat produksi Let's Encrypt diterbitkan via HTTP-01 untuk `hera.203.0.113.10.nip.io` (`--cert-name hp_panel_5`), diunggah lewat `/api/ops` `cert_upload`, terpasang 0640 root:hera-nginx; HTTPS lokal 127.0.0.1:18443 dengan SNI domain mengembalikan 200 dan verifikasi sertifikat 0; `certbot renew --dry-run` lulus.
- **Reboot VPS**: setelah `systemctl reboot`, layanan panel, agen, monitor, database, situs, phpMyAdmin, mail, webmail, admin mail, spamd, dan spamass-milter kembali aktif; panel/manifest/situs HTTP/situs HTTPS/webmail/phpMyAdmin merespons 200. Panel dan seluruh data uji (termasuk situs 5, modul mail, PowerDNS, dan sertifikat) tetap berada di VPS uji.
- **Profil RAM 1-2 GB (batas kernel pada VPS nyata)**: VPS yang sama di-boot dengan parameter kernel `mem=1024M` lalu `mem=2048M` setelah layanan tambahan (mail, Roundcube, PowerDNS, situs 5) dinonaktifkan sementara. Pada `mem=1024M`, `MemTotal` 895 MiB, `sysinfo.profile()` = `compact`, MariaDB dibangkitkan dengan `max_connections=12`/`innodb-buffer-pool-size=32M`, FPM situs `pm.max_children=1`, OPcache `16M`/`max_accelerated_files=2000`, monitor interval 30 detik; panel, manifest, situs, dan phpMyAdmin merespons 200; peralihan PHP 8.3.37 -> 8.4.28 -> 8.3.37 berhasil; `MemAvailable` akhir sekitar 439 MiB dan tidak ada OOM kernel. Pada `mem=2048M`, `MemTotal` 1902 MiB, profil `light`, MariaDB `max_connections=16`/`pool 64M`, FPM `pm.max_children=2`, OPcache `32M`/`5000`, monitor 20 detik; panel, situs, phpMyAdmin, dan peralihan PHP yang sama lulus; `MemAvailable` sekitar 1436 MiB, tanpa OOM. Boot kemudian dikembalikan ke RAM 4 GB (3915 MiB), konfigurasi standard dibangkitkan ulang, layanan tambahan diaktifkan lagi, dan panel/situs 3/situs 5 HTTPS/webmail/phpMyAdmin kembali 200.

Yang tetap belum tervalidasi: VM/VPS dengan RAM fisik 2 GB (1 GB sudah diuji di VPS kedua), restore seluruh state panel ke host terpisah (restore situs lintas host sudah lulus), PWA yang dipasang di perangkat fisik, integrasi GitHub/Cloudflare dengan kredensial akun nyata, dan audit independen. Sudo tanpa sandi sementara masih dipakai untuk pengujian.

## VPS kedua (1 core/1 GB) dan restore lintas host 26 Desember 2026

VPS kedua terpisah: `panel2` / `203.0.113.11`, Ubuntu 24.04.5 x86_64, 1 core, RAM 961 MiB, disk 19 GB, KVM. Ditambahkan swap 2 GB. Karena akses IPv6 ke Launchpad timeout, `/etc/gai.conf` diberi preferensi IPv4 agar PPA dapat ditambahkan.

- **Instalasi fisik 1 GB**: `deploy/install-vps.sh` profil Standard selesai; sembilan modul Standard sehat. `sysinfo.profile()` = compact, MariaDB dibangkitkan dengan `max-connections=12`/`innodb-buffer-pool-size=32M`, phpMyAdmin `pm.max_children=2`, PHP-FPM situs memakai `pm.max_children=1`, OPcache 16M/2000, monitor 30 detik, agen 1 worker. Panel, manifest, PWA, dan phpMyAdmin merespons 200. RAM terpakai sekitar 500 MiB dengan swap hampir tidak terpakai.
- **Restore situs lintas host**: di VPS utama dibuat penanda file `www/restore-test.txt` dan tabel `restore_check` pada situs 5, lalu backup Restic dijalankan (snapshot `9d433eb4...`, repo 1.1 MB). Repo dan kunci disalin ke VPS kedua; situs 5 dibuat dan di-deploy lalu `restore_full` dijalankan lewat API panel dengan kata sandi admin. Hasil: state `done`, checksum SHA-256 kedua file uji sama, baris `restore_check` sama, situs HTTP 200.
- **Bug yang ditemukan dan diperbaiki**: `stage_volume` menyalin volume dengan `cp -a` sehingga UID/GID host lama (1002) terbawa ke host baru yang user situsnya ber-UID 1001; file menjadi milik UID tak dikenal dan situs tidak bisa menulis. Perbaikan memetakan kepemilikan seluruh isi volume ke user situs tujuan (kecuali `lost+found`). Restore diulang: file menjadi `1001:1001`, uji tulis sebagai `hp_panel_5` berhasil, HTTP 200, checksum dan database tetap sama.
- **Upgrade RAM 1 GB -> 2 GB**: RAM fisik VPS kedua dinaikkan sehingga `MemTotal` menjadi 1968 MiB dan `sysinfo.profile()` menjadi `light`. Konfigurasi compact dari boot 1 GB tidak otomatis berubah; runtime diterapkan ulang: MariaDB 16 koneksi/pool 64M, phpMyAdmin 2 worker, situs 5 FPM 2 worker, OPcache 32M/5000, agen 2 worker, monitor 20 detik. Semua layanan aktif, panel dan situs 5 merespons 200, RAM terpakai sekitar 445 MiB dengan 1522 MiB tersedia; swap 2 GB tetap terpasang.
- **Bug default PHP**: deploy situs baru memilih versi enabled terkecil; setelah 8.2 ditambahkan, situs baru mendapat 8.2. Query diperbaiki agar memilih 8.3 bila aktif, lalu versi enabled tertinggi. Ini ditemukan saat site baru panel2 mendapat 8.2 sementara sumber 8.3.

Belum divalidasi: VPS fisik 2 GB, restore seluruh panel/state host (bukan hanya situs), audit independen, dan integrasi GitHub/Cloudflare dengan kredensial nyata.

## Pembaruan validasi lokal 25 Desember 2026

Profil dasar (`Standard`: panel, Nginx, PHP multi-versi 8.3/8.4, isolasi Native, MariaDB bersama, Git/GitHub, phpMyAdmin, backup, monitoring) dan gerbang RAM modul ditambahkan. Pengukuran langsung pada VM/VPS dengan RAM 1 GB dan 2 GB belum dilakukan; VPS uji sebelumnya memakai 4 GB. Sebelum mengklaim dukungan 1–2 GB, siapkan VM Ubuntu 24.04 dengan RAM tersebut dan jalankan `tests/wsl-panel.py`, `tests/wsl-ops.py`, `tests/wsl-gateway.py`, `tests/wsl-php-config.py`, `tests/wsl-php-versions.py`, dan `tests/wsl-phpmyadmin.py` sambil memantau `MemAvailable`, swap, dan OOM.

Di WSL Ubuntu 24.04 (bukan VPS baru) 27 unit test Rust, 6 CLI test, uji API Node (termasuk `tests/mfa.cjs`), uji browser MFA di Chrome terhadap server WSL sementara, suite Python unit/integrasi CI yang tidak memerlukan lab (termasuk `tests/dbconnect.py`), typecheck/build UI dan pemindai i18n lulus. Uji lab WSL terbatas (`wsl-panel`, `wsl-ops`, `wsl-file-volume`, `wsl-restore`, `wsl-resize`, `wsl-database-move`, `wsl-purge` Native/Container) juga lulus. Setelah stack email, rclone 1.76.1 dan Docker dipasang, `wsl-mail` sampai `wsl-mail-continuity` (termasuk S3, retry, notifikasi dan continuity), `wsl-dns --panel`, `wsl-openlitespeed` dengan image asli, serta tiga skenario `wsl-reboot` (reboot bersih, backup berjalan, instalasi WordPress Native berjalan) lulus; tiga tes lab lama diperbaiki agar mengikuti perilaku notice backoff, domain dinamis dan `cfdns`. Perubahan mencakup SQLite WAL dengan `busy_timeout` 10 detik dan izin grup `hera-data`, hardening `hera-agent.service`, logging JSON terstruktur (termasuk event keamanan `security.*`), serta verifikasi dua faktor TOTP opsional dengan verifikasi sandi saat pendaftaran, pencabutan sesi lain saat aktivasi dan kode pemulihan 100-bit yang dihapus setelah dipakai. Unit `hera-agent.service` sudah dipasang ulang dan aktif di lab; `ProtectSystem`/`ProtectKernel*` dan `NoNewPrivileges` sengaja tidak dipakai agar mount situs baru dan Podman rootless berfungsi. Pembaruan lanjutan 25 Desember 2026 lulus untuk restore database tambahan dengan rollback/recovery (`wsl-restore.py`), validasi sertifikat domain+alias/SAN/wildcard (`wsl-certificate.py`), antispam mailbox di Sieve dengan Dovecot nyata (`wsl-mail-antispam.py`), OpenLiteSpeed Docker ke PHP-FPM situs nyata (`wsl-ols-php.py`), serta hak akses pengguna database pada database utama dan database tambahan dengan pencabutan saat database dihapus (`wsl-database-users.py`, `wsl-database-move.py`) dan akun SFTP hanya baca yang menolak unggahan (`wsl-sftp.py`); uji layanan OLS produksi di systemd/VPS, aset WordPress/login staging lewat OLS, dan restore ke host terpisah tetap belum diuji. Gunakan prosedur di bawah pada VPS/server uji untuk memvalidasi ulang, lalu lanjutkan ke butir 4 dan 5 sebelum mempertimbangkan produksi.

## Pemeriksaan awal

Setelah server tersedia dan aksesnya diberikan melalui mekanisme yang disetujui, catat versi OS dan kernel, arsitektur, ruang disk, RAM, status systemd, cgroup v2 dan AppArmor. Periksa port dan layanan yang sudah ada sebelum memasang paket. Jangan menghentikan layanan yang tidak dibuat untuk lab. Tinjau `README.md`, `deploy/PILOT.md`, `deploy/OPERASI.md`, dan installer sebelum menjalankan perintah yang mengubah sistem.

Di root source tepercaya, bangun UI dan binary Linux, lalu jalankan pemeriksaan proyek dan host:

```sh
npm --prefix ui ci
npm --prefix ui run check
npm --prefix ui run build
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cargo build --locked
./target/debug/hera doctor
```

Catat keluaran `doctor`, termasuk AppArmor. Perintah tersebut tidak membuktikan seluruh isolasi; verifikasi juga delegasi cgroup, Podman rootless, volume dan socket sesuai prosedur lab. Jika prasyarat gagal, hentikan persiapan dan selidiki; jangan menonaktifkan kontrol keamanan untuk memaksa lulus.

## Validasi sebelum mempertimbangkan produksi

1. Siapkan DNS dan akun sintetis, lalu uji provisioning Native dan Container, kuota, batas antar situs, penangguhan, penghapusan dan pembatalan.
2. Uji backup dan restore secara terpisah, termasuk memulihkan salinan ke host uji lain dan mengukur konsistensi file/database. Simpan kunci backup secara terpisah; jangan menaruhnya di Git atau laporan.
3. Uji restart saat idle dan saat pekerjaan aktif, serta periksa pemulihan setelah kegagalan dan status setiap layanan.
4. Setelah pemilik menentukan repositori dan zona uji, uji GitHub dan Cloudflare dengan izin minimum. Jangan gunakan zona atau token produksi untuk percobaan awal.
5. Serahkan versi dan konfigurasi yang tepat kepada auditor independen menggunakan [ruang lingkup audit](AUDIT-SCOPE.md). Perbaiki dan uji ulang temuan sebelum menerima kode pelanggan publik.

Uji WSL bukan bukti keamanan server ini. Catat perintah, versi, hasil, keterbatasan dan pembersihan fixture tanpa menyimpan kata sandi, token, kunci privat atau data pelanggan.
