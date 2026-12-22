# Ruang lingkup audit independen HeraPanel

Dokumen ini menyiapkan pekerjaan auditor eksternal; ini bukan laporan audit dan tidak menyatakan HeraPanel aman untuk produksi. Audit harus memakai commit dan diff yang disepakati, serta lingkungan uji terisolasi dengan data sintetis dan izin tertulis untuk setiap sistem eksternal.

## Cakupan yang disarankan

- Otorisasi dan isolasi antar admin, reseller, pelanggan, situs dan mailbox; pembatalan sesi, batas kuota dan operasi bersamaan.
- Batas antara panel, antrean dan agen root: validasi parameter, identitas situs dan volume, akses file, operasi Git dan penanganan kesalahan.
- Isolasi Native dan Podman rootless, socket, database, cgroup, mount, dan dampak proses situs yang dikompromikan. Verifikasi AppArmor dan kontrol host di lingkungan target nyata.
- Backup dan restore: akses kunci, isolasi repositori, konsistensi file/database, rollback, pemulihan saat proses terputus, dan uji pemulihan di host terpisah.
- HTTP, TLS, cookie, CSRF, otorisasi API dan proxy; penerbitan sertifikat dan keamanan konfigurasi produksi.
- GitHub, DNS dan Cloudflare menggunakan repositori dan zona uji yang ditunjuk pemilik; cek batas token, replay, otorisasi serta penanganan kegagalan tanpa menyalin rahasia ke laporan.
- Dependensi, instalasi, pembaruan, audit log, pemulihan setelah reboot dan prosedur respons insiden.

## Bukti lab 2026-12-21

Pengujian lokal dilakukan pada Ubuntu 24.04 WSL 2 terhadap basis `9c03ef3` beserta perubahan working tree. Tes Rust, Python dan integrasi API lulus; tiga situs demo panel lulus pemeriksaan HTTP, volume dan kuota. Tes operasi file, restore dalam fixture terisolasi, pembesaran volume, reboot bersih dan HTTPS dengan CA pilot juga lulus. Pengujian restore sempat menemukan fixture yang terhubung ke database lab utama; fixture diperbaiki dan objek uji yang dibuat pada percobaan itu dihapus.

Uji lanjutan mencakup penghapusan dan pembatalan fixture Native dan Container serta restart saat backup dan instalasi WordPress sedang berjalan. Pengujian penghapusan menemukan pemakaian ulang ID situs yang dapat menggabungkan backup dan konfigurasi lama; perbaikan dan batas migrasi dicatat di [PENGHAPUSAN.md](PENGHAPUSAN.md). AppArmor tidak tersedia pada host WSL tersebut. Reboot saat pembersihan, browser nyata, host terpisah, GitHub dan Cloudflare nyata belum diuji dalam sesi ini. Hasil ini tidak menggantikan audit independen, uji pemulihan bencana atau persetujuan produksi.

## Hasil yang diminta dari auditor

Minta laporan tertulis yang menyebut versi dan konfigurasi yang diuji, metodologi, bukti yang telah disanitasi, tingkat dan dampak setiap temuan, langkah reproduksi yang aman, rekomendasi perbaikan, batas cakupan, serta hasil pengujian ulang setelah perbaikan. Jangan sertakan kata sandi, token, kunci backup, isi mailbox, atau data pelanggan.
