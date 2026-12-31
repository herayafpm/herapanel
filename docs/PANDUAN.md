# Panduan fitur HeraPanel

Panduan ini menjelaskan alur panel pilot. Menu dan tombol bergantung pada peran, status situs, serta layanan yang terpasang. Fitur operasi server memerlukan panel Linux dan agen yang disiapkan sesuai [README](../README.md); demo lokal saja belum memasang situs. Gambar dibuat dari API dan data contoh, bukan data server atau akun GitHub sebenarnya.

**Jelajahi:** [Situs](#membuat-dan-mengelola-situs) · [File](#file-manager) · [GitHub](#git-dan-github) · [Backup](#backup-dan-pemulihan) · [DNS](#dns-dan-https-situs) · [Pengalihan URL](#pengalihan-url) · [Cron situs](#cron-situs) · [Keamanan situs](#keamanan-situs) · [Monitoring](#monitoring) · [Email](#email-internal) · [Verifikasi dua faktor](#verifikasi-dua-faktor)

## Navigasi dan pencarian

![Direktori alat di dashboard](screenshots/dashboard.png)

![Direktori alat di dashboard pada layar mobile](screenshots/dashboard-mobile.png)

1. Masuk ke panel menggunakan akun yang sudah dibuat. Pilih **Ringkasan** untuk melihat direktori alat.
2. Ketik nama alat atau situs pada kotak pencarian; `Ctrl+K` memindahkan fokus ke pencarian. Alat dikelompokkan menurut fungsi.
   Pintasan kategori membawa Anda ke kelompok alat; informasi akun dan jumlah situs ditampilkan di samping direktori pada layar lebar.
3. Jika alat memerlukan situs dan ada beberapa situs yang siap, pilih situs di halaman pemilihan. Menu untuk akun customer lebih terbatas daripada menu admin.
4. Setiap menu atau alat dari direktori dibuka sebagai **tab menu baru** di bar tab bawah header, seperti tab peramban. Tab lama tetap terbuka sehingga Anda dapat berpindah antarproses, membuka tab **Ringkasan** baru dengan tombol **+**, dan menutup tab dengan tombol silang. Daftar tab tersimpan di `localStorage` peramban ini (`hera.menu.tabs`, maksimal 20 tab); tab yang tidak diizinkan untuk peran aktif disembunyikan. Alamat halaman mengikuti tab aktif pada fragmen URL (`#/home`, `#/site`, `#/panel/<id>`, `#/site/<id>/<tab>`, dan seterusnya), sehingga muat ulang, bookmark, serta tombol kembali/maju peramban bekerja. Saat berpindah tab, halaman dan sub-alat situs dipulihkan; draf formulir non-rahasia (kecuali kata sandi) serta folder/filter File Manager disimpan per tab di `sessionStorage` (`hera.editor.<tab>`, `hera.ops.<tab>.<site>`, `hera.mail.<tab>`, `hera.modules.<tab>`), dan draf File Manager tetap dipulihkan. Berkas/menu berat dimuat saat dibutuhkan (lazy-load). Halaman akun/paket tetap dibatasi untuk customer, dan tautan pintasan kategori hanya menggulir direktori.
5. Pilih **Atur urutan kelompok** di direktori alat, lalu gunakan **Naik**/**Turun** untuk mengubah urutan kelompok. Urutan disimpan di `localStorage` peramban ini (`hera.groups.order`) dan tidak memengaruhi akun lain.
6. Tema dan bahasa dapat dipilih dari bagian atas; pilihan disimpan di browser. Draf File Manager yang belum disimpan disimpan sementara di `sessionStorage` peramban (`hera.file-draft.<id>`) dan dipulihkan saat membuka kembali tab **File Manager** pada tab peramban yang sama, termasuk setelah berpindah tab menu atau muat ulang halaman. Menyimpan berkas, memilih **Kembali** lalu membuang draf, atau berpindah tab alat setelah konfirmasi akan menghapus draf. Draf belum berpindah ke tab atau peramban lain.
7. Pada layar sempit, header menjadi dua baris (logo, tombol tema/bahasa, keluar, lalu kotak pencarian selebar layar), tab menu dapat digulir horizontal dan tab aktif otomatis terlihat, direktori alat memakai 2–3 kolom, panel pelanggan bertumpuk rapi, serta tabel lebar dapat digulir horizontal di dalam kartunya. Diuji pada lebar 320–1024 px tanpa overflow halaman.
8. Panel dapat dipasang sebagai aplikasi (PWA): browser menyediakan **Install app**/tambahkan ke layar utama lewat `manifest.webmanifest` dan ikon 192/512/maskable. Service worker menyimpan aset statis yang sudah dikunjungi untuk mempercepat pemuatan; data API tetap selalu diambil dari server dan memerlukan sesi login. Safe-area iOS/Android dihormati pada header dan konten. Jendela standalone terpasang sudah diverifikasi visual di Chrome Windows fisik (27 Desember 2026, tanpa tab/address bar) dan di emulator Android 14 dengan Chrome 113 (peluncuran ikon membuka `WebappActivity`, `display-mode: standalone=true`, tanpa address bar/tab); verifikasi di perangkat mobile fisik belum dilakukan. HTTPS panel dengan gerbang Nginx asli, unit systemd, `nginx -t`, sertifikat pilot, dan Chrome Windows 159 nyata sudah diuji 28 Desember 2026 (lihat `deploy/HTTPS.md`).

![Halaman pemilihan situs](screenshots/pilih-situs.png)

## Akun dan paket

![Daftar akun hosting dengan data contoh](screenshots/akun.png)

1. Admin membuka **Paket hosting**, menambah paket, dan mengisi batas situs serta alokasi disk.
2. Di **Akun hosting**, buat akun pelanggan atau reseller dan pilih paket. Reseller dapat membuat paket dan pelanggan sesuai alokasi yang dimilikinya.
3. Gunakan tindakan akun atau paket yang tersedia untuk mengubah pengaturan. Penangguhan akun mencabut sesi akun terkait. Perhatikan dependensi sebelum menghapus akun atau paket.

Alokasi disk paket adalah anggaran, bukan pengukuran penggunaan disk aktual. Perincian aturan peran dan alokasi ada pada [alur pengelolaan](REFERENSI.md#alur-pengelolaan).

## Ubah kata sandi akun sendiri

![Halaman penggantian kata sandi](screenshots/ubah-sandi.png)

1. Buka **Ubah kata sandi** dari menu utama atau kelompok **Preferensi akun**.
2. Isi kata sandi saat ini, kata sandi baru dan konfirmasinya. Sandi baru harus berukuran 12–128 byte UTF-8.
3. Pilih **Simpan**. Jika berhasil, seluruh sesi akun ini berakhir dan Anda harus masuk kembali dengan sandi baru. Pekerjaan yang masih mengantre pada sesi yang dicabut dibatalkan; pekerjaan yang sudah berjalan mengikuti pemeriksaan agen yang berlaku.

Percobaan perubahan dibatasi per akun. Sandi panel berbeda dari sandi mailbox, database atau GitHub. Perubahan sandi juga membatalkan tantangan login dua faktor yang belum selesai.

## Verifikasi dua faktor

Verifikasi dua faktor bersifat opsional untuk setiap akun panel. Kata sandi tetap diperlukan, termasuk saat mendaftar dan menonaktifkan.

1. Buka **Verifikasi dua faktor** dari menu utama atau kelompok **Preferensi akun**, masukkan kata sandi saat ini, lalu pilih **Aktifkan verifikasi dua faktor**.
2. Buka aplikasi autentikator (TOTP, SHA-1, 6 digit, 30 detik), lalu tambahkan akun memakai kunci rahasia atau tautan `otpauth` yang ditampilkan. Kunci pendaftaran berlaku 10 menit dan jangan dibagikan.
3. Masukkan kode 6 digit untuk mengonfirmasi. Panel menampilkan **8 kode pemulihan satu kali** (masing-masing 20 karakter dalam 4 kelompok); simpan di tempat aman karena kode hanya ditampilkan sekali. Aktivasi MFA mengakhiri sesi lain akun ini; sesi saat ini tetap aktif.
4. Saat masuk berikutnya, masukkan nama dan sandi, lalu kode 6 digit atau salah satu kode pemulihan. Tantangan login berlaku 5 menit. Kode TOTP yang sudah dipakai tidak dapat diulang dan kode pemulihan yang sudah dipakai langsung dihapus.
5. Untuk menonaktifkan, buka kembali **Verifikasi dua faktor** dan masukkan sandi saat ini beserta kode verifikasi atau kode pemulihan yang belum dipakai. Jika perangkat autentikator hilang, gunakan kode pemulihan yang tersisa.

Percobaan verifikasi yang gagal dibatasi per akun. Jika seluruh kode pemulihan hilang dan perangkat autentikator tidak tersedia, operator perlu memulihkan akses melalui database panel secara langsung; jangan menonaktifkan verifikasi dua faktor tanpa verifikasi faktor yang sah.

## Membuat dan mengelola situs

![Daftar situs dengan data contoh](screenshots/situs.png)

1. Pilih **Tambah situs** atau buka **Situs web**. Isi domain tanpa protokol atau path, pilih pemilik dan mode isolasi yang tersedia. Semua situs memakai tipe PHP generik dengan dokumen root `www/` dan titik masuk bawaan `www/index.php`.
2. Menyimpan situs mencatat permintaan di panel. Pada instalasi Linux yang sudah disiapkan, admin memilih **Terapkan di server** untuk menjalankan provisioning dan menunggu status siap. Situs baru mendapat halaman `www/index.php` bawaan; situs lama tetap dilayani sebagai kode PHP biasa di `www/`.
3. Buka **Kelola** pada situs siap untuk operasi file, Git, backup, volume, routing PHP, scan aplikasi dan DNS. Setiap alat memiliki halaman kerja sendiri, dengan menu situs di samping. Tab **Routing & scan** mengatur fallback front controller dan menjalankan scan aplikasi read-only. **Kuota** mengatur sumber daya sesuai batas paket dan host.
4. Untuk menghentikan atau menghapus situs, baca terlebih dahulu [prosedur penghapusan](../deploy/PENGHAPUSAN.md), termasuk masa tunggu, pembatalan, dan backup akhir.

## File Manager

![File Manager dengan data contoh](screenshots/file-manager.png)

1. Buka **File Manager** dari direktori alat, pilih situs, lalu buka folder yang diperlukan. Jalur dimulai dari volume situs; gunakan navigasi lokasi untuk kembali ke direktori utama atau folder sebelumnya.
2. Cari berdasarkan nama, saring folder atau berkas, dan urutkan berdasarkan nama, ukuran, atau waktu perubahan terakhir. Gunakan **Tampilkan berkas tersembunyi** untuk mengatur tampilan nama yang diawali titik; berkas yang dilindungi panel seperti `.env` tetap tidak tersedia. Waktu ditampilkan dalam zona waktu browser; waktu folder adalah waktu perubahan entri folder, bukan waktu terbaru dari seluruh isinya. Folder selalu ditampilkan lebih dulu; urutan ukuran hanya membandingkan berkas, bukan ukuran total isi folder. Pilih **Muat ulang berkas** untuk mengambil daftar terbaru; pencarian tetap aktif pada folder yang sama dan dikosongkan saat berpindah folder. Gunakan kontrol yang tersedia untuk membuat atau mengedit teks, mengunggah, dan mengunduh. Simpan draf sebelum meninggalkan editor.

   Untuk membuat folder, pilih **Folder baru**, masukkan satu nama folder, lalu pilih **Buat folder**.

   ![Halaman membuat folder dengan data contoh](screenshots/folder-baru.png)

   Pilih **Cari di subfolder** untuk mencari nama dari lokasi saat ini, lalu buka folder hasil atau folder induk berkas. Pencarian tidak membaca isi berkas, tidak mengikuti tautan, dan melewati nama terlindungi serta perangkat lain. Hasil dibatasi 200 item, 10.000 entri, 16 tingkat atau lima detik; tanda hasil tidak lengkap berarti sebagian item dilewati atau batas tercapai.

   ![Pencarian subfolder dengan data contoh](screenshots/cari-subfolder.png)
3. Editor membatasi teks hingga 256 KiB; browser akan diminta memperingatkan sebelum halaman ditutup atau dimuat ulang saat ada draf atau unggahan aktif. Unggahan memakai potongan dan dibatasi ruang serta kuota. Gunakan **Jeda unggahan** untuk berhenti setelah potongan aktif selesai, atau **Batalkan unggahan** untuk menghapus data sementara. Untuk melanjutkan, pilih ulang berkas asli yang sama. Panel mencocokkan nama, ukuran dan waktu modifikasi, tetapi tidak memverifikasi keseluruhan isi; jangan melanjutkan dengan berkas yang berbeda meskipun metadatanya sama. Jika koneksi terputus saat penyelesaian, muat ulang daftar, hapus pencarian atau filter, dan periksa apakah berkas sudah ada sebelum mencoba lagi.

   ![Unggahan dengan tombol jeda dan batal](screenshots/unggahan.png)
4. Untuk berkas biasa atau folder, pilih **Salin** atau **Pindahkan**, lalu isi jalur tujuan relatif dari direktori utama, misalnya `www/baru.txt`. Pindah juga dapat mengganti nama. Seluruh isi folder termasuk berkas tersembunyi ikut berpindah dan situs dapat terganggu jika folder aplikasi dipindahkan. Salinan folder dibatasi 64 MiB, 2.000 entri dan 16 tingkat; tautan, berkas khusus, hard link atau nama terlindungi di dalamnya menyebabkan salinan ditolak. Hentikan perubahan pada sumber saat menyalin. Folder salinan memakai izin 0700 dan berkasnya 0600; sesuaikan izin bila diperlukan. Tujuan yang sudah ada tidak ditimpa.

   Salin, pindahkan, arsipkan, ekstrak, dan ubah izin dibuka sebagai halaman kerja tersendiri. Periksa lokasi sumber dan tujuan sebelum menjalankan operasi.

   ![Halaman arsip folder dengan data contoh](screenshots/arsipkan-folder.png)
5. Pilih **Buang** untuk memindahkan berkas biasa atau folder ke **Tempat sampah**. Untuk folder, tinjau lokasi dan dampaknya pada halaman berikutnya sebelum memindahkan seluruh isinya. Anda dapat mengembalikannya ke lokasi semula selama nama tersebut belum dipakai. Berkas dan folder—termasuk folder berisi data—dapat dihapus permanen setelah peninjauan; tautan di dalam folder tidak diikuti. Tempat sampah memakai ruang volume; backup lama dapat tetap menyimpan salinan data yang telah dihapus.

   ![Peninjauan penghapusan permanen dengan data contoh](screenshots/hapus-permanen.png)
6. Pilih **Izin** pada berkas atau folder untuk melihat dan mengganti izin akses yang tersedia. Berkas biasa mendukung 0600, 0640, 0644, 0660, 0664, 0700, 0750, 0755, 0770, 0775, serta setgid 2640, 2644 dan 2755; folder mendukung 0700, 0750, 0755, 0770, 0775, setgid 2770/2775 dan sticky 1777. Mode setuid (misalnya 4755), izin tulis publik untuk folder (0777) dan mode lain di luar daftar ditolak. Pilihan yang memberi akses kepada grup atau pengguna lain dapat membuat data terbaca oleh pengguna lain di server; sesuaikan dengan kebutuhan aplikasi.
7. Pilih **Arsipkan** pada berkas atau folder dan tentukan nama tujuan berakhiran `.zip`, `.tar`, `.tar.gz`, `.tgz`, `.tar.bz2`, `.tbz2`, `.tar.xz`, `.txz`, atau `.gz` (khusus satu berkas biasa). Untuk arsip yang sudah ada, pilih **Ekstrak** dan tentukan folder baru; untuk `.gz` tunggal, tentukan nama berkas baru di folder yang sudah ada. Arsip dan hasil ekstraksi dibatasi 64 MiB, 2.000 entri dan 16 tingkat; nama terlindungi, tautan, berkas khusus, sparse, arsip terenkripsi, ZIP64 dan multi-disk ditolak. Hasil ekstraksi memiliki izin privat. Hentikan perubahan pada sumber saat membuat atau mengekstrak arsip.
8. Pilih **Pemakaian disk** untuk memperkirakan blok disk yang dipakai item yang terlihat di folder saat ini. Pilih nama folder untuk menelusurinya. Angka tersebut bukan total kuota volume: nama terlindungi, tempat sampah, tautan dan perangkat lain tidak dihitung, dan hasil dapat terpotong atau melewati item yang tidak dapat dibaca.

![Perkiraan pemakaian disk dengan data contoh](screenshots/pemakaian-disk.png)

Lihat [operasi File Manager](../deploy/OPERASI.md#file-manager) untuk pembatasan berkas, konflik penyimpanan dan kemampuan yang belum tersedia.

## Git dan GitHub

![Pemilihan repositori GitHub dengan akun contoh](screenshots/github.png)

1. Masuk ke **Panel pelanggan** akun tersebut (pelanggan login langsung, atau admin membuka **Akun hosting → Buka panel pelanggan**), lalu buka bagian **GitHub**. Pemilik akun atau admin membuat GitHub App akun lewat **Buat GitHub App otomatis** atau mengisi Client ID dan slug sesuai [panduan GitHub App](../deploy/GITHUB-APP.md). Setelah manifest dibuat, aktifkan **Enable Device Flow** sekali di halaman aplikasi GitHub.
2. Di bagian **GitHub** panel pelanggan, klik **Hubungkan akun GitHub**, lalu masukkan kode dari panel pada halaman resmi GitHub. Token akun disimpan terenkripsi di database panel.
3. Instal aplikasi pada akun GitHub yang sesuai jika belum, lalu pilih repositori yang boleh dibaca.
4. Buka **Panel pelanggan → Situs web → Kelola situs → Git**, pilih **Muat repositori**, pilih repositori, lalu **Hubungkan repositori**.
5. Tinjau cabang dan commit, lalu pilih **Terbitkan** jika sudah sesuai. Untuk perubahan berikutnya, muat ulang repositori lalu perbarui mirror.

Fitur ini tidak menulis ke repositori GitHub dan tidak mengaktifkan deploy otomatis. Koneksi nyata masih perlu diuji. Deploy otomatis membutuhkan pengaturan dan akses fetch terpisah seperti pada [webhook](../deploy/WEBHOOK.md). Aturan rilis aplikasi dan rollback ada di [operasi Git](../deploy/OPERASI.md#git).

## Staging

1. Di halaman **Git**, bagian **Staging**, tentukan domain staging atau gunakan domain bawaan, kemudian pilih **Buat staging**.
2. Simpan kata sandi yang ditampilkan dan tunggu provisioning. Staging memiliki database dan volume sendiri, memakai alokasi akun, dan mulai tanpa salinan data produksi.
3. Setelah menguji rilis pada staging, admin dapat memilih **Promosikan ke produksi** bila commit memenuhi persyaratan.

Alur lengkap dan batas pengujiannya ada di [panduan staging](../deploy/STAGING.md).

## Backup dan pemulihan

![Halaman backup dengan data contoh](screenshots/backup.png)

1. Buka **Backup**, pilih situs, dan buat snapshot atau atur jadwal yang tersedia. Periksa hasilnya pada daftar snapshot lokal. Gunakan **Snapshot lebih lama** atau **Snapshot lebih baru** untuk berpindah halaman; setiap halaman menampilkan hingga 20 snapshot. Navigasi halaman memerlukan agen yang diperbarui bersama panel. Jika daftar berubah saat berpindah halaman, muat ulang dan periksa kembali pilihan snapshot. Bagian **Retensi backup** menentukan berapa snapshot lokal terbaru yang disimpan (0 = semua); snapshot lama dihapus otomatis setelah backup berikutnya berhasil, atau segera dengan tombol **Hapus snapshot lama sekarang** setelah konfirmasi. Retensi tidak menghapus salinan di repositori eksternal.
2. Pilih snapshot dan **Pulihkan berkas** untuk membuka halaman pemulihan. Masukkan jalur relatif dari direktori utama situs, misalnya `www/index.php`. Hasil berada di folder yang sama dengan akhiran `.restore-` acak; berkas asli tidak ditimpa. **Pulihkan situs ke salinan** meninjau lalu membuat salinan terverifikasi di direktori privat server, bukan situs baru yang langsung aktif; sediakan ruang host. **Pulihkan penuh** membuka halaman peninjauan snapshot dan situs yang akan diganti; konfirmasi dengan kata sandi admin untuk mengganti data situs aktif.

   ![Halaman pemulihan satu berkas dengan data contoh](screenshots/pemulihan-berkas.png)

   ![Halaman pemulihan ke salinan dengan data contoh](screenshots/pemulihan-salinan.png)

   ![Halaman peninjauan pemulihan penuh dengan data contoh](screenshots/pemulihan-penuh.png)

3. Sediakan ruang yang cukup dan simpan kunci backup di tempat terpisah. Untuk salinan kedua dan latihan restore, ikuti petunjuk operator.

Backup file dan database tidak dibekukan pada waktu yang persis sama. **Pulihkan penuh** memulihkan volume, database utama, dan database tambahan situs yang tercatat di snapshot (profil tabel InnoDB dasar; view, trigger, routine, event dan relasi lintas skema ditolak); database tambahan yang tidak ada di snapshot dihapus setelah restore berhasil, sedangkan pengguna database tidak ikut dipulihkan. Persyaratan, batas restore, dan pemulihan eksternal dijelaskan di [backup dan volume](../deploy/OPERASI.md#backup-dan-volume).

### Backup/restore seluruh state panel (operator)

Selain backup per situs, operator dapat membuat snapshot seluruh state panel dengan `sudo python3 -B /opt/hera/lab/panelstate.py backup`, melihat daftar dengan `list`, dan memulihkannya ke host lain yang sudah memasang modul yang sama memakai `restore --snapshot latest --yes`. Alat ini menghentikan layanan sementara, menyimpan database panel, konfigurasi `/etc/hera`, state agen dan volume situs, MariaDB, mail, Git, TLS, serta kredensial login root dalam repositori Restic terenkripsi di `/var/backups/hera-panel`, lalu memetakan ulang UID/GID lintas host saat restore. Installer juga mengaktifkan timer `hera-state-backup.timer` untuk backup otomatis harian pukul 02:30 UTC (retensi 7 snapshot). Rincian cakupan, batasan, dan langkah host tujuan ada di [backup dan restore state panel](../deploy/OPERASI.md#backup-dan-restore-seluruh-state-panel).

## Volume dan kuota

![Pengaturan volume situs](screenshots/volume.png)

Buka **Volume**, pilih situs, periksa ukuran dan pilih kapasitas baru untuk memperbesar. Periksa ruang host dan backup lebih dahulu; volume tidak dapat diperkecil dari panel. CPU, RAM dan jumlah tugas diatur melalui **Kuota** pada daftar situs. Rincian batas ada di [operasi volume](../deploy/OPERASI.md#backup-dan-volume). Batas image ext4 adalah kuota volume situs. Data host di luar volume (misalnya home situs) dapat dibatasi terpisah dengan kuota user filesystem opsional lewat `lab/fsquota.py` bila filesystem `/var/lib/hera-lab/homes` dipasang dengan `usrquota` (ext4) atau `uquota` (XFS); lihat [MONITORING.md](../deploy/MONITORING.md).

## DNS dan HTTPS situs

![Pengaturan DNS dan HTTPS situs](screenshots/dns.png)

1. Buka **DNS & HTTPS** untuk situs yang siap. Pilih konfigurasi manual, PowerDNS, atau Cloudflare sesuai penyiapan server.
2. Untuk Cloudflare, ikuti [panduan Cloudflare](../deploy/CLOUDFLARE.md), termasuk izin token terbatas dan batas record yang dapat dikelola. Gunakan zona uji saat validasi awal.
3. Periksa record dan propagasi sebelum meminta HTTPS otomatis. Sertifikat publik memerlukan domain dan konfigurasi yang valid.

Jangan membagikan token dalam chat atau memasukkannya ke repositori. Integrasi Cloudflare dan penerbitan untuk domain nyata sudah diuji 31 Desember 2026 di panel2; batas pengujian ada di [CLOUDFLARE.md](../deploy/CLOUDFLARE.md). Untuk sertifikat panel, lihat [HTTPS panel](../deploy/HTTPS.md).

**Pasang sertifikat manual**: admin atau pemilik situs dapat menempelkan rantai sertifikat PEM dan kunci privat di bagian bawah tab **DNS & HTTPS**. Agen memeriksa dengan OpenSSL bahwa sertifikat dan kunci privat cocok, sertifikat belum kedaluwarsa, dan sertifikat mencakup domain situs beserta semua alias yang tersimpan (termasuk pencocokan SAN/wildcard melalui `openssl x509 -checkhost`). Pemasangan mengganti sertifikat aktif situs secara atomik dan memuat ulang frontend; bila pemuatan ulang gagal, sertifikat sebelumnya dikembalikan. Kunci privat dikirim melalui antrean lokal agen, dihapus dari payload saat pekerjaan diambil, dan tidak dicatat di audit. Menyimpan sertifikat manual tidak mengubah profil DNS atau penerbitan ACME; pembaruan otomatis ACME berikutnya dapat menggantinya. Sertifikat yang tidak mencakup alias akan ditolak sampai sertifikat pengganti atau daftar alias diubah.

**Subdomain dan alias**: admin atau pemilik situs dapat menambahkan hingga 10 subdomain dari domain situs sendiri (misalnya `www.domain` atau `blog.domain`) di tab **DNS & HTTPS**. Panel menolak nama di luar domain situs, wildcard, duplikat, dan situs staging. Alias dirender sebagai `server_name` Nginx atau pemetaan listener OpenLiteSpeed untuk vhost yang sama; record DNS untuk alias tetap harus diatur terpisah. Unggah sertifikat manual memvalidasi cakupan semua alias yang tersimpan, sehingga sertifikat harus memuat SAN yang sesuai sebelum dapat dipasang. Daftar disimpan root 0600 di `/etc/hera/hp_panel_ID.domains.json` dan ikut dihapus saat situs dibersihkan.

## Pengalihan URL

Buka **Pengalihan** untuk situs yang siap. Panel menyimpan hingga 50 aturan pengalihan jalur persis atau prefiks. Untuk aturan persis, isi jalur sumber yang diawali `/` (bukan `/` dan tanpa query); untuk prefiks, akhiri sumber dengan `/*`, misalnya `/lama/*` (bukan `/*`; `/lama` tanpa garis miring tidak dicocokkan). Tujuan berupa jalur relatif atau URL `http(s)`, serta status 301 atau 302. Pada prefiks, tujuan tidak boleh memuat query atau fragmen; sisa jalur setelah prefiks diteruskan setelah tujuan dan query string permintaan dipertahankan. Contoh `/lama/a/b?x=1` dengan tujuan `/baru` menjadi `/baru/a/b?x=1`. Untuk jalur persis, tujuan relatif atau URL tanpa query mempertahankan query string permintaan. Gunakan **Hapus** untuk menghapus aturan; perubahan langsung memuat ulang rute situs. Pengalihan dirender pada frontend Nginx dan OpenLiteSpeed (sebagai aturan rewrite); renderer OpenLiteSpeed diuji dengan `openlitespeed -t` dan runtime HTTP di container Docker (`tests/wsl-ols-runtime.py`), termasuk urutan rewrite, pengalihan persis/prefiks, dan query string. Aturan disimpan sebagai berkas root 0600 di `/etc/hera/hp_panel_ID.redirects`.

## Cron situs

Buka **Cron** untuk situs yang siap. Tambahkan pekerjaan dengan jadwal lima kolom (menit jam tanggal bulan hari) atau makro `@hourly`, `@daily`, `@weekly`, `@monthly`, `@yearly`, lalu isi perintah dan pilih **Tambah pekerjaan**. Pekerjaan dapat dinonaktifkan tanpa dihapus; pilih **Simpan cron** untuk menerapkan daftar. Panel menyimpan hingga 20 pekerjaan per situs dan hanya menulis pekerjaan aktif ke crontab akun Linux situs. Karakter kontrol, baris baru, tanda `%`, dan perintah lebih dari 500 karakter ditolak.

Perintah berjalan di host sebagai pengguna Linux situs, **di luar sandbox PHP** Native maupun Container, dengan batas cgroup layanan PHP tidak berlaku. Gunakan hanya perintah yang tepercaya. Menghapus situs juga menghapus crontab dan daftar cron-nya.

## Keamanan situs

Buka **Keamanan situs** untuk situs yang siap. Aturan dirender pada frontend Nginx dan OpenLiteSpeed; konfigurasi OpenLiteSpeed lolos `openlitespeed -t`, diuji runtime HTTP pada container Docker (`tests/wsl-ols-runtime.py`), dan aplikasi PHP pada soket PHP-FPM situs nyata berhasil diakses lewat OpenLiteSpeed Docker termasuk gateway PHP generik, fallback, alias, autentikasi folder dan 404 (`tests/wsl-ols-php.py`). Instalasi bersih VPS dengan pilihan OpenLiteSpeed di panel2 (27 Desember 2026) sudah lulus untuk situs nyata + PHP-FPM + staging end-to-end, termasuk restore lintas host state lengkap; fresh install OpenLiteSpeed dengan installer final dari OS yang di-rebuild penyedia lulus lagi 28 Desember 2026 (`FRESH_OLS_CHECK_OK`, `FRESH_OLS_POSTREBOOT_OK`), regresi instalasi bersih Nginx dan restore balik snapshot OpenLiteSpeed ke target Nginx juga lulus (pilihan target dipertahankan). Benchmark lokal, multi-run, soak 15 menit, dan soak 2 jam 40 worker OLS vs Nginx sudah lulus di loopback 1 vCPU 28 Desember 2026; trafik produksi nyata di luar loopback belum diuji.

**Perlindungan folder** meminta HTTP Basic sebelum jalur yang dipilih dapat diakses. Jalur `/` melindungi halaman utama; jalur lain seperti `/anggota` melindungi folder tersebut beserta isinya. Tambahkan pengguna (1–32 huruf kecil, angka, titik, `-` atau `_`) dan kata sandi 8–128 byte. Daftar maksimum 30 jalur dan 20 pengguna. Pengguna lama mempertahankan kata sandinya bila kolom sandi baru dikosongkan. Panel menyimpan hash SHA-512 crypt di `/var/lib/hera-agent/hp_panel_ID.protect.htpasswd` (grup `hera-nginx`) dan aturan root 0600 di `/etc/hera/hp_panel_ID.protect`. Situs staging belum mendukung perlindungan folder.

**Blokir alamat IP** menolak akses situs dari alamat atau rentang CIDR IPv4/IPv6 melalui direktif `deny` Nginx atau `accessControl` OpenLiteSpeed, maksimum 50 aturan. Alamat `127.0.0.1` dan `::1` tidak dapat diblokir karena dipakai probe agen. Perubahan langsung memuat ulang rute situs; aturan disimpan di `/etc/hera/hp_panel_ID.ips`.

## Database khusus

Menu **Database situs** menampilkan nama database bawaan untuk situs yang dapat dilihat akun Anda. Gunakan pencarian untuk menemukan domain, pemilik, atau nama database. Pemilik situs dan admin dapat memilih **Periksa database** untuk memeriksa keberadaan, jumlah tabel/view, dan perkiraan ukuran dari MariaDB pada saat itu. Pilih **Lihat tabel** untuk melihat dan menyaring metadata hingga 100 tabel/view; penyaringan hanya mencakup hasil yang sudah dimuat. Angka ukuran adalah perkiraan mesin database, bukan kuota.

Jika modul phpMyAdmin terpasang (default pada profil Standard), agen menyalakan layanan phpMyAdmin lokal di `127.0.0.1:19444` dan halaman **Database situs** menampilkan tombol **Buka phpMyAdmin**. Modul dapat dinonaktifkan dari Module Manager; penonaktifan menghentikan layanan dan menyembunyikan tautan tanpa menghapus data. phpMyAdmin memakai autentikasi cookie dan terhubung ke MariaDB lewat soket lokal; masuk dengan pengguna database tambahan yang dibuat di panel (akun situs `unix_socket` tanpa sandi tidak dapat dipakai untuk login cookie, dan login root dinonaktifkan). Layanan hanya mendengarkan di loopback, folder `setup`/`test` ditolak, dan tautan baru muncul setelah agen menandai layanan siap.

Pemilik situs dan admin juga dapat memilih **Pengguna database** untuk mengelola hingga 5 pengguna MariaDB tambahan bagi database situs tersebut. Akhiran nama 1–16 huruf kecil, angka atau garis bawah dan diawali huruf; nama lengkapnya `hp_panel_<id situs>_<akhiran>`. Setiap pengguna selalu memiliki hak akses pada database utama: **Hanya baca** (`SELECT`) atau **Baca dan tulis** (`SELECT`, `INSERT`, `UPDATE`, `DELETE`). Saat membuat atau mengedit pengguna, pengguna juga dapat diberi hak **Hanya baca**, **Baca dan tulis**, atau **Tidak diberi akses** secara terpisah untuk setiap database tambahan situs yang sudah ada; pengaturan yang disimpan menggantikan seluruh daftar hak database tambahan pengguna tersebut. Kata sandi minimal 12 karakter, tidak disimpan atau ditampilkan panel, dan saat mengedit boleh dikosongkan untuk mempertahankan sandi lama. Menghapus pengguna membuat aplikasi yang memakai kredensial itu kehilangan akses. Menghapus database tambahan mencabut hak semua pengguna database situs atas database itu.

Pengguna database tambahan ikut dipindahkan saat database akun dipindah ke instance MariaDB khusus beserta hak akses database utama dan database tambahannya, dan dihapus saat situs dibersihkan. Pengguna tidak termasuk dump backup/restore situs: restore pada instance yang sama mempertahankan pengguna, sedangkan pemulihan ke instance atau host lain memerlukan pembuatan ulang pengguna.

Di halaman **Pengguna database**, pemilik situs dan admin juga dapat membuat hingga 5 **database tambahan** per situs. Akhiran 1–12 huruf kecil, angka, atau garis bawah dan diawali huruf; nama lengkap `hp_panel_<id situs>_<akhiran>`. Database dibuat di instance MariaDB situs saat ini dan akun MariaDB `unix_socket` situs mendapat hak penuh atas database tersebut sehingga aplikasi situs dapat membuat tabel melaluinya. Pengguna database tambahan dapat diberi hak akses terpisah ke tiap database tambahan saat membuat atau mengedit pengguna; database tambahan baru belum otomatis memberi akses kepada pengguna lama. Database tambahan ikut dipindahkan ke instance khusus dan dihapus saat purge; daftar disimpan root 0600 di `/var/lib/hera-agent/hp_panel_ID.databases.json`. Backup/restore penuh situs kini menyertakan database tambahan: dump dan metadata (nama, charset, collation) disimpan dalam snapshot, dipulihkan ke skema sementara lalu ditukar secara atomik bersama database utama, dan dikembalikan bila restore gagal. Profil restore database dibatasi pada tabel InnoDB dasar tanpa view, trigger, routine, event atau relasi lintas skema; database tambahan yang tidak ada di snapshot dihapus saat restore. Pengguna database tidak ikut dipulihkan.

![Daftar tabel database dengan data contoh](screenshots/database-tabel.png)

![Inventaris database situs dengan data contoh](screenshots/database-situs.png)

Admin dapat membuka **Akun hosting → Database**, meninjau alokasi RAM, lalu meminta pemindahan ke instance MariaDB khusus atau kembali ke shared sesuai pilihan yang tersedia. Halaman peninjauan menunjukkan akun, tujuan, RAM dan dampak sebelum permintaan dikirim; pembatalan pada halaman ini tidak memulai pemindahan. Pemindahan menghentikan situs akun sementara dan memeriksa hasil impor. Penghapusan salinan lama juga memiliki halaman peninjauan tersendiri. Baca [database khusus](../deploy/DEDICATED-DB.md) sebelum menjalankannya; pengujian lab penuh masih diperlukan.

![Peninjauan pemindahan database dengan data contoh](screenshots/database-tinjau.png)

## Monitoring

Admin dapat mengatur notifikasi email/Telegram/webhook dan mengirim tes dari bagian **Notifikasi peringatan** di menu Monitoring; panel menyimpan konfigurasi dan agen menulis `/var/lib/hera-monitor/notify.json` root 0600. Metrik yang ditampilkan mencakup I/O disk, kapasitas/ruang filesystem, ringkasan log tersimpan, sisa masa berlaku sertifikat, antrean email, umur/status backup, serta grafik 24 jam/30 hari. Operator dapat mengaktifkan ekspor Prometheus di `GET /metrics` dengan token `HERA_PROMETHEUS_TOKEN`; seri per situs `hera_site_*` bersifat opt-in lewat `HERA_PROMETHEUS_SITES=all|3,5` dan `HERA_PROMETHEUS_SITE_LIMIT` (lihat [referensi](REFERENSI.md) dan [MONITORING.md](../deploy/MONITORING.md)).

Buka **Monitoring** untuk melihat kesehatan dan riwayat server atau situs sesuai hak akun. Admin juga melihat bagian **Backup state panel** berisi status backup terakhir, snapshot, dan status salinan offsite, serta peringatan **Backup state panel** bila backup state terjadwal gagal, salinan offsite gagal, atau backup sukses terakhir lebih dari 26 jam lalu. Status bergantung pada data layanan pengumpul; data yang kedaluwarsa bukan bukti situs sehat. Dashboard utama juga menampilkan ringkasan **Pemakaian volume aktual** dari metrik volume terbaru situs-situs yang terlihat beserta jumlah situs terukur; metrik kedaluwarsa atau belum tersedia tidak dijumlahkan. Lihat [monitoring](../deploy/MONITORING.md) untuk metrik, peringatan dan keterbatasannya.

Kolom volume dan inode menunjukkan penggunaan filesystem situs yang terpasang. Kapasitas filesystem dapat berbeda dari ukuran volume yang dialokasikan; bila volume tidak terbaca, nilainya tidak diperbarui dan akhirnya ditandai kedaluwarsa.

Peringatan volume dan inode muncul setelah penggunaan di atas 85% selama 10 menit. Peringatan baru ditutup setelah enam sampel normal; hilangnya data tidak dianggap sebagai pemulihan.

## Log situs

Admin dapat membuka tab **Log** pada halaman alat situs untuk melihat bagian akhir (maksimal 64 KiB) dari **Log akses**, **Log error**, atau **Log error PHP** situs. Log akses dan error ditulis per situs di `/var/log/hera-sites/` oleh frontend Nginx maupun OpenLiteSpeed dan diputar otomatis pada ukuran 5 MiB dengan empat arsip terkompresi (`logrotate`). Log error PHP dibaca dari `php-errors.log` di volume situs. Untuk log akses, panel juga menghitung ringkasan jumlah permintaan, byte terkirim, dan respons 4xx/5xx dari log yang masih tersimpan (maksimal enam berkas per situs termasuk arsip rotasi, dibatasi jumlah baris/byte); angka ini bukan tagihan bandwidth. Tombol **Unduh log** menyimpan teks log yang sedang ditampilkan sebagai berkas `.log`. Tampilan ini hanya diagnostik baca dan tidak mengubah situs. Format log OpenLiteSpeed sudah diverifikasi cocok dengan parser panel pada uji runtime Docker; rotasi logrotate OLS dengan penulis fd terbuka, soak 2 jam, dan timer `hera-logrotate.timer` 15 menit sudah diuji di panel2 28 Desember 2026.

## Bandwidth situs

Buka **Bandwidth situs** dari kelompok **Server dan layanan** untuk melihat ringkasan permintaan, byte terkirim, dan respons 4xx/5xx per situs yang terlihat oleh akun Anda, beserta totalnya. Pelanggan melihat situs miliknya sendiri; admin melihat semua situs siap. Angka dihitung dari log akses Nginx dan OpenLiteSpeed yang masih tersimpan dengan batas yang sama seperti tab **Log** (maksimal enam berkas per situs, termasuk arsip rotasi) dan bukan tagihan bandwidth. Setiap pemuatan menyimpan riwayat bulanan ke `/var/lib/hera-agent/hp_panel_ID.bandwidth.json` (root 0600, 18 bulan terakhir). Nilai riwayat adalah **nilai tertinggi** dari pemindaian berkala untuk tiap bulan, sehingga rotasi log tidak menurunkan angka yang sudah tercatat; tampilan menampilkan tabel bulanan dan grafik SVG sederhana. Riwayat ini perkiraan dari log tersimpan, bukan tagihan atau jaminan akurasi lintas rotasi. Gunakan **Muat ulang bandwidth** untuk menghitung ulang.

## Akun SFTP

Admin atau pemilik situs membuka tab **SFTP** pada halaman alat situs untuk menambah hingga 5 akun SFTP tambahan. Nama akun berbentuk `hs_<id situs>_<akhiran>`; akhiran 1–12 huruf kecil, angka, atau garis bawah dan diawali huruf. Akun memakai UID situs yang sama, sehingga dapat membaca dan menulis berkas situs yang sama, tetapi dibatasi chroot ke folder situs dan hanya dapat memakai SFTP tanpa shell. Kata sandi minimal 12 karakter, tidak ditampilkan setelah disimpan; kosongkan saat mengedit untuk mempertahankan sandi. Menghapus akun mencabut akses dan memutus sesi baru; sesi aktif akan berakhir saat layanan dimulai ulang. Centang **Akun hanya baca (tanpa unggah, ubah, hapus, atau ganti nama)** saat membuat atau mengedit akun agar akun hanya dapat membaca daftar dan mengunduh berkas melalui SFTP; unggah, ubah, hapus, ganti nama, dan perubahan metadata ditolak oleh layanan SFTP (`ForceCommand internal-sftp -R`).

Saat mengedit akun, kunci publik SSH dapat ditambahkan untuk masuk tanpa sandi. Format yang diterima: `ssh-ed25519`, `ssh-rsa` minimal 2048 bit, `ecdsa-sha2-nistp256/384/521`, serta kunci FIDO `sk-ssh-ed25519@openssh.com`/`sk-ecdsa-sha2-nistp256@openssh.com`; komentar opsional maksimum 200 karakter. Setiap akun dapat memiliki hingga 5 kunci, satu kunci per operasi, dan kunci duplikat ditolak. Sidik jari `SHA256:...` ditampilkan di panel; menghapus kunci langsung mencabut akses dengan kunci itu. Kunci disimpan di berkas state agen root 0600 dan dirender ke `/etc/ssh/hera-sftp-authorized-keys/<nama akun>` milik root 0644; kunci publik bukan rahasia.

Akun juga dapat dibuat tanpa kata sandi dengan kunci publik sejak awal, atau kata sandi dapat dinonaktifkan saat mengedit akun. Opsi ini hanya tersedia bila akun memiliki minimal satu kunci SSH; kunci terakhir tidak dapat dihapus selama sandi dinonaktifkan. Akun tanpa sandi memakai akun Unix terkunci sehingga hanya autentikasi kunci yang dapat masuk. Untuk mengaktifkan kembali sandi, isi kata sandi baru.

Layanan OpenSSH terpisah (`hera-sftp.service`) mendengarkan hanya di `127.0.0.1:2222` dengan konfigurasi `/etc/ssh/hera-sftp_config`, host key khusus SFTP `/etc/ssh/hera-sftp_host_ed25519_key` (root 0600), `PubkeyAuthentication yes`, `AuthorizedKeysFile` di direktori kunci tersebut, algoritma `Ciphers`/`MACs`/`KexAlgorithms`/`HostKeyAlgorithms` yang dibatasi, dan chroot per situs di `/var/lib/hera-sftp/`. Admin dapat menekan **Rotasi kunci host** di tab SFTP; kunci baru dibuat, layanan dimulai ulang, dan bila gagal kunci lama dikembalikan. Setelah rotasi, klien harus menerima sidik jari host key baru. Diperlukan paket `openssh-server` yang terpasang di server; agen menulis konfigurasi, mount jail, unit layanan, dan memuat ulang layanan saat akun, kunci, atau host key berubah. Saat situs dibersihkan, akun SFTP, kunci, dan jail-nya ikut dihapus sebelum volume dilepas.

## Routing PHP dan scan aplikasi

Tab **Routing & scan** pada halaman alat situs mengatur **Fallback routing**. Front controller generik `lab/front.php` melayani berkas yang ada di `www/`: skrip `.php` dijalankan dan berkas statis dikirim dengan tipe MIME yang sesuai (GET/HEAD; metode lain mendapat 405). Bila berkas atau folder yang diminta tidak ada, panel memakai fallback: bawaan `index.php` di akar dokumen, `404` untuk menonaktifkan fallback, atau jalur relatif `.php` lain (misalnya `public/index.php`). Folder tanpa `index.php` atau permintaan tak dikenal mengikuti fallback yang sama. Permintaan ke dotfile (kecuali `/.well-known/`), berkas sumber PHP seperti `.php.bak`/`.phtml`, dan path di luar volume `/data` ditolak. Fallback disimpan root 0600 di `/etc/hera/hp_panel_ID.routing`; mengubahnya langsung memuat ulang konfigurasi frontend Nginx/OpenLiteSpeed dan mengembalikan nilai lama bila gagal. Rilis Git aktif memakai akar dokumen `.hera-releases/<versi>` dan wajib memiliki `index.php` di akar.

Bagian **Scan jenis aplikasi** membaca nama dan metadata berkas di `www/` secara read-only untuk mendeteksi WordPress, Laravel, CodeIgniter, Yii, PHP kustom, HTML statis, atau kosong/tidak terdeteksi, beserta versi yang terbaca dan bukti jalur berkas. Scanner tidak menjalankan kode, tidak mengikuti symlink, dibatasi jumlah entri/ukuran/waktu dan dapat diperluas dengan pendeteksi baru di `lab/appscan.py` (misalnya framework lain atau bahasa lain); hasil bersifat informasi dan bukan tipe situs. Tidak ada fitur pasang/hapus aplikasi atau pemulihan berkas inti WordPress/Laravel di panel.

## Konfigurasi PHP

Admin membuka tab **PHP** pada halaman alat situs untuk memilih versi PHP yang **aktif** (**8.2**, **8.3**, **8.4**, atau **8.5**; keempat versi dipasang oleh profil Standard) dan mengatur pool PHP-FPM situs: `memory_limit` (32–1024 MiB), `upload_max_filesize` (1–512 MiB), `post_max_size` (1–512 MiB; harus sama atau lebih besar dari `upload_max_filesize`), dan `max_execution_time` (10–300 detik). Nilai awal 64/8/8/30 pada PHP 8.3. Menyimpan konfigurasi membangun ulang root FPM situs, memulai ulang layanan situs Native, atau membangun ulang image container situs sesaat. Pengaturan non-default disimpan root 0600 di `/var/lib/hera-agent/hp_panel_ID.php.json` dan dikembalikan otomatis bila penerapan runtime gagal. Pastikan aplikasi situs kompatibel dengan versi PHP yang dipilih.

Admin dapat menonaktifkan versi PHP yang tidak dipakai dari bagian **Versi PHP** di **Module Manager**. Versi nonaktif tidak muncul sebagai pilihan situs dan tidak boleh dipakai konfigurasi situs; penonaktifan ditolak bila masih ada situs yang memakai versi tersebut atau bila akan menonaktifkan versi aktif terakhir. Setelah semua situs dipindahkan ke versi lain, versi lama dapat dinonaktifkan lalu diaktifkan kembali tanpa kehilangan data. Pada host ≤ 2 GiB, panel menyesuaikan OPcache dan jumlah worker FPM secara otomatis; detail batas dan tingkatannya ada di [referensi teknis](REFERENSI.md).

## Module Manager

Setelah meninjau rencana, admin dapat menekan **Terapkan dari dashboard**; dashboard membuat dan memverifikasi titik pulih snapshot state panel lebih dulu lewat unit transient, lalu menerapkan rencana dan menampilkan hasilnya. Perintah manual yang ditampilkan juga memuat `--checkpoint`. Pilihan web server pada Module Manager hanya untuk instalasi baru; untuk migrasi instalasi berjalan (Nginx↔OpenLiteSpeed) gunakan bagian **Migrasi web server** di bawahnya (atau CLI `sudo python3 /opt/hera/lab/webserver-migrate.py --to nginx|openlitespeed`). Tombol tersebut meminta agen membuat checkpoint terverifikasi lewat unit transient, mengganti frontend, dan memverifikasi situs; target binary harus sudah terpasang.

Admin membuka **Module Manager**, memilih profil atau modul, lalu meninjau dependensi, konflik dan rencana. Profil **Standard (dasar)** adalah default instalasi: panel, Nginx, PHP multi-versi 8.2/8.3/8.4/8.5, isolasi Native, MariaDB bersama, Git deployment/GitHub, phpMyAdmin, backup dan monitoring. Modul tambahan seperti Container/Podman, email, PowerDNS, Reseller, OpenLiteSpeed dan versi PHP baru dipasang belakangan tanpa install ulang. Panel menampilkan perintah yang dapat ditinjau dan dijalankan operator di server; memilih profil di dashboard tidak langsung memasang paket. Modul berat digerbangi sesuai RAM host. Lihat [panduan modul](../deploy/MODULES.md) dan [OpenLiteSpeed eksperimental](../deploy/OPENLITESPEED.md). Semua peran memakai kerangka navigasi tanpa sidebar; menu utama hosting ditampilkan sebagai ikon dan kelompok alat di dashboard. Setiap menu yang dibuka masuk ke tab menu baru di bar tab seperti peramban, dan URL mengikuti tab aktif. Admin dan reseller dapat membuka **Panel pelanggan** (juga sebagai tab baru), memilih akun pelanggan, lalu menambah situs dan mengelola alatnya dari tampilan panel pelanggan tersebut.

## Email internal

Jika modul email telah dipasang dan tersedia untuk akun, buka **Email internal** untuk mengelola mailbox dan alias yang diizinkan. Admin juga dapat menyiapkan jadwal backup, salinan offsite, dan notifikasi. Lihat [panduan email](../deploy/EMAIL-INTERNAL.md) untuk prasyarat, batas peran, restore mailbox, dan pengujian.

Pemilik mailbox (pelanggan pada domainnya sendiri atau admin) dapat membuka **Filter email** pada mailbox untuk mengelola hingga 20 aturan Sieve: pilih header `From`, `To`, atau `Subject`, kondisi mengandung atau sama dengan, lalu pindahkan ke folder atau buang. Buat folder tujuan lebih dulu melalui webmail. Aturan diperiksa berurutan dan berhenti pada kecocokan pertama. **Balasan otomatis** dapat diaktifkan dengan subjek, pesan, dan interval 1–30 hari; balasan dikirim paling banyak sekali per pengirim dalam interval tersebut dan tidak dijalankan setelah aturan filter yang berhenti cocok.

Menyimpan filter mengaktifkan script Sieve `hera-panel`; script Sieve lain (misalnya buatan Roundcube) tetap tersimpan tetapi tidak aktif. **Kosongkan filter** menghapus aturan dan balasan otomatis panel lalu memulihkan script aktif sebelumnya bila masih ada; bila antispam mailbox masih aktif, script panel tetap dipertahankan untuk bagian spam. Penerusan/redirect ke alamat lain belum tersedia karena kebijakan Sieve pilot menonaktifkan aksi redirect dan pengiriman keluar; gunakan alias untuk meneruskan ke mailbox lokal. Aturan, balasan otomatis, dan pengaturan antispam mailbox disimpan root 0600 di `/etc/hera-mail/sieve-<alamat>.json`.

Filter email juga menyediakan **Penyaringan spam mailbox**. Aktifkan pemrosesan berdasarkan header `X-Spam-Flag` dari antispam global, pilih tindakan **Pindahkan ke Junk** atau **Buang**, lalu isi daftar putih dan hitam masing-masing hingga 50 alamat atau pola `*@domain` per baris; alamat yang sama tidak boleh ada di kedua daftar. Header `X-Spam-Flag` yang cocok memakai tindakan spam, kecuali pengirim ada di daftar putih; daftar hitam selalu memakai tindakan spam tanpa menunggu header. Saat tindakan **Pindahkan ke Junk** diaktifkan, panel memastikan folder `Junk` ada melalui `doveadm mailbox create`. Pemeriksaan spam dijalankan sebelum aturan pengguna dan menghentikan aturan berikutnya bila cocok. Daftar hitam tetap bekerja meski antispam global nonaktif; deteksi berbasis header memerlukan antispam global/Postfix milter aktif. Pengaturan ini tidak menolak pesan di SMTP dan bukan uji deliverability eksternal.

Admin juga dapat mengelola **Antispam** lokal berbasis SpamAssassin untuk semua domain email internal. Aktifkan/nonaktifkan antispam, pilih skor spam minimum 1–20, tandai subjek spam dengan `[SPAM]`, serta isi daftar putih dan hitam hingga 50 alamat atau pola `*@domain` per daftar. Saat disimpan, panel menulis `/etc/hera-mail/antispam.json` (root 0600), `/etc/spamassassin/zz-hera-antispam.cf`, menambahkan atau mencabut blok milter Postfix di `/etc/hera-mail/postfix/main.cf`, memuat ulang Postfix, dan memulai ulang `spamd.service`. Antispam berjalan lokal di loopback (`--local`, tanpa kueri DNS eksternal) dan memakai layanan `spamd.service` serta `spamass-milter.service`; pesan ditandai dengan header `X-Spam-Flag`/`X-Spam-Status`. Pengaturan global berlaku untuk semua domain dan menjadi sumber header yang diproses antispam per mailbox; tidak ada penolakan pesan di SMTP dan bukan uji deliverability ke penyedia eksternal. Paket yang dibutuhkan: `spamassassin`, `spamd`, `spamass-milter`.

## Pengoperasian dan bantuan

- [Memulai ulang dan pemulihan lab](../deploy/REBOOT.md)
- [Memperbarui instalasi lab](../deploy/UPDATE-LAB.md)
- [Status pengujian dan batas pilot](../deploy/PILOT.md)
- [Persiapan VPS uji](../deploy/SERVER-UJI.md)
- [Ruang lingkup audit independen](../deploy/AUDIT-SCOPE.md)

Untuk masalah operasi, periksa pesan panel dan log layanan yang sesuai; hindari menyalin sandi, token, atau data pelanggan ke laporan.
