# Email internal Tahap 3

**Catatan publikasi:** alamat IP publik, hostname penyedia, PTR, dan fingerprint host key di dokumen ini telah disensor dengan placeholder atau alamat dokumentasi (TEST-NET); hasil dan angka pengujian tidak diubah.

Pilot memakai Postfix untuk SMTP, Dovecot untuk IMAP dan pengiriman lokal LMTP, serta Roundcube untuk webmail. Layanan berjalan terpisah dari dashboard HeraPanel dan situs. Port layanan di bawah mendengarkan di loopback. Domain uji adalah `aksara.mail.test` dan `selaras.mail.test`. Konfigurasi SMTP membatasi tujuan pada alamat lokal yang terdaftar. [Dokumentasi LMTP Dovecot](https://doc.dovecot.org/2.3/configuration_manual/howto/postfix_dovecot_lmtp/)

## Instalasi Ubuntu 24.04 WSL

Jalankan dari root repositori pada WSL yang sudah memasang HeraPanel. Installer menggunakan paket Ubuntu dan unit systemd khusus Hera. Installer berhenti bila layanan Postfix atau Dovecot bawaan sudah aktif. Opsi pemasangan paket menahan unit bawaan sebelum memasang dependensi.

```sh
sudo apt-get update
sudo python3 -B deploy/install-mail-wsl.py --install-packages
```

Jalankan installer tanpa `--install-packages` untuk menerapkan ulang konfigurasi. Installer mempertahankan akun, kunci TLS, mailbox, dan database preferensi webmail.

| Akses | Endpoint | Autentikasi |
| --- | --- | --- |
| Webmail | [https://127.0.0.1:19443/](https://127.0.0.1:19443/) | Alamat lengkap dan kata sandi mailbox |
| IMAP | `127.0.0.1:1993` | TLS langsung, alamat lengkap dan kata sandi mailbox |
| Submission | `127.0.0.1:1587` | STARTTLS wajib, alamat lengkap dan kata sandi mailbox |
| Penerimaan lokal | `127.0.0.1:2525` | Alamat penerima terdaftar, STARTTLS tersedia |
| ManageSieve | `127.0.0.1:4190` | STARTTLS wajib, alamat lengkap dan kata sandi mailbox |

Kata sandi sintetis `alice@aksara.mail.test` dan `budi@selaras.mail.test` disimpan di `/root/hera-mail-login` dengan izin 0600. Gunakan CA pilot `/etc/hera-mail/tls/ca.crt` pada klien uji agar sertifikat diverifikasi. Penyimpanan mailbox berada di `/var/lib/hera-mail/mail` dan preferensi Roundcube di `/var/lib/hera-mail/webmail`.

## Mailbox, alias dan filter

Buka **Email internal** di dashboard admin atau pelanggan. Akun aksara dan selaras masing-masing mengelola domain sendiri. Tabel SQLite `mail_domains` mengikat domain pilot ke ID pelanggan. Jika akun dihapus, kepemilikan dikosongkan dan akun pengganti tidak otomatis mendapat akses. Reseller dan pelanggan tanpa domain tidak memiliki akses. Admin dapat mengelola kedua domain dan alias lintas domain. Pelanggan hanya dapat melihat dan mengubah alias dengan alamat serta tujuan di domain sendiri.

### Domain email dinamis

Admin menambah dan menghapus domain di **Email internal › Domain email pelanggan**. Setiap pelanggan memiliki satu domain. Panel menyimpan kepemilikan di SQLite (`mail_domains`), sedangkan broker menyimpan daftar domain aktif di `/etc/hera-mail/domains` (satu per baris). Broker mengisi peta Postfix `vdomains` dan `local-senders` dari daftar itu lalu memuat ulang Postfix. Jika pemuatan gagal, daftar dikembalikan. Domain hanya dapat dihapus setelah semua mailbox dan aliasnya dihapus. Batasnya 50 domain. Panel tidak mengatur DNS, jadi catatan MX domain baru harus dibuat terpisah.

Instalasi lama perlu menjalankan ulang `deploy/install-mail-wsl.py` satu kali. `main.cf` sekarang memakai `virtual_mailbox_domains = hash:/etc/hera-mail/postfix/vdomains`, dan installer membuat berkas `domains` dari akun pilot bila belum ada. Installer juga memasang override `roundcube-gc.service` dan `roundcube-cleandb.service` agar keduanya memakai PHP 8.3, konfigurasi `/etc/hera-mail/roundcube`, dan akun `hera-webmail`; tanpa override itu, pada host dengan `php` default 8.5 kedua unit gagal karena bentrok fungsi `array_first()` Roundcube dan memakai konfigurasi/akun yang salah. Override `roundcube-gc.service` diuji di panel2 dan VPS utama pada 28 Desember 2026; override `roundcube-cleandb.service` ditambahkan dan diuji di kedua host 29 Desember 2026: kedua unit selesai dengan `Result=success`/`ExecMainStatus=0`, kedua timer aktif/enabled, `systemctl --failed` kosong, dan email E2E + login web Roundcube kedua akun berhasil (sandi salah 401). Uji logika broker tanpa root dengan `python3 -B tests/mail-domains.py`.

Indikator menampilkan penggunaan STORAGE dari Dovecot, batas per mailbox, dan persentase. Klik **Perbarui pemakaian** untuk membaca ulang. Data yang gagal dibaca ditandai tidak tersedia.

Tambah mailbox dengan alamat pada salah satu domain pilot, kata sandi, dan kuota 1–1.024 MiB. Gunakan **Edit** untuk mengubah kuota atau mengganti kata sandi. Perubahan mengakhiri sesi IMAP mailbox terkait. Kuota awal adalah 100 MiB. Dovecot menerapkan batas pada penyimpanan melalui IMAP dan pengiriman LMTP, dengan alokasi tambahan untuk Trash.

Alias meneruskan pesan ke satu mailbox lokal yang sudah ada. Admin dapat membuat alias, mengganti tujuannya, atau menghapus alias. Alias menerima pesan bagi mailbox tujuan tanpa membuat inbox atau kredensial baru.

Di Roundcube, pengguna mailbox membuka **Settings → Filters** untuk membuat aturan Sieve dan **Settings → Out of Office** untuk menyiapkan balasan otomatis. Pigeonhole menerapkan aturan saat pesan masuk melalui LMTP. Balasan otomatis mengikuti interval Sieve per pengirim. Pilot membatasi pengiriman ke domain lokal dan menonaktifkan aksi Sieve redirect. [Dokumentasi Sieve Dovecot](https://doc.dovecot.org/2.3/configuration_manual/sieve/configuration/)

Panel dashboard juga menyediakan tombol **Filter email** pada setiap mailbox untuk mengelola aturan folder/buang, balasan otomatis, dan penyaringan spam per mailbox tanpa membuka webmail. Panel menulis script `hera-panel` melalui `doveadm sieve` setelah pemeriksaan sintaks `sievec`, mengaktifkannya, dan mengingat script aktif sebelumnya. Script Sieve lain tetap tersimpan tetapi tidak aktif selama filter panel aktif; **Kosongkan filter** menghapus aturan dan balasan otomatis panel lalu memulihkan script sebelumnya bila masih ada, tetapi mempertahankan script panel bila antispam mailbox aktif. Aturan, balasan, dan pengaturan antispam mailbox disimpan root 0600 di `/etc/hera-mail/sieve-<alamat>.json`. Penerusan/redirect belum tersedia karena `sieve_max_redirects = 0` dan pengiriman keluar dinonaktifkan; gunakan alias untuk penerusan lokal.

**Penyaringan spam mailbox** di **Filter email** memakai header `X-Spam-Flag` dari antispam global: aktif/nonaktif, tindakan **Pindahkan ke Junk** atau **Buang**, serta daftar putih dan hitam hingga 50 alamat/pola `*@domain` per daftar. Whitelist mengabaikan header `X-Spam-Flag`; blacklist selalu memakai tindakan spam. Pemeriksaan spam dijalankan sebelum aturan pengguna dan menghentikan aturan berikutnya saat cocok. Folder `Junk` dibuat otomatis melalui `doveadm mailbox create` saat tindakan Junk diaktifkan. Tanpa antispam global/milter, deteksi berbasis header tidak mendapat `X-Spam-Flag`, tetapi daftar hitam lokal tetap bekerja; pesan tidak ditolak di SMTP dan deliverability eksternal belum diuji.

## Antispam lokal

Admin dapat mengatur antispam SpamAssassin global di bagian **Antispam** pada panel Email internal: aktif/nonaktif, ambang skor 1–20, daftar putih dan hitam hingga 50 alamat/pola `*@domain` per daftar, serta opsi menandai subjek dengan `[SPAM]`. Pengaturan disimpan sebagai `/etc/hera-mail/antispam.json` (root 0600) dan `/etc/spamassassin/zz-hera-antispam.cf`; saat aktif panel menambahkan blok milter bertanda pada `/etc/hera-mail/postfix/main.cf` yang mengarah ke socket `spamass-milter`, memuat ulang Postfix, dan memulai ulang `spamd.service`. Saat nonaktif blok milter dicabut sehingga pesan tidak diproses milter.

Paket yang diperlukan: `spamassassin`, `spamd`, dan `spamass-milter`. `deploy/install-mail-wsl.py --install-packages` memasang paket tersebut, menulis `/etc/default/spamd` dan `/etc/default/spamass-milter`, menyiapkan `/var/lib/hera-mail/spamd`, serta mengaktifkan kedua layanan. `spamd` berjalan lokal di loopback 7830 dengan `--local` (tanpa kueri DNS eksternal) dan `--nouser-config`; `spamass-milter` berjalan di socket Postfix dan memanggil `spamc` ke 127.0.0.1:7830. Pesan spam mendapat header `X-Spam-Flag`/`X-Spam-Status` dan opsional subjek `[SPAM]`. Pengaturan global berlaku untuk semua domain internal dan menjadi masukan bagi penyaringan spam per mailbox; tidak menolak pesan di SMTP dan tidak menguji deliverability ke penyedia eksternal. Uji unit: `tests/mail-antispam.py`; uji lab: `tests/wsl-mail-antispam.py` dengan Postfix, SpamAssassin, Sieve dan Dovecot nyata (global serta per-mailbox Junk/whitelist/blacklist/discard) beserta pembersihan konfigurasi; UI diuji di `tests/tool-directory-browser.cjs`.

Submission menerima paling banyak 10 penerima per mailbox terautentikasi dalam jendela bergulir 60 detik. Kelebihan mendapat respons SMTP sementara `451`. Listener penerimaan menolak alamat pengirim internal yang mencoba melewati submission.

## Backup dan restore satu mailbox

Klik **Backup** pada alamat yang dipilih dan tunggu ID snapshot. Klik **Restore** untuk melihat hingga 100 backup terbaru milik alamat itu. Pilih **Pulihkan**, periksa alamat dan nama folder, lalu konfirmasi. Restore ditolak jika folder pemulihan sudah ada. Backup disimpan lokal. Daftar membedakan snapshot manual dan otomatis.

Operator juga dapat menggunakan CLI.

```sh
sudo /opt/hera/mailbox-backup.py backup budi@selaras.mail.test
sudo /opt/hera/mailbox-backup.py restore budi@selaras.mail.test ID_SNAPSHOT_LENGKAP
```

Backup menyinkronkan pesan dan folder melalui Dovecot ke Maildir sementara lalu menyimpannya di repositori Restic terenkripsi per alamat di `/var/backups/hera-mail`. Simpan kata sandi repositori terpisah dari salinan cadangan. Restore memverifikasi snapshot milik alamat yang diminta, lalu mengimpor pesan ke pohon folder `Restore-<id>` pada mailbox tersebut. Operator dapat meninjau folder itu lewat IMAP atau daftar folder Roundcube sebelum memindahkan pesan. Jika impor terputus, periksa folder pemulihan yang sudah dibuat sebelum mencoba impor berikutnya.

Cakupan cadangan pilot adalah pesan, folder, dan status pesan pada satu mailbox. Preferensi Roundcube, konfigurasi layanan, dan antrean SMTP dikelola terpisah.

## Jadwal harian dan retensi

Buka **Email internal → Backup otomatis dan retensi**. Pelanggan mengatur domain miliknya. Admin mendapat formulir terpisah per domain. Pilih semua mailbox atau satu alamat, jam UTC (02.00 UTC sama dengan 09.00 WIB), dan jumlah snapshot otomatis yang disimpan per mailbox (1–90, bawaan 7). Centang aktivasi dan simpan. Jadwal awal nonaktif. Menonaktifkannya menghentikan proses berikutnya dan mempertahankan cadangan. Pekerjaan yang sudah berjalan dapat selesai.

Timer systemd memeriksa jadwal setiap menit selama WSL berjalan. Setelah jam terpilih, jadwal yang belum sukses hari itu dijalankan, termasuk bila baru diaktifkan. Satu domain mendapat satu putaran sukses per tanggal UTC. Perubahan setelah sukses berlaku hari berikutnya. Hari yang terlewat penuh saat WSL mati tidak dibuat ulang. Lihat waktu dan jumlah keberhasilan atau kegagalan terakhir dengan **Perbarui pemakaian**.

Setiap alamat mempunyai repositori dan kunci penguncian sendiri. Proses yang diulang mengenali tag tanggal sehingga tidak membuat duplikat. Setelah Restic mengonfirmasi snapshot otomatis terbaru, proses menghapus ID otomatis yang melebihi batas lalu menjalankan prune. Snapshot manual tidak ikut rotasi. Mengurangi retensi dapat menghapus snapshot otomatis lama secara permanen pada putaran berikutnya. Salin cadangan penting ke lokasi terpisah.

Konfigurasi dan ringkasan terakhir tersimpan di `/etc/hera-mail/schedule-<domain>.json` dan `/etc/hera-mail/last-<domain>.json`. Periksa timer dan log dengan perintah berikut.

```sh
systemctl list-timers hera-mail-backup.timer
sudo journalctl -u hera-mail-backup.service
```

## Backup offsite S3-compatible

Admin membuka **Email internal → Backup offsite S3** untuk domain yang dipilih. Siapkan bucket privat dan kredensial terbatas untuk membaca, menulis, membuat daftar dan menghapus objek pada prefix `hera-mail/<domain>/`. Masukkan endpoint HTTPS tanpa path, bucket, region dan kedua kunci, centang aktivasi lalu simpan. HTTP hanya diizinkan untuk 127.0.0.1 di lab. Gunakan panel lewat loopback atau koneksi terlindungi. Kredensial disimpan dalam berkas root 0600 `/etc/hera-mail/offsite-<domain>.json`. Panel tidak mengembalikan kedua kunci. Nonaktifkan untuk menghentikan akses tanpa menghapus konfigurasi atau objek.

Untuk instalasi lama pasang dependensi dengan `sudo apt-get install python3-boto3`. Klik **Uji koneksi S3** sebelum menyimpan. Uji memakai nilai formulir, termasuk kunci tersimpan jika kedua kolom kosong dan endpoint sama. Uji meminta daftar objek lalu menulis, membaca dan menghapus objek acak 32 byte di `hera-mail/<domain>/.probe-*`. Uji tidak mengubah konfigurasi atau status backup. Jika penghapusan ditolak, periksa objek uji yang tertinggal. Penyimpanan sendiri tidak menjalankan uji.

Menu **Email internal** menampilkan jumlah mailbox yang percobaan backup S3 terakhirnya gagal. Panel memeriksa status setiap 30 detik. Buka menu untuk melihat alamat, waktu lokal, jenis manual atau otomatis, ID singkat saat berhasil, atau alasan kegagalan dan waktu sukses sebelumnya jika tersedia. Setelah memperbaiki konfigurasi, ulangi backup mailbox terkait. Peringatan hilang setelah pekerjaan berhasil atau retry dibatalkan, selama tidak ada kegagalan aktif lain. Riwayat terakhir mengikuti alamat meskipun tujuan berubah. Broker dan timer mencatat hasil di `/etc/hera-mail/s3-last-<alamat>.json` dengan izin 0600. Perintah Restic atau CLI mailbox langsung tidak memperbarui indikator. Bila backup lokal terjadwal gagal sebelum langkah S3, lihat status jadwal lokal.

Jalankan **Backup S3** pada mailbox uji, lalu **Restore S3 → Pulihkan**. Tombol **Backup** dan **Restore** tetap menggunakan disk lokal. Setiap jadwal yang sukses di lokal juga menjalankan backup S3 jika aktif. Keduanya mengambil data langsung dari Dovecot secara berurutan sehingga isi bisa berbeda jika ada email masuk. Jika S3 gagal, status jadwal mencatat kegagalan dan timer mencoba lagi. Rotasi berlaku terpisah di setiap repositori dengan batas yang sama. Perubahan tujuan mengalihkan daftar snapshot ke tujuan baru. Untuk mengakses snapshot sebelumnya gunakan kembali tujuan lama.

**Simpan kunci pemulihan di lokasi aman terpisah** setelah backup S3 pertama setiap mailbox. Salin `/var/backups/hera-mail/<alamat>/offsite/key` ke penyimpanan rahasia di luar host. Tanpa kunci ini snapshot tidak bisa dibuka meskipun kredensial S3 tersedia. Untuk pemulihan host, siapkan kembali akun mailbox, konfigurasi S3 dan kunci di path yang sama (root 0600) sebelum menjalankan backup baru. Gunakan `--offsite` pada perintah CLI backup, snapshots atau restore.

## Riwayat dan percobaan ulang S3

Buka **Email internal → Riwayat backup S3** di mailbox terkait. Panel menyimpan 50 percobaan terakhir per alamat, termasuk jenis, waktu, nomor percobaan, kegagalan dan ID snapshot yang berhasil. Riwayat dapat dilihat ketika S3 putus. Catatan lama diambil dari status terakhir yang sudah ada. Riwayat ini terpisah dari daftar snapshot yang masih tersedia untuk restore.

Buka **Email internal → Pengaturan retry S3**. Admin dapat mengatur setiap domain. Pelanggan hanya dapat mengatur domain sendiri. Batas bawaan 10 retry di luar percobaan pertama. Pilih 0–30, dengan 0 untuk menghentikan pengulangan otomatis. Atur jeda awal dan maksimum dalam menit (1–1440, maksimum harus sama atau lebih besar). Jeda berlipat dua sampai batas maksimum. Nilai bawaan menghasilkan jeda 1, 2, 4, 8, 16, 32, lalu 60 menit. Kebijakan tersimpan di `/etc/hera-mail/retry-<domain>.json`. Perubahan langsung berlaku untuk pekerjaan tertunda, termasuk ketika batas dinaikkan lagi. Pekerjaan dari versi lama tetap menggunakan waktu retry yang sudah tercatat untuk jeda pertamanya.

**Retry sekarang** melewati jeda atau batas untuk satu percobaan. Jika gagal, percobaan itu ikut dihitung. Saat batas tercapai, peringatan tetap terlihat sampai pekerjaan berhasil atau dibatalkan. **Batalkan retry** menghentikan antrean yang dipilih setelah konfirmasi. Tindakan ini tidak menghentikan proses yang sedang berjalan, menghapus snapshot, atau menonaktifkan jadwal selanjutnya. Untuk pekerjaan harian, status jadwal hari yang dibatalkan tetap gagal. Jika antrean berubah saat panel terbuka, muat ulang status sebelum mencoba lagi.

Timer memeriksa pekerjaan gagal setiap menit selama WSL aktif. Panel menampilkan waktu paling awal untuk percobaan berikutnya. Mematikan S3 menjeda retry. Mematikan jadwal atau mengeluarkan mailbox dari jadwal menjeda retry otomatis terkait. Setelah diaktifkan kembali, percobaan menggunakan konfigurasi yang berlaku saat itu. Kegagalan sebelum fitur ini dipasang hanya muncul sebagai riwayat.

Backup manual dan harian memiliki antrean terpisah per mailbox. Menekan **Backup S3** ketika masih ada pekerjaan manual gagal langsung mencoba ulang pekerjaan itu. Restic memeriksa tag pekerjaan manual atau tanggal UTC untuk menghindari snapshot ganda jika konfirmasi sebelumnya terputus. Jika belum ada snapshot, percobaan ulang mengambil isi mailbox saat itu. Saat jadwal hari berikutnya tiba, pekerjaan harian mengikuti tanggal terbaru. Riwayat dan antrean disimpan bersama secara atomik di berkas status di atas.

## Email batas retry dan pemulihan

Buka **Email internal → Notifikasi email backup S3**. Admin melihat formulir untuk setiap domain. Pelanggan hanya melihat domain miliknya. Pilihan **Mailbox yang terdampak (bawaan)** mengirim langsung ke mailbox yang mengalami kegagalan. Untuk memusatkan notifikasi, pilih satu mailbox terdaftar di domain tersebut lalu klik **Simpan penerima**. Pengaturan mencakup backup manual dan harian. Pilih kembali opsi bawaan dan simpan untuk mengembalikan perilaku awal.

Pilih alamat yang ingin diuji lalu klik **Kirim email uji**. Periksa INBOX untuk subjek **[HeraPanel] Uji notifikasi backup S3**. Uji memakai pilihan saat ini, tanpa menyimpan pengaturan, mengakses S3, atau menjalankan backup. Untuk menguji mode bawaan, pilih salah satu mailbox secara eksplisit dan kirim email uji tanpa menyimpan.

Broker memvalidasi alamat saat pengaturan disimpan dan saat pesan dikirim. Alamat eksternal, domain lain, alias, dan mailbox yang tidak terdaftar ditolak. Dovecot menyimpan pesan langsung di INBOX tanpa meneruskan pesan atau memicu balasan otomatis. Pesan menyebut mailbox sumber tanpa endpoint, kunci atau keluaran mentah Restic. Konfigurasi ada di `/etc/hera-mail/notice-<domain>.json` dengan izin 0600. Perubahan berlaku untuk pemberitahuan baru. Pesan yang sudah masuk antrean mempertahankan penerimanya.

Setiap mailbox memiliki status insiden terpisah untuk backup manual dan harian. Ketika batas tercapai, termasuk kegagalan pertama bila batas 0, satu email **Batas retry backup S3 tercapai** dikirim. Kegagalan berikutnya untuk jenis yang sama tidak mengulang pemberitahuan. Keberhasilan berikutnya untuk jenis itu mengirim satu email **Backup S3 pulih**. Backup rutin yang sukses tanpa insiden tidak mengirim email. Pembatalan menutup insiden tanpa email pemulihan.

Antrean email disimpan bersama status S3 sebelum pengiriman. Jika Dovecot sementara tidak bisa menyimpan pesan, timer memeriksa setiap menit apakah retry email sudah jatuh tempo. Periksa jurnal `hera-mail-admin` dan `hera-mail-backup` untuk pesan `notification deferred`. Setiap pemberitahuan memiliki Message-ID tetap. Bila pencatatan pengiriman terputus, broker memeriksa ID itu di INBOX sebelum mencoba lagi. Jika pengguna memindahkan atau menghapus pesan sebelum pemeriksaan ulang pada kondisi tersebut, duplikasi masih mungkin terjadi.

## Pengujian

```sh
sudo python3 -B tests/wsl-mail.py
sudo python3 -B tests/wsl-mail-controls.py
sudo python3 -B tests/wsl-mail-sieve.py
sudo python3 -B tests/wsl-mail-antispam.py
sudo python3 -B tests/wsl-mail-tenants.py
# Lab tanpa konfigurasi S3 dan jadwal aktif, dengan rclone serve s3 tersedia di PATH
sudo python3 -B tests/wsl-mail-s3.py
sudo python3 -B tests/wsl-mail-backoff.py
# Lab dengan rclone, dua akun IMAP sintetis, mailbox recovery dari uji isolasi dan tanpa konfigurasi S3, retry atau penerima khusus
sudo python3 -B tests/wsl-mail-notices.py
# Timer aktif, tanpa konfigurasi atau status S3 sebelumnya. Tunggu hingga tiga menit.
sudo python3 -B tests/wsl-mail-retry.py
sudo journalctl -u hera-mail-postfix -u hera-mail-dovecot -u hera-mail-php -u hera-webmail
```

Paket `rclone` 1.60 di Ubuntu 24.04 belum memiliki `serve s3`; pasang rclone yang lebih baru (misalnya rilis resmi di `/usr/local/bin`) sebelum menjalankan uji S3. Pada 23 Desember 2026 seluruh perintah uji di atas ditambah `wsl-mail-notice-backoff.py` dan `wsl-mail-continuity.py` lulus di lab WSL Ubuntu 24.04.

Uji membuat pesan sintetis di kedua mailbox. Alur pengujian mencakup autentikasi submission, penolakan relay, pemeriksaan identitas pengirim, akses IMAP, baca dan kirim melalui Roundcube, serta restore pesan ke folder terpisah dengan pesan yang lebih baru tetap tersedia.

Uji kontrol membuat mailbox sintetis tambahan melalui API dashboard. Uji tersebut memeriksa penggantian kata sandi, perubahan rute alias, kuota IMAP dan LMTP, penyaringan Sieve, balasan otomatis, serta penolakan penerima ke-11.

Untuk uji Chrome dari PowerShell, gunakan mailbox sintetis hasil uji isolasi. Jalankan di lab tanpa konfigurasi S3, riwayat, kebijakan retry khusus maupun jadwal aktif.

```powershell
node tests/mail-retry-controls.cjs recovery-XXXXXXXXXX@aksara.mail.test
node tests/mail-notification-controls.cjs recovery-XXXXXXXXXX@aksara.mail.test
```

### Retry pengiriman notifikasi email S3

Buka **Email internal → Retry pengiriman notifikasi email S3**. Pilih batas retry otomatis (0–30), jeda awal dan jeda maksimum (1–1440 menit), lalu klik **Simpan retry email**. Setiap domain memiliki pengaturan sendiri. Pengaturan ini tidak mengubah retry pekerjaan backup S3.

Bawaan memberi 10 retry setelah pengiriman pertama. Jeda dimulai dari 1 menit, lalu 2, 4, 8, 16, 32 dan selanjutnya 60 menit. Waktu di riwayat adalah waktu paling awal timer boleh mencoba lagi. Pilih 0 untuk menonaktifkan retry otomatis. Pengiriman pertama dan tombol **Kirim ulang** tetap tersedia.

Perubahan berlaku untuk pesan yang masih gagal. Menaikkan batas dapat mengaktifkan lagi pesan yang sebelumnya mencapai batas. Kirim ulang manual yang gagal menghitung ulang jeda dari percobaan terakhir tanpa mengurangi jatah otomatis. Tekan **Perbarui riwayat** untuk melihat hasil timer.

Jalankan `python3 tests/wsl-mail-notice-backoff.py` sebagai root di lab untuk menguji jeda dengan jam simulasi dan status sementara.

### Riwayat pengiriman notifikasi S3

Di **Email internal**, buka **Riwayat backup S3** pada mailbox sumber. **Perbarui riwayat** mengambil status terbaru. Panel menampilkan hingga 25 kejadian per mailbox, dengan prioritas untuk antrean yang belum selesai. Riwayat mencakup batas retry dan pemulihan sejak fitur ini dipasang. Email uji tidak masuk riwayat.

- **Menunggu** berarti pesan masih dalam antrean.
- **Gagal kirim** berarti percobaan terakhir gagal. Timer mencoba lagi jika jatah otomatis masih tersedia. Pilih **Kirim ulang** untuk mencoba segera dengan penerima awal. Tindakan ini tidak menjalankan backup.
- **Dijeda** berarti timer melewati pesan ini dan kirim ulang manual tidak tersedia. Pilih **Lanjutkan** untuk mengaktifkannya kembali dengan jumlah percobaan dan waktu kegagalan terakhir yang sama. Jika sudah jatuh tempo dan jatah masih ada, timer dapat mencoba pada pemeriksaan berikutnya.
- **Dibatalkan** berarti pesan dikeluarkan dari antrean. Riwayat mencatat waktu pembatalan. Pesan tidak dapat dilanjutkan atau dikirim ulang.
- **Terkirim** berarti pesan berhasil disimpan atau Message-ID yang sama sudah ditemukan di INBOX penerima. Status ini tidak menunjukkan apakah pesan sudah dibaca.

Pilih **Jeda** pada pesan gagal atau **Batalkan retry email** pada pesan gagal maupun dijeda. Konfirmasikan pembatalan di browser. Kontrol hanya berlaku untuk satu notifikasi. Pekerjaan backup dan notifikasi pemulihan lain tetap berjalan. Setiap perubahan membatalkan token sebelumnya sehingga klik ulang dari tampilan lama ditolak.

Broker memeriksa setiap pesan secara terpisah. Pesan yang tertunda tidak menghalangi notifikasi baru. Jika timer lebih dulu memproses pesan, perbarui riwayat sebelum mencoba lagi. Pemeriksaan Message-ID setelah gangguan bergantung pada pesan yang masih ada di INBOX.

Uji khusus lab dengan jadwal nonaktif melalui `node tests/mail-notice-history.cjs <alamat-mailbox-recovery-lab>` menggunakan mailbox sintetis tanpa riwayat S3. Uji menghentikan timer backup sementara, menyimulasikan kegagalan penyimpanan, memeriksa isolasi dan kirim ulang melalui Chrome, lalu mengaktifkan timer kembali. Satu pesan uji tertinggal di INBOX.

### Audit tindakan notifikasi email S3

Buka **Email internal → Riwayat backup S3 → Audit notifikasi email S3** pada mailbox sumber. Secara bawaan panel menyimpan 25 tindakan manual terbaru per mailbox. Setiap catatan menampilkan waktu, ID akun panel dari sesi, tindakan, hasil, penerima, jenis backup, fase dan potongan ID insiden. Gunakan **Perbarui riwayat** untuk melihat tindakan dari sesi lain.

Audit mencatat jeda, lanjutkan, pembatalan dan kirim ulang termasuk kirim ulang yang gagal. Percobaan otomatis, akses yang ditolak dan penggunaan ulang token lama tidak menambah catatan. Pelanggan hanya dapat membaca audit mailbox di domainnya. Admin dapat membuka audit semua domain yang dikelola.

#### Retensi dan halaman audit

Buka **Email internal → Retensi audit notifikasi email S3**. Masukkan 1–100 aktivitas per mailbox lalu pilih **Simpan retensi audit**. Pengaturan berlaku untuk seluruh mailbox domain itu. Jika batas diturunkan, panel meminta konfirmasi dan menghapus permanen catatan terlama yang melebihi batas. Menaikkan kembali batas tidak mengembalikan catatan tersebut. Antrean pengiriman dan riwayat backup tetap tersimpan terpisah dari daftar audit.

Gunakan **Umur maksimum (hari)** untuk mengaktifkan pembersihan berdasarkan waktu per domain. Nilai 0 (bawaan, termasuk konfigurasi lama) menonaktifkan batas umur dan mempertahankan batas jumlah. Pilih 1–365 hari untuk menghapus catatan saat umurnya mencapai batas. Satu hari adalah 24 jam sejak waktu aktivitas dalam UTC. Misalnya untuk batas 1 hari, aktivitas pukul 10.15 UTC kedaluwarsa pukul 10.15 UTC hari berikutnya.

Mengaktifkan atau memperketat batas memerlukan konfirmasi dan langsung membersihkan catatan di luar batas. Sistem menerapkan batas umur sebelum batas jumlah. Selama WSL aktif, timer hera-mail-backup memeriksa setiap menit meskipun jadwal backup S3 nonaktif. Catatan kedaluwarsa tidak muncul saat riwayat dimuat ulang, termasuk sebelum timer menghapusnya dari penyimpanan. Memperpanjang atau menonaktifkan batas tidak mengembalikan catatan yang kedaluwarsa.

Audit menampilkan aktivitas terbaru terlebih dahulu, 10 baris per halaman secara bawaan. Pilih 5, 10, 25 atau 50 baris lalu gunakan **Sebelumnya** dan **Berikutnya**. Perubahan filter atau ukuran halaman mengembalikan tampilan ke halaman pertama.

#### Pratinjau dan pembersihan manual

Di **Retensi audit notifikasi email S3**, isi batas jumlah dan umur untuk domain yang dipilih lalu klik **Pratinjau pembersihan**. Panel menghitung jumlah aktivitas tersimpan, yang akan dihapus dan yang tersisa untuk setiap mailbox dengan audit. Pratinjau tidak mengubah data. Catatan kedaluwarsa yang masih menunggu timer ikut dihitung walaupun sudah tersembunyi dari daftar audit.

Pembersihan sekali pakai memakai batas yang lebih ketat untuk masing-masing aturan antara isian dan pengaturan tersimpan. Nilai umur 0 berarti tanpa batas umur. Filter dan halaman daftar audit tidak membatasi pembersihan. Klik **Bersihkan sekarang** dan periksa domain serta jumlah pada dialog sebelum mengonfirmasi penghapusan permanen. Membatalkan dialog tidak menjalankan pembersihan. Tombol dinonaktifkan bila tidak ada catatan yang perlu dihapus.

Jika audit berubah, timer sudah membersihkan catatan atau mailbox sibuk, buat pratinjau baru. Perintah manual tidak mengubah retensi otomatis, antrean notifikasi atau pekerjaan backup. Untuk mengubah kebijakan otomatis gunakan **Simpan retensi audit**.

#### Riwayat pembersihan audit

Untuk pembersihan sekali pakai, isi batas jumlah dan umur lalu pilih **Pratinjau pembersihan riwayat**. Panel menghitung seluruh catatan yang tersimpan per mailbox di domain tersebut, termasuk yang tersembunyi oleh filter atau batas tampilan. Untuk setiap batas, sistem memakai aturan yang lebih ketat antara isian dan retensi tersimpan. Periksa jumlah awal, yang akan dihapus dan yang tersisa. Pilih **Bersihkan riwayat sekarang** dan konfirmasi penghapusan permanen. Jika data berubah, ulangi pratinjau. Tindakan ini mempertahankan retensi tersimpan, audit notifikasi dan antrean email serta tidak menambah catatan pembersihan baru.

Bagian **Catatan riwayat yang akan dihapus** menampilkan hingga 20 catatan per halaman. Setiap catatan memuat mailbox, waktu lokal, sumber, pelaksana, hasil pembersihan audit saat itu, batas retensi saat itu, dan alasan catatan masuk daftar penghapusan. Sistem memeriksa umur terlebih dahulu, lalu jumlah per mailbox. Tombol **Bersihkan riwayat sekarang** berlaku untuk seluruh halaman. Jika data berubah saat berpindah halaman, buat pratinjau baru.

Gunakan **Mailbox pratinjau** dan **Alasan penghapusan** secara terpisah atau bersamaan. Panel menghitung hasil di seluruh halaman dan kembali ke halaman pertama saat filter berubah. Saat filter aktif, **Bersihkan hasil filter** hanya menghapus catatan yang cocok di semua halaman. Tombol nonaktif jika hasil kosong. Periksa jumlah, domain, mailbox dan alasan dalam dialog sebelum mengonfirmasi. Untuk membersihkan semua calon penghapusan domain, pilih **Reset filter pratinjau** terlebih dahulu. Pembersihan manual tidak mengubah kebijakan retensi. Timer tetap dapat menghapus catatan lain yang mencapai batas umur tersimpan.

**Balikkan pilihan di halaman ini** mengubah status centang setiap catatan pada halaman aktif saja. Pilihan di halaman lain tetap sama. Di tampilan khusus, hanya catatan yang tampil pada halaman tersebut saat tombol ditekan yang berubah. Catatan yang kemudian masuk ke halaman itu tidak ikut berubah.

**Balikkan pilihan di semua halaman hasil filter** mencentang semua catatan yang belum dicentang dan membatalkan semua centang sebelumnya. Tombol ini berlaku untuk seluruh hasil filter, termasuk catatan yang tidak terlihat di tampilan khusus. Tanpa filter, pembalikan mencakup seluruh pratinjau. Tekan dua kali tanpa mengubah filter atau centang untuk mengembalikan pilihan awal.

Gunakan **Pilih semua hasil filter di semua halaman** untuk mencentang seluruh hasil yang cocok. Tanpa filter, tombol ini memilih semua calon penghapusan. Anda dapat membatalkan centang tertentu sebelum mengekspor atau menghapus pilihan.

Untuk memilih satu per satu, centang catatan pada halaman mana pun. Pilihan tetap tersimpan saat berpindah halaman. **Pilih semua di halaman ini** dan **Batalkan pilihan di halaman ini** hanya mengubah centang pada halaman aktif. **Bersihkan pilihan** menggantikan tombol pembersihan massal selama ada centang. Periksa jumlah pilihan seluruh halaman sebelum mengonfirmasi. Membatalkan dialog mempertahankan centang. **Kosongkan pilihan di semua halaman**, perubahan filter atau pratinjau baru menghapus centang tanpa menghapus catatan. Jika data berubah, buat pratinjau baru dan pilih ulang.

**Tampilkan hanya catatan yang belum dicentang** menampilkan sisa hasil filter dari semua halaman dengan nomor asli. Catatan yang baru dicentang langsung keluar dari daftar. Jika semuanya dicentang, panel kembali ke semua hasil. Tampilan ini tidak mengubah cakupan ekspor CSV maupun pembersihan.

**Tampilkan hanya catatan yang dicentang** menggabungkan pilihan dari semua halaman dalam urutan hasil filter. Nomor catatan tetap sama. Membatalkan centang langsung mengeluarkan catatan dari tampilan ini. **Kembali ke semua hasil** membuka halaman semula tanpa mengubah pilihan. Jika semua centang dibatalkan, panel kembali otomatis ke semua hasil.

**Ekspor CSV belum dicentang di halaman ini** mengunduh hanya baris tanpa centang yang tampil pada halaman aktif, sesuai urutan tampilan. Angka pada tombol menunjukkan jumlah baris yang akan diunduh. Tombol nonaktif jika tidak ada baris tanpa centang pada halaman tersebut. Pilihan di semua halaman tetap tersimpan.

**Ekspor CSV dicentang di halaman ini** mengunduh hanya catatan yang dicentang pada halaman aktif dalam urutan tampilan. Angka pada tombol menunjukkan jumlah centang di halaman tersebut. Jika semua centang berada di halaman lain, tombol ini nonaktif. Gunakan **Ekspor CSV pilihan** untuk menyertakan centang dari semua halaman.

**Ekspor CSV halaman ini** mengunduh semua catatan pada halaman aktif sesuai urutan tampilan, termasuk baris yang perlu digulir untuk dibaca. Pada tampilan khusus, CSV hanya memuat catatan yang tampil di halaman tersebut. Angka pada tombol menunjukkan jumlah baris data. Nama file menyertakan nomor halaman. Ekspor mempertahankan pilihan di semua halaman.

**Ekspor CSV belum dicentang** mengunduh semua catatan yang belum dicentang di seluruh halaman hasil filter, sesuai urutan pratinjau. Angka pada tombol menunjukkan jumlah catatan yang akan diunduh. Jika belum ada centang, CSV memuat seluruh hasil filter. Tombol nonaktif jika tidak ada catatan yang tersisa. Ekspor mempertahankan centang dan halaman aktif.

Centang catatan di satu atau beberapa halaman lalu pilih **Ekspor CSV pilihan** untuk mengunduh hanya catatan yang dicentang dalam urutan pratinjau. Ekspor mempertahankan pilihan. Mengubah filter mengosongkan pilihan.

Pilih **Ekspor CSV hasil filter** untuk mengunduh seluruh hasil yang cocok, termasuk catatan yang tidak dicentang. Jika hasil kosong, tombol ekspor nonaktif. Pilih **Reset filter pratinjau** lalu **Ekspor CSV seluruh pratinjau** untuk mengunduh semua calon penghapusan tanpa menghapus data. Kolom terakhir menjelaskan alasan penghapusan riwayat. Kolom **Dihapus** menunjukkan jumlah aktivitas audit yang dihapus pada pembersihan terdahulu. Waktu di CSV menggunakan UTC. Panel memeriksa ulang setiap halaman dan membatalkan unduhan jika pratinjau berubah atau tidak lengkap.

Jalankan `node tests/mail-cleanup-preview.cjs` untuk menguji formulir di Chrome dengan data sementara di Ubuntu 24.04 WSL.

Buka **Email internal → Retensi audit notifikasi email S3 → Riwayat pembersihan audit** untuk domain yang dipilih. Tekan **Perbarui riwayat pembersihan** setelah timer berjalan. Atur **Catatan pembersihan per mailbox** dari 1 hingga 100 (bawaan 25), lalu pilih **Simpan retensi pembersihan**. Pengaturan berlaku per domain. Penurunan batas memerlukan konfirmasi dan menghapus permanen catatan pembersihan terlama yang melebihi batas di setiap mailbox. Menaikkan batas tidak mengembalikan catatan yang terhapus. Pengaturan ini tidak mengubah retensi audit notifikasi atau antrean email.

Atur **Umur riwayat pembersihan (hari)** secara terpisah dari umur audit notifikasi. Nilai 0 (bawaan untuk domain baru dan konfigurasi lama) menonaktifkan batas umur. Nilai 1–365 menghapus catatan saat umurnya mencapai jumlah hari tersebut, dihitung per 24 jam dalam UTC sejak pembersihan. Pengaktifan atau pengetatan batas memerlukan konfirmasi. Sistem menerapkan batas umur sebelum batas jumlah.

Saat WSL aktif, timer backup memeriksa riwayat setiap menit. Riwayat yang dimuat ulang dan CSV langsung mengecualikan catatan kedaluwarsa, termasuk sebelum timer menghapusnya dari penyimpanan. Penghapusan catatan pembersihan tidak membuat catatan baru. Menonaktifkan batas umur tidak memulihkan catatan yang sudah kedaluwarsa.

Daftar domain menggabungkan mailbox dan mengambil catatan terbaru sebanyak batas tersebut sebelum memfilter. Misalnya jika batasnya 25, setiap mailbox menyimpan hingga 25 catatan dan daftar domain menampilkan 25 catatan terbaru dari gabungan semua mailbox. Pilih 5, 10 (bawaan), 25 atau 50 baris per halaman. Perubahan filter atau ukuran halaman kembali ke halaman pertama. Total dan CSV mencakup semua hasil filter lintas halaman.

Filter **Sumber**, **Pelaku**, **Cari mailbox**, **Dari tanggal** dan **Sampai tanggal** berlaku bersama pada catatan terbaru sesuai batas domain. Pilih Sistem untuk timer atau ID akun untuk tindakan pengguna. Pencarian mailbox mencocokkan sebagian alamat tanpa membedakan huruf besar dan kecil. Kedua tanggal termasuk dalam rentang berdasarkan waktu lokal browser. Pilih **Reset filter pembersihan** untuk menghapus filter.

**Ekspor CSV pembersihan** memeriksa ulang akses dan mengambil data terkini dari server sebelum menerapkan filter. Hasil kosong tidak menghasilkan unduhan. CSV menggunakan UTF-8 dengan BOM dan waktu UTC. Kolom mencakup mailbox, sumber, pelaku, jumlah sebelum, dihapus dan tersisa, batas aktivitas, serta umur maksimum dalam hari (0 berarti tanpa batas umur). Ekspor tidak menyertakan isi audit atau token. File memuat alamat email dan ID akun sehingga perlu disimpan sesuai hak akses domain.

Setiap mailbox yang mengalami penghapusan menghasilkan satu catatan berisi waktu, sumber, akun pemicu atau sistem, jumlah sebelum pembersihan, jumlah dihapus, jumlah tersisa dan batas yang berlaku. Sumber mencakup pembersihan manual, timer otomatis, penyimpanan retensi dan pemangkasan otomatis saat aktivitas baru dicatat. Pada pemangkasan otomatis, jumlah awal sudah mencakup aktivitas baru. Pratinjau, pembatalan, permintaan yang ditolak dan pemeriksaan tanpa penghapusan tidak menambah catatan.

Riwayat ini dimulai saat fitur dipasang. Retensi catatan pembersihan terpisah dari batas umur dan jumlah aktivitas audit. Catatan tidak menyimpan isi aktivitas yang dihapus.

#### Filter dan ekspor CSV

Di **Audit notifikasi email S3**, pilih tindakan, hasil, akun atau rentang tanggal. Kedua tanggal termasuk dalam rentang menurut waktu lokal browser. Kolom pencarian mencocokkan sebagian alamat penerima atau ID insiden tanpa membedakan huruf besar dan kecil. Semua filter berlaku bersama. **Reset filter** menampilkan seluruh catatan yang dimuat untuk mailbox ini.

Pilih **Perbarui riwayat** untuk memuat aktivitas terbaru. **Ekspor CSV** mengunduh seluruh hasil filter dari semua halaman mailbox yang dipilih, sesuai batas retensi. Tombol tidak aktif ketika hasil kosong. Sebelum mengunduh, panel meminta ulang audit dari server dan menerapkan kembali filter. Jika pemeriksaan gagal atau hasilnya kosong, panel tidak mengunduh salinan lama. File menggunakan UTF-8 dengan BOM, pemisah koma dan waktu UTC. Kolom mencakup mailbox sumber, ID akun, tindakan, hasil, penerima, jenis backup, fase dan ID insiden lengkap. Browser menetralkan awalan formula dan meratakan karakter kontrol. Simpan unduhan sesuai pembatasan akses pelanggan karena file berisi alamat email dan ID akun.

Uji filter dan format CSV dengan `node --experimental-strip-types tests/mail-audit-csv.mjs` pada Node 22.22. Uji unduhan Chrome termasuk dalam `tests/mail-notice-history.cjs`.

## Deliverability keluar dan diagnosis 31 Desember 2026

Pengiriman keluar ke domain eksternal tetap **dinonaktifkan secara bawaan** di `deploy/mail/postfix-main.cf` (`default_transport = error:external delivery disabled`, `relay_transport = error:external relay disabled`). Fitur opsional relay keluar, pengiriman langsung port 25, dan penandatanganan OpenDKIM tersedia lewat CLI operator (lihat bagian di bawah). Pada 31 Desember 2026 pengiriman langsung port 25 dari panel2 ke Gmail diuji dengan domain nyata (lihat bagian uji di bawah); PTR, MX/inbound, dan verifikasi inbox masih belum lengkap sehingga email keluar belum boleh dianggap siap produksi.

Pemeriksaan konektivitas keluar 30 Desember 2026 dari kedua host (hanya TCP 25/EHLO/STARTTLS, tanpa mengirim email):

- panel2 `203.0.113.12`: `gmail-smtp-in.l.google.com:25` berhasil (EHLO 250, STARTTLS OK) dan `mx01.mail.icloud.com:25` berhasil (EHLO 250, STARTTLS OK); `mx1.mail.yahoo.com` gagal `Network is unreachable` pada IPv4 yang dipilih.
- VPS utama `203.0.113.10`: `gmail-smtp-in.l.google.com:25` berhasil (EHLO 250, STARTTLS OK); `mx1.mail.yahoo.com` gagal `Connection refused` dan `mx01.mail.icloud.com` timeout.
- PTR: VPS utama `<PTR-vps-utama>`, panel2 `<PTR-panel2>`. Keduanya belum Forward-Confirmed ke nama host pengirim yang akan dipakai dan harus diubah di penyedia VPS setelah domain serta HELO final ditetapkan.
- Sudah tersedia dan diuji 31 Desember 2026: domain nyata dengan DNS di Cloudflare, SPF/DKIM/DMARC yang dapat diterbitkan, keputusan pengiriman langsung port 25, dan mailbox Gmail eksternal untuk uji terima. Belum: perubahan PTR di penyedia VPS, MX/inbound, serta verifikasi Inbox/Spam dan Authentication-Results Gmail.

Alat diagnosis tanpa mengirim email tersedia di `deploy/check-mail-deliverability.py` (stdlib Python 3; membaca resolver dari `--resolver` atau `/etc/resolv.conf`):

```sh
python3 -B deploy/check-mail-deliverability.py --domain contoh.id --selector hera \
  --mail-host mail.contoh.id --check-port25 --strict
```

Skrip memeriksa TXT SPF, DMARC `_dmarc`, DKIM `<selector>._domainkey`, MX, PTR/FCrDNS untuk `--mail-host`, dan opsional TCP 25 + STARTTLS ke MX; `--json` menghasilkan laporan JSON dan `--strict` keluar dengan kode 1 bila ada pemeriksaan gagal atau belum lengkap. Skrip sudah diuji pada `aksara.mail.test` (semua record belum ada, `--strict` gagal) dan `gmail.com` (SPF/DMARC/MX terbaca; port 25 + STARTTLS ke kelima MX Gmail berhasil dari panel2). Ini alat diagnosis, bukan bukti penerimaan di inbox dan bukan pengganti uji kirim/terima nyata. Uji unit offline untuk parser dan pemeriksaan DNS-nya ada di `tests/deliverability.py`.

### Relay keluar, pengiriman langsung port 25, dan DKIM opsional

Operator root dapat mengaktifkan relay SMTP dan/atau penandatanganan DKIM lewat `deploy/configure-mail-deliverability.py` (tidak mengubah perilaku bawaan bila tidak dijalankan):

```sh
sudo python3 -B deploy/configure-mail-deliverability.py apply \
  --domain aksara.mail.test --selector hera \
  --relay-host smtp.relay.example --relay-port 587 \
  --relay-user mailer --relay-password-file /root/relay-password \
  --relay-security starttls --mail-ip 203.0.113.7
# Atau pengiriman langsung port 25 tanpa relay (butuh A/SPF/PTR yang benar):
sudo python3 -B deploy/configure-mail-deliverability.py apply \
  --domain mail.contoh.id --selector hera \
  --direct --helo-host mail.contoh.id --mail-ip 203.0.113.7 --dmarc-policy none
sudo python3 -B deploy/configure-mail-deliverability.py disable
```

- `apply` mengganti seluruh state outbound: domain yang diberikan (harus terdaftar di `/etc/hera-mail/domains`) mendapat kunci RSA 2048 `/etc/hera-mail/dkim/<domain>/<selector>.private` (root:`opendkim` 0640; kunci lama dipertahankan bila sudah ada), tabel OpenDKIM di `/etc/hera-mail/opendkim/`, konfigurasi `/etc/hera-mail/opendkim.conf`, state `/etc/hera-mail/outbound.json` (0600), dan unit `hera-mail-opendkim.service` (milter TCP loopback `127.0.0.1:8892`). Relay atau mode langsung ditulis ke blok `# hera-relay-begin/end` di `/etc/hera-mail/postfix/main.cf` (`--direct` mengisi `default_transport=smtp`/`relay_transport=smtp` tanpa `relayhost`; `--helo-host` mengganti `myhostname`), kredensial relay ke `/etc/hera-mail/postfix/outbound-sasl.db`, dan listener submission `127.0.0.1:1587` diberi `smtpd_relay_restrictions=permit_sasl_authenticated,reject` hanya selama relay atau mode langsung aktif. `--direct` dan `--relay-host` tidak boleh dipakai bersamaan. `smtp` ditambahkan ke `master.cf`; milter SpamAssassin dan OpenDKIM digabung oleh `lab/mailmilter.py`. `apply` mencetak saran record DKIM, DMARC, SPF (jika `--mail-ip` diberikan), dan pengingat PTR; password relay tidak pernah dicetak. `--relay-security` menerima `starttls` (bawaan), `tls`, atau `none` (hanya loopback, tanpa autentikasi).
- `disable` mengembalikan `main.cf`/`master.cf` ke pengiriman internal-only (`default_transport`/`relay_transport` kembali `error:...`), menghapus state outbound/SASL, dan menghentikan `hera-mail-opendkim.service`; kunci DKIM dipertahankan. Menjalankan ulang `deploy/install-mail-wsl.py` menulis ulang `main.cf`/`master.cf` dari template sehingga `apply` perlu dijalankan ulang setelah installer.
- Paket `opendkim`, `opendkim-tools`, dan `python3-dkim` kini termasuk paket installer email. Uji unit: `tests/mail-outbound.py` (komposisi milter, render relay/direct/DKIM/master, validasi domain/selector/relay, saran DNS) dan `tests/mail-inbound.py` (render listener MX publik, validasi host/bind/TLS). Uji lab `tests/wsl-mail-outbound.py` lulus di WSL: apply DKIM+relay ke sink SMTP loopback, kirim lewat submission TLS sebagai `alice@aksara.mail.test` ke `recipient@example.org`, pesan diterima sink dengan `DKIM-Signature` `d=aksara.mail.test`, verifikasi kriptografis `dkim.verify=True`, lalu `disable` memulihkan `main.cf` dan menonaktifkan layanan.

### Uji pengiriman langsung port 25 ke Gmail (31 Desember 2026)

Di panel2 dengan domain uji `mail.<domain-uji>` dan mailbox `alice@mail.<domain-uji>`:

- Record Cloudflare ditambahkan melalui API: `A mail.<domain-uji>` ke IPv4 panel2 (DNS only), TXT SPF `v=spf1 ip4:<IPv4-panel2> -all`, TXT DKIM `hera._domainkey.mail.<domain-uji>` dari kunci RSA 2048 OpenDKIM, dan TXT `_dmarc.mail.<domain-uji>` `p=none` dengan `rua` ke alias `postmaster@mail.<domain-uji>` (diteruskan ke mailbox alice). `check-mail-deliverability.py` melaporkan SPF, DKIM, DMARC, MX, dan PTR **OK** setelah record `mail.<domain-uji>` dibuat di Cloudflare dan PTR panel2 di penyedia VPS diubah ke `mail.<domain-uji>`.
- Panel2 memasang paket `opendkim`/`opendkim-tools`/`python3-dkim`, me-mask `opendkim.service` bawaan, lalu menjalankan `configure-mail-deliverability.py apply --domain mail.<domain-uji> --selector hera --direct --helo-host mail.<domain-uji> --mail-ip <IPv4-panel2> --dmarc-policy none`. `myhostname` menjadi `mail.<domain-uji>`, tidak ada relayhost, submission 1587 mengizinkan relay hanya bagi pengguna terautentikasi, dan OpenDKIM mencatat `DKIM-Signature field added (s=hera, d=mail.<domain-uji>)`.
- Email dikirim lewat submission STARTTLS terautentikasi sebagai `alice@mail.<domain-uji>` ke mailbox Gmail eksternal. Log Postfix mencatat `relay=gmail-smtp-in.l.google.com... status=sent (250 2.0.0 OK ... - gsmtp)` dan antrean kosong. Percobaan setelah PTR diperbaiki juga diterima server Gmail. Pengguna mengonfirmasi Gmail menampilkan SPF PASS (IP VPS utama), DKIM PASS (`mail.heraya.my.id`), dan DMARC PASS; email uji awal sempat masuk Spam lalu ditandai bukan spam oleh pengguna sehingga pindah ke Inbox. Ini membuktikan autentikasi dan penerimaan server Gmail lulus, bukan jaminan masuk Inbox atau lolos spam; pengguna tetap perlu memeriksa Inbox/Spam. Domain/IP baru serta riwayat pengiriman sebelumnya dapat membuat pesan awal masuk Spam; tandai bukan spam dan bangun reputasi bertahap.
- PTR/rDNS panel2 di penyedia VPS sudah diubah ke `mail.<domain-uji>`. MX `mail.<domain-uji>` (prioritas 10) ditambahkan lewat Cloudflare dan listener publik port 25 diaktifkan dengan `deploy/configure-mail-inbound.py apply --host mail.<domain-uji> --bind <IPv4-panel2> --tls-cert /etc/hera-mail/tls/public.crt --tls-key /etc/hera-mail/tls/public.key`. Sertifikat Let's Encrypt untuk `mail.<domain-uji>` diterbitkan lewat DNS-01 Cloudflare dan dipasang khusus untuk listener publik; listener loopback submission, Dovecot, dan webmail tetap memakai sertifikat pilot/CA lama. Renewal hook Certbot memperbarui `public.crt`/`public.key` dan me-reload Postfix.
- Uji masuk dari host eksternal ke `mail.<domain-uji>:25` dengan STARTTLS dan verifikasi sertifikat Let's Encrypt berhasil: `MAIL FROM` eksternal diterima, `RCPT` ke alice diterima, pesan masuk ke INBOX alice (terverifikasi lewat IMAP/log LMTP `status=sent ... Saved`), `RCPT` ke domain lain ditolak `554 5.7.1 Relay access denied`, dan penerima tak terdaftar ditolak `550 5.1.1 User unknown`. Balasan dari Gmail sekarang dapat diterima selama port 25 publik tetap terbuka.
- Balasan Gmail pengguna (`Re: HeraPanel outbound test ee727ff3`) terverifikasi masuk ke INBOX alice; `certbot renew --dry-run` di panel2 lulus dan hook pembaruan sertifikat mail berjalan. Yang belum: pemantauan penempatan Inbox Gmail jangka panjang untuk hasil akhir (email uji awal sempat masuk Spam lalu ditandai bukan spam; header SPF/DKIM/DMARC PASS sudah dikonfirmasi pengguna), relay TLS/autentikasi ke penyedia nyata, pengujian beban/penyalahgunaan MX publik; pengujian lab tetap memakai relay loopback tanpa TLS dan kunci DNS lokal tiruan.

### Produksi di VPS utama (31 Desember 2026)

Email produksi dipindahkan dari panel2 ke VPS utama dengan backup state pra-perubahan (`panelstate.py backup --keep 7`, snapshot `2d1ae12d483ce226868c11ab2a67967a1888e92c14a8fa1bd8f196bd5e3de45d`, `ok=true`) dan pengujian pascaperubahan:

- Domain `mail.<domain-uji>`, mailbox `alice@mail.<domain-uji>` (sandi lama dipakai ulang; file login root 0600 ditransfer tanpa dicetak), dan alias `postmaster@mail.<domain-uji>` ditambahkan lewat panel VPS utama. Data mailbox panel2 (termasuk balasan Gmail pengguna) disalin ke VPS utama dan diverifikasi lewat IMAP.
- Paket `opendkim`/`opendkim-tools`/`python3-dkim` dipasang, service bawaan `opendkim.service` di-mask, dan `configure-mail-deliverability.py apply --domain mail.<domain-uji> --selector hera --direct --helo-host mail.<domain-uji> --mail-ip <IPv4-VPS-utama> --dmarc-policy none` menerapkan pengiriman langsung port 25 + DKIM baru. Sertifikat Let's Encrypt baru diterbitkan lewat DNS-01 Cloudflare khusus listener publik, lalu `configure-mail-inbound.py apply --host mail.<domain-uji> --bind <IPv4-VPS-utama> --tls-cert /etc/hera-mail/tls/public.crt --tls-key /etc/hera-mail/tls/public.key` mengaktifkan port 25 publik; loopback submission/Dovecot/webmail tetap memakai sertifikat pilot.
- Cloudflare diarahkan ke VPS utama: A `mail.<domain-uji>` -> IPv4 VPS utama (DNS only), SPF `v=spf1 ip4:<IPv4-VPS-utama> -all`, dan TXT DKIM diganti ke kunci publik OpenDKIM VPS utama; MX tetap `mail.<domain-uji>` prioritas 10, DMARC awal `p=none`, lalu dinaikkan ke `p=quarantine` dan kemudian `p=reject` pada 31 Desember 2026 setelah laporan agregat Google menunjukkan seluruh pengiriman `spf=pass`/`dkim=pass` (uji outbound setelah `p=reject` tetap diterima Gmail `250`) (lihat SERVER-UJI.md); backup email S3 nyata dengan `test_s3`, backup manual offsite, jadwal harian 02:00 UTC retensi 7, restore mailbox dari snapshot S3 (folder recovery berisi 7 pesan lalu dibersihkan), dan offsite S3 untuk domain lab panel2 `aksara.mail.test`/`selaras.mail.test` juga lulus 31 Desember 2026.
- Uji keluar dari VPS utama ke Gmail (`HeraPanel production outbound 968905d5`) diterima `250 2.0.0 OK ... - gsmtp`, antrean kosong, OpenDKIM log `DKIM-Signature field added (s=hera, d=mail.<domain-uji>)`. Uji masuk dari host eksternal ke `mail.<domain-uji>:25` (`HeraPanel production inbound d8d43a11`) memverifikasi sertifikat Let's Encrypt, menolak relay `554`, menerima alice `250`, dan pesan masuk ke INBOX alice di VPS utama (bersama 3 pesan hasil migrasi, termasuk balasan Gmail).
- `check-mail-deliverability.py` melaporkan SPF/DKIM/DMARC/MX **OK**. PTR IP VPS utama sudah diubah di penyedia VPS ke `mail.<domain-uji>`; nameserver authoritative (`rdns1/rdns2.hostinger.com`) mengembalikan nama baru, tetapi resolver publik 1.1.1.1/8.8.8.8 masih menyajikan cache lama dengan TTL 6–24 jam sehingga pemeriksaan PTR OK menunggu cache kedaluwarsa.
- Pembersihan panel2 setelah cutover: domain/mailbox/alias uji dihapus lewat panel (entri mailbox di `/etc/hera-mail/users` dibersihkan manual karena panel belum punya aksi hapus mailbox), `configure-mail-deliverability.py disable` dan `configure-mail-inbound.py disable` mengembalikan pengiriman internal-only/loopback, `myhostname` dipulihkan ke `mail.hera.test`, sertifikat `mail.<domain-uji>` dan kredensial Cloudflare/hook dihapus, serta DKIM/OpenDKIM config dibersihkan. Panel2 kembali hanya memakai domain lab `aksara.mail.test`/`selaras.mail.test`. PTR panel2 sudah dikembalikan manual di penyedia VPS ke hostname/domain pemilik (bukan lagi `mail.<domain-uji>`).

### Penerimaan email masuk (MX port 25)

`deploy/configure-mail-inbound.py apply --host mail.<domain> --bind <IPv4-publik> [--tls-cert ... --tls-key ...]` menambahkan listener SMTP publik port 25 di `master.cf` dalam blok terkelola `# hera-inbound-begin/end`, mengubah `inet_interfaces` menjadi `127.0.0.1, <IPv4-publik>` (nilai sebelumnya disimpan di `/etc/hera-mail/inbound.json` mode 0600), dan me-reload Postfix. Listener publik menolak relay (`reject_unauth_destination`), menolak penerima tak terdaftar, tidak mengizinkan SASL, dan memakai TLS oportunistik; listener loopback 2525/1587 tetap tersedia. `disable` menghapus blok dan mengembalikan `inet_interfaces`. MX domain di Cloudflare harus menunjuk ke host tersebut (DNS only) dan port 25 masuk harus terbuka di penyedia VPS. Uji unit: `tests/mail-inbound.py`.
