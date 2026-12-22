# Panduan fitur HeraPanel

Panduan ini menjelaskan alur panel pilot. Menu dan tombol bergantung pada peran, status situs, serta layanan yang terpasang. Fitur operasi server memerlukan panel Linux dan agen yang disiapkan sesuai [README](../README.md); demo lokal saja belum memasang situs. Gambar dibuat dari API dan data contoh, bukan data server atau akun GitHub sebenarnya.

**Jelajahi:** [Situs](#membuat-dan-mengelola-situs) · [File](#file-manager) · [GitHub](#git-dan-github) · [Backup](#backup-dan-pemulihan) · [DNS](#dns-dan-https-situs) · [Monitoring](#monitoring) · [Email](#email-internal)

## Navigasi dan pencarian

![Direktori alat di dashboard](screenshots/dashboard.png)

1. Masuk ke panel menggunakan akun yang sudah dibuat. Pilih **Ringkasan** untuk melihat direktori alat.
2. Ketik nama alat atau situs pada kotak pencarian; `Ctrl+K` memindahkan fokus ke pencarian. Alat dikelompokkan menurut fungsi.
3. Jika alat memerlukan situs dan ada beberapa situs yang siap, pilih situs di halaman pemilihan. Menu untuk akun customer lebih terbatas daripada menu admin.
4. Tema dan bahasa dapat dipilih dari bagian atas; pilihan disimpan di browser.

![Halaman pemilihan situs](screenshots/pilih-situs.png)

## Akun dan paket

![Daftar akun hosting dengan data contoh](screenshots/akun.png)

1. Admin membuka **Paket hosting**, menambah paket, dan mengisi batas situs serta alokasi disk.
2. Di **Akun hosting**, buat akun pelanggan atau reseller dan pilih paket. Reseller dapat membuat paket dan pelanggan sesuai alokasi yang dimilikinya.
3. Gunakan tindakan akun atau paket yang tersedia untuk mengubah pengaturan. Penangguhan akun mencabut sesi akun terkait. Perhatikan dependensi sebelum menghapus akun atau paket.

Alokasi disk paket adalah anggaran, bukan pengukuran penggunaan disk aktual. Perincian aturan peran dan alokasi ada pada [alur pengelolaan](REFERENSI.md#alur-pengelolaan).

## Membuat dan mengelola situs

![Daftar situs dengan data contoh](screenshots/situs.png)

1. Pilih **Tambah situs** atau buka **Situs web**. Isi domain tanpa protokol atau path, pilih pemilik, aplikasi, dan mode yang tersedia.
2. Menyimpan situs mencatat permintaan di panel. Pada lab Linux, admin memilih **Terapkan di WSL** untuk menjalankan provisioning dan menunggu status siap.
3. Buka **Kelola** pada situs siap untuk operasi file, Git, backup, volume dan DNS. Setiap alat memiliki halaman kerja sendiri, dengan menu situs di samping. **Kuota** mengatur sumber daya sesuai batas paket dan host.
4. Untuk menghentikan atau menghapus situs, baca terlebih dahulu [prosedur penghapusan](../deploy/PENGHAPUSAN.md), termasuk masa tunggu, pembatalan, dan backup akhir.

## File Manager

![File Manager dengan data contoh](screenshots/file-manager.png)

1. Buka **File Manager** dari direktori alat, pilih situs, lalu buka folder yang diperlukan. Jalur dimulai dari volume situs.
2. Gunakan kontrol pada tab untuk membuat atau mengedit teks, mengunggah berkas, dan mengunduh berkas yang tersedia. Simpan draf sebelum meninggalkan editor.
3. Editor membatasi teks hingga 256 KiB; unggahan memakai potongan dan dibatasi ruang serta kuota. Jika unggahan terputus, pilih ulang berkas asal yang sama untuk melanjutkan.

Lihat [operasi File Manager](../deploy/OPERASI.md#file-manager) untuk pembatasan berkas, konflik penyimpanan dan kemampuan yang belum tersedia.

## Git dan GitHub

![Pemilihan repositori GitHub dengan akun contoh](screenshots/github.png)

1. Admin mendaftarkan GitHub App dan mengatur Client ID dan slug sesuai [panduan GitHub App](../deploy/GITHUB-APP.md). Langkah ini diperlukan sekali sebelum fitur dapat digunakan.
2. Buka **Git**, pilih situs, lalu **Hubungkan akun GitHub**. Masukkan kode dari panel pada halaman resmi GitHub dan setujui akses.
3. Instal aplikasi pada akun yang sesuai jika belum, lalu pilih repositori yang boleh dibaca. Di panel pilih **Muat repositori**, pilih repositori, kemudian **Hubungkan repositori**.
4. Tinjau cabang dan commit, lalu pilih **Terbitkan** jika sudah sesuai. Untuk perubahan berikutnya, perbarui mirror; sesi GitHub bersifat sementara.

Fitur ini tidak menulis ke repositori GitHub dan tidak mengaktifkan deploy otomatis. Koneksi nyata masih perlu diuji. Deploy otomatis membutuhkan pengaturan dan akses fetch terpisah seperti pada [webhook](../deploy/WEBHOOK.md). Aturan rilis aplikasi dan rollback ada di [operasi Git](../deploy/OPERASI.md#git).

## Staging

1. Di halaman **Git**, bagian **Staging**, tentukan domain staging atau gunakan domain bawaan, kemudian pilih **Buat staging**.
2. Simpan kata sandi yang ditampilkan dan tunggu provisioning. Staging memiliki database dan volume sendiri, memakai alokasi akun, dan mulai tanpa salinan data produksi.
3. Setelah menguji rilis pada staging, admin dapat memilih **Promosikan ke produksi** bila commit memenuhi persyaratan.

Alur lengkap dan batas pengujiannya ada di [panduan staging](../deploy/STAGING.md).

## Backup dan pemulihan

![Halaman backup dengan data contoh](screenshots/backup.png)

1. Buka **Backup**, pilih situs, dan buat snapshot atau atur jadwal yang tersedia. Periksa hasilnya pada daftar snapshot.
2. Pilih snapshot untuk memulihkan satu berkas atau membuat salinan situs terverifikasi. **Pulihkan penuh** mengganti data situs aktif dan meminta konfirmasi kata sandi admin.
3. Sediakan ruang yang cukup dan simpan kunci backup di tempat terpisah. Untuk salinan kedua dan latihan restore, ikuti petunjuk operator.

Backup file dan database tidak dibekukan pada waktu yang persis sama. Persyaratan, batas restore, dan pemulihan eksternal dijelaskan di [backup dan volume](../deploy/OPERASI.md#backup-dan-volume).

## Volume dan kuota

![Pengaturan volume situs](screenshots/volume.png)

Buka **Volume**, pilih situs, periksa ukuran dan pilih kapasitas baru untuk memperbesar. Periksa ruang host dan backup lebih dahulu; volume tidak dapat diperkecil dari panel. CPU, RAM dan jumlah tugas diatur melalui **Kuota** pada daftar situs. Rincian batas ada di [operasi volume](../deploy/OPERASI.md#backup-dan-volume).

## DNS dan HTTPS situs

![Pengaturan DNS dan HTTPS situs](screenshots/dns.png)

1. Buka **DNS & HTTPS** untuk situs yang siap. Pilih konfigurasi manual, PowerDNS, atau Cloudflare sesuai penyiapan server.
2. Untuk Cloudflare, ikuti [panduan Cloudflare](../deploy/CLOUDFLARE.md), termasuk izin token terbatas dan batas record yang dapat dikelola. Gunakan zona uji saat validasi awal.
3. Periksa record dan propagasi sebelum meminta HTTPS otomatis. Sertifikat publik memerlukan domain dan konfigurasi yang valid.

Jangan membagikan token dalam chat atau memasukkannya ke repositori. Integrasi Cloudflare dan penerbitan untuk domain nyata masih perlu diuji. Untuk sertifikat panel, lihat [HTTPS panel](../deploy/HTTPS.md).

## Database khusus

Admin dapat membuka **Akun hosting → Database**, meninjau alokasi RAM, lalu meminta pemindahan ke instance MariaDB khusus atau kembali ke shared sesuai pilihan yang tersedia. Pemindahan menghentikan situs akun sementara dan memeriksa hasil impor. Baca [database khusus](../deploy/DEDICATED-DB.md) sebelum menjalankannya; pengujian lab penuh masih diperlukan.

## Monitoring

Buka **Monitoring** untuk melihat kesehatan dan riwayat server atau situs sesuai hak akun. Status bergantung pada data layanan pengumpul; data yang kedaluwarsa bukan bukti situs sehat. Lihat [monitoring](../deploy/MONITORING.md) untuk metrik, peringatan dan keterbatasannya.

## Module Manager

Admin membuka **Module Manager**, memilih profil atau modul, lalu meninjau dependensi, konflik dan rencana. Panel menampilkan perintah yang dapat ditinjau dan dijalankan operator di server; memilih profil di dashboard tidak langsung memasang paket. Lihat [panduan modul](../deploy/MODULES.md) dan [OpenLiteSpeed eksperimental](../deploy/OPENLITESPEED.md).

## Email internal

Jika modul email telah dipasang dan tersedia untuk akun, buka **Email internal** untuk mengelola mailbox dan alias yang diizinkan. Admin juga dapat menyiapkan jadwal backup, salinan offsite, dan notifikasi. Lihat [panduan email](../deploy/EMAIL-INTERNAL.md) untuk prasyarat, batas peran, restore mailbox, dan pengujian.

## Pengoperasian dan bantuan

- [Memulai ulang dan pemulihan lab](../deploy/REBOOT.md)
- [Memperbarui instalasi lab](../deploy/UPDATE-LAB.md)
- [Status pengujian dan batas pilot](../deploy/PILOT.md)
- [Persiapan VPS uji](../deploy/SERVER-UJI.md)
- [Ruang lingkup audit independen](../deploy/AUDIT-SCOPE.md)

Untuk masalah operasi, periksa pesan panel dan log layanan yang sesuai; hindari menyalin sandi, token, atau data pelanggan ke laporan.
