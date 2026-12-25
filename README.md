# HeraPanel

HeraPanel adalah panel hosting tahap pilot untuk mengelola situs, akun, paket, dan layanan pada lingkungan Linux. Dashboard memakai Rust, SQLite, dan React; agen lab Python (`lab/`) menjalankan operasi server yang diizinkan.

**[Panduan pengguna](docs/PANDUAN.md)** · **[Kontribusi](CONTRIBUTING.md)** · **[Keamanan](SECURITY.md)** · **[Lisensi Apache 2.0](LICENSE)**

[Pemetaan fitur panel hosting](docs/PERBANDINGAN-CPANEL.md) membandingkan fitur yang tersedia dan pekerjaan yang masih diperlukan berdasarkan dokumentasi publik cPanel.

> **Status:** proyek ini masih dalam tahap pilot. Jangan membuka panel ke internet atau menggunakannya untuk pelanggan produksi sebelum pengujian dan audit yang tercantum dalam [hasil pilot](deploy/PILOT.md) dan [persiapan server uji](deploy/SERVER-UJI.md) selesai. GitHub App dan Cloudflare nyata belum diuji.

![Direktori alat pada dashboard HeraPanel](docs/screenshots/dashboard.png)

*Screenshot memakai akun dan data contoh dengan API tiruan; angka dan status bukan keadaan server nyata.*

### Yang dapat dicoba

- Membuat akun, paket dan situs, serta meninjau status dan alokasi.
- Mengubah kata sandi sendiri dan mengaktifkan verifikasi dua faktor (TOTP) opsional dengan kode pemulihan.
- Mengelola file situs, pengalihan URL, cron per situs, perlindungan folder, blokir IP, log situs, bandwidth situs, pengguna database, phpMyAdmin lokal, sertifikat manual, akun SFTP, versi/konfigurasi PHP, rilis Git, backup, volume, dan DNS melalui halaman alat terpisah pada instalasi Linux yang sesuai.
- Mencoba koneksi akun GitHub dan pemilihan repositori baca saja; integrasi dengan GitHub sungguhan masih perlu divalidasi.
- Meninjau monitoring, rencana modul dan gerbang RAM, versi PHP 8.3/8.4 yang dapat dinonaktifkan, serta email internal ketika layanan terkait tersedia; pengguna dapat mengatur filter folder/buang dan balasan otomatis mailbox dari panel.

### Untuk kontributor

Perubahan dokumentasi, perbaikan bug dan pengujian diterima. Mulai dari [CONTRIBUTING.md](CONTRIBUTING.md) untuk persiapan, pemeriksaan dan cara mengirim perubahan. Laporkan kerentanan mengikuti [SECURITY.md](SECURITY.md). Kode HeraPanel dilisensikan dengan [Apache License 2.0](LICENSE); dependensi dan aset pihak ketiga tetap mengikuti lisensi masing-masing.

## Mulai di sini

1. Baca [panduan setiap fitur](docs/PANDUAN.md) untuk mengenal menu dan alur penggunaan.
2. Untuk mencoba dashboard lokal, ikuti [Menjalankan panel lokal](#menjalankan-panel-lokal). Dashboard demo tidak otomatis memasang layanan hosting.
3. Untuk lab Linux, baca [Dashboard WSL](docs/REFERENSI.md#tahap-2--dashboard-wsl), persyaratannya, dan [operasi situs](deploy/OPERASI.md) sebelum memasang agen.
4. Untuk fitur GitHub, daftarkan aplikasi dan atur akses baca sesuai [panduan GitHub App](deploy/GITHUB-APP.md). Pengujian layanan GitHub sebenarnya masih diperlukan.

| Fitur | Panduan |
| --- | --- |
| Situs, file, Git, backup, volume dan DNS | [Panduan pengguna](docs/PANDUAN.md) · [Operasi situs](deploy/OPERASI.md) |
| Akun, paket dan database situs | [Akun dan paket](docs/PANDUAN.md#akun-dan-paket) · [Database situs](docs/PANDUAN.md#database-khusus) · [Database khusus](deploy/DEDICATED-DB.md) |
| Keamanan akun | [Ubah kata sandi](docs/PANDUAN.md#ubah-kata-sandi-akun-sendiri) · [Verifikasi dua faktor](docs/PANDUAN.md#verifikasi-dua-faktor) |
| GitHub dan staging | [GitHub App](deploy/GITHUB-APP.md) · [Webhook](deploy/WEBHOOK.md) · [Staging](deploy/STAGING.md) |
| DNS dan HTTPS | [Cloudflare](deploy/CLOUDFLARE.md) · [HTTPS panel](deploy/HTTPS.md) |
| Layanan server | [Monitoring](deploy/MONITORING.md) · [Module Manager](deploy/MODULES.md) · [Email](deploy/EMAIL-INTERNAL.md) |
| Pengoperasian dan pengujian | [Pilot](deploy/PILOT.md) · [Reboot](deploy/REBOOT.md) · [Penghapusan](deploy/PENGHAPUSAN.md) · [Audit](deploy/AUDIT-SCOPE.md) |

## Menjalankan panel lokal

Untuk mencoba dashboard dengan data demo pada mesin pengembangan:

```sh
npm --prefix ui ci
npm --prefix ui run build
cargo build --locked
./target/debug/hera init-demo
./target/debug/hera serve
```

Buka `http://127.0.0.1:8787`. Di Windows, gunakan `.\target\debug\hera.exe` sebagai nama binary. Build Windows memerlukan target GNU dan import library SQLite lokal seperti dijelaskan di [referensi Windows](docs/REFERENSI.md#build-windows-gnu-dengan-toolchain-lokal-opsional); alternatifnya jalankan build dan uji dengan WSL. Jalankan `init-demo` sekali di direktori data baru dan simpan sandi acak yang dicetak di terminal pribadi. Dashboard demo tidak memasang atau menjalankan layanan hosting. Untuk pengaturan, variabel lingkungan dan Linux lab, baca [referensi instalasi](docs/REFERENSI.md).

## Arsitektur

| Direktori | Isi |
| --- | --- |
| `src/` | Panel dan API Rust/Axum, sesi, MFA/TOTP dan SQLite |
| `ui/` | Dashboard React/TypeScript dan bundle |
| `lab/` | Agen lab Python dan alat provisioning Linux |
| `deploy/` | Konfigurasi layanan dan panduan operasional |
| `tests/` | Pengujian unit, integrasi, agen dan browser |

Lihat [rancangan](RANCANGAN.md), [contoh konfigurasi](examples/sites.json), dan [referensi teknis](docs/REFERENSI.md). Screenshot pada dokumentasi memakai data contoh.
