# Keamanan

HeraPanel adalah pilot dan belum menjalani audit independen. Status pengujian dan pekerjaan sebelum produksi ada di [hasil pilot](deploy/PILOT.md), [server uji](deploy/SERVER-UJI.md), dan [cakupan audit](deploy/AUDIT-SCOPE.md).

## Melaporkan kerentanan

Jangan publikasikan rincian yang dapat dieksploitasi dalam issue publik. Jika fitur pelaporan privat tersedia pada repositori, gunakan **Security → Advisories → Report a vulnerability**. Bila tidak tersedia, hubungi pemilik repositori melalui kanal privat yang disepakati terlebih dahulu; jangan mengirim rahasia melalui issue, pull request, atau chat publik.

Sertakan versi atau commit, komponen terdampak, dampak, kondisi yang diperlukan, dan langkah reproduksi dengan data sintetis. Hapus token, sandi, kunci, alamat internal, dan data pelanggan dari bukti. Jangan menguji sistem orang lain tanpa izin. Proyek belum menetapkan SLA tanggapan atau program bug bounty.

## Pengoperasian pilot

Gunakan instalasi terisolasi, batasi akses panel, dan ikuti batas masing-masing integrasi pada [dokumentasi](docs/PANDUAN.md). Verifikasi dua faktor TOTP tersedia opsional per akun, tetapi belum diwajibkan untuk operator; aktifkan bila memungkinkan dan simpan kode pemulihan secara terpisah. Hak akses GitHub, DNS, backup, dan operasi server harus diberikan sesempit mungkin. Simpan kredensial di luar source dan repositori.
