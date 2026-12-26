# Kelola situs WSL

Di [dashboard lokal](http://127.0.0.1:8787), login sebagai admin, buka **Situs web** lalu **Kelola** pada situs berjalan. Installer membutuhkan paket Ubuntu `restic certbot python3-certbot-dns-cloudflare mariadb-client git e2fsprogs` selain prasyarat di README. Jalankan `npm --prefix ui ci` dan `npm --prefix ui run build` sebelum membangun Rust. Ikuti langkah instalasi VPS atau WSL di README. Jangan gunakan server Windows yang terpisah untuk mengendalikan agen Linux.

Operasi melalui POST `/api/ops` menggunakan sesi panel dan header X-Hera. Hanya satu pekerjaan per situs. Agen memeriksa kembali sesi admin, status akun, generasi deployment dan volume sebelum menjalankan pekerjaan. Periksa `journalctl -u hera-agent` jika gagal. Jangan memulai deployment ketika backup atau penyalinan masih aktif. Panel dan agen masih memakai SQLite yang sama dalam mode WAL dengan `busy_timeout` 10 detik; installer membuat grup `hera-data` dan direktori data setgid, sedangkan `lab/dbconnect.py` mengatur `hera.db*` buatan agen ke `0660` agar berkas WAL/SHM dapat ditulis keduanya. Unit agen memakai hardening yang tidak mengganggu mount situs dan Podman rootless (`ProtectClock`, `ProtectHostname`, `LockPersonality`, `RestrictRealtime`). Galat database, HTTP 5xx, kegagalan agen (misalnya `http.server_error`, `database.error`, `agent.*`), dan peristiwa keamanan (`security.*`: login, logout, perubahan sandi, MFA, manajemen akun/situs, operasi situs, database khusus, staging, modul, hook, dan email) dicatat sebagai JSON terstruktur ke stderr layanan tanpa sandi, token, kode, atau rahasia. Hasil baca sementara berada di database hingga 15 menit.

## File Manager

Admin dapat menyalin atau memindahkan berkas biasa dan folder ke jalur relatif lain pada volume situs. Tujuan harus belum ada; operasi tidak mengikuti symlink dan menolak hard link berkas. Salinan dibatasi 64 MiB dan dibuat dengan izin 0600 untuk berkas dan 0700 untuk folder. Salinan folder dibatasi 2.000 entri dan 16 tingkat; adanya symlink, hard link, berkas khusus, nama terlindungi seperti `.env` atau `.git`, atau objek pada perangkat berbeda membatalkan seluruh salinan. Salinan tidak dipublikasikan sampai selesai; berkas sementara yang tertinggal setelah proses berhenti mendadak memerlukan pemeriksaan operator. Pemeriksaan perubahan sumber adalah upaya terbaik, bukan snapshot konsisten; hentikan penulisan aplikasi sebelum menyalin. Pindah pada direktori yang sama dapat mengganti nama. Pemindahan folder membawa seluruh isinya, termasuk berkas tersembunyi dan symlink sebagai entri, tanpa mengikuti symlink; tindakan ini dapat mengganggu aplikasi. Pemindahan lintas filesystem ditolak.

Pencarian subfolder membandingkan nama tanpa membaca isi berkas. Pekerja tidak mengikuti symlink dan melewati nama terlindungi serta perangkat lain; kedalaman dibatasi 16 tingkat, dengan batas 10.000 entri, 200 hasil dan lima detik. Hasil ditandai tidak lengkap jika ada item yang tidak dapat diperiksa atau batas tercapai. Pencarian ini bukan inventaris seluruh isi volume atau fitur pencarian isi berkas.

Berkas biasa dan folder dapat dipindahkan ke tempat sampah privat `.hera-trash` di volume situs dan dipulihkan ke lokasi semula tanpa menimpa nama yang ada. Folder dipindahkan dengan seluruh isi, termasuk berkas tersembunyi dan symlink sebagai entri tanpa mengikutinya. Penghapusan permanen memerlukan konfirmasi dan hanya tersedia untuk berkas biasa atau folder kosong; pulihkan folder berisi data lalu kosongkan sebelum menghapus permanen. Tempat sampah tidak otomatis dikosongkan dan menggunakan kuota volume. Backup dapat memuat isi tempat sampah dan snapshot lama dapat menyimpan salinan sesudah penghapusan permanen. Symlink dan hard link tidak dapat dibuang sebagai objek langsung. Item dengan metadata rusak tidak ditampilkan; operator harus memeriksa cadangan dan kondisi volume sebelum perbaikan manual.

Izin berkas biasa dapat diubah ke 0600, 0640, 0644, 0660, 0664, 0700, 0750, 0755, 0770, 0775, 2640, 2644 atau 2755; folder ke 0700, 0750, 0755, 0770, 0775, 1777, 2770 atau 2775. Mode setuid (4xxx), izin tulis publik untuk folder (0777) dan mode lain di luar daftar ditolak. Operasi tidak mengikuti symlink dan tidak menerima hard link berkas. Pekerja perlu dapat membuka objek terlebih dahulu, sehingga objek tanpa izin baca bagi pemilik mungkin memerlukan perbaikan oleh operator. Perubahan tidak rekursif dan memberi akses grup atau pengguna lain sesuai pilihan; setgid pada folder membuat berkas baru mewarisi grup folder, sedangkan sticky pada folder membatasi penghapusan oleh pengguna lain. Periksa dampaknya sebelum menyimpan.

File Manager dapat membuat ZIP dari satu berkas biasa atau folder, serta mengekstrak ZIP ke folder baru tanpa menimpa tujuan. Saat mengarsipkan folder, simpan arsip di luar folder sumber. Batas arsip dan total isi adalah 64 MiB, 2.000 entri dan 16 tingkat; metadata pusat maksimum 2 MiB. Hanya ZIP tanpa enkripsi dengan metode stored atau deflate yang diterima; ZIP64 dan multi-disk belum didukung. Jalur absolut, `..`, nama terlindungi, duplikat, benturan berkas/folder, symlink, berkas khusus, hard link sumber dan isi pada perangkat berbeda ditolak. Ekstraksi hanya membuat folder 0700 dan berkas 0600. Hasil dipublikasikan setelah pemeriksaan selesai; data sementara yang tertinggal setelah proses terhenti mendadak memerlukan pemeriksaan operator. Pemeriksaan perubahan sumber adalah upaya terbaik, bukan snapshot; hentikan penulisan saat mengarsipkan atau mengekstrak.

**Pemakaian disk** memindai item yang terlihat pada folder terpilih dan menampilkan blok yang dialokasikan (`st_blocks × 512`), bukan ukuran logis maupun total kuota volume. Nama terlindungi termasuk tempat sampah, symlink, berkas khusus dan perangkat lain dilewati; hard link dihitung sekali. Root folder yang sedang ditinjau sendiri tidak dimasukkan ke jumlah. Pemindaian dibatasi 2.000 entri langsung, 10.000 item, 16 tingkat dan sekitar 5 detik; item yang tidak dapat dibaca juga dilewati. Panel menandai hasil terpotong atau item yang dilewati. Angka adalah perkiraan saat pemindaian, bukan snapshot atau pengganti pemeriksaan ruang volume dan host.

Jalur relatif terhadap volume situs. Pekerja melakukan chroot lalu menurunkan hak ke UID situs. Letakkan kode aplikasi di folder `www/` dengan `index.php` sebagai titik masuk; situs baru mendapat halaman PHP awal. Editor CodeMirror menerima teks UTF-8 hingga 256 KiB. Tombol **Unduh** mengalirkan berkas teks atau biner langsung ke browser, termasuk berkas yang melampaui batas editor. Folder menampilkan maksimal 2.000 entri. Unggahan memakai potongan 256 KiB dan dibatasi ruang bebas serta kuota volume, hingga 10 GiB. Pilih ulang berkas asli dengan nama, ukuran dan waktu modifikasi yang sama untuk melanjutkan dari offset yang tercatat. Berkas sementara memakai ruang volume dan dikecualikan dari backup. Unggahan selesai dipublikasikan secara atomik dengan nama baru. Penyimpanan membandingkan SHA-256 sebelum penggantian atomik. Jika konflik, salin draf sebelum memuat ulang. Tautan simbolis, .env, wp-config.php, .git dan direktori rilis disembunyikan. Filter ini tidak mendeteksi setiap kemungkinan rahasia dalam kode. Hanya untuk admin tepercaya.

Saat unggah berlangsung, **Jeda unggahan** menunggu potongan aktif selesai dan menyimpan data sementara. Pilih kembali berkas asli dengan nama, ukuran dan waktu modifikasi yang sama untuk melanjutkan; kecocokan isi keseluruhan tidak diverifikasi. **Batalkan unggahan** menunggu potongan aktif lalu meminta agen menghapus bagian sementara; berkas yang sudah selesai tidak dihapus. Jika koneksi terputus atau pembatalan gagal, bagian sementara dapat tertinggal dan tetap memakai ruang volume. Pilih kembali berkas yang sama dan batalkan lagi, atau minta operator memeriksa volume. Jangan melanjutkan unggahan identik dari beberapa tab secara bersamaan.

## Git

Situs PHP demo selaras.example memiliki mirror lokal cabang main. Tinjau hash, terbitkan, lalu gunakan tombol kembali jika diperlukan. Rilis generik memerlukan `index.php` di akar arsip; tidak ada lagi persyaratan atau profil khusus WordPress/Laravel. Penerapan mengekstrak arsip ke `.hera-releases/<commit>-acak`, memeriksa `index.php`, memuat ulang frontend, dan menguji HTTP 200. Nama terlindungi seperti `.env` dan `wp-config.php` tetap tidak disertakan ke rilis Git; kelola konfigurasi rahasia di luar arsip. Kode diarsipkan tanpa menjalankan skrip build, hook atau submodule. Batas arsip 256 MiB. Front controller generik melayani berkas statis, menjalankan PHP, dan memakai fallback routing situs. Rute sebelumnya dipulihkan jika pemeriksaan gagal. Satu versi sebelumnya dapat dipilih. Direktori rilis tetap memakai ruang volume. Uji rilis hanya meminta halaman utama. Jangan menerbitkan kode tidak tepercaya pada Native.

Untuk situs baru, operator menyiapkan bare repository milik hera-git di `/var/lib/hera-git/hp_panel_ID`. Ganti ID dengan nomor situs. Untuk fetch sesuai permintaan, tetapkan origin HTTPS yang disetujui dan buat berkas penanda kosong milik root `/etc/hera/hp_panel_ID.fetch`. Jangan sertakan token dalam URL. Fetch dilakukan saat peninjauan dan sebelum publikasi. Webhook, build Composer dan migrasi database tidak dijalankan dalam publikasi Git.

## Backup dan volume

Restic menggunakan repositori per situs di `/var/backups/hera/hp_panel_ID/repo`. Kunci lokal ada di `key` pada direktori induk dengan izin 0600. Simpan salinan kunci terpisah. Snapshot biasa berisi volume, penanda rilis, metadata situs, dump MariaDB single-transaction untuk database utama, serta dump dan metadata (nama skema, charset, collation) hingga 5 database tambahan situs. File dan database tidak dibekukan bersamaan. Pilih interval per situs di tab Backup. Agen menjalankan backup yang jatuh tempo ketika situs berstatus siap dan aktif. Jadwal dan retensi bertahan saat agen dimulai ulang. Setelah kegagalan, agen mencoba lagi dalam 15 menit. WSL harus berjalan agar jadwal diproses. Retensi backup menyimpan N snapshot lokal terbaru (N=0 berarti semua); snapshot yang lebih lama dihapus dengan `restic forget --prune` setelah backup berikutnya berhasil atau saat admin menekan **Hapus snapshot lama sekarang**. Retensi hanya berlaku pada repositori lokal: salinan di repositori eksternal, penanda `copied-*` untuk snapshot yang dihapus, dan snapshot yang tidak memakai tag situs tidak ikut dihapus. Snapshot baru dilindungi dari pemangkasan. Kegagalan pemangkasan dilaporkan di status backup tanpa membatalkan snapshot baru. **Pulihkan berkas** menyalin satu berkas ke folder aslinya dengan akhiran .restore-acak. **Pulihkan situs ke salinan** menyimpan volume dan dump MariaDB terverifikasi di direktori privat `restore-*`.

Di tab **Backup**, pilih snapshot lalu **Pulihkan penuh**. Masukkan kembali kata sandi admin untuk mengganti volume, rilis aktif dan database situs dengan isi snapshot. Agen memverifikasi Restic, mengimpor dump database utama dan dump setiap database tambahan ke skema sementara dengan hak terbatas, lalu menukar tabel ke skema tujuan. Sediakan ruang host untuk ekstraksi, image ext4 pengganti, skema sementara (termasuk skema `hera_xs_*`/`hera_xo_*` untuk database tambahan) dan snapshot sebelum penggantian. Jika unduhan situs masih berlangsung, tunggu sampai selesai sebelum mencoba lagi.

Agen menahan trafik, menghentikan runtime serta mengunci akun MariaDB situs sebelum mengambil snapshot pra-restore. Setelah pergantian, agen menguji halaman utama melalui rute privat sebelum membukanya kembali. Jika pemeriksaan gagal, agen mengembalikan image, rilis, tabel database utama dan database tambahan sebelumnya. Database tambahan yang ada saat ini tetapi tidak terdapat di snapshot dihapus setelah restore berhasil, dan dikembalikan bila rollback. Saat agen terputus di tengah pergantian, jurnal lokal menyimpan status untuk rollback ketika agen mulai lagi. Jika rollback terhalang, periksa `journalctl -u hera-agent`, perbaiki penyebabnya dan mulai ulang agen selama jendela pemeliharaan. Pertahankan direktori `/var/lib/hera-agent/hp_panel_ID.restore` hingga pemulihan selesai.

Restore penuh mendukung profil database terkelola dengan tabel InnoDB dan relasi dalam satu skema, baik untuk database utama maupun database tambahan. Agen menolak view, trigger, routine, event, tabel non-InnoDB dan relasi lintas skema yang terdeteksi; metadata snapshot yang tidak lengkap, nama/encoding database tambahan tidak valid, duplikat atau dump hilang juga ditolak. Snapshot historis mengikuti cakupan dump pada saat snapshot dibuat. Versi runtime mengikuti profil situs terpasang. Akun pengguna database, hak akses per pengguna tambahan dan konsistensi lintas database tetap tidak termasuk jaminan restore; restore lintas host satu situs sudah diuji, tetapi skenario beberapa situs/database tambahan/pengguna database masih perlu latihan tersendiri.

Untuk salinan kedua, siapkan repositori Restic terinisialisasi khusus situs. Buat dua berkas root 0600 di /etc/hera dengan awalan hp_panel_ID. Akhiran .repository berisi lokasi Restic dan .password berisi sandi repositori kedua. Agen menyalin snapshot sesudah backup dan menyediakan tombol ulang jika gagal. Label Tersalin menandai keberhasilan copy saat itu. Verifikasi repositori eksternal dan latihan pemulihan tetap diperlukan.

Pembesaran ext4 membuat snapshot lokal terlebih dahulu. Jumlah alokasi termasuk permintaan yang masih diproses tidak boleh melebihi paket. Disk bersifat sparse. Periksa sisa ruang host dan backup sebelum memperbesar. Batas 10 GiB per situs. Penyusutan tidak diaktifkan karena memerlukan prosedur offline. Jika listrik terputus, periksa ukuran image, loop, filesystem dan catatan SQLite sebelum mengulang.

### Backup dan restore seluruh state panel

`lab/panelstate.py` (terpasang di `/opt/hera/lab/panelstate.py`) membuat snapshot Restic terenkripsi seluruh state panel di `/var/backups/hera-panel`, terpisah dari repositori backup per situs di `/var/backups/hera`. Jalankan sebagai root pada jendela pemeliharaan karena layanan dihentikan sementara:

```sh
sudo python3 -B /opt/hera/lab/panelstate.py backup
sudo python3 -B /opt/hera/lab/panelstate.py list
```

Alat menolak backup bila ada operasi/deployment aktif atau jurnal restore situs, memeriksa SQLite dengan `quick_check`, dan menyalakan kembali hanya layanan yang tadi aktif. Installer memasang dan mengaktifkan `hera-state-backup.timer`: backup otomatis harian pukul 02:30 UTC dengan delay acak 15 menit dan retensi 7 snapshot lewat `hera-state-backup.service` (`backup --keep 7`). Ubah jadwal dengan `sudo systemctl edit hera-state-backup.timer`, atau matikan dengan `sudo systemctl disable --now hera-state-backup.timer`. Backup manual tanpa `--keep` menyimpan semua snapshot; `backup --keep N` memangkas snapshot tertua di luar N terbaru memakai `restic forget --prune`. Kunci `/run/hera-state-backup.lock` mencegah backup/restore ganda, dan unit backup sendiri tidak dihentikan saat mode pemeliharaan. Cakupan: database panel dan `/etc/hera`, state agen `/var/lib/hera-agent` termasuk image ext4 volume situs serta konfigurasi PHP/cron/SFTP, datadir MariaDB bersama dan khusus, backup situs `/var/backups/hera` dan backup mail, Git mirror, `/var/lib/hera-mail` + `/etc/hera-mail`, phpMyAdmin, `/etc/letsencrypt`, jail/kunci SFTP, dan `/root/hera-panel-login`. Root runtime PHP (`/var/lib/hera-lab`), metrics monitoring, log situs, dan layanan host-level di luar panel (PowerDNS manual, OpenLiteSpeed) tidak dicakup dan dibuat ulang atau diatur terpisah.

Untuk restore ke host lain: siapkan Ubuntu 24.04, pasang installer HeraPanel dan modul/paket yang sama dengan host sumber, lalu salin folder `/var/backups/hera-panel` (repo + kunci) ke lokasi yang sama di host tujuan dengan kepemilikan root dan izin 0700/0600. Jangan menaruh kunci di Git atau chat. Di host tujuan:

```sh
sudo python3 -B /opt/hera/lab/panelstate.py --repo /var/backups/hera-panel list
sudo python3 -B /opt/hera/lab/panelstate.py --repo /var/backups/hera-panel restore --snapshot latest --yes
```

Restore memvalidasi snapshot di staging lebih dulu, membuat akun situs/database khusus yang diperlukan, dan memetakan ulang kepemilikan berkas berdasarkan nama akun (UID/GID host sumber dapat berbeda) termasuk seluruh isi image ext4 situs. Marker runtime lama dilepas agar agen membangun kembali root PHP sesuai profil RAM host tujuan; state target lama dipindahkan ke `pre-restore-<waktu>` di folder repo. Setelah layanan dimulai, agen merekonsiliasi situs lewat bootcheck dan menulis ulang crontab situs; situs Container memerlukan modul Container/Podman terpasang dan image diimpor ulang. Periksa `journalctl -u hera-agent` dan status situs setelah restore. Backup dari mesin yang sama dapat dipulihkan dengan `--repo` bawaan. Batas: host tujuan harus memakai versi HeraPanel dan modul yang sama; restore lintas host dengan modul email/Container dan seluruh state host belum diuji, dan metrics/log tidak ikut dipulihkan. Rollback penukaran state, lock, dan retensi diuji unit di `tests/panelstate.py`; service timer nyata diuji di kedua VPS (lihat SERVER-UJI.md).

## DNS dan HTTPS

Domain .example tidak bisa dipakai untuk penerbitan sertifikat publik. Demo memakai sertifikat mandiri selama 30 hari. Tidak ada CA yang ditambahkan ke Windows. Uji dari WSL dengan sertifikat yang ditentukan secara eksplisit.

```sh
curl --resolve selaras.example:18443:127.0.0.1 --cacert /etc/hera/tls/hp_panel_3/fullchain.pem https://selaras.example:18443/
```

Untuk domain milik operator, buat situs baru dengan nama domain publik yang tepat. Konfigurasikan gerbang HTTPS agar meneruskan SNI dan trafik TLS ke 127.0.0.1:18443 di WSL. Jangan meneruskan port admin 8787. Port 443 yang sudah dipakai tidak diubah. Uji rute dari luar sebelum mengalihkan trafik pengguna.

### Profil DNS per situs

Buat profil hanya setelah memeriksa kepemilikan domain. Agen membaca `/etc/hera/hp_panel_ID.json` berdasarkan ID situs di database. Gunakan pemilik root dan izin 0600. Nama domain harus sama dengan nama situs. Tab **DNS & HTTPS** menampilkan penyedia dan tujuan A. Pemilik situs dan reseller tidak memiliki akses ke antrean operasi admin.

**Manual** menampilkan record yang harus dipasang di penyedia. Tombol **Periksa record A** membandingkan hasil resolver host dengan alamat yang ditetapkan. Resolver host bisa memakai cache atau data lokal.

```json
{"provider":"manual","domain":"app.example","ipv4":"192.0.2.10"}
```

**PowerDNS** menggunakan API di 127.0.0.1. Sediakan zona terlebih dahulu. Simpan kunci API mentah di `/etc/hera/hp_panel_ID.key`, milik root dengan izin 0600. Jangan membuka API ke internet. Batasi kunci dan jalur akses di sisi penyedia. Agen hanya meminta perubahan record A untuk nama situs di dalam zona yang ditentukan. Record A, AAAA atau CNAME yang bertentangan menghentikan operasi. Penulisan diikuti pembacaan ulang. Hindari perubahan paralel dari alat lain karena API menggunakan penggantian RRset.

```json
{"provider":"powerdns","domain":"app.toko.test","zone":"toko.test","ipv4":"192.0.2.10","port":8081}
```

Nilai contoh manual dan PowerDNS hanya untuk lab. Profil tidak mengubah delegasi di registrar. Periksa jawaban otoritatif dan pertahankan MX, TXT, DKIM, serta DMARC sebelum memindahkan zona. Jika API tidak dapat dihubungi setelah penulisan, periksa status di penyedia sebelum mengulangi tindakan.

**Cloudflare** tetap menjadi bawaan untuk konfigurasi lama tanpa `provider`. Profil dan token kini dapat diisi dari panel ([CLOUDFLARE.md](CLOUDFLARE.md)); berkas manual di bawah tetap berlaku. HTTPS otomatis tersedia pada profil ini. Ganti seluruh nilai contoh. Gunakan IP publik yang dapat dirutekan.

```json
{"domain":"app.example","zone_id":"ID_ZONA_CLOUDFLARE","ipv4":"IP_PUBLIK","email":"admin@example.test"}
```

Berkas `/etc/hera/hp_panel_ID.ini` milik root dengan izin 0600 berisi satu baris `dns_cloudflare_api_token = TOKEN` dengan izin DNS terbatas pada zona tersebut. Jangan memasukkan kredensial ke Git atau chat. Pilih Terbitkan record A. Agen menolak record A, AAAA atau CNAME yang bertentangan. Setelah propagasi, pilih Aktifkan HTTPS otomatis. Tindakan itu mengajukan sertifikat publik Let's Encrypt melalui DNS-01 dan menyetujui ketentuan ACME. Certbot timer memperbarui sertifikat dan menjalankan deploy hook untuk memuat ulang Nginx. Periksa dengan certbot renew --dry-run setelah penerbitan. Pengalihan HTTP publik belum ada. Editor record, mode proxy, dan pembersihan saat situs dihapus dijelaskan di [CLOUDFLARE.md](CLOUDFLARE.md).

## Verifikasi

- `sudo python3 -B tests/wsl-panel.py` memeriksa deployment demo pada rute bawaan.
- `sudo python3 -B tests/wsl-ops.py` menguji otorisasi, file, konflik dan penolakan operasi tidak valid. Menulis dua berkas uji kecil.
- `python3 -B tests/siteops-restic-integration.py` menguji navigasi 21 snapshot dan retensi `forget --prune` dalam repositori Restic sementara; memerlukan Restic terpasang dan tidak memakai repositori situs.
- `sudo unshare --mount --propagation private python3 -B tests/wsl-file-volume.py` menguji pekerja berkas dengan dua volume ext4 sementara, chroot dan UID terpisah. Uji mengikat direktori situs sementara hanya dalam namespace mount privat; tidak mengubah volume situs lab yang sudah ada.
- `sudo unshare --mount --propagation private python3 -B tests/wsl-restore.py` menguji restore, database tambahan, rollback dan pemulihan agen dengan image ext4, repositori Restic serta instans MariaDB sementara.
- `sudo python3 -B tests/wsl-resize.py` memperbesar ext4 sementara dengan langkah backup dimock. Uji Restic dijalankan terpisah.
- Di Windows, `npm install --prefix .tools playwright-core` lalu `node tests/ops-browser.cjs` untuk menguji dialog admin di Chrome.
