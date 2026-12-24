# OpenLiteSpeed (eksperimental)

OpenLiteSpeed adalah pilihan kedua untuk web server publik. Pilihan dibuat **saat instalasi baru** dan disimpan di
`/etc/hera/web_server` (`nginx` atau `openlitespeed`). Mengganti web server pada instalasi yang berjalan **tidak**
didukung dan ditolak perencana; itu memerlukan rencana migrasi tersendiri (lihat RANCANGAN.md).

## Cara kerja

- Model situs yang sama (`web.panel_model`) dipakai Nginx dan OpenLiteSpeed: titik masuk aplikasi, sertifikat, penjaga
  restore, login staging. Keduanya tidak bisa berbeda soal itu.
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
| Hanya `/` ke aplikasi | `location = /` | aturan rewrite: `/` menjadi `/index.php`, selain itu ditolak |
| Jawaban penolakan | 404 | 403 |
| Penjaga restore | 503 tanpa header rahasia | 403 tanpa header rahasia |
| Probe staging | header rahasia melewati login | listener probe terpisah `127.0.0.1:18789` tanpa login; tanpa rahasia |
| Host tak dikenal di TLS | handshake ditolak | sertifikat situs pertama dipakai sebagai bawaan listener |
| Pengguna proses | `hera-nginx` | `root` memulai, pekerja turun ke `hera-nginx` |

## Yang teruji dan yang belum

Teruji tanpa OpenLiteSpeed (`python3 -B tests/agent-ols.py`, `tests/modules.py`): teks konfigurasi setiap kasus
(situs biasa, WordPress, Laravel, restore, staging berlogin, staging tertutup, TLS), validasi nilai berbahaya,
peralihan revisi, pemulihan saat uji atau muat ulang gagal, pemilihan web server oleh agen dan probe, perencana
(pilihan, penolakan pergantian, peringatan eksperimental).

Pilot terisolasi `tests/wsl-openlitespeed.py` dengan image OpenLiteSpeed asli di Docker lulus untuk dua UID uji
(32101 dan 32102): proses PHP berjalan dengan identitas terpisah, soket `lsphp`, batas cgroup, penolakan konfigurasi
salah dan pemulihan setelah restart. Uji itu tidak memvalidasi konfigurasi yang dihasilkan `lab/ols.py` maupun integrasi
dengan PHP-FPM dan situs HeraPanel.

**Belum teruji, harus dilihat pertama kali di lab:**

- Paket OpenLiteSpeed tidak ada di Ubuntu; repositori LiteSpeed tidak terjangkau dari sesi pengembangan, jadi
  pemasangan paket adalah langkah manual (`modules.py detect` mencatatnya).
- Sintaks konfigurasi (`extprocessor ... address UDS:/...`, `context`, `realm`, `vhssl`, `rewrite` dengan `[F]`/`[L]`,
  `map ... *`) ditulis dari dokumentasi, belum dimuat biner asli. Argumen `-t -c` dan `-n` pada `lab/ols.py` dan unit
  juga belum diverifikasi.
- Apakah FCGI OpenLiteSpeed memakai `docRoot` + `/index.php` sebagai `SCRIPT_FILENAME` (`/app/index.php`,
  `/data/www/public/index.php`) tanpa memeriksa keberadaan berkas di host. Bila tidak, tidak ada situs yang menjawab.
- `$_SERVER`/header, aset statis WordPress, login staging, urutan rewrite terhadap context, dan nama header.
- Unit systemd (kapabilitas yang dibuang, `ProtectSystem=strict`) belum dicoba dengan proses OpenLiteSpeed nyata.
- Perlindungan folder dan blokir IP kini dirender pada konfigurasi OpenLiteSpeed (`realm`/`authName` pada context serta `accessControl { deny ... }`) dan lolos `openlitespeed -t` dengan biner nyata di Docker; perilaku runtime OLS belum diuji. Pengalihan URL juga dirender sebagai aturan rewrite OpenLiteSpeed dan lolos `openlitespeed -t`. Log akses/error per situs tetap belum tersedia pada OpenLiteSpeed; tab **Log** tetap dapat menampilkan log error PHP dari volume situs dan phpMyAdmin merupakan layanan terpisah.
- Tidak ada ukuran RAM atau latensi dibanding Nginx.

Karena itu modul ditandai **eksperimental** di Module Manager dan setiap rencana yang memuatnya membawa peringatan.
