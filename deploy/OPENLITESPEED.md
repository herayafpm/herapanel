# OpenLiteSpeed (eksperimental)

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
  menukar symlink `current` secara atomik dan memuat ulang `hera-sites`. Bila uji atau muat ulang gagal, revisi sebelumnya
  tetap atau dipulihkan. Tiga revisi terakhir disimpan.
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
Uji-uji Docker tersebut belum menjalankan unit systemd produksi; uji situs nyata + PHP-FPM + staging pada instalasi VPS
penuh dengan pilihan OLS tetap belum ada.

**Uji systemd VPS (26 Desember 2026, panel2):** paket OpenLiteSpeed 1.9.6 resmi diunduh dari `openlitespeed.org`, dipasang dengan `install.sh` (`USE_LSPHP7=no`), lalu sebuah unit systemd smoke dengan konfigurasi hasil `lab/ols.py` dijalankan. Uji ini menemukan dan memperbaiki bug produksi: runtime OLS mengabaikan `-c` sehingga konfigurasi harus disalin ke `/usr/local/lsws/conf/httpd_config.conf`; direktori `logs/error.log`, `cgid`, `autoupdate`, `tmp` membutuhkan izin tulis saat `ProtectSystem=strict`; `ols.apply` harus membuat `log`/`empty` di dalam revisi; unit memakai `ExecStart={bin} -n` dan `ReadWritePaths={root} {logs} /usr/local/lsws`. Setelah perbaikan, unit aktif, listener `127.0.0.1:28788`/`28789` terbuka, `/` menjawab 503 tanpa PHP-FPM, `/promo` 301 ke `http://shop.test/baru`, dan `/old/x` 302 ke `https://example.org/base/x`. Semua berkas/unit/proses uji dihapus; Nginx panel2 tetap aktif. Belum diuji end-to-end: instalasi baru dengan pilihan OpenLiteSpeed, situs nyata lewat OLS produksi, dan lalu lintas nyata jangka panjang; gerbang login staging dan staging ke PHP-FPM sudah diuji di Docker (`tests/wsl-ols-staging.py`, `tests/wsl-ols-staging-php.py`) dan rotasi log disimulasikan dengan logrotate nyata (`tests/wsl-logrotate.py`). **Belum teruji, harus dilihat pertama kali di lab:**

- Paket OpenLiteSpeed tidak ada di Ubuntu; repositori LiteSpeed tidak terjangkau dari sesi pengembangan, jadi
  pemasangan paket adalah langkah manual (`modules.py detect` mencatatnya). Pengujian fungsional memakai image Docker;
  smoke systemd terbatas di panel2 dicatat di atas.
- Konfigurasi hasil `lab/ols.py` sudah dimuat biner nyata di container Docker (`mime`, listener, vhost, rewrite,
  realm/auth, accessControl, log per situs) dan lolos `openlitespeed -t`; permintaan PHP dan statis nyata lewat gateway
  `/app/front.php`, fallback `404`, dan variabel routing teruji pada situs uji. Gerbang login staging dan permintaan
  staging terautentikasi ke PHP-FPM situs nyata sudah diuji di Docker (`tests/wsl-ols-staging.py`,
  `tests/wsl-ols-staging-php.py`), tetapi instalasi VPS penuh dengan pilihan OLS, `$_SERVER`/header aplikasi selain uji
  gateway, dan isolasi Container systemd lewat OLS tetap belum diuji end-to-end.
- Unit systemd dengan proses OpenLiteSpeed nyata kini sudah dicoba lewat smoke test di panel2 (lihat atas), tetapi instalasi baru penuh dengan pilihan OpenLiteSpeed dan situs nyata belum dijalankan.
- Perlindungan folder, blokir IP, pengalihan, dan log akses/error per situs dirender pada vhost OpenLiteSpeed dan
  diuji runtime HTTP di container Docker; rotasi log disimulasikan dengan `logrotate` nyata dan penulis fd terbuka
  (`tests/wsl-logrotate.py`), tetapi lalu lintas OLS nyata jangka panjang di VPS dan uji layanan produksi penuh belum
  dilakukan. Tab **Log** kini membaca log OLS maupun error PHP.
- Tidak ada ukuran RAM atau latensi dibanding Nginx.

Karena itu modul ditandai **eksperimental** di Module Manager dan setiap rencana yang memuatnya membawa peringatan.
