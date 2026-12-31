# OpenLiteSpeed (eksperimental)

**Catatan publikasi:** alamat IP publik, hostname penyedia, PTR, dan fingerprint host key di dokumen ini telah disensor dengan placeholder atau alamat dokumentasi (TEST-NET); hasil dan angka pengujian tidak diubah.

OpenLiteSpeed adalah pilihan kedua untuk web server publik. Pilihan dibuat **saat instalasi baru** dan disimpan di
`/etc/hera/web_server` (`nginx` atau `openlitespeed`). Mengganti web server pada instalasi yang berjalan **tidak**
didukung dan ditolak perencana; itu memerlukan rencana migrasi tersendiri (lihat RANCANGAN.md).

## Cara kerja

- Model situs yang sama (`web.panel_model`) dipakai Nginx dan OpenLiteSpeed: gateway front controller generik
  (`/app/front.php`), dokumen root (`/data/www` atau `.hera-releases/<versi>`), fallback routing, sertifikat,
  penjaga restore dan login staging. Keduanya tidak bisa berbeda soal itu.
- Vhost OpenLiteSpeed memakai `context /` dengan `location /app/` dan `allowBrowse 1`, rewrite semua rute ke
  `/front.php` (gateway PHP generik), aturan `[E=HERA_DOCROOT:...]`/`[E=HERA_FALLBACK:...]` untuk meneruskan
  pengaturan routing ke PHP-FPM, context perlindungan folder dengan `location /app/front.php` dan realm/auth, serta
  `scriptHandler { add fcgi:hera-<id> php }` yang mengarah ke soket FastCGI PHP-FPM situs. Bentuk `type fcgi`/`handler`
  pada context lama tidak dipakai karena OLS tidak memetakan skrip PHP pada context direktori dengan benar untuk
  permintaan terautentikasi. `extprocessor` memakai `persistConn 0`: koneksi persisten dari beberapa worker OLS dapat
  menahan seluruh `pm.max_children` PHP-FPM situs sehingga permintaan berikutnya menggantung.
- PHP berjalan lewat **FastCGI ke PHP-FPM situs yang sudah ada** (soket per situs, layanan systemd atau Podman per
  situs), persis seperti Nginx. Isolasi situs tidak berubah. LSAPI/LSPHP tidak dipakai, sehingga tidak ada
  identitas bersama atau suEXEC yang perlu dibuktikan.
- `lab/ols.py` menulis satu **revisi** konfigurasi lengkap di `<base>/ols/revisions/<waktu>/`, mengujinya, lalu
  menukar symlink `current` secara atomik dan me-restart `hera-sites`. Bila uji atau restart gagal, revisi sebelumnya
  tetap atau dipulihkan. Tiga revisi terakhir disimpan. Unit memakai `ExecStart=... -n`; `reload`/SIGUSR1 pada mode itu
  meninggalkan master lama dan tidak memuat konfigurasi baru, sehingga setiap perubahan rute memakai `systemctl restart`
  singkat. `prepare_gateway` menyalin gateway generik ke `/app/front.php` di host (PHP-FPM situs melihat salinannya di
  chroot masing-masing).
- Setiap nilai yang masuk ke berkas konfigurasi (domain, nama, jalur, token) diperiksa ketat; nilai yang memuat baris
  baru, spasi atau kurung ditolak.

## Perbedaan dengan Nginx

| Hal | Nginx | OpenLiteSpeed |
| --- | --- | --- |
| Semua rute ke aplikasi | `location /` ke gateway `/app/front.php` | rewrite semua rute ke `/front.php` dengan context `/app/` |
| Jawaban route tak dikenal | diteruskan ke gateway: fallback situs (`index.php`/404/custom) | sama, melalui gateway |
| Env routing | `fastcgi_param HERA_DOCROOT/HERA_FALLBACK` | rewrite `[E=HERA_DOCROOT:...]`/`[E=HERA_FALLBACK:...]` |
| Penjaga restore | 503 tanpa header rahasia | 403 tanpa header rahasia |
| Probe staging | header rahasia melewati login | listener probe terpisah `127.0.0.1:18789` tanpa login; tanpa rahasia |
| Host tak dikenal di TLS | handshake ditolak | sertifikat situs pertama dipakai sebagai bawaan listener |
| Pengguna proses | `hera-nginx` | `root` memulai, pekerja turun ke `hera-nginx` |

## Yang teruji dan yang belum

Teruji tanpa OpenLiteSpeed (`python3 -B tests/agent-ols.py`, `tests/modules.py`): teks konfigurasi setiap kasus
(situs biasa, fallback custom/404, restore, staging berlogin, staging tertutup, TLS), validasi nilai berbahaya,
peralihan revisi, pemulihan saat uji atau muat ulang gagal, pemilihan web server oleh agen dan probe, perencana
(pilihan, penolakan pergantian, peringatan eksperimental).

Pilot terisolasi `tests/wsl-openlitespeed.py` dengan image OpenLiteSpeed asli di Docker lulus untuk dua UID uji
(32101 dan 32102): proses PHP berjalan dengan identitas terpisah, soket `lsphp`, batas cgroup, penolakan konfigurasi
salah dan pemulihan setelah restart. `tests/wsl-ols-config.py` menjalankan `openlitespeed -t` dengan biner nyata di
Docker untuk konfigurasi hasil `lab/ols.py`; `tests/wsl-ols-runtime.py` menjalankan OpenLiteSpeed nyata di container
terisolasi dan memverifikasi pengalihan persis/prefiks, perlindungan folder HTTP Basic (401 tanpa kredensial, 503 tanpa
PHP-FPM saat kredensial benar), blokir IP, alias host, log akses per situs dan rollback. `tests/wsl-ols-php.py`
menjalankan OpenLiteSpeed Docker dengan soket PHP-FPM situs nyata dari lab dan membuktikan gateway generik: halaman
PHP/statis, fallback `404`, Host alias, dan Basic Auth 401/404 untuk folder `/members-*` beserta subjalurnya.
`tests/wsl-ols-staging.py` menjalankan OLS asli di Docker dengan situs staging ber-htpasswd dan memverifikasi login
staging di lapisan OLS: tanpa kredensial atau kredensial salah menjawab 401 dengan `WWW-Authenticate: Basic realm="Staging"`,
header `X-Hera-Probe` salah tetap 401, kredensial benar lolos ke gateway (503 karena container uji ini tidak menyediakan
PHP-FPM), listener probe terpisah `18789` tetap dapat dijangkau tanpa login/rahasia, dan staging tertutup tanpa htpasswd
menjawab 403 baik tanpa maupun dengan kredensial. `tests/wsl-ols-staging-php.py` melanjutkan uji yang sama ke soket
PHP-FPM situs nyata: tanpa kredensial/salah atau hanya header `X-Hera-Probe` tetap 401, kredensial benar menjalankan
PHP (`sapi=fpm-fcgi`), header `X-Robots-Tag: noindex, nofollow` terkirim, berkas statis terlayani, dan listener probe
`18789` melayani PHP tanpa login; header `X-Hera-Probe` yang disuntikkan klien tidak pernah membuka login. Berbeda dengan
Nginx, OLS tidak memakai header rahasia di listener publik (agen memakai listener probe terpisah), sehingga header dari
klien terautentikasi tidak dianggap rahasia. `tests/wsl-logrotate.py` menguji kebijakan `/etc/logrotate.d/hera-sites`
dari `sitelogs.prepare()` dengan biner `logrotate` nyata dan penulis yang menahan file log terbuka: `copytruncate`,
`delaycompress`, `compress`, dan `rotate 4` menghasilkan `.1` plus `.2.gz`–`.4.gz` tanpa log aktif sparse/terlalu besar.
Uji Docker tersebut memakai biner OpenLiteSpeed asli tetapi bukan unit systemd VPS; hasil instalasi VPS nyata di bawah
melengkapi jalur tersebut.

**Uji systemd VPS (26 Desember 2026, panel2):** paket OpenLiteSpeed 1.9.6 resmi diunduh dari `openlitespeed.org`, dipasang dengan `install.sh` (`USE_LSPHP7=no`), lalu unit systemd smoke dengan konfigurasi hasil `lab/ols.py` dijalankan. Uji ini menemukan dan memperbaiki bug produksi: runtime OLS mengabaikan `-c` sehingga konfigurasi harus disalin ke `/usr/local/lsws/conf/httpd_config.conf`; direktori `logs/error.log`, `cgid`, `autoupdate`, `tmp` membutuhkan izin tulis saat `ProtectSystem=strict`; `ols.apply` harus membuat `log`/`empty` di dalam revisi; unit memakai `ExecStart={bin} -n` dan `ReadWritePaths={root} {logs} /usr/local/lsws`. Smoke unit aktif, listener `127.0.0.1:28788`/`28789` terbuka, `/` menjawab 503 tanpa PHP-FPM, `/promo` 301, dan `/old/x` 302. Semua berkas/unit/proses uji dihapus setelah smoke.

**Instalasi bersih VPS dengan pilihan OpenLiteSpeed (27 Desember 2026, panel2):** Ubuntu 24.04.5, 1 vCPU, RAM 4 GB (3916 MiB), disk 19 GB. Paket OpenLiteSpeed 1.9.6 resmi dipasang manual (`openlitespeed-1.9.6.tgz`, `USE_LSPHP7=no`, `install.sh`), lalu `deploy/install-vps.sh <binary> --web-server openlitespeed` dijalankan dari source. Hasil:

- Installer menolak pergantian pilihan, memeriksa `/usr/local/lsws/bin/openlitespeed`, menambah PPA `ondrej/php` manual lewat Launchpad API + keyserver Ubuntu dengan IPv4 paksa (tanpa `launchpadlib` yang menggantung), menulis `/etc/hera/web_server=openlitespeed`, dan menjalankan `modules.py detect/apply --profile standard --web-server openlitespeed`. Pengujian menemukan `nginx.service` masih aktif di port 80 dan webAdmin OLS masih bind `*:7080`; installer kemudian diperbaiki untuk menonaktifkan `nginx.service`/`lshttpd.service`/`openlitespeed.service` dan memindahkan webAdmin ke `127.0.0.1:7080`, lalu perbaikan diterapkan manual di panel2. Installer final dengan baris-baris ini awalnya baru diverifikasi `bash -n` + tes unit/konfigurasi; pada 28 Desember 2026 panel2 di-rebuild total dari penyedia dan fresh install Nginx diuji, lalu panel2 di-rebuild ulang dan fresh install OLS dengan installer final lulus juga (lihat bagian berikut).
- Modul sehat: `core`, `openlitespeed`, `php`, `native`, `backup`, `monitoring`, `mariadb`, `git`, `phpmyadmin`; `webserver` belum terpasang. Panel 8787, phpMyAdmin 19444, dan backup awal (status `ok=true`) berfungsi.
- Situs Native panel2 (`selaras.example`) di-deploy lewat API sampai `ready`, HTTP 200; staging (`staging.selaras.example`) dibuat dan siap: tanpa kredensial 401 dengan `WWW-Authenticate: Basic realm="Staging"` dan `X-Robots-Tag: noindex, nofollow`, kredensial salah/header `X-Hera-Probe` 401, kredensial benar 200, listener probe terpisah `18789` 200 tanpa login. Hanya satu master OLS hidup, listener loopback saja (`8787`, `18788`, `18789`, `18443`, `19444`, `7080`), log OLS tanpa `ERROR`.
- Bug yang ditemukan dan diperbaiki pada uji nyata ini: (1) OLS memerlukan salinan gateway di `/app/front.php` host (`prepare_gateway`); (2) unit memerlukan `BindPaths=/dev/shm`, `CAP_FOWNER`, `SuccessExitStatus=255`, dan konfigurasi server-level `accesslog` agar startup bersih; (3) `systemctl reload-or-restart` dengan `ExecReload=kill -USR1` pada mode `-n` membuat master baru yatim dan tidak memuat rute baru — `ols.apply` sekarang `systemctl restart` dan `ExecReload` dihapus; (4) installer menonaktifkan Nginx port 80 dan membatasi webAdmin ke loopback; (5) `modules.py detect` melewati modul web server lawan pilihan. Regresi: `tests/agent-ols.py`, `tests/modules.py`.

**Rebuild OS bersih kedua dan fresh OpenLiteSpeed dengan installer final (28 Desember 2026, panel2):** Penyedia me-rebuild panel2 menjadi Ubuntu 24.04.5 bersih (1 vCPU, RAM 3916 MiB, disk 19 GB, KVM; IP tetap `203.0.113.12`; host key ED25519 baru `<fingerprint-ED25519-panel2-3>`). Paket OpenLiteSpeed 1.9.6 resmi dipasang manual (`openlitespeed-1.9.6.tgz`, `USE_LSPHP7=no`, `install.sh`), unit `lshttpd`/`openlitespeed` dinonaktifkan, dan webAdmin dibatasi ke `127.0.0.1:7080`. `deploy/install-vps.sh <binary> --web-server openlitespeed` dari source commit `1dee502` (binary debug di-strip SHA-256 `964f0882fcc19c9fc47e4349d804720acd8bf4d41af2d50b500c4e03c029d80c`) selesai 11:46:43–11:49:49 UTC (3 menit 6 detik):
- `/etc/hera/web_server=openlitespeed`; 9 modul sehat (`core`, `openlitespeed`, `php`, `native`, `backup`, `monitoring`, `mariadb`, `git`, `phpmyadmin`; `webserver` belum terpasang). `nginx`, `lshttpd`, dan `openlitespeed` service tidak aktif (`nginx`/`lshttpd` disabled). `hera-sites` menjalankan `/usr/local/lsws/bin/openlitespeed -n`; hanya ada satu master OLS; listener hanya loopback `8787`, `18788`, `18789`, `19444`, `7080` (tidak ada `0.0.0.0:80`/`*:7080`).
- Panel `127.0.0.1:8787`, phpMyAdmin `127.0.0.1:19444`, dan backup awal `b92902e9340b46900f77c4584a736cbed9331c5710bb1347cf63ea6a92732982` (`ok=true`) berfungsi; `/root/hera-panel-login` mode 0600 root; tabel baru (`module_migrations`, `module_actions`, `monitor_notify`, `monitor_notify_actions`) ada.
- Situs 3 Native `selaras.example` di-deploy sampai `ready` HTTP 200; staging `staging.selaras.example` siap: tanpa kredensial 401 `Basic realm="Staging"` + `X-Robots-Tag: noindex, nofollow`, kredensial salah/header `X-Hera-Probe: fake` 401, kredensial benar 200, listener probe `18789` 200 tanpa login, host tak dikenal 403, log OLS tanpa `ERROR`, agen tanpa `reconcile_failed` (`FRESH_OLS_CHECK_OK`, `FRESH_OLS_EXTRA_OK`).
- Reboot pertama OS hasil rebuild 28 Desember 2026 (permintaan 11:50:24 UTC, boot 11:50:38 UTC, SSH kembali 11:50:56 UTC; boot ID `155fa2e5-f32a-4cc1-926e-4230c50d82b6` → `47a8d41c-9347-4f77-a2a5-33da98bc483e`) lulus: layanan utama aktif, `nginx`/`lshttpd`/`openlitespeed` tetap nonaktif, 9 modul sehat, backup `b92902e...` tetap sehat, panel/phpMyAdmin 200, situs 3 200, staging 401, host tak dikenal 403/404, probe 18789 200, tanpa `notify.json`, agen bersih (`FRESH_OLS_POSTREBOOT_OK`).
- Keadaan akhir: panel2 adalah instalasi fresh OLS Standard dari OS hasil rebuild; situs 3 dan staging 5 `ready`, snapshot terakhir `b92902e...`, source di `/home/hera/hera-src`. VPS utama tidak diubah.

**Restore lintas host penuh ke target OpenLiteSpeed (27 Desember 2026, panel2):** snapshot state lengkap VPS utama `fa61265d...` (situs 3/4/5, Email + Roundcube, Container, data host) dipulihkan ke panel2 4 GB yang sudah memasang modul `mail`, `roundcube`, `container` dan paket PowerDNS manual. Restore mempertahankan pilihan web server target (`openlitespeed`) dan modul web server target meskipun snapshot sumber memakai Nginx; hasil JSON mencantumkan peringatan pilihan target dipertahankan. Setelah dua bug restore lintas host diperbaiki (`remap_tree` memetakan ulang direktori dua kali saat UID target bertabrakan; UID/GID numerik di `/etc/hera-mail/users` Dovecot harus dipetakan), restore final lulus: situs 3, 4 (Container/Podman rootless), dan 5 `ready` serta HTTP 200 dengan isi sama seperti sumber; HTTPS 18443 dan rantai sertifikat sama; volume ext4 dan baris database `restore_check` terpulihkan; login IMAP/SMTP kedua akun email berhasil; panel, phpMyAdmin, dan webmail 200; modul `mail`, `roundcube`, `container`, `powerdns` sehat; alert Monitoring kosong. Setelah restore, panel2 juga lulus backup ulang (`ad181e24...`, memuat `web_server=openlitespeed` dan UID/GID email target) lalu reboot penuh: semua layanan, situs, HTTPS, Container, IMAP/SMTP, panel, phpMyAdmin, webmail, dan backup status kembali sehat. Regresi arah balik juga lulus 27 Desember 2026: panel2 dibersihkan dan installer final `--web-server nginx` lulus (situs Native + staging + phpMyAdmin), lalu snapshot OLS `ad181e24...` direstore ke target Nginx dengan peringatan pilihan target dipertahankan; target tetap Nginx, modul `webserver` aktif, situs 3/4/5 + HTTPS + Email/IMAP/SMTP + Container + PowerDNS lulus. Detail bukti dan batasan ada di [SERVER-UJI.md](SERVER-UJI.md).

**Yang belum diuji atau masih terbatas:**

- Paket OpenLiteSpeed tetap pemasangan manual (tidak ada di repo Ubuntu; paket resmi 1.9.6 dipakai di atas).
- Uji lokal 28 Desember 2026 (panel2 1 vCPU/4 GB): benchmark singkat 3 x 300 request `GET /` via PHP-FPM 20 worker menghasilkan median 693,1 RPS OLS vs 663,7 RPS Nginx dengan memori frontend serupa; 420 request + lima rotasi `logrotate -f` dan parser Log/Bandwidth juga lulus. Uji beban berkelanjutan 60 detik dengan 40 worker menghasilkan 42.858 request OLS (714,0 req/s; p50 39,8 ms; p95 145,6 ms; nol error) vs 45.197 request Nginx (752,3 req/s; p50 35,1 ms; p95 138,0 ms; nol error), memori cgroup puncak 8,15 MB vs 6,56 MB. Multi-run 3 x 30 detik: OLS 709,1/703,6/692,5 rps vs Nginx 680,6/623,7/705,9 rps, semua 200. Soak 15 menit 40 worker: OLS 658.961 request (732,2 req/s; p95 156,1 ms; CPU 204,39 s) vs Nginx 645.324 request (717,0 req/s; p95 156,6 ms; CPU 188,80 s), nol error; `MemoryCurrent` naik ~53 MB pada keduanya dan pada Nginx terukur sebagai page cache log akses (`file` 49 MB, `anon` 2,17 MB), bukan kebocoran anon. Log akses mencapai 16 MiB/situs sebelum rotasi harian. Soak 2 jam 40 worker (7.200 detik): OLS 5.064.258 request (703,4 req/s; p95 160,2 ms; CPU 1.610,94 s) vs Nginx 5.078.604 request (705,4 req/s; p95 161,4 ms; CPU 1.405,54 s), semua 200 tanpa error; `MemoryCurrent` akhir ~372,6 vs ~371,4 MiB seluruhnya page cache log (`anon` stabil 3,53 vs 2,07 MiB, `file` ~358 MiB, korelasi log vs file 0,9999), log tumbuh ~367–368 MiB selama 2 jam tanpa rotasi karena `logrotate.timer` harian. Sejak 28 Desember 2026 installer memasang `hera-logrotate.timer` yang memeriksa ukuran tiap 15 menit (lihat catatan operasional di bawah). Ini uji lokal 1 vCPU, **bukan** benchmark produksi.
- Catatan operasional log: access log OLS ter-buffer; rotasi paksa `logrotate -f` segera setelah batch kecil dapat dilewati `notifempty` meski `logrotate` sukses. Beri jeda flush atau andalkan pemicu ukuran 5M pada trafik berkelanjutan; pada uji dengan jeda 2 detik arsip `.1`/`.2.gz`–`.4.gz` terbentuk dan `.5` terhapus sesuai `rotate 4`. Timer `hera-logrotate.timer` (15 menit, `hera-logrotate.service`) menghindari tunggakan rotasi harian pada trafik tinggi; di panel2 28 Desember 2026 unit lolos `systemd-analyze verify`, timer enabled/active, dan `systemctl start hera-logrotate.service` (`Result=success`, status 0) merotasi tiga log soak 123 MiB menjadi `.1` dengan log aktif 0 byte dan situs tetap 200.
- Kedua arah restore web server sudah diuji (snapshot Nginx/legacy ke target OpenLiteSpeed dan snapshot OpenLiteSpeed ke target Nginx); kombinasi target berpilihan eksplisit dan konfigurasi multi-web-server lain di luar itu belum. State PowerDNS (`/etc/powerdns` + `/var/lib/powerdns`, termasuk API key dan zona) kini ikut snapshot/restore dan sudah diuji lintas host 28 Desember 2026; target tetap memerlukan paket/akun `pdns`.
- Uji Docker/CI tidak menjalankan systemd VPS; verifikasi VPS di atas dilakukan manual pada panel2.

Karena itu modul ditandai **eksperimental** di Module Manager dan setiap rencana yang memuatnya membawa peringatan.
