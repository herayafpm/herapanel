# Pemetaan fitur panel hosting

Dokumen ini membandingkan kebutuhan yang terlihat dalam dokumentasi publik cPanel dengan implementasi HeraPanel. Ini adalah peta pekerjaan, bukan klaim kompatibilitas atau kesetaraan keamanan. cPanel dan WHM adalah merek pihak lain; HeraPanel adalah proyek terpisah. Fitur cPanel yang tersedia dapat berbeda menurut versi dan konfigurasi penyedia.

Rujukan: [daftar alat cPanel](https://docs.cpanel.net/cpanel/), [antarmuka Tools](https://docs.cpanel.net/cpanel/the-cpanel-interface/the-cpanel-interface/), [navigasi Meridian](https://docs.cpanel.net/cpanel/meridian/getting-started/welcome-to-meridian/), [File Manager](https://docs.cpanel.net/cpanel/files/file-manager/), dan [Database Wizard](https://docs.cpanel.net/cpanel/databases/database-wizard/).

| Area | Pola yang disediakan cPanel | Kondisi HeraPanel saat ini | Pekerjaan berikutnya |
| --- | --- | --- | --- |
| Navigasi | Pencarian, kelompok alat, informasi akun dan statistik; tema Meridian menyediakan hub menurut tujuan | Direktori berdasarkan peran, pencarian, pintasan kategori, ringkasan akun, halaman kerja per alat, alamat hash yang dapat dibagikan untuk halaman utama/alat situs, urutan kelompok yang tersimpan di peramban, serta pemulihan draf editor File Manager dari `sessionStorage` | Pengujian peramban untuk lebih banyak kombinasi peran dan riwayat navigasi; draf belum berpindah tab atau peramban |
| File | Daftar, unggah, unduh, editor, salin, pindah, ganti nama, izin, hapus, pemulihan dan arsip | Lihat waktu perubahan, cari nama termasuk subfolder dengan batas, saring jenis, urutkan, buat, unggah, unduh, edit, salin/pindah, izin terbatas termasuk grup baca/tulis, tempat sampah dan penghapusan folder berisi data, arsip ZIP/TAR/TAR.GZ/TAR.BZ2/TAR.XZ terbatas; admin saja | Format arsip lain di luar ZIP/TAR (misalnya 7z/RAR), izin khusus seperti setuid/sticky, dan uji ulang isolasi pada server uji |
| Backup | Backup dan panduan pemulihan | Snapshot situs lokal dengan halaman, opsional salinan eksternal, jadwal dan halaman peninjauan restore | Inventaris sumber backup eksternal dan uji restore ke host lain |
| Situs dan domain | Kelola domain, pengalihan dan fitur terkait | Situs per akun, provisioning pilot, DNS manual/PowerDNS/Cloudflare, HTTPS sesuai profil, pengalihan jalur persis dan prefiks (`/*`) pada frontend Nginx | Pengelolaan subdomain yang lebih lengkap, wildcard domain/subdomain, dukungan pengalihan pada OpenLiteSpeed dan uji DNS/sertifikat penyedia nyata |
| Git | Mengelola repositori dan deploy | Mirror situs, tinjau commit, terbitkan/rollback, GitHub App sementara dan webhook terpisah | Uji GitHub sungguhan; alur kredensial jangka panjang dan deploy otomatis belum setara |
| Database | Database, pengguna dan hak akses melalui wizard atau daftar | Inventaris database situs berdasarkan hak akun; pemilik situs dan admin memeriksa keberadaan dan perkiraan ukuran, memilih instance bersama/khusus, serta mengelola hingga 5 pengguna database tambahan per situs (hanya baca atau baca/tulis, sandi di-hash MariaDB, ikut pindah instance dan dibersihkan saat purge) | Database tambahan per akun, hak akses granular/kuota, phpMyAdmin, dan pemulihan kredensial ke host terpisah |
| Email | Mailbox, webmail, forwarder dan alat email lain | Mailbox, alias, webmail, backup dan pengaturan operasional jika modul dipasang; filter folder/buang dan balasan otomatis dapat dikelola dari panel, sedangkan Roundcube tetap tersedia pada pilot lokal | Antispam, deliverability, penerusan/redirect email dan uji pengiriman ke penyedia nyata |
| Keamanan | Sertifikat, kontrol akses, penggantian sandi dan alat perlindungan | Status DNS dan sertifikat, isolasi pilot, kontrol sesi, perubahan sandi sendiri, verifikasi dua faktor TOTP opsional, serta perlindungan folder dan blokir IP pada frontend Nginx | Kebijakan MFA wajib tidak dijadwalkan; manajemen sertifikat lebih lengkap, dukungan kontrol keamanan pada OpenLiteSpeed dan audit independen |
| Statistik | Statistik penggunaan dan lalu lintas | Monitoring server/situs, penggunaan volume dan inode per situs, peringatan, perkiraan disk untuk item terlihat, tampilan ekor log akses/error Nginx dan error PHP per situs (64 KiB terakhir, rotasi 5 MiB), ringkasan permintaan/byte/error dari log tersimpan, serta unduh log | Pemakaian kuota lengkap, agregasi bandwidth per akun, dan grafik yang terverifikasi |
| Software dan lanjutan | Pengelolaan aplikasi, versi PHP, cron dan alat server | Profil aplikasi pilot, perencana modul dan cron per situs melalui akun Linux situs | Versi/konfigurasi runtime per situs dan pengelolaan aplikasi yang teruji; cron masih berjalan di host tanpa sandbox runtime |
| Akses berkas | Akun FTP/SFTP | SFTP diuji sebagai bagian lab, belum tersedia pengelolaan akun mandiri di panel | Manajemen akses SFTP per akun, pencabutan dan audit |

## Urutan kerja yang disarankan

1. Selesaikan alur File Manager dan pengujian batas akses antar situs sebelum menambahkan tindakan yang dapat mengubah atau menghapus data.
2. Buat pengelolaan database dan pengguna yang dibatasi per akun, dengan backup, audit dan pengujian restore.
3. Lengkapi domain, DNS, sertifikat dan email di lingkungan uji nyata; jangan menggunakan zona atau kotak surat produksi untuk pengujian awal.
4. Tambahkan navigasi, monitoring, keamanan akun dan pengaturan runtime berdasarkan kebutuhan operator, disertai pengujian setiap peran.
5. Jalankan audit independen dan latihan pemulihan pada host terpisah sebelum mempertimbangkan penggunaan produksi.

Status terperinci dan batas pengujian masing-masing fitur ada di [panduan pengguna](PANDUAN.md) dan [hasil pilot](../deploy/PILOT.md). Jangan menampilkan aksi yang belum tersedia sebagai fitur yang sudah bekerja.
