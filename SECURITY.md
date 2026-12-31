# Keamanan

HeraPanel adalah pilot dan belum menjalani audit independen. Audit keamanan internal 29 Desember 2026 (review kode + uji dinamis aman) menemukan dan memperbaiki tujuh item; laporan dan risiko residualnya ada di [audit internal](deploy/AUDIT-INTERNAL-2026-12-29.md). Itu bukan pengganti audit pihak ketiga. Status pengujian dan pekerjaan sebelum produksi ada di [hasil pilot](deploy/PILOT.md), [server uji](deploy/SERVER-UJI.md), dan [cakupan audit](deploy/AUDIT-SCOPE.md).

## Melaporkan kerentanan

Jangan publikasikan rincian yang dapat dieksploitasi dalam issue publik. Pelaporan privat (*private vulnerability reporting*) sudah diaktifkan pada repositori `herayafpm/herapanel`; gunakan **Security → Advisories → Report a vulnerability**. Bila menu itu tidak tersedia, hubungi pemilik repositori melalui kanal privat yang disepakati terlebih dahulu; jangan mengirim rahasia melalui issue, pull request, atau chat publik.

Repositori publik ini mengaktifkan CodeQL default setup (Actions, JavaScript/TypeScript, Python, Rust), secret scanning + push protection, Dependabot alerts/security updates, dan approval PR untuk kontributor eksternal. Triage CodeQL 31 Desember 2026: 4 alert diperbaiki (penulisan file sementara/config lebih ketat dan fallback sandi kosong MFA), 7 alert di-dismiss dengan alasan terdokumentasi (3 `used in tests`, 3 `false positive`, 1 `won't fix`); 0 open alert. Sertakan versi atau commit, komponen terdampak, dampak, kondisi yang diperlukan, dan langkah reproduksi dengan data sintetis. Hapus token, sandi, kunci, alamat internal, dan data pelanggan dari bukti. Jangan menguji sistem orang lain tanpa izin. Proyek belum menetapkan SLA tanggapan atau program bug bounty.

## Pengoperasian pilot

Gunakan instalasi terisolasi, batasi akses panel, dan ikuti batas masing-masing integrasi pada [dokumentasi](docs/PANDUAN.md). Verifikasi dua faktor TOTP tersedia opsional per akun, tetapi belum diwajibkan untuk operator; aktifkan bila memungkinkan dan simpan kode pemulihan secara terpisah. Hak akses GitHub, DNS, backup, dan operasi server harus diberikan sesempit mungkin. Simpan kredensial di luar source dan repositori.
