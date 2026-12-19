# Kelola situs WSL

Di [dashboard lokal](http://127.0.0.1:8787), login sebagai admin, buka **Situs web** lalu **Kelola** pada situs berjalan. Installer membutuhkan paket Ubuntu `restic certbot python3-certbot-dns-cloudflare mariadb-client git e2fsprogs` selain prasyarat di README. Jalankan `npm --prefix ui ci` dan `npm --prefix ui run build` sebelum membangun Rust. Ikuti langkah instalasi WSL di README. Jangan gunakan server Windows yang terpisah untuk mengendalikan agen Linux.

Operasi melalui POST `/api/ops` menggunakan sesi panel dan header X-Hera. Hanya satu pekerjaan per situs. Agen memeriksa kembali sesi admin, status akun, generasi deployment dan volume sebelum menjalankan pekerjaan. Periksa `journalctl -u hera-agent` jika gagal. Jangan memulai deployment ketika backup atau penyalinan masih aktif. Panel dan agen masih memakai SQLite yang sama. Hasil baca sementara berada di database hingga 15 menit.

## File Manager

Jalur relatif terhadap volume situs. Pekerja melakukan chroot lalu menurunkan hak ke UID situs. Gunakan folder www untuk aplikasi yang sudah dipasang. PHP demo memakai halaman diagnostik internal sampai ada rilis Git. Editor CodeMirror menerima teks UTF-8 hingga 256 KiB. Tombol **Unduh** mengalirkan berkas teks atau biner langsung ke browser, termasuk berkas yang melampaui batas editor. Folder menampilkan maksimal 2.000 entri. Unggahan memakai potongan 256 KiB dan dibatasi ruang bebas serta kuota volume, hingga 10 GiB. Pilih ulang berkas asli dengan nama, ukuran dan waktu modifikasi yang sama untuk melanjutkan dari offset yang tercatat. Berkas sementara memakai ruang volume dan dikecualikan dari backup. Unggahan selesai dipublikasikan secara atomik dengan nama baru. Penyimpanan membandingkan SHA-256 sebelum penggantian atomik. Jika konflik, salin draf sebelum memuat ulang. Tautan simbolis, .env, wp-config.php, .git dan direktori rilis disembunyikan. Filter ini tidak mendeteksi setiap kemungkinan rahasia dalam kode. Hanya untuk admin tepercaya. Ekstraksi arsip dan penghapusan melalui dashboard belum tersedia.

## Git

Situs PHP demo selaras.example memiliki mirror lokal cabang main. Tinjau hash, terbitkan, lalu gunakan tombol kembali jika diperlukan. Rilis PHP dan WordPress memerlukan index.php di akar. WordPress juga memerlukan core lengkap tanpa wp-config.php atau wp-content/uploads. Penerapan menyalin konfigurasi situs aktif dan memakai folder uploads situs. Laravel memerlukan public/index.php, bootstrap/app.php dan vendor/autoload.php dari build tepercaya, serta memakai .env dan storage situs. Folder storage di Git dapat memuat .gitignore atau .gitkeep. Konfigurasi aplikasi yang perlu diubah di luar rilis dikelola oleh operator. Rute pilot menguji halaman utama dan Nginx masih menggunakan paket aset WordPress bawaan. Kode diarsipkan tanpa menjalankan skrip build, hook atau submodule. Batas arsip 256 MiB. Agen memeriksa ulang commit, memasang rilis terpisah, memvalidasi Nginx dan menguji HTTP 200. Rute sebelumnya dipulihkan jika pemeriksaan gagal. Satu versi sebelumnya dapat dipilih. Direktori rilis tetap memakai ruang volume. Uji aplikasi hanya meminta halaman utama. Jangan menerbitkan kode tidak tepercaya pada Native.

Untuk situs baru, operator menyiapkan bare repository milik hera-git di `/var/lib/hera-git/hp_panel_ID`. Ganti ID dengan nomor situs. Untuk fetch sesuai permintaan, tetapkan origin HTTPS yang disetujui dan buat berkas penanda kosong milik root `/etc/hera/hp_panel_ID.fetch`. Jangan sertakan token dalam URL. Fetch dilakukan saat peninjauan dan sebelum publikasi. Webhook, build Composer dan migrasi database tidak dijalankan dalam publikasi Git.

## Backup dan volume

Restic menggunakan repositori per situs di `/var/backups/hera/hp_panel_ID/repo`. Kunci lokal ada di `key` pada direktori induk dengan izin 0600. Simpan salinan kunci terpisah. Snapshot biasa berisi volume, penanda rilis, metadata situs dan dump MariaDB single-transaction. File dan database tidak dibekukan bersamaan. Pilih interval per situs di tab Backup. Agen menjalankan backup yang jatuh tempo ketika situs berstatus siap dan aktif. Jadwal bertahan saat agen dimulai ulang. Setelah kegagalan, agen mencoba lagi dalam 15 menit. WSL harus berjalan agar jadwal diproses. Tidak ada penghapusan snapshot otomatis. **Pulihkan berkas** menyalin satu berkas ke folder aslinya dengan akhiran .restore-acak. **Pulihkan situs ke salinan** menyimpan volume dan dump MariaDB terverifikasi di direktori privat `restore-*`.

Di tab **Backup**, pilih snapshot lalu **Pulihkan penuh**. Masukkan kembali kata sandi admin untuk mengganti volume, rilis aktif dan database situs dengan isi snapshot. Agen memverifikasi Restic dan mengimpor dump ke skema sementara dengan hak terbatas. Sediakan ruang host untuk ekstraksi, image ext4 pengganti, skema sementara dan snapshot sebelum pergantian. Jika unduhan situs masih berlangsung, tunggu sampai selesai sebelum mencoba lagi.

Agen menahan trafik, menghentikan runtime serta mengunci akun MariaDB situs sebelum mengambil snapshot pra-restore. Setelah pergantian, agen menguji halaman utama melalui rute privat sebelum membukanya kembali. Jika pemeriksaan gagal, agen mengembalikan image, rilis dan tabel sebelumnya. Saat agen terputus di tengah pergantian, jurnal lokal menyimpan status untuk rollback ketika agen mulai lagi. Jika rollback terhalang, periksa `journalctl -u hera-agent`, perbaiki penyebabnya dan mulai ulang agen selama jendela pemeliharaan. Pertahankan direktori `/var/lib/hera-agent/hp_panel_ID.restore` hingga pemulihan selesai.

Restore penuh mendukung profil database terkelola dengan tabel InnoDB dan relasi dalam satu skema. Agen menolak view, trigger, routine, event, tabel non-InnoDB dan relasi lintas skema yang terdeteksi. Snapshot historis mengikuti cakupan dump pada saat snapshot dibuat. Versi runtime mengikuti profil situs terpasang.

Untuk salinan kedua, siapkan repositori Restic terinisialisasi khusus situs. Buat dua berkas root 0600 di /etc/hera dengan awalan hp_panel_ID. Akhiran .repository berisi lokasi Restic dan .password berisi sandi repositori kedua. Agen menyalin snapshot sesudah backup dan menyediakan tombol ulang jika gagal. Label Tersalin menandai keberhasilan copy saat itu. Verifikasi repositori eksternal dan latihan pemulihan tetap diperlukan.

Pembesaran ext4 membuat snapshot lokal terlebih dahulu. Jumlah alokasi termasuk permintaan yang masih diproses tidak boleh melebihi paket. Disk bersifat sparse. Periksa sisa ruang host dan backup sebelum memperbesar. Batas 10 GiB per situs. Penyusutan tidak diaktifkan karena memerlukan prosedur offline. Jika listrik terputus, periksa ukuran image, loop, filesystem dan catatan SQLite sebelum mengulang.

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
- `sudo unshare --mount --propagation private python3 -B tests/wsl-restore.py` menguji restore, rollback dan pemulihan agen dengan image ext4, repositori Restic serta instans MariaDB sementara.
- `sudo python3 -B tests/wsl-resize.py` memperbesar ext4 sementara dengan langkah backup dimock. Uji Restic dijalankan terpisah.
- Di Windows, `npm install --prefix .tools playwright-core` lalu `node tests/ops-browser.cjs` untuk menguji dialog admin di Chrome.
