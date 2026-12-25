# Persiapan server uji terpisah

Gunakan VM atau VPS Ubuntu 24.04 khusus dengan data sintetis dan akses operator yang sah. Jangan memakai server pelanggan atau database produksi. Jangan membuka panel ke internet: pilot panel dan situs uji hanya untuk lingkungan internal sebagaimana dijelaskan di README.

## Hasil VPS uji 21 Desember 2026

VPS Ubuntu 24.04 x86-64, 1 vCPU dan 4 GB RAM berhasil menjalankan lab dengan cgroup v2 dan AppArmor aktif. Source yang diuji berasal dari commit `9c03ef3` ditambah perubahan working tree, termasuk perbaikan ID situs. Sebanyak 26 tes Rust lulus. Tiga situs demo lulus pemeriksaan HTTP, isolasi, kuota dan volume; uji operasi file serta penghapusan dan pembatalan Native/Container juga lulus. Satu permintaan awal penjadwalan hapus menghasilkan HTTP 500; permintaan ulang dan rangkaian fixture baru lulus, tetapi penyebab awal belum diketahui.

Panel dan frontend situs mendengarkan di loopback; panel berhasil diakses melalui SSH tunnel. Setelah pengujian, sudo tanpa sandi sementara dicabut. Pada pemeriksaan sesaat sistem memiliki sekitar 3,1 GiB RAM tersedia dan 43 GiB disk bebas; ini bukan pengukuran kapasitas atau beban produksi. Backup fixture penghapusan dipertahankan di server. VPS reboot, pemulihan ke host terpisah, integrasi penyedia nyata dan audit independen belum diuji.

## Pembaruan validasi lokal 25 Desember 2026

Profil dasar (`Standard`: panel, Nginx, PHP multi-versi 8.3/8.4, isolasi Native, MariaDB bersama, Git/GitHub, phpMyAdmin, backup, monitoring) dan gerbang RAM modul ditambahkan. Pengukuran langsung pada VM/VPS dengan RAM 1 GB dan 2 GB belum dilakukan; VPS uji sebelumnya memakai 4 GB. Sebelum mengklaim dukungan 1–2 GB, siapkan VM Ubuntu 24.04 dengan RAM tersebut dan jalankan `tests/wsl-panel.py`, `tests/wsl-ops.py`, `tests/wsl-gateway.py`, `tests/wsl-php-config.py`, `tests/wsl-php-versions.py`, dan `tests/wsl-phpmyadmin.py` sambil memantau `MemAvailable`, swap, dan OOM.

Di WSL Ubuntu 24.04 (bukan VPS baru) 27 unit test Rust, 6 CLI test, uji API Node (termasuk `tests/mfa.cjs`), uji browser MFA di Chrome terhadap server WSL sementara, suite Python unit/integrasi CI yang tidak memerlukan lab (termasuk `tests/dbconnect.py`), typecheck/build UI dan pemindai i18n lulus. Uji lab WSL terbatas (`wsl-panel`, `wsl-ops`, `wsl-file-volume`, `wsl-restore`, `wsl-resize`, `wsl-database-move`, `wsl-purge` Native/Container) juga lulus. Setelah stack email, rclone 1.76.1 dan Docker dipasang, `wsl-mail` sampai `wsl-mail-continuity` (termasuk S3, retry, notifikasi dan continuity), `wsl-dns --panel`, `wsl-openlitespeed` dengan image asli, serta tiga skenario `wsl-reboot` (reboot bersih, backup berjalan, instalasi WordPress Native berjalan) lulus; tiga tes lab lama diperbaiki agar mengikuti perilaku notice backoff, domain dinamis dan `cfdns`. Perubahan mencakup SQLite WAL dengan `busy_timeout` 10 detik dan izin grup `hera-data`, hardening `hera-agent.service`, logging JSON terstruktur (termasuk event keamanan `security.*`), serta verifikasi dua faktor TOTP opsional dengan verifikasi sandi saat pendaftaran, pencabutan sesi lain saat aktivasi dan kode pemulihan 100-bit yang dihapus setelah dipakai. Unit `hera-agent.service` sudah dipasang ulang dan aktif di lab; `ProtectSystem`/`ProtectKernel*` dan `NoNewPrivileges` sengaja tidak dipakai agar mount situs baru dan Podman rootless berfungsi. Pembaruan lanjutan 25 Desember 2026 lulus untuk restore database tambahan dengan rollback/recovery (`wsl-restore.py`), validasi sertifikat domain+alias/SAN/wildcard (`wsl-certificate.py`), antispam mailbox di Sieve dengan Dovecot nyata (`wsl-mail-antispam.py`), OpenLiteSpeed Docker ke PHP-FPM situs nyata (`wsl-ols-php.py`), serta hak akses pengguna database pada database utama dan database tambahan dengan pencabutan saat database dihapus (`wsl-database-users.py`, `wsl-database-move.py`) dan akun SFTP hanya baca yang menolak unggahan (`wsl-sftp.py`); uji layanan OLS produksi di systemd/VPS, aset WordPress/login staging lewat OLS, dan restore ke host terpisah tetap belum diuji. Gunakan prosedur di bawah pada VPS/server uji untuk memvalidasi ulang, lalu lanjutkan ke butir 4 dan 5 sebelum mempertimbangkan produksi.

## Pemeriksaan awal

Setelah server tersedia dan aksesnya diberikan melalui mekanisme yang disetujui, catat versi OS dan kernel, arsitektur, ruang disk, RAM, status systemd, cgroup v2 dan AppArmor. Periksa port dan layanan yang sudah ada sebelum memasang paket. Jangan menghentikan layanan yang tidak dibuat untuk lab. Tinjau `README.md`, `deploy/PILOT.md`, `deploy/OPERASI.md`, dan installer sebelum menjalankan perintah yang mengubah sistem.

Di root source tepercaya, bangun UI dan binary Linux, lalu jalankan pemeriksaan proyek dan host:

```sh
npm --prefix ui ci
npm --prefix ui run check
npm --prefix ui run build
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cargo build --locked
./target/debug/hera doctor
```

Catat keluaran `doctor`, termasuk AppArmor. Perintah tersebut tidak membuktikan seluruh isolasi; verifikasi juga delegasi cgroup, Podman rootless, volume dan socket sesuai prosedur lab. Jika prasyarat gagal, hentikan persiapan dan selidiki; jangan menonaktifkan kontrol keamanan untuk memaksa lulus.

## Validasi sebelum mempertimbangkan produksi

1. Siapkan DNS dan akun sintetis, lalu uji provisioning Native dan Container, kuota, batas antar situs, penangguhan, penghapusan dan pembatalan.
2. Uji backup dan restore secara terpisah, termasuk memulihkan salinan ke host uji lain dan mengukur konsistensi file/database. Simpan kunci backup secara terpisah; jangan menaruhnya di Git atau laporan.
3. Uji restart saat idle dan saat pekerjaan aktif, serta periksa pemulihan setelah kegagalan dan status setiap layanan.
4. Setelah pemilik menentukan repositori dan zona uji, uji GitHub dan Cloudflare dengan izin minimum. Jangan gunakan zona atau token produksi untuk percobaan awal.
5. Serahkan versi dan konfigurasi yang tepat kepada auditor independen menggunakan [ruang lingkup audit](AUDIT-SCOPE.md). Perbaiki dan uji ulang temuan sebelum menerima kode pelanggan publik.

Uji WSL bukan bukti keamanan server ini. Catat perintah, versi, hasil, keterbatasan dan pembersihan fixture tanpa menyimpan kata sandi, token, kunci privat atau data pelanggan.
