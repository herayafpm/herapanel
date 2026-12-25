# Referensi instalasi dan pengembangan

Panduan ini memuat rincian lab dan referensi teknis HeraPanel. Mulai dari [README](../README.md) untuk gambaran proyek dan [panduan pengguna](PANDUAN.md) untuk fitur panel.

## Instalasi VPS Ubuntu 24.04

`deploy/install-vps.sh` adalah installer VPS generik untuk profil **Standard**. Jalankan sebagai root dari root repositori dengan binary Linux (`sudo bash deploy/install-vps.sh target/debug/hera`). Skrip memeriksa Ubuntu 24.04, memasang paket dasar termasuk Nginx, MariaDB, Restic, Certbot, Git, dan PHP 8.3/8.4; PHP 8.4 berasal dari PPA `ondrej/php` karena arsip Ubuntu 24.04 hanya menyediakan PHP 8.3. Skrip juga membuat pengguna sistem (`hera-panel`, `hera-data`, `hera-nginx`, `hera-git`), direktori `/var/lib/hera-lab`, `/srv/hera/sites`, `/etc/hera`, dan `/var/backups/hera`, menyiapkan `hera-db.service` pada soket `/run/hera-db/mariadb.sock`, memasang binary/unit systemd, menginisialisasi data demo bila database belum ada, lalu menjalankan `modules.py detect` dan `modules.py apply --profile standard`.

Panel, frontend situs, dan phpMyAdmin hanya mendengarkan di loopback (`127.0.0.1:8787`, `18788`, `18443`, `19444`); akses operator memakai SSH tunnel. Direktori `/var/lib/hera-agent` memakai mode `0711` agar pengguna `hera-panel` dapat memeriksa penanda `phpmyadmin.ready`, sedangkan berkas status agen tetap dimiliki root. Pemasangan ulang mempertahankan database panel; paket dan profil yang sudah terpasang tidak dihapus. Kredensial demo acak hanya ditulis root ke `/root/hera-panel-login`.

Status pengujian 25 Desember 2026: installer lulus di VPS Ubuntu 24.04.5 x86-64 (1 vCPU, RAM 4 GB, systemd, cgroup v2) untuk instalasi bersih, pemasangan ulang idempoten, kesembilan modul Standard sehat, deploy situs Native lewat API panel (`selaras.example`), HTTP 200, pindah versi PHP 8.3→8.4, dan login phpMyAdmin memakai pengguna database situs. Total RAM terpakai sekitar 562 MiB dari 3915 MiB dengan satu situs dan panel berjalan; ini bukan pengukuran beban atau RAM 1–2 GB. Belum diuji: RAM 1–2 GB, reboot VPS, pemasangan modul email/Container/PowerDNS dari Module Manager, TLS/ACME nyata, dan host restore terpisah.

## Tahap 2 • Dashboard WSL

Buka [HeraPanel](http://127.0.0.1:8787) di Windows saat Ubuntu 24.04 WSL aktif. Hindari menjalankan server Windows di port yang sama. Akun demo WSL terpisah dari data Windows. Ambil hanya baris admin di terminal pribadi.

```powershell
wsl -d Ubuntu-24.04 -u root -- grep "^admin " /root/hera-panel-login
```

Di **Situs web**, buat situs di bawah pelanggan aktif dan pilih aplikasi serta mode. Admin memilih **Terapkan di server** untuk membuat layanan nyata. Tombol **Kuota** mengubah CPU, RAM dan jumlah tugas atau mencoba ulang pekerjaan gagal. Agen memproses beberapa situs sekaligus: maksimal empat pekerjaan, satu per situs, dengan batas dua instalasi awal, dua backup atau restore berat, dan satu restore penuh pada saat yang sama. Pekerjaan lain untuk situs yang sedang sibuk menunggu gilirannya. **Berjalan** adalah hasil pemeriksaan saat penerapan terakhir. Panel memuat ulang data setiap empat detik. Pemeriksaan kesehatan kontinu belum tersedia.

- `hera-panel.service` berjalan sebagai pengguna hera-panel dengan SQLite di `/var/lib/hera-panel/data/hera.db`. Opsi `HERA_PROVISION=1` mengaktifkan aksi admin Deploy. `hera-agent.service` berjalan sebagai root dari salinan kode tepercaya di `/opt/hera/lab`. Jangan membuka akses panel atau situs ini ke internet.
- Panel dan agen berbagi database SQLite yang sama dalam mode WAL dengan `busy_timeout` 10 detik. Installer membuat grup `hera-data`, menambahkan `hera-panel` ke grup itu, memakai direktori data setgid `2770` milik `hera-panel:hera-data`, dan menyelaraskan berkas `hera.db*`. Panel memakai `UMask=0077`; agen memakai umask bawaan agar artefak situs tetap 0644/0755, lalu `lab/dbconnect.py` memaksa pembuatan WAL/SHM dan mengatur `hera.db*` ke `0660` agar berkas buatan root dapat ditulis panel melalui grup `hera-data`. Unit agen tetap berjalan sebagai root untuk operasi systemd, mount, chown, layanan dan Podman rootless. Opsi hardening yang dipakai hanya `ProtectClock`, `ProtectHostname`, `LockPersonality` dan `RestrictRealtime`; `ProtectSystem`/`ProtectKernel*` tidak dipakai karena mount namespace privat menyembunyikan mount situs baru, sedangkan `NoNewPrivileges` tidak dipakai karena diwarisi ke Podman dan memblokir helper setuid `newuidmap`. Galat database, HTTP 5xx, kegagalan agen, dan peristiwa keamanan (`security.*`) dicatat sebagai JSON terstruktur ke stderr; lihat `sudo journalctl -u hera-panel -u hera-agent`.
- Nginx `hera-sites.service` menggunakan HTTP 127.0.0.1:18788 dan HTTPS 127.0.0.1:18443 untuk situs bersertifikat. Gunakan Host sesuai nama domain. Port 18787 tetap untuk benchmark. Tiga situs demo yang sudah diterapkan bisa diuji dari PowerShell.

```powershell
curl.exe -H "Host: aksara.example:18788" http://127.0.0.1:18788/
curl.exe -H "Host: toko.aksara.example:18788" http://127.0.0.1:18788/
curl.exe -H "Host: selaras.example:18788" http://127.0.0.1:18788/
```

- Satu UID, database, soket PHP dan volume ext4 khusus per situs. CPU 100% setara satu inti. Batas 10–200%, RAM 256–2.048 MiB, tugas 32–512. Anggaran alokasi RAM panel 4.096 MiB di luar layanan lab lain. Volume 1–10 GiB dapat diperbesar, dihitung terhadap disk paket. Angka disk paket diperlakukan sebagai GiB. Berkas image bersifat sparse tanpa reservasi fisik. Metadata ext4 mengurangi ruang efektif. Data MariaDB, image container dan log host berada di luar volume.
- Penangguhan mengeluarkan rute dan menghentikan runtime. Pengaktifan ulang memakai data yang sama. Domain dan mode terkunci setelah permintaan pertama. Penghapusan situs terkelola ditolak untuk menjaga data. Jika instalasi awal berhenti di tengah penyalinan, periksa volume sebelum pemulihan manual.
- Semua situs adalah situs PHP generik dengan dokumen root `www/` dan entry `www/index.php`. Permintaan melewati front controller `lab/front.php` yang melayani berkas statis, menjalankan PHP dan memakai fallback yang dapat diatur per situs. WordPress dan Laravel bukan tipe situs lagi; kode lama di folder `www/` tetap berjalan sebagai aplikasi PHP biasa dan deteksi jenisnya tersedia lewat scan read-only. Buka [panduan Kelola](../deploy/OPERASI.md) untuk unduhan File Manager, Git, backup dan restore penuh, volume, DNS dan HTTPS. Penghapusan terkelola mengikuti prosedur dan batas pada [panduan penghapusan](../deploy/PENGHAPUSAN.md).
- Prasyarat instalasi ulang adalah lab Ubuntu di bawah ini, layanan MariaDB dan frontend lab serta dukungan loop ext4; rilis WordPress/Laravel tidak lagi diperlukan. Bangun UI dan binary Linux dahulu. Jalankan `sudo bash deploy/install-wsl.sh target/debug/hera` saat tidak ada pekerjaan aktif. Installer memulai ulang dashboard dan agen. Unit systemd diaktifkan saat distro mulai.
- Periksa `sudo journalctl -u hera-agent -n 50` untuk kegagalan. Jalankan `sudo python3 -B tests/wsl-panel.py` untuk memeriksa tiga situs demo aktif. Jangan jalankan benchmark bersama provisioning jika ingin mengukur penggunaan RAM lab secara terpisah.

## Menjalankan panel lokal

Bangun dahulu dengan `cargo build --locked` (lihat [Menjalankan dari source](#menjalankan-dari-source)). Perintah berikut berlaku di Linux dan macOS.

```sh
./target/debug/hera init-demo
./target/debug/hera serve
```

Di Windows gunakan jalur `.\target\debug\hera.exe`.

```powershell
.\target\debug\hera.exe init-demo
.\target\debug\hera.exe serve
```

Jalankan `init-demo` sekali dan simpan sandi acak yang dicetak di terminal pribadi. Untuk sesi berikutnya cukup jalankan `serve`. Buka [panel lokal](http://127.0.0.1:8787) dengan akun admin, studio (reseller), aksara, selaras atau bumi (pelanggan). Hentikan server dengan Ctrl+C. Gunakan direktori kerja yang sama agar database tetap berada di `data/hera.db`.

Akun, paket dan situs di `init-demo` adalah data contoh dengan ID tetap, hanya untuk pengembangan. Panel ini untuk pengembangan lokal melalui HTTP loopback saja. Jangan publikasikan lewat proxy. Sesi berumur satu jam dan diperpanjang setiap ada aksi yang berhasil (polling tidak menghitung). Login dibatasi 8 kegagalan per menit untuk setiap nama akun. Saat startup, akun demo versi sebelumnya otomatis mendapat paket awal. Situs awal adalah data contoh. Perubahan formulir disimpan permanen di SQLite. Prototipe lengkap di dashboard.html tetap terpisah.

### Verifikasi dua faktor (TOTP)

Verifikasi dua faktor bersifat opsional per akun panel dan diaktifkan dari menu **Verifikasi dua faktor**. Parameter TOTP mengikuti standar autentikator: SHA-1, 6 digit, periode 30 detik, toleransi ±1 langkah, dengan pencegahan pemakaian ulang kode. Pendaftaran dimulai dengan memverifikasi sandi saat ini, lalu menampilkan kunci rahasia dan tautan `otpauth` selama 10 menit. Setelah kode dikonfirmasi, panel membuat 8 kode pemulihan satu kali 20 karakter (100 bit) yang hanya ditampilkan sekali; digest SHA-256 disimpan dan baris kode dihapus setelah dipakai, rahasia TOTP disimpan di database SQLite privat, dan sesi lain milik akun diakhiri. Saat masuk dengan MFA aktif, `/api/login` mengembalikan `{"mfa":true}` dan cookie tantangan `hera_mfa` berumur 5 menit tanpa membuat sesi; `/api/login/mfa` memverifikasi kode TOTP atau kode pemulihan lalu membuat cookie sesi `hera`. Menonaktifkan MFA memerlukan sandi saat ini dan kode TOTP atau kode pemulihan yang belum dipakai. Percobaan pendaftaran, aktivasi, verifikasi login, perubahan sandi, dan penonaktifan dibatasi per akun; perubahan sandi menghapus seluruh tantangan MFA yang tertunda. Peristiwa keamanan (login berhasil/gagal, logout, perubahan sandi, MFA, dan penolakan verifikasi) dicatat sebagai event JSON `security.*` tanpa sandi, token, kode, atau rahasia. Uji API: `node tests/mfa.cjs`. Uji browser Chrome: `node tests/mfa-browser.cjs`.

### Pengaturan lewat variabel lingkungan

| Variabel | Bawaan | Fungsi |
| --- | --- | --- |
| `HERA_BIND` | `127.0.0.1:8787` | Alamat dan port yang didengarkan panel. |
| `HERA_DATA` | `data` (relatif terhadap folder kerja) | Folder database `hera.db`. Gunakan jalur absolut agar tidak bergantung pada folder tempat panel dijalankan. |
| `HERA_HOSTS` | kosong | Nama Host tambahan yang diterima, dipisah koma. Bawaan hanya alamat bind dan `localhost:<port>`. |
| `HERA_METRICS` | `<HERA_DATA>/metrics.db` | Database yang ditulis pengumpul monitoring. Panel hanya membacanya. |
| `HERA_WEBMAIL` | `https://127.0.0.1:19443/` | Alamat webmail pada dialog Email internal. Harus `http://` atau `https://`. |
| `HERA_DB_BUDGET` | `1024` | Total RAM (MiB) yang boleh dipesan semua instance MariaDB khusus akun. |
| `HERA_ALLOW_REMOTE` | kosong | Setel `1` agar `HERA_BIND` boleh bukan loopback. Panel hanya melayani HTTP, jadi pasang di belakang gerbang HTTPS dan jangan buka ke internet. |
| `HERA_HTTPS` | kosong | Setel `1` bila panel dijangkau lewat gerbang TLS di loopback ([deploy/HTTPS.md](../deploy/HTTPS.md)). Cookie diberi `Secure` hanya untuk permintaan yang benar-benar lewat gerbang. Tidak boleh dikombinasikan dengan bind non-loopback. |
| `HERA_HSTS_SECONDS` | `0` | Umur HSTS (0 sampai 63072000), hanya dikirim lewat gerbang. Bawaan mati karena CA pilot plus HSTS dapat mengunci peramban. |

Tanpa variabel ini perilaku sama seperti sebelumnya. Alamat bind yang salah atau bukan loopback tanpa `HERA_ALLOW_REMOTE=1` menghentikan panel sebelum database dibuka. Agen WSL membaca `HERA_DATA` yang sama untuk menemukan database. Skrip uji Python dan Node membaca `HERA_BIND` yang sama (bawaan 8787), jadi jalankan dengan variabel itu bila port lain dipakai. Uji pengaturan dengan `node tests/config.cjs` dan mode HTTPS dengan `node tests/https.cjs`.


## Deploy otomatis dari GitHub

Admin dapat mengaktifkan per situs agar push ke cabang terpilih menerbitkan commit terbarunya, dengan pemulihan ke rilis sebelumnya bila situs gagal diperiksa. Tanda tangan HMAC, filter repositori dan cabang, serta batas laju diuraikan di [deploy/WEBHOOK.md](../deploy/WEBHOOK.md). Hanya GitHub yang didukung dan belum dicoba dengan GitHub atau mirror Git asli. Admin juga dapat membuat satu situs staging per situs produksi dan mempromosikan commit-nya ke produksi ([deploy/STAGING.md](../deploy/STAGING.md)); belum dicoba di lab WSL. Admin dapat menghubungkan situs ke zona Cloudflare dan mengelola record DNS dari panel ([deploy/CLOUDFLARE.md](../deploy/CLOUDFLARE.md)); belum dicoba dengan Cloudflare nyata. Admin juga dapat memberi satu akun instance MariaDB sendiri dengan batas RAM dan pemindahan terverifikasi ([deploy/DEDICATED-DB.md](../deploy/DEDICATED-DB.md)); belum dicoba di lab WSL.

## Tema dan bahasa

Dashboard punya dua pilihan di header (dan di halaman masuk): tema Otomatis (mengikuti sistem), Terang atau Gelap, serta bahasa Indonesia atau English. Pilihan disimpan di peramban ini (`localStorage`), bukan di akun.

- Teks sumber memakai bahasa Indonesia dan sekaligus menjadi kunci terjemahan: `t("Simpan")` di `ui/*.tsx`, kamus Inggris di `ui/en.ts`. Teks baru harus dibungkus `t()` dan diberi entri di `ui/en.ts`, kalau tidak `node tests/i18n.mjs` gagal (CI memeriksa teks mentah, entri yang hilang atau tak terpakai, dan placeholder `{nama}`).
- Pesan galat dari API yang ada di `src/*.rs` ikut diterjemahkan. Pesan dinamis dari agen Python dan broker email tampil apa adanya (Indonesia) bila tidak ada di kamus.
- Ekspor CSV tetap berbahasa Indonesia agar berkas dari pengguna berbeda sebanding.
- Teks yang hanya tampil di dialog yang butuh lab (File Manager, backup, email internal) diperiksa oleh pemindai statis, belum dilihat satu per satu di peramban.

## Navigasi dan URL

Dashboard menyimpan halaman aktif pada fragmen URL (`#/home`, `#/site`, `#/account`, `#/plan`) dan alat situs pada `#/site/<id>/<tab>`. Perubahan hash memakai `history.replaceState` saat state berubah, `history.pushState` saat menu utama dipilih, dan listener `hashchange` memvalidasi ulang situs serta peran (customer dibatasi ke halaman situs/ringkasan). Alat situs hanya dibuka dari hash bila pengguna admin dengan mode Linux dan situs siap. Urutan kelompok alat disimpan di `localStorage` kunci `hera.groups.order`; tombol **Naik**/**Turun** hanya mengubah urutan tampilan. `tests/tool-directory-browser.cjs` memeriksa urutan kelompok, pemulihan urutan, navigasi hash halaman, dan muat ulang pada tab alat situs. Draf editor File Manager yang belum disimpan ditulis ke `sessionStorage` kunci `hera.file-draft.<site id>` (basis folder, nama berkas, isi, versi) setiap isi berubah, dipulihkan saat tab File Manager dibuka kembali atau halaman dimuat ulang dengan peringatan status, lalu dihapus saat simpan sukses atau reset setelah konfirmasi buang; isi draf divalidasi ulang sebelum dipakai dan tidak berpindah tab/peramban.

## File Manager

- `sitefiles.py`: operasi arsip TAR memakai `tarfile` streaming dengan batas 64 MiB, 2.000 entri, 16 tingkat dan penolakan tautan/berkas khusus. Format tujuan `.tar`, `.tar.gz`, `.tgz`, `.tar.bz2`, `.tbz2`, `.tar.xz`, `.txz` memilih mode tulis sesuai akhiran; ekstraksi memakai `r|*` sehingga kompresi terdeteksi, kesalahan `lzma`/`zlib`/`gzip` diubah menjadi galat validasi. `tests/sitefiles-tar.py` mencakup semua format, arsip rusak, path traversal dan batas; `tests/sitefiles-gzip.py` menguji kompresi/ekstraksi GZIP satu berkas biasa (`.gz`, bukan `.tar.gz`), batas 64 MiB, target baru tanpa menimpa, penolakan folder/tautan/arsip rusak dan pembersihan berkas sementara; UI `isArchive`/`isGzipArchive` mengenali akhiran yang sama dan `tests/wsl-ops.py` menjalankan alur GZIP melalui worker chroot sungguhan. `sitefiles.py` membatasi `file_chmod` ke izin yang ditampilkan UI: berkas biasa 0600/0640/0644/0660/0664/0700/0750/0755/0770/0775/2640/2644/2755, folder 0700/0750/0755/0770/0775/1777/2770/2775; mode setuid (4xxx), tulis publik folder 0777 dan mode lain ditolak, symlink serta hard link berkas ditolak. `tests/sitefiles-permissions.py` memeriksa semua mode yang diterima beserta penolakan mode berbahaya dan symlink/hard link; UI menampilkan pilihan setgid/sticky sesuai jenis objek dan diuji di `tests/tool-directory-browser.cjs`.

`lab/redirects.py` memvalidasi dua bentuk sumber tanpa mengubah skema: jalur persis dan prefiks berakhiran `/*` (basis harus jalur valid bukan `/`, tujuan prefiks tanpa query/fragmen). `lab/web.py` merender aturan prefiks sebagai `location ^~ /basis/` dengan `rewrite ^/basis/(.*)$ tujuan/$1 permanent|redirect`, sehingga sisa jalur dan query string dipertahankan, sedangkan aturan persis tetap memakai `location =`. `lab/ols.py` (renderer OpenLiteSpeed) menulis aturan `RewriteRule` untuk pengalihan persis/prefiks, aturan `[E=HERA_DOCROOT:...]`/`[E=HERA_FALLBACK:...]` untuk gateway, rewrite semua rute ke `/front.php` (front controller generik `/app/front.php`), context berdasarkan `location` (akar situs `location /app/` dan context perlindungan `location /app/front.php`) dengan `allowBrowse 1`, `realm hera-protect-<name>`, `scriptHandler { add fcgi:hera-<label> php }`, `extprocessor` FastCGI ke soket situs dengan `persistConn 0` (koneksi persisten dimatikan karena beberapa worker OLS dapat menahan koneksi melebihi `pm.max_children` PHP-FPM sehingga permintaan berikutnya menggantung), blok `accessControl { deny ... }`, log per situs, dan `mime /usr/local/lsws/conf/mime.properties` yang diperlukan startup runtime. `lab/web.py` merender fastcgi_param yang sama untuk Nginx; keduanya memakai model situs yang sama (`gateway`, `docroot`, `fallback`). `siteops.save_redirects`, `save_protect`, `save_ip_block`, dan `save_routing` menerima mode OpenLiteSpeed. `tests/agent-ols.py` memeriksa teks/urutan/validasi; `tests/wsl-ols-config.py` menjalankan `openlitespeed -t` biner nyata di Docker; `tests/wsl-ols-runtime.py` menjalankan OpenLiteSpeed nyata di container Docker terisolasi dan memeriksa pengalihan persis/prefiks (termasuk query string), HTTP Basic 401/503 untuk jalur terlindungi, blokir IP 403, alias host, log akses per situs yang terbaca parser, serta rollback (tanpa PHP-FPM, autentikasi yang lolos menghasilkan 503). `tests/wsl-ols-php.py` menjalankan OLS Docker dengan soket PHP-FPM situs nyata dari lab, memverifikasi gateway PHP generik: halaman PHP/statis, fallback `404`, Host alias, Basic Auth 401/404 untuk folder terlindungi, dan pemeliharaan `persistConn 0`; layanan OpenLiteSpeed produksi di systemd/VPS dan login staging lewat OLS tetap belum diuji. `tests/redirects.py`, `tests/wsl-ops.py`, dan `tests/wsl-gateway.py` mencakup validasi, fallback, berkas statis/PHP, perlindungan path, dan pembersihan.

## Subdomain dan alias

`lab/aliases.py` menyimpan daftar hingga 10 subdomain di bawah domain situs sendiri dalam `/etc/hera/hp_panel_ID.domains.json` root 0600; validasi menolak domain lain, uppercase, wildcard, label tidak valid, duplikat, dan situs staging. `web.panel_model` memasukkan `aliases`; Nginx menambahkannya ke `server_name`, sedangkan `ols.render` menambahkan entri `map` listener untuk setiap alias pada vhost yang sama. Operasi `/api/ops` `aliases` (`{"aliases":[...]}`) diizinkan untuk admin/pemilik situs, mengganti seluruh daftar, memuat ulang frontend, dan mengembalikan daftar sebelumnya bila reload gagal; `info` memuat `aliases`; `sitepurge.filesystem` menghapus berkasnya. UI mengelola daftar di tab **DNS & HTTPS** dan memperingatkan bahwa record DNS untuk alias harus diatur terpisah; unggah sertifikat manual memeriksa cakupan semua alias tersimpan. Uji unit: `tests/aliases.py`; uji OLS: `tests/agent-ols.py`, `tests/wsl-ols-runtime.py` dan `tests/wsl-ols-php.py`; routing Nginx nyata dan pembersihan diuji di `tests/wsl-ops.py`; UI diuji di `tests/tool-directory-browser.cjs`.

### Routing PHP generik dan scan aplikasi

`lab/front.php` adalah front controller generik yang dipasang root ke `/app/front.php` di root runtime PHP setiap situs. Nginx mengirim semua permintaan lewat FastCGI dengan `SCRIPT_FILENAME /app/front.php`, `HERA_DOCROOT` (`/data/www` atau `/data/.hera-releases/<versi>`) dan `HERA_FALLBACK`; OpenLiteSpeed menulis rewrite ke `/front.php` dan variabel lingkungan permintaan `[E=HERA_DOCROOT:...]`/`[E=HERA_FALLBACK:...]`. Gateway memvalidasi path, menolak dotfile (kecuali `/.well-known/`), berkas sumber PHP seperti `.php.bak`/`.phtml`, dan path di luar `/data`; berkas statis dikirim dengan MIME yang sesuai (HEAD tanpa isi, metode lain 405), `.php` yang ada dijalankan dengan `SCRIPT_NAME`/`SCRIPT_FILENAME`/`DOCUMENT_ROOT` yang disesuaikan, folder memakai `index.php` bila ada, dan permintaan yang tidak ditemukan memakai fallback. Fallback valid adalah `index.php` (default), `404`, atau jalur relatif `.php` yang aman; disimpan root 0600 di `/etc/hera/hp_panel_ID.routing` dan diubah lewat operasi `/api/ops` `routing` (`{"fallback":"..."}`), dengan rollback dan reload frontend. `lab/agent.py` menghapus kolom lama `sites.app` lewat migrasi SQLite, membuat `www/index.php` bawaan untuk situs baru, dan sekali memigrasikan situs lama (sitel tanpa `www` mendapat halaman PHP awal; folder lama dengan `public/index.php` mendapat shim `www/index.php`). `lab/siteid.py` tidak lagi memasukkan `app`; snapshot lama yang masih memiliki kunci `app` tetap dicocokkan. Rilis Git generik cukup memiliki `index.php` di akar arsip. Uji unit: `tests/routing.py`, `tests/agent-ols.py`; uji lab: `tests/wsl-gateway.py` (berkas statis, PHP, fallback default/404/custom, keamanan dotfile/sumber, perubahan routing) dan `tests/wsl-ops.py`.

`lab/appscan.py` adalah scanner read-only berpendaftar detektor (`@detector`) untuk folder `www/`: WordPress, Laravel, CodeIgniter, Yii, PHP kustom, HTML statis, dan kosong/tidak terdeteksi, dengan versi bila terbaca serta bukti jalur. Scanner tidak menjalankan kode, tidak mengikuti symlink, dibatasi 2.000 entri, 4 detik, kedalaman 12 dan 128 KiB per berkas yang dibaca untuk versi. Operasi `/api/ops` `app_scan` diizinkan admin atau pemilik situs; UI tab **Routing & scan** menampilkan tombol scan dan hasilnya. Tidak ada lagi fitur pemasangan/penghapusan aplikasi, `app_info`, `app_repair`, atau pemulihan berkas inti WordPress/Laravel. Uji unit: `tests/appscan.py`; uji lab: `tests/wsl-apps.py`; UI di `tests/tool-directory-browser.cjs`.

## Pengguna database situs

`lab/dbusers.py` mengelola pengguna MariaDB tambahan dengan nama `hp_panel_<id>_<akhiran>` pada instance yang dipakai situs (`site['dbsock']`). Validasi akhiran `[a-z][a-z0-9_]{0,15}`, maksimum 5 pengguna per situs, kata sandi 12–128 byte tanpa karakter kontrol, hak akses utama `read` (`SELECT`) atau `write` (`SELECT, INSERT, UPDATE, DELETE`) pada database situs, serta `extras` opsional berisi maksimum 5 `{suffix, privilege}` unik untuk database tambahan situs yang ada (`dbextra.load`), masing-masing `read`/`write`. `SHOW GRANTS` diurai per skema (`grants`); `list_users` mengembalikan `{name, suffix, privilege, extras}` tanpa hash atau sandi, dengan `extras` diurutkan menurut suffix. Saat menyimpan, daftar `extras` menggantikan seluruh hak database tambahan pengguna; pernyataan `CREATE/ALTER USER`, `REVOKE` dan `GRANT` untuk database utama maupun tambahan dikirim lewat stdin ke klien `mariadb` root soket. `revoke_schema` mencabut hak semua pengguna pada satu database tambahan dan mengembalikan daftar hak untuk rollback lewat `grant_schema`; `dbextra.delete` memanggilnya sebelum menghapus database dan memulihkan hak bila penghapusan gagal. Pengguna database situs adalah pemilik situs atau admin (sama seperti `database_inspect`) melalui operasi `/api/ops` `db_users`, `db_user_save` dan `db_user_delete`; payload antrean berisi sandi sementara dan dihapus (`payload='{}'`) saat agen mengambil pekerjaan, dan audit `security.operation` hanya mencatat aktor, situs, jenis, dan job. Kata sandi tidak disimpan di SQLite panel atau berkas konfigurasi.

`lab/dbmove.py` menyalin pengguna tambahan beserta hash `mysql_native_password` dan seluruh hak aksesnya (database utama dan database tambahan) ke instance tujuan sebelum beralih, membersihkan pengguna tujuan bila pemindahan gagal, dan menghapus pengguna pada salinan lama saat discard. `lab/sitepurge.py` menghapus pengguna tambahan pada instance aktif dan salinan lama. Backup/restore situs hanya memuat data database, bukan akun pengguna; restore pada instance yang sama mempertahankan pengguna, sedangkan host/instance lain memerlukan pembuatan ulang. Uji unit: `tests/dbusers.py`; uji lab: `tests/wsl-database-users.py` (koneksi nyata sebagai pengguna baca dan tulis untuk database utama dan tambahan, rotasi sandi, batas 5, scoping tenant, pencabutan hak saat database tambahan dihapus, cleanup) dan `tests/wsl-database-move.py` (hak database tambahan ikut pindah); komponen UI diuji di `tests/tool-directory-browser.cjs`.

`lab/dbextra.py` menambahkan hingga 5 database MariaDB tambahan per situs dengan nama `hp_panel_<id>_<akhiran>` (akhiran 1–12 `[a-z][a-z0-9_]{0,11}`). Daftar disimpan root 0600 di `/var/lib/hera-agent/hp_panel_ID.databases.json`; `create` menjalankan `CREATE DATABASE` dan `GRANT ALL PRIVILEGES` kepada akun `unix_socket` situs, `delete` mencabut hak semua pengguna database situs atas database itu lalu menjatuhkan database dan mengembalikan state serta hak bila gagal. Operasi `/api/ops` `db_extras`, `db_extra_create`, `db_extra_delete` diizinkan admin/pemilik situs. `dbmove` menyalin, memeriksa checksum, dan memindahkan database tambahan ke instance khusus; `dbmove.discard` dan `sitepurge.database` menjatuhkannya; `sitepurge.state_files` menunda penghapusan berkas state hingga langkah database. Backup penuh (`siteops.backup`) menyimpan dump `mariadb-dump --single-transaction` dan metadata charset/collation tiap database tambahan di `site.json` (`extras`) serta berkas `extra-<skema>.sql` dalam snapshot; restore (`siterestore.py`) memvalidasi metadata/dump, mengimpor ke skema sementara `hera_xs_<token>_<index>`, lalu menukar tabel ke skema bernama sama melalui `hera_xo_<token>_<index>` setelah cutover, termasuk menghapus database tambahan yang tidak ada di snapshot, dengan rollback yang mengembalikan skema dan state `dbextra` sebelumnya. Profil database dibatasi pada tabel InnoDB dasar tanpa view, trigger, routine, event atau relasi lintas skema; pengguna database tidak ikut. Uji unit: `tests/dbextra.py`; uji lab: `tests/wsl-extra-db.py`, `tests/wsl-database-move.py`, dan `tests/wsl-restore.py` (restore, rollback, recovery dengan database tambahan); UI di `tests/tool-directory-browser.cjs`.

### Konfigurasi PHP situs

`lab/phpconfig.py` memvalidasi dan menyimpan versi (`8.3` atau `8.4`) serta empat nilai pool (`memory_limit`, `upload_max_filesize`, `post_max_size`, `max_execution_time`) root 0600 di `/var/lib/hera-agent/hp_panel_ID.php.json`; konfigurasi yang sama dengan default versi tersebut menghapus berkas. Kedua versi dipasang oleh modul `php` (paket `php8.3-*` dan `php8.4-*`), sehingga instalasi awal sudah multi-PHP. Tabel `php_versions` di SQLite menyimpan status aktif tiap versi dan kolom `deployments.php_version` menyimpan versi situs; migrasi Rust/agen menambah kolom/tabel dan menyinkronkan berkas konfigurasi lama. `lab/phpconfig.enabled_versions`/`version_enabled` membaca status tersebut; `siteops.save_php_config` menolak versi nonaktif dan memperbarui kolom setelah runtime berhasil, sedangkan `info` mengembalikan `php_versions` untuk pilihan UI. API admin `/api/php_versions` (`get`/`set`) menolak menonaktifkan versi yang masih dipakai `deployments` atau versi aktif terakhir; `tests/wsl-php-versions.py` menguji siklus nyata dan `tests/phpconfig.py`/`tests/modules.cjs` menguji validasi. `web.prepare_root` memilih biner `/usr/sbin/php-fpm8.3` atau `/usr/sbin/php-fpm8.4` dan direktori ekstensi `/usr/lib/php/20230831` atau `/usr/lib/php/20240924`, menyalin biner/modul/pustaka ke root situs, serta menulis `etc/fpm.conf`; batas OPcache/worker mengikuti profil RAM. Operasi `/api/ops` `php_config` (admin) memvalidasi bentuk di Rust, menyimpan pengaturan, memanggil `web.prepare_root`, lalu memulai ulang layanan Native (`isolation.native(..., version)`) atau membangun ulang image Container serta menghapus image lama (`isolation.container(..., version)`). Bila runtime gagal diterapkan, pengaturan dan root sebelumnya dibuat ulang dan runtime lama dijalankan kembali sebelum galat diteruskan. Paket lab `php8.4-fpm` diperlukan untuk versi 8.4; modul 8.4 sudah tersedia di `/usr/lib/php/20240924`. Uji unit: `tests/phpconfig.py`; uji lab: `tests/wsl-php-config.py` (Native dan Container nyata, perpindahan 8.3→8.4, versi PHP dari berkas PHP uji sementara di folder `www`, validasi, reset) dan `tests/wsl-php-versions.py`; tab **PHP** diuji di `tests/tool-directory-browser.cjs`. Versi PHP lain di luar 8.3/8.4 belum didukung.

### Profil ringan dan gerbang RAM

`lab/sysinfo.py` membaca `MemTotal` dari `/proc/meminfo` (dapat ditimpa `HERA_RAM_MB` untuk uji) dan memilih profil `compact` (≤ 1024 MiB), `light` (≤ 2048 MiB), atau `standard`. Nilai profil dipakai untuk menyesuaikan:
- OPcache dan PHP-FPM: compact 16 MiB/2.000 berkas/1 worker; light 32 MiB/5.000 berkas/2 worker; standard 64 MiB/10.000 berkas/3 worker.
- Agen: worker pool 1/2/4 dan lane provisioning/backup 1/1/2; Restic `GOMAXPROCS` 1/1/2.
- Monitoring: interval 30/20/10 detik dan worker probe HTTP 1/2/4, dengan ambang waktu disk tetap 10 menit.
- MariaDB bersama: buffer pool 32/64/64 MiB, koneksi 12/16/24, `performance_schema=OFF`; instance khusus juga memakai `performance_schema=OFF`.
- phpMyAdmin: `pm = ondemand` dengan maksimum worker 2 pada profil ringan dan 4 pada standard.

Katalog `lab/modules.json` memuat profil `minimal`, `standard` (default; diperlukan panel, Nginx, PHP 8.3+8.4, isolasi Native, backup, monitoring, MariaDB, Git/GitHub, phpMyAdmin), dan `full`. Modul `native` memisahkan isolasi systemd/cgroup dari `container` (Podman rootless, `min_ram_mb=4096`). Modul email/Roundcube membutuhkan minimal 2048 MiB dan memberi peringatan di bawah 4096 MiB; PowerDNS/OpenLiteSpeed memiliki ambang sendiri. `modules.plan` menolak modul dengan `min_ram_mb` di atas RAM host dan menambahkan peringatan untuk `recommended_ram_mb`. Modul dapat dinonaktifkan setelah instalasi; `disable_scripts`/`enable_scripts` menjalankan pembersihan modul (phpMyAdmin menghapus penanda `phpmyadmin.ready` dan agen mematuhinya saat start). Uji unit: `tests/light.py`, `tests/modules.py`, `tests/modules.cjs`; profil ringan belum diuji pada VM 1 GB/2 GB nyata.

### phpMyAdmin lokal

`lab/phpmyadmin.py` adalah modul `phpmyadmin` yang termasuk profil **Standard** (default): memerlukan `/usr/share/phpmyadmin/index.php`, `/usr/sbin/php-fpm8.3`, MariaDB dan PHP. Agen membuat pengguna sistem `hera-phpmyadmin`, direktori `/var/lib/hera-phpmyadmin/{tmp,sessions}`, konfigurasi PHP di `/etc/phpmyadmin/config.inc.php` (root:`hera-phpmyadmin` 0640, rahasia cookie 32 karakter di `/etc/hera-phpmyadmin/blowfish` 0600), pool FPM `pm = ondemand` di `/etc/hera-phpmyadmin/php-fpm.conf` (maks. 2 worker pada profil ringan, 4 pada standard), Nginx loopback `127.0.0.1:19444` di `/etc/hera-phpmyadmin/nginx.conf`, unit `hera-phpmyadmin-php.service` dan `hera-phpmyadmin.service`, lalu menandai `/var/lib/hera-agent/phpmyadmin.ready` (0644). Menonaktifkan modul menghentikan layanan dan menghapus penanda; mengaktifkan kembali menjalankan `ensure()`; agen tidak menyalakan ulang layanan saat modul nonaktif. phpMyAdmin memakai autentikasi cookie, soket `/run/hera-db/mariadb.sock`, menolak login tanpa sandi/root, dan menutup `/setup/`, `/test/`, serta nama berawalan titik. `/api/me` mengembalikan URL `phpmyadmin` hanya bila berkas siap ada (`HERA_PHPMYADMIN`, default `http://127.0.0.1:19444/`); UI menampilkan tombol **Buka phpMyAdmin** di halaman Database situs. Uji unit: `tests/phpmyadmin.py`; uji lab: `tests/wsl-phpmyadmin.py` (toggle modul, login cookie nyata dengan pengguna DB situs, daftar database terlihat, penolakan sandi salah); tautan UI diuji di `tests/tool-directory-browser.cjs`. Paket `phpmyadmin` diperlukan di server.

#### Sertifikat manual

`lab/certupload.py` memvalidasi payload `{certificate, private_key}` (PEM, maksimal 65.536 byte, tanpa NUL) di direktori sementara root: `openssl x509 -pubkey` dicocokkan dengan `openssl pkey -pubout`, `openssl x509 -checkhost <nama>` harus cocok untuk domain situs dan setiap alias (maksimal 10 alias, termasuk SAN/wildcard), dan `-checkend 0` menolak sertifikat kedaluwarsa. `siteops.save_certificate` membaca daftar alias situs dan mengirimkannya ke validasi, mencadangkan berkas di `/etc/hera/tls/hp_panel_ID/`, memasang pasangan baru lewat `public_site.install` (root:`hera-nginx` 0640), lalu memanggil reload frontend; bila reload gagal, berkas lama dikembalikan (atau dihapus bila sebelumnya tidak ada) dan frontend dimuat ulang. Operasi `/api/ops` `cert_upload` diizinkan untuk admin atau pemilik situs, dicatat sebagai `security.operation` tanpa isi sertifikat/kunci, dan payload antrean dibersihkan saat agen mengambil pekerjaan. UI tab **DNS & HTTPS** menyediakan textarea sertifikat dan kunci privat; diuji dengan API tiruan di `tests/tool-directory-browser.cjs`. Unit `tests/certupload.py` memakai OpenSSL nyata untuk kunci/domain tidak cocok, alias/SAN/wildcard, alias kurang cakupan dan PEM rusak; uji lab `tests/wsl-certificate.py` mengunggah self-signed untuk situs 3, menolak sertifikat saat alias ditambahkan, memasang sertifikat dengan SAN untuk domain+alias, memeriksa berkas 0640, koneksi HTTPS SNI untuk domain dan alias, rollback, lalu mengembalikan keadaan awal.

## Bandwidth situs

Operasi `/api/ops` `bandwidth` (`{}`) mengembalikan ringkasan `sitelogs.summary(name)` ditambah `history` bulanan dari `lab/bwhistory.py`, dan diizinkan untuk admin atau pemilik situs (daftar yang sama dengan pengguna database), tanpa izin pelanggan lain. `sitelogs.monthly(name)` mengelompokkan baris log akses per `YYYY-MM` dengan batas enam berkas/32 MiB/200.000 baris yang sama; `bwhistory.record` menyimpan nilai tertinggi tiap bulan ke `/var/lib/hera-agent/hp_panel_ID.bandwidth.json` root 0600, maksimal 18 bulan, sehingga rotasi atau pemotongan log tidak menurunkan angka tersimpan. Komponen `ui/bandwidth.tsx` memuat ringkasan untuk setiap situs siap yang terlihat secara paralel melalui antrean ops, memvalidasi bentuk angka dan riwayat, menjumlahkan total, menampilkan tabel bulanan dan grafik SVG sederhana; halaman dibuka dari **Server dan layanan → Bandwidth situs**. Nilai tetap perkiraan dari log akses tersimpan, bukan tagihan/riwayat akurat lintas rotasi. Diuji oleh `tests/sitelogs.py`, `tests/bwhistory.py`, bagian bandwidth di `tests/tool-directory-browser.cjs`, dan `tests/wsl-database-users.py`.

### Akun SFTP situs

`lab/sftpauth.py` menyimpan daftar akhiran akun, kunci publik SSH, akun tanpa sandi, dan akun hanya baca dalam satu berkas state root 0600 di `/var/lib/hera-agent/hp_panel_ID.sftp.json` (format lama daftar akhiran tetap dibaca; format baru `{"accounts":[...],"keys":{...},"password_disabled":[...],"read_only":[...]}`). `parse_public_key` memvalidasi satu baris OpenSSH untuk tipe `ssh-ed25519`, `ssh-rsa` 2048–8192 bit, `ecdsa-sha2-nistp256/384/521`, `sk-ssh-ed25519@openssh.com`, dan `sk-ecdsa-sha2-nistp256@openssh.com`, memeriksa struktur wire/blob base64, komentar maksimum 200 karakter tanpa karakter kontrol, lalu menghitung sidik jari `SHA256:`. Setiap akun maksimum 5 kunci unik. `sftp_save` dapat membuat akun tanpa sandi dari kunci publik atau menonaktifkan/mengaktifkan kembali sandi (memerlukan minimal satu kunci; kunci terakhir tidak dapat dihapus selama sandi nonaktif; akun Unix dikunci dengan `usermod -L`). `sftp_save` menerima `read_only` boolean; akun hanya baca dirender pada blok `Match User` terpisah dengan `ForceCommand internal-sftp -R` sehingga operasi baca/unduh/list/stat tetap diizinkan sedangkan unggah, hapus, ganti nama, mkdir, dan perubahan izin ditolak. `sync_authorized` merender baris kanonik ke `/etc/ssh/hera-sftp-authorized-keys/<username>` root 0644 (direktori root 0755) dan menolak direktori/berkas symlink; `render_config` memuat `PubkeyAuthentication yes`, `AuthorizedKeysFile`, `Ciphers`, `MACs`, `KexAlgorithms`, dan `HostKeyAlgorithms` terbatas.

Host key SFTP khusus `/etc/ssh/hera-sftp_host_ed25519_key` root 0600 dibuat otomatis dengan `ssh-keygen` bila belum ada; admin dapat memanggil `/api/ops` `sftp_host_rotate` (`{}`) untuk membuat kunci baru, memuat ulang layanan, dan mengembalikan kunci lama bila gagal. `sftp_accounts`/`sftp_save`/`sftp_delete`/kunci mengembalikan `host_key` (fingerprint) dan UI menampilkan tombol rotasi khusus admin. Klien harus menerima fingerprint host baru setelah rotasi.

`lab/sftpauth.py` juga membuat pengguna Linux `hs_<id>_<akhiran>` dengan UID/GID situs (`useradd -M -o`), mengatur sandi melalui `chpasswd` (stdin, tidak dicatat), dan menghapusnya dengan `userdel -f` agar tetap terhapus meski ada proses lain ber-UID situs. Setiap situs dengan akun mendapat jail `/var/lib/hera-sftp/hp_panel_ID` milik root dan bind mount systemd dari `/srv/hera/sites/hp_panel_ID` ke `.../home`; passwd akun memakai home `/home` di dalam chroot. Konfigurasi `/etc/ssh/hera-sftp_config` berisi daftar `Match User` per situs dengan `ChrootDirectory`, `ForceCommand internal-sftp`, tanpa TCP/agent/X11 forwarding dan tanpa TTY; layanan `hera-sftp.service` berjalan sebagai root pada `127.0.0.1:2222` dengan `RuntimeDirectory=hera-sftp sshd`. Perubahan akun/kunci/host key memvalidasi `sshd -t`, menulis unit/config, memulai ulang layanan, dan menunggu banner SSH siap; kegagalan sinkronisasi mengembalikan state/kunci lama atau menghapus berkas kunci akun agar tidak fail-open. Operasi `/api/ops` `sftp_accounts`, `sftp_save`, `sftp_delete`, `sftp_key_add`, `sftp_key_delete`, `sftp_host_rotate` diizinkan untuk admin atau (kecuali rotasi host key) pemilik situs; payload sandi dibersihkan saat pekerjaan diambil dan audit `security.operation` tidak memuat sandi. `sitepurge.volume` memanggil `sftpauth.cleanup_site` sebelum melepas mount situs dan menghapus berkas kunci situs. Paket lab `openssh-server` (dan `sshpass` untuk pengujian sandi) diperlukan. Unit: `tests/sftpauth.py`; uji lab: `tests/wsl-sftp.py` (SSH sungguhan, chroot, UID bersama, tanpa shell, rotasi sandi, autentikasi kunci publik, pencabutan kunci, akun tanpa sandi, akun hanya baca pada akun bersandi dan akun berkunci, penolakan unggah read-only, rotasi host key, batas 5, pembersihan); UI diuji di `tests/tool-directory-browser.cjs`.

## Log situs

`lab/sitelogs.py` membaca ekor maksimal 64 KiB dari `/var/log/hera-sites/hp_panel_ID.access.log`, `.error.log` (ditulis frontend Nginx atau OpenLiteSpeed) dan `php-errors.log` di volume situs; berkas harus reguler, symlink ditolak, dan pembacaan dibatasi agar tidak memuat seluruh berkas. Untuk `log=access`, respons `logs` juga memuat `summary` (`requests`, `bytes`, `errors`, `truncated`) yang dihitung dari maksimal 6 berkas log akses tersimpan (termasuk `.1` dan arsip `.gz`), 32 MiB atau 200.000 baris; `monthly` mengelompokkan angka yang sama per `YYYY-MM` untuk riwayat bandwidth. Baris malformed tidak dihitung sebagai permintaan dan ringkasan bukan tagihan bandwidth. UI menampilkan ringkasan tersebut dan tombol **Unduh log** mengunduh teks ekor yang sedang dimuat. `lab/agent.py` memanggil `sitelogs.prepare()` saat startup sebagai root untuk membuat direktori milik `hera-nginx` dan kebijakan `/etc/logrotate.d/hera-sites` (5 MiB, 4 arsip, `copytruncate`); unit `hera-sites.service` diberi `ReadWritePaths=/var/log/hera-sites` dan `web.py`/`ols.py` menambahkan log per server/vhost. Operasi `/api/ops` `logs` (`{"log":"access"|"error"|"php"}`) hanya untuk admin dan menghormati antrean situs; `sitepurge.py` menghapus log situs yang dibersihkan. Uji unit: `tests/sitelogs.py`; uji lab: bagian log di `tests/wsl-ops.py` dan `tests/wsl-ols-runtime.py`; komponen UI dan unduhan di `tests/tool-directory-browser.cjs`. Log per situs OpenLiteSpeed lolos uji runtime Docker, tetapi rotasi jangka panjang OLS belum diuji.

## Module Manager

Menu **Module Manager** (admin, mode WSL) menampilkan modul terpasang, aktif dan sehat, lalu menyusun rencana perubahan dari profil Minimal, Standard atau Full Hosting. Dashboard hanya merencanakan: ia menunjukkan dependensi, konflik, paket dan perintah `sudo python3 /opt/hera/lab/modules.py apply …` yang dijalankan admin di server. Katalog ada di `lab/modules.json`. Cakupan dan hal yang belum teruji ada di [deploy/MODULES.md](../deploy/MODULES.md). Web server dipilih saat instalasi baru: Nginx (bawaan) atau OpenLiteSpeed eksperimental ([deploy/OPENLITESPEED.md](../deploy/OPENLITESPEED.md)). Uji tanpa server: `python3 -B tests/modules.py` dan `node tests/modules.cjs`.

## Monitoring

Menu **Monitoring** menampilkan kesehatan server dan situs, peringatan aktif, serta grafik 24 jam dan 30 hari dari pengumpul `lab/monitor.py`. Dashboard utama mengambil ringkasan `GET /api/monitor` dan menjumlahkan `volume_used_mib`/`volume_total_mib` terbaru yang tidak kedaluwarsa untuk situs dalam cakupan pengguna, menampilkan total dan jumlah situs terukur. Pengumpul berjalan sebagai layanan `hera-monitor` terpisah. Cakupan, batas dan hal yang belum ada ada di [deploy/MONITORING.md](../deploy/MONITORING.md). Uji tanpa layanan: `python3 -B tests/monitor.py` dan `node tests/monitoring-ui.mjs`.

## Setelah reboot WSL

Setelah boot agen menunggu systemd tenang, lalu mengantrekan ulang situs `ready` yang volume, unit, atau soketnya tidak kembali. Cara membuktikannya di lab dengan `tests/wsl-reboot.py` ada di [deploy/REBOOT.md](../deploy/REBOOT.md).

## Menghapus situs

Situs yang sudah dipasang dihentikan dulu dan datanya dihapus permanen setelah 7 hari, dengan backup akhir. Selama menunggu, penghapusan bisa dibatalkan. Instalasi yang gagal diulang otomatis tiga kali. Rincian, hal yang tidak ikut dihapus, dan bagian yang belum diuji di lab ada di [deploy/PENGHAPUSAN.md](../deploy/PENGHAPUSAN.md).

## Alur pengelolaan

1. Admin membuat paket berisi jumlah slot situs dan alokasi disk dalam GB. Gunakan paket itu saat membuat akun pelanggan langsung atau reseller.
2. Reseller membuat paket sendiri dan akun pelanggan. Total slot dan disk yang dialokasikan ke pelanggan, termasuk yang ditangguhkan, tidak boleh melebihi paket induk. Alokasi disk belum mengukur isi disk aktual.
3. Admin, reseller atau pelanggan membuat situs pada akun pelanggan yang diizinkan. Gunakan nama domain tanpa protokol atau jalur. Hanya admin dapat memilih Native. Pembuatan catatan terpisah dari tindakan penerapan admin WSL.
4. Penangguhan akun mencabut sesi akun serta pelanggan turunannya. Situs yang belum diterapkan hanya berubah status di panel. Hapus situs sebelum menghapus akun dan pindahkan pelanggan dari paket sebelum menghapus paket. Hapus paket milik reseller sebelum menghapus reseller.

API menerima sesi melalui cookie. GET `/api/me` mengirim ringkasan sesuai peran. POST `/api/manage` memakai JSON dengan field `action` dan header `X-Hera: 1`. Lihat [contoh uji API](../tests/session.cjs) untuk operasi Plan, Account, Site, Pause, Suspend dan Delete. Setiap mutasi memeriksa ulang sesi, izin dan kuota dalam transaksi.

Untuk memperbarui bundle setelah mengubah React, jalankan `npm --prefix ui ci` lalu `npm --prefix ui run build` sebelum membangun Rust. Bundle yang sudah dibuat disertakan di binary. Uji integrasi dengan `node tests/mfa.cjs` dan `node tests/session.cjs` setelah build saat port yang sesuai kosong (uji MFA memakai port 19012, uji sesi memakai `HERA_BIND`). Uji batas login dan perpanjangan sesi dengan `node tests/login-limits.cjs`. Setel TEST_BROWSER=1 bila Playwright dan Chrome tersedia. Uji browser alur MFA memakai `node tests/mfa-browser.cjs` (port 19013; di Windows dapat memakai `HERA_URL` dan `HERA_PASSWORDS` untuk server WSL sementara atau `HERA_BIN` untuk binary Windows GNU). Helper SQLite bersama diuji oleh `python3 -B tests/dbconnect.py`.

### Cron situs dan keamanan situs

Tab **Cron**, **Keamanan situs**, dan **Pengalihan** memakai antrean `/api/ops` yang sama dengan operasi situs lain; hanya admin/pemilik situs yang berhak dan sesi aktif yang lolos, payload divalidasi di Rust lalu divalidasi ulang di agen. `lab/cron.py` memeriksa lima kolom atau makro, batas 20 pekerjaan, karakter kontrol dan `%`, lalu menulis hanya pekerjaan aktif melalui `crontab -u hp_panel_ID -`; daftar root 0600 disimpan di `/var/lib/hera-agent/hp_panel_ID.cron`. `lab/dirprotect.py` menyimpan hash SHA-512 crypt pengguna dan jalur root 0600 di `/etc/hera/hp_panel_ID.protect`, menurunkan htpasswd `0640` root:`hera-nginx` di `/var/lib/hera-agent/hp_panel_ID.protect.htpasswd`, dan `lab/ipblock.py` menyimpan CIDR tervalidasi di `/etc/hera/hp_panel_ID.ips`. `lab/web.py` merender lokasi `auth_basic` untuk prefiks folder serta direktif `deny`; `lab/ols.py` merender perlindungan folder, blokir IP, pengalihan, dan log per situs, serta diuji runtime HTTP pada container Docker (`tests/wsl-ols-runtime.py`). Penghapusan situs menghapus berkas aturan, htpasswd, alias, dan crontab, serta log situs. Uji unit: `python3 -B tests/cron.py` dan `python3 -B tests/siteguard.py`; uji lab HTTP Basic, blokir IP, alias, dan crontab: bagian akhir `tests/wsl-ops.py`.

### Filter email panel

`/api/mail` menerima aksi `sieve_get` dan `sieve_save` dengan pemeriksaan domain yang sama seperti aksi email lain. `lab/mail-admin.py` memvalidasi maksimum 20 aturan (`from`/`to`/`subject`, `contains`/`is`, folder atau `discard`), folder tanpa `..`, subjek/pesan balasan 1–30 hari, dan menolak `redirect`; `sieve_save` juga menerima `antispam` opsional (`enabled` boolean, `action` `junk`/`discard`, `whitelist`/`blacklist` masing-masing maksimal 50 alamat atau pola `*@domain` tanpa duplikat dan tanpa irisan). `sieve_script` menambahkan `fileinto` bila ada aturan folder atau antispam Junk, menaruh blok spam sebelum aturan pengguna (header `X-Spam-Flag` kecuali pengirim di daftar putih, lalu daftar hitam tanpa syarat header; Junk memakai `fileinto "Junk"; stop;` atau `discard; stop;`), lalu memeriksa sintaks dengan `sievec` dan menulis script `hera-panel` melalui `doveadm sieve put` serta mengaktifkannya. Sebelum menyimpan antispam Junk, `sieve_ensure_junk` memastikan folder `Junk` ada melalui `doveadm mailbox list/create`. State root 0600 `/etc/hera-mail/sieve-<alamat>.json` menyimpan `rules`, `vacation`, `previous`, dan `antispam`; script aktif sebelumnya dipulihkan saat script panel kosong. Mengosongkan aturan/balasan tetap mempertahankan antispam mailbox, sehingga script panel tetap aktif bila antispam diaktifkan; script lain tidak dihapus. Respons berisi data daftar mailbox beserta `sieve` (`rules`, `vacation`, `antispam`, `active`, `script_active`, `previous`, `scripts`); `sieve_save` dicatat sebagai `security.mail`, sedangkan `sieve_get` tidak. Uji unit: `python3 -B tests/mail-sieve.py`; uji lab: `tests/wsl-mail-sieve.py` dan bagian per-mailbox di `tests/wsl-mail-antispam.py` (Junk, whitelist, blacklist lokal, discard); komponen UI diuji lewat `tests/tool-directory-browser.cjs`.

### Antispam lokal

`/api/mail` menerima aksi admin `antispam_save`; `mail_control` menolak aksi ini untuk scope pelanggan dan `mail-admin.py` memeriksa scope admin. `lab/mail-admin.py` memvalidasi `enabled`, `required_score` 1–20, `whitelist`, `blacklist` (maks. 50 alamat/pola `*@domain` per daftar, tanpa duplikat atau irisan), dan `rewrite_subject`, menyimpan state root 0600 di `/etc/hera-mail/antispam.json`, menulis `/etc/spamassassin/zz-hera-antispam.cf` (`required_score`, `report_safe 0`, `use_bayes 0`, header `X-Spam-Flag`/`X-Spam-Status`, daftar putih/hitam, opsional `[SPAM]`), lalu menambah/mencabut blok milter bertanda `# hera-antispam-begin/end` di `/etc/hera-mail/postfix/main.cf`, memuat ulang Postfix, dan memulai ulang `spamd.service`; bila gagal, ketiga berkas dipulihkan dan layanan dicoba dimuat ulang. Konfigurasi layanan berasal dari `deploy/mail/spamd.default` (`--local`, loopback 7830, user `debian-spamd`, `--nouser-config`, helper home `/var/lib/hera-mail/spamd`) dan `deploy/mail/spamass-milter.default` (`-I`, spamc ke 127.0.0.1:7830). `deploy/install-mail-wsl.py` memasang paket `spamassassin`/`spamd`/`spamass-milter`, menulis berkas `/etc/default`, menyiapkan `/var/lib/hera-mail/spamd`, memanggil `--sync` untuk membuat konfigurasi lokal awal, dan mengaktifkan/me-restart layanan; `listing` menyertakan `antispam`. UI admin menampilkan bagian Antispam di panel Email internal. Pengaturan global berlaku untuk semua domain; antispam per mailbox memakai header `X-Spam-Flag` dari konfigurasi global ini melalui script Sieve `hera-panel` (lihat bagian filter email), dan daftar hitam mailbox tetap bekerja tanpa header. SpamAssassin/milter tidak menolak pesan di SMTP dan deliverability eksternal belum diuji. Uji unit: `tests/mail-antispam.py`; uji lab: `tests/wsl-mail-antispam.py` (global dan per-mailbox); UI di `tests/tool-directory-browser.cjs`.

## Menjalankan dari source

Gunakan Rust stable dan Cargo dari direktori proyek. Linux dan macOS memakai SQLite bundled dan memerlukan compiler C. Tidak ada langkah tambahan. Urutan yang sama dijalankan CI di [workflow](../.github/workflows/ci.yml): format, clippy, test, typecheck UI, build UI lalu uji integrasi. [Nightly workflow](../.github/workflows/nightly.yml) menjalankan uji peramban (termasuk `tests/mfa-browser.cjs`) dan volume ext4 terisolasi, serta uji lab WSL tambahan bila variabel repositori `HERA_LAB_RUNNER=true` dan runner `hera-lab` tersedia.

```sh
cargo test --locked
cargo run --locked -- plan examples/sites.json
cargo run --locked -- doctor
```

### Build Windows GNU dengan toolchain lokal (opsional)

Build Windows native yang didukung adalah target `x86_64-pc-windows-gnu`. Target ini memakai `winsqlite3.dll` bawaan Windows, bukan SQLite bundled. Linker membutuhkan import library `.tools/libsqlite3.a` di root proyek, misalnya hasil `gendef` dan `dlltool` dari MinGW. Berkas itu dan toolchain portabel di `.tools/` tidak disertakan dalam source (folder itu ada di `.gitignore`). Bila berkasnya tidak ada, `build.rs` menghentikan build dengan pesan yang menjelaskan hal ini. Toolchain portabel dan npm lokal dapat diarahkan lewat sesi PowerShell.

```powershell
$env:CARGO_HOME = "$PWD\.tools\cargo"
$env:RUSTUP_HOME = "$PWD\.tools\rustup"
$env:Path = "$PWD\.tools\mingw64\bin;$env:CARGO_HOME\bin;$env:Path"
rustup target add x86_64-pc-windows-gnu
cargo build --locked --target x86_64-pc-windows-gnu
cargo test --locked --target x86_64-pc-windows-gnu
node .tools/package/bin/npm-cli.js --prefix ui run build
.\target\x86_64-pc-windows-gnu\debug\hera.exe plan .\examples\sites.json
```

Bila toolchain GNU belum tersedia, gunakan WSL Ubuntu 24.04 untuk build dan uji seperti pada bagian lab di atas. `cargo build --locked` dengan target MSVC bawaan Windows bukan jalur yang didukung proyek ini.

## Aturan simulasi

- Masukan merupakan konfigurasi operator tepercaya. ID akun dan situs memakai 1–12 huruf kecil ASCII atau angka. ID situs harus unik di dalam akun.
- Akses `internal` mengizinkan mode `native` atau `container`. Akses `managed` memerlukan Container. Akses `public` ditolak selama pilot.
- CPU 100% setara satu inti. Jumlah alokasi CPU dan RAM situs tidak boleh melebihi anggaran akun. RAM server harus mencakup reservasi sistem dan seluruh anggaran akun. Nilai 128 tugas per situs adalah usulan awal.
- Rencana yang valid menghasilkan JSON dengan `dry_run`. Kesalahan membatalkan seluruh keluaran dan mengembalikan kode 1. Nilai contoh 4096 MiB menyisakan 512 MiB di luar reservasi dan alokasi akun.

## Matriks isolasi tahap 1

Jalankan `cargo run --locked -- matrix examples/lab.json`. Contoh historis ini menamai fixture WordPress A, WordPress B dan Laravel untuk perbandingan beban; nama situs hanya mewakili beban uji dan bukan tipe aplikasi panel saat ini.

Masukan memakai format `plan` dan harus memuat kedua mode. Semua situs wajib berakses `internal` karena setiap situs akan disimulasikan di Native. Keluaran JSON memuat tiga rencana terpisah. `hybrid` mengikuti masukan, sedangkan `native` dan `container` hanya mengganti backend. Kuota, identitas dan jalur tetap sama untuk perbandingan. Jalankan skenario secara bergantian saat lab tersedia.

Perintah ini hanya menghasilkan rencana. Pengukuran latensi dan verifikasi isolasi di Linux masih perlu dilakukan.

## Lab isolasi nyata di Ubuntu 24.04

Gunakan distro WSL khusus lab dengan systemd dan cgroup v2. Jalankan dari root proyek yang tepercaya. Skrip bekerja sebagai root dan khusus untuk contoh bawaan. Gunakan nama akun dan jalur baru tanpa data sebelumnya. Skrip mengelola akun Linux `hp_aksara_wpa`, `hp_aksara_laravel`, `hp_selaras_wpb`, home di `/var/lib/hera-lab/homes`, serta kepemilikan dan mode 0700 volume di `/srv/hera/sites/<akun Linux>`.

```sh
sudo apt-get install podman uidmap slirp4netns fuse-overlayfs nginx php8.3-fpm php8.3-opcache tzdata mariadb-server-core mariadb-client-core php8.3-mysql php8.3-xml php8.3-mbstring php8.3-curl composer unzip
# Opsional untuk fitur lab: versi PHP kedua, phpMyAdmin loopback, SFTP, dan pengujiannya
sudo apt-get install php8.4-fpm phpmyadmin openssh-server sshpass
# Antispam lokal dipasang oleh deploy/install-mail-wsl.py --install-packages (spamassassin, spamd, spamass-milter).
cargo build --locked
sudo python3 -B lab/isolation.py target/debug/hera hybrid
sudo python3 -B lab/isolation.py target/debug/hera hybrid --verify
```

Ganti `hybrid` dengan `native` atau `container` untuk skenario lain. Tanpa `--verify`, skrip menghentikan skenario sebelumnya, mempertahankan volume, memasang unit baru dan memeriksa proses. Jika gagal di tengah jalan, periksa log dan jalankan ulang. Tidak ada rollback otomatis. Unit aktif diatur untuk startup melalui systemd. WSL dapat menghentikan distro saat tidak digunakan.

- Native memakai unit sistem `hera-<akun Linux>.service` dengan root filesystem minimal, volume sendiri di `/data`, dan jaringan privat.
- Container memakai Quadlet di `/etc/containers/systemd/users/<UID>`, image PHP-FPM lokal berdasarkan ID, jaringan none, serta UID non-root. Skrip mengaktifkan linger dan batas `user-<UID>.slice` untuk akun Container. Pengaturan akun ini tetap ada setelah beralih ke Native.
- Nginx lab berjalan sebagai `hera-nginx` pada `127.0.0.1:18787`. Instans ini memakai konfigurasi sendiri di `/var/lib/hera-lab/nginx.conf`. Hentikan dengan `sudo systemctl disable --now hera-nginx`. Lab tidak memerlukan pool PHP bawaan.
- Uji dengan `curl -H 'Host: wpa.hera.test:18787' http://127.0.0.1:18787/`. Host lainnya adalah `laravel.hera.test` dan `wpb.hera.test`. Sebelum aplikasi dipasang, rute `/` menjalankan pemeriksaan. Setelah pemasangan, pemeriksaan pindah ke `/__hera` dan halaman aplikasi tersedia di `/`.
- PHP-FPM berjalan tanpa php.ini dengan maksimal tiga worker per situs. Setiap soket berada di direktori 0710 khusus situs dan grup frontend. Skrip PHP menulis file uji `own` dan memeriksa jalur host. Verifikasi memeriksa HTTP, penolakan rute lain, UID, seccomp, namespace jaringan, kuota dan izin antarvolume serta soket. Jalankan ulang penerapan setelah paket PHP atau pustaka diperbarui untuk menyalin dependensi terbaru.
- Untuk menghentikan Native gunakan `sudo systemctl disable --now hera-<akun Linux>.service`. Untuk Container hentikan unit yang sama melalui systemd pengguna dan pindahkan berkas Quadlet lab keluar dari direktori generator sebelum memuat ulang. Akun, image, konfigurasi dan data tetap ada.

### Fixture WordPress dan Laravel lama (historis)

Pemasang aplikasi lab `lab/apps.py` dan profil panel WordPress/Laravel telah dipensiunkan. Contoh benchmark tiga situs di `examples/lab.json` dan laporan lama tetap disimpan sebagai dokumentasi historis; jangan menganggapnya sebagai fitur panel saat ini. Pada lab yang sudah memiliki volume lama, folder `www/` berisi WordPress/Laravel tetap dilayani sebagai situs PHP generik. Untuk instalasi lab kosong, situs baru mendapat halaman PHP awal di `www/index.php`; letakkan kode aplikasi PHP sendiri di `www/` atau terbitkan rilis Git dengan `index.php` di akar. Scanner **Scan jenis aplikasi** dapat mendeteksi WordPress/Laravel pada kode yang sudah ada, tetapi tidak memasang atau memulihkan berkas intinya.

Nginx/OLS lab tahap awal memakai aturan khusus WordPress/aset statis; aturan itu sudah dihapus dari jalur situs panel dan diganti front controller generik. Laporan benchmark lama juga masih menyebut aset WordPress dan worker Laravel yang dibuat oleh harness historis; hasil tersebut tidak diverifikasi ulang untuk front controller baru.

### MariaDB bersama di lab

Penerapan lab juga mengaktifkan `hera-db.service`. Data berada di `/var/lib/hera-lab-db`. MariaDB hanya memakai soket Unix `/run/hera-db/mariadb.sock`, terlihat sebagai `/run/db/mariadb.sock` dalam sandbox. PHP memakai mysqli dan mysqlnd. Autentikasi `unix_socket` memetakan UID host ke pengguna database bernama sama. Setiap proses dengan UID tersebut memiliki izin yang sama. Pertahankan pemetaan keep-id pada Podman.

Setiap situs mendapat empat koneksi dan hak SELECT, INSERT, UPDATE serta DELETE hanya pada database sendiri. Penerapan ulang menyetel kembali hak ketiga pengguna lab. Gunakan `--verify` untuk menghindari perubahan konfigurasi. Setiap GET ke rute uji memperbarui satu baris sintetis di tabel `lab_check`, membaca ulang penanda, lalu memeriksa penolakan SELECT dan UPDATE tanpa perubahan baris pada dua database lain. Nilai `denied: 4` menunjukkan keempat operasi ditolak. Jika MariaDB berhenti, ketiga situs terdampak.

Untuk memeriksa status gunakan `sudo systemctl status hera-db`. Untuk administrasi lokal gunakan `sudo mariadb --no-defaults --socket=/run/hera-db/mariadb.sock`. Jangan gunakan instans lab ini untuk data produksi.

## Pemeriksaan host

`doctor` memeriksa Ubuntu 24.04 x86-64, systemd, pengendali cgroups v2 dan AppArmor. Status berkas Podman hanya informasi. Kode keluar 1 di Windows memang diharapkan. Pemeriksaan ini belum memvalidasi delegasi cgroup, jaringan, kuota disk, profil AppArmor per layanan, Quadlet, atau kesiapan Podman rootless.

Yang belum ada atau belum teruji: verifikasi dua faktor tetap opsional dan belum diwajibkan untuk operator (alur API dan browser Chrome sudah diuji lokal; workflow nightly belum dijalankan di GitHub Actions), database Dedicated di layanan lab (migrasi terisolasi sudah diuji), delegasi DNS publik, integrasi layanan eksternal nyata (GitHub, Cloudflare, PowerDNS publik, OpenLiteSpeed dengan konfigurasi HeraPanel/FastCGI, email keluar, reboot VPS, restore ke host terpisah) dan audit keamanan independen. Uji lab WSL untuk stack email, PowerDNS sementara, OpenLiteSpeed pilot dan tiga skenario reboot sudah lulus ([PILOT.md](../deploy/PILOT.md), [REBOOT.md](../deploy/REBOOT.md)). Worker, cron, Composer, SFTP, batas kuota dan volume, serta latensi di bawah beban sudah diuji. Hasilnya ada di [PILOT.md](../deploy/PILOT.md), [lab/BENCHMARK.md](../lab/BENCHMARK.md) dan laporan uji panjang di bawah. Perintah CLI (`doctor`, `plan`, `matrix`) berdiri sendiri. Dashboard tidak memakainya, dan keduanya tidak saling memanggil.

## Benchmark web WSL

[Laporan dan data tiga mode isolasi](../lab/BENCHMARK.md) mencakup RAM, CPU, latensi dan dampak lonjakan WordPress A pada dua situs lain.

[Perbandingan sebelum dan sesudah OPcache](../lab/OPCACHE.md). Lab mengaktifkan OPcache 64 MiB per situs di PHP-FPM Native dan Podman rootless.

## Uji worker, penjadwalan, Composer dan SFTP

Gunakan WSL Ubuntu 24.04 x86-64 dengan instalasi aplikasi lab, php8.3-cli, php8.3-intl, Composer paket Ubuntu, openssh-client dan openssh-sftp-server. Terapkan ulang mode pilihan melalui lab/isolation.py setelah memperbarui kode agar PHP-FPM Native berada di slice situs yang sama dengan proses tambahan. Jangan melakukan pergantian mode selama uji berjalan. Sesuaikan jalur binary dan mode dengan lab aktif.

```sh
sudo python3 -B lab/isolation.py /var/cache/hera-build/debug/hera hybrid --verify
sudo python3 -B lab/jobs.py /var/cache/hera-build/debug/hera hybrid sftp worker composer cron
```

- Worker Laravel memproses satu job melalui koneksi database pada antrean acak. Pengujian memeriksa bahwa handler berjalan dan antrean itu kembali kosong.
- Composer memvalidasi proyek Laravel secara offline tanpa plugin atau skrip. Uji ini belum mencakup unduhan dan pemasangan dependensi.
- Cron memakai timer systemd sekali jalan untuk setiap situs. Tugas PHP memeriksa volume, identitas database serta penolakan baca dan tulis lintas situs. Pemeriksaan yang sama dijalankan oleh handler Laravel dan sebelum validasi Composer.
- SFTP memakai klien OpenSSH dengan opsi -D dan sftp-server lokal lewat stdin/stdout. Untuk kedua mode, systemd menjalankan server sementara dengan UID situs di filesystem minimal yang hanya memasang satu volume data. Uji mengunggah, mengunduh dan menghapus berkas acak serta memastikan jalur volume situs lain tidak terlihat. Autentikasi SSH dan koneksi jaringan belum diuji.
- Tugas PHP Native masuk slice hera_&lt;nama Linux&gt;.slice. Tugas PHP Podman memakai container sementara dari ID image situs, dengan jaringan none dan volume situs sendiri. SFTP dan tugas tambahan berbagi kuota situs dengan aplikasi. Pengujian ini tidak memasang worker atau jadwal permanen.

## Uji jangka panjang dengan worker Laravel

[Status pengujian](../lab/long-20261217/status.json) · [Perbandingan otomatis](../lab/long-20261217/report.md) · [Uji singkat terpisah](../lab/pilot-1217/report.md)

Rangkaian penuh menjalankan Native, Podman rootless dan hibrida secara berurutan. Setiap pergantian mode menghentikan situs lab sementara. Jangan menjalankan deployment lain pada saat bersamaan. Pemeriksaan layanan dilakukan sebelum 15 menit sepi per mode. Masing-masing mode mendapat tiga pasang profil dengan dan tanpa worker. Setiap profil mencakup 30 menit normal (5 permintaan/detik) dan 5 menit lonjakan (10 permintaan/detik). Total waktu minimal 11 jam 15 menit. Proses terakhir memverifikasi kembali hibrida.

Saat aktif, satu proses PHP CLI mempertahankan Laravel yang sudah dimuat dan menjalankan queue:work --once setiap lima detik pada antrean MariaDB terpisah. Pekerjaan memeriksa volume dan izin database. Waktu yang dicatat mencakup pengiriman, eksekusi dan konfirmasi antrean kosong. Ini bukan uji antrean yang menerima banyak pekerjaan serentak. Profil tanpa worker memakai trafik HTTP yang sama. Tidak ada simulasi email atau backup.

Status berubah setiap sepuluh detik selama fase sepi dan beban. Setelah tiap profil, direktori keluaran berisi berkas JSON terkompresi, summary.csv dan report.md. Laporan lengkap memiliki 18 profil dan status complete. CPU 100% setara satu inti. RAM host memakai MemTotal dikurangi MemAvailable. Proyeksi mengurangi RAM p95 normal terburuk dengan worker dari kapasitas nominal. Kolom margin dalam CSV mengurangi pemakaian dari 75% kapasitas. Nilai positif berarti cadangan 25% masih terpenuhi pada sampel itu. Beban aplikasi dijalankan pada satu host WSL tanpa mengganti batas RAM global. Hasil tidak membuktikan perilaku reclaim, swap atau OOM di VPS lain.

Untuk pengulangan manual pada lab khusus dengan aplikasi yang sudah terpasang, pilih direktori keluaran baru. Tambahkan `--quick` untuk uji singkat dengan worker saja.

```sh
sudo python3 -B lab/endurance.py /var/cache/hera-build/debug/hera lab/ulang-panjang
```

[Hasil uji panjang 17 Desember 2026 dan rekomendasi VPS](../lab/long-20261217/rekomendasi.md)
