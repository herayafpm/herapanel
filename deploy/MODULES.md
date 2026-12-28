# Module Manager

Katalog modul HeraPanel (`lab/modules.json`), perencana, dan pemasang dalam satu program: `lab/modules.py`.
Dashboard (menu **Module Manager**, hanya admin, mode WSL) hanya **merencanakan**. Perubahan nyata dijalankan admin di
server dengan perintah yang ditampilkan dashboard.

## Profil

| Profil | Dipasang | Opsional |
| --- | --- | --- |
| Minimal | modul wajib saja | MariaDB, Git, phpMyAdmin |
| Standard (default) | Minimal + MariaDB, Git, phpMyAdmin | Container, Reseller |
| Full Hosting | Standard + Mail, Roundcube, PowerDNS, Reseller | Container |

Profil **Standard** adalah profil dasar yang dipakai saat instalasi baru. Profil ini memasang panel, Nginx, PHP multi-versi
(8.2, 8.3, 8.4, dan 8.5), isolasi Native, backup, monitoring, MariaDB bersama, Git deployment/GitHub, dan phpMyAdmin lokal.
Podman/Container, email, PowerDNS, ClamAV, dan instance MariaDB khusus tidak dipasang otomatis dan ditambahkan
belakangan.

Modul wajib (Core, Nginx, PHP, Isolasi Native, Backup, Monitoring) tidak bisa dinonaktifkan. Memilih profil menambah
modulnya tanpa mencopot modul lain yang sudah ada. Setiap modul memiliki batas RAM minimum (`min_ram_mb`) dan saran RAM
(`recommended_ram_mb`); rencana yang melampaui RAM host ditolak untuk modul berat atau diberi peringatan. Contohnya
Container membutuhkan minimal 3584 MiB dan email minimal 2048 MiB dengan saran 4096 MiB; 4 GB VPS yang terbaca ~3915 MiB lolos dengan peringatan.

## Aturan rencana

- Dependensi dipasang lebih dulu dan diberi alasan ("dependensi X").
- Modul yang `available: false` ditahan beserta alasannya; modul `experimental` (OpenLiteSpeed) boleh direncanakan tetapi membawa peringatan.
- Web server dipilih dengan `--web-server nginx|openlitespeed` saat instalasi baru ([OPENLITESPEED.md](OPENLITESPEED.md)). Pilihan itu mengganti modul wajib dan dependensinya. Pergantian pada instalasi yang sudah berjalan ditolak.
- Konflik (Nginx vs OpenLiteSpeed) menahan rencana.
- Modul tidak bisa dinonaktifkan selama modul aktif lain membutuhkannya atau masih dipakai (situs terpasang memakai database, domain email, akun reseller, hook Git aktif, zona PowerDNS).
- Menonaktifkan menghentikan layanan modul dan **mempertahankan semua data**. Penghapusan permanen tidak ada di alat ini.
- Rencana yang berisi modul bertanda manual (Core, Monitoring, OpenLiteSpeed) tidak dijalankan; pasang manual lalu `modules.py detect`.
- Menonaktifkan modul menjalankan layanan berhenti dan skrip pembersihan modul (misalnya penanda phpMyAdmin dihapus) tanpa menghapus data.

## Menjalankan

```bash
sudo python3 /opt/hera/lab/modules.py status
sudo python3 /opt/hera/lab/modules.py plan  --profile standard
sudo python3 /opt/hera/lab/modules.py apply --profile standard --dry-run
sudo python3 /opt/hera/lab/modules.py apply --profile standard
sudo python3 /opt/hera/lab/modules.py detect
```

Di VPS Ubuntu 24.04 baru, `deploy/install-vps.sh` memasang prasyarat (termasuk PPA `ondrej/php` untuk PHP 8.2/8.4/8.5) dan menjalankan profil `standard` sekaligus; lihat [referensi instalasi](../docs/REFERENSI.md#instalasi-vps-ubuntu-2404).

`apply` memakai kunci (satu proses sekaligus), memasang satu modul per langkah, memeriksa kesehatannya sebelum mencatat,
dan menyimpan status (`/var/lib/hera-agent/modules.json`, 0600) setelah tiap modul. Bila gagal ia berhenti di modul itu;
jalankan lagi setelah memperbaikinya, rencana dihitung ulang dari yang tercatat.

## Cara kerja dengan dashboard

Agen melaporkan status modul tiap 30 detik ke tabel `modules` dan menjawab permintaan di `module_plans`. Panel tidak
pernah mengubah server. Satu permintaan rencana per admin menunggu jawaban pada satu waktu.

## Status pengujian

Teruji tanpa server: perencana, urutan, konflik, alasan penahan, gerbang RAM dan peringatan, profil `standard`, penerapan
dengan pelari palsu (gagal, lanjut, dry run, kunci, mode berkas), sisi agen dengan skema nyata (`tests/modules.py`), API
panel asli termasuk penolakan menonaktifkan versi PHP terpakai/terakhir (`tests/modules.cjs`).

Teruji di lab WSL: `detect`, `plan --profile standard`, serta `apply --remove phpmyadmin` dan `apply --add phpmyadmin`
(penanda layanan dan tautan panel hilang lalu pulih) melalui `tests/wsl-phpmyadmin.py`. Penonaktifan/aktivasi kembali versi
PHP lewat `/api/php_versions` dan siklus situs nyata diuji `tests/wsl-php-versions.py`; konfigurasi PHP 8.2-8.5 diuji
`tests/wsl-php-config.py` dan `tests/wsl-php-versions.py`.

Teruji di VPS Ubuntu 24.04.5 1 vCPU/4 GB: `deploy/install-vps.sh` memasang profil `standard` dari VPS bersih,
dijalankan ulang tanpa menimpa database, toggle `apply --remove phpmyadmin`/`apply --add phpmyadmin` bekerja, deploy situs
Native, pindah PHP 8.2/8.3/8.4/8.5, login phpMyAdmin, reboot VPS, ACME Let's Encrypt nyata, serta HTTPS lokal. Modul
`mail` + `roundcube` dipasang lewat Module Manager setelah memperbaiki urutan paket `postfix` sebelum `spamass-milter`;
keduanya sehat dan layanan aktif setelah reboot. Modul `container` dipasang lewat Module Manager setelah gate minimum disesuaikan ke 3584 MiB; situs Container `bumi.example` siap dan HTTP 200. PowerDNS awalnya dipasang manual; sejak 28 Desember 2026 modul memasang `pdns-server` + `pdns-backend-sqlite3`, membuat skema SQLite dan `/etc/powerdns/pdns.d/hera.conf` loopback dengan API key acak, lalu memverifikasi API 127.0.0.1:8081.

**Diuji 27 Desember 2026 (panel2):** instalasi bersih Ubuntu 24.04.5 4 GB dengan `--web-server openlitespeed` berhasil (paket OLS 1.9.6 resmi dipasang manual lebih dulu): modul `core`, `openlitespeed`, `php`, `native`, `backup`, `monitoring`, `mariadb`, `git`, `phpmyadmin` sehat, `webserver` tidak terpasang, situs Native + staging Basic auth + probe OLS lulus. Setelah memasang `mail`, `roundcube`, `container` lewat Module Manager, snapshot state lengkap VPS utama (Email + Roundcube + Container) berhasil direstore lintas host ke panel2 dengan pilihan OpenLiteSpeed target dipertahankan; situs Native/Container, login IMAP/SMTP, webmail, panel, phpMyAdmin, dan seluruh modul (termasuk PowerDNS manual) sehat. Detail di [OPENLITESPEED.md](OPENLITESPEED.md) dan [SERVER-UJI.md](SERVER-UJI.md).

Regresi 27 Desember 2026: installer final `--web-server nginx` lulus di panel2 setelah reset manual (modul Standard sehat, situs Native + staging, phpMyAdmin, backup awal), dan restore snapshot OpenLiteSpeed `ad181e24...` ke target Nginx lulus dengan pilihan target dipertahankan (modul `webserver` aktif, `openlitespeed` tidak terpasang; situs 3/4/5, HTTPS, Email/IMAP/SMTP, Container, PowerDNS sehat).

PowerDNS otomatis diuji 28 Desember 2026 di panel2: setelah paket/config/database lama dihapus, `modules.py apply --add powerdns` memasang paket dan menjalankan `deploy/install-powerdns.py`, membuat `/var/lib/powerdns/pdns.sqlite3` + `/etc/powerdns/pdns.d/hera.conf` (API key acak), API 127.0.0.1:8081 merespons 200, zona uji dapat dibuat/dihapus, dan pemasangan ulang mempertahankan config/API key (`config_preserved=yes`, 0 modul diubah). State `/etc/powerdns` + `/var/lib/powerdns` ikut snapshot/restore state panel; target tetap memerlukan paket/akun `pdns` saat restore.

Modul Reseller di VPS diuji 28 Desember 2026 di panel2 dengan akun reseller nyata `studio`: awalnya `belum terpasang`, `modules.py apply --add reseller` memasang flag sehat; `plan --remove reseller` ditolak (`1 akun reseller masih ada.`) dan `apply` keluar 1; setelah peran akun sementara diubah untuk uji lalu dikembalikan, `apply --remove reseller` menonaktifkan flag (1 modul diubah), `apply --add reseller` mengaktifkannya kembali, dan tabel `modules` agen menunjukkan `installed=1 enabled=1 healthy=1` untuk reseller. Modul PowerDNS otomatis, email/Roundcube, dan Container juga sudah diuji di VPS panel2. **Titik pulih dan penerapan dari dashboard (28 Desember 2026):** `modules.py apply --checkpoint` membuat snapshot state panel lewat `panelstate.py backup --keep 7` lalu memverifikasi ID-nya muncul di daftar snapshot sebelum menerapkan perubahan; perintah yang ditampilkan dashboard menyertakan `--checkpoint`, dan `create_checkpoint` diuji unit di `tests/modules.py`. Tombol **Terapkan dari dashboard** menulis permintaan ke `module_actions`; agen menjalankan `lab/module-runner.py` di unit transient `hp-modules-<id>` (di luar `hera-agent` agar backup checkpoint yang menghentikan layanan Hera tidak memutus penerapan) lalu helper menjalankan `modules.py apply --checkpoint` dan menyimpan hasil aman ke database. Diuji hidup di panel2: rencana `add reseller` → checkpoint `b275de98...` → `reseller sehat`; layanan dan situs 200 (`MODULE_APPLY_DASHBOARD_OK`). Diuji ulang di panel2 OS hasil rebuild 28 Desember 2026: pemasangan modul `mail`/`roundcube`/`container`/`powerdns`/`reseller` lewat CLI dengan checkpoint `83dad483...` (semua sehat), lalu apply dari dashboard untuk disable/enable PowerDNS dengan checkpoint `af47995b5b36...` dan `c79ed7987438...`, config PowerDNS dipertahankan, situs 3/4 200 dan staging 401 (`MODULE_APPLY_DASHBOARD_OK`). `tests/agent-modules.py` menguji klaim/penugasan unit dan jalur gagal. **Migrasi web server pada instalasi berjalan (28 Desember 2026):** `lab/webserver-migrate.py --to nginx|openlitespeed` (root, target binary harus sudah terpasang: paket Nginx atau `/usr/local/lsws/bin/openlitespeed`) membuat checkpoint state terverifikasi, menghentikan `hera-sites` lama, memperbarui `/etc/hera/web_server` + registry modul, me-restart agen untuk merender/menjalankan frontend target, dan memverifikasi semua situs `ready` HTTP 200; kegagalan mengembalikan pilihan/registry lama dan frontend lama. Diuji hidup di panel2: OLS→Nginx (checkpoint `ea727ae3...`, 3/3 situs 200, `webserver sehat`) lalu Nginx→OLS (checkpoint `598b455d...`, 3/3 situs 200). Rencana Module Manager tetap tidak menawarkan pergantian web server; migrasi dari dashboard ditambahkan 28 Desember 2026 lewat tombol **Migrasi web server** (API `action:"migrate"` dengan target `web_server`, tabel `module_migrations`, agen menjalankan `lab/migration-runner.py` lewat unit transient `hp-migrate-<id>`). Diuji hidup di panel2 pada OS hasil rebuild dengan Chrome Windows 159: Nginx→OpenLiteSpeed (checkpoint `add373f919bb...`) lalu OpenLiteSpeed→Nginx (checkpoint `d4ecf101a60b...`), situs 3 200 dan staging 401 setelah tiap arah, final Nginx, `webserver sehat`, `openlitespeed terpasang, nonaktif` (`MIGRATION_UI_BROWSER_OK`). Target tidak tersedia diuji live lewat API dashboard: error `Target belum terpasang`, tanpa checkpoint, web server dan situs tetap Nginx (`MIGRATION_FAILURE_LIVE_OK`); rollback setelah verifikasi target gagal diuji unit di `tests/webserver-migrate.py`. Uji ini juga menemukan dan memperbaiki `panelstate.py backup`: jika penghentian layanan gagal, layanan yang sempat berhenti kini dimulai kembali lewat blok `finally` yang sama. **Belum ada:** PWA standalone di perangkat mobile fisik (Chrome Windows fisik dan emulator Android 14 sudah diverifikasi pada 27 Des 2026; perangkat fisik Android/iOS belum). Profil RAM fisik 1 GB dan 2 GB sudah diuji di VPS kedua (lihat SERVER-UJI.md).
