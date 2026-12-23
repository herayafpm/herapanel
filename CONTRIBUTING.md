# Berkontribusi ke HeraPanel

Terima kasih telah membantu. HeraPanel masih pilot; gunakan data contoh dan lingkungan uji terpisah. Baca [status pilot](deploy/PILOT.md) dan [panduan fitur](docs/PANDUAN.md) sebelum mengubah perilaku operasional.

## Menyiapkan lingkungan

Gunakan Git, Rust stable dengan Cargo, Node.js dan npm. Untuk operasi agen, proyek menggunakan Python dan lab Ubuntu 24.04 seperti dijelaskan di [README](docs/REFERENSI.md#lab-isolasi-nyata-di-ubuntu-2404). Dashboard demo dapat dijalankan secara lokal tanpa mengaktifkan layanan hosting Linux.

```sh
git clone https://github.com/herayafpm/herapanel.git
cd herapanel
npm --prefix ui ci
npm --prefix ui run build
cargo build --locked
./target/debug/hera init-demo
./target/debug/hera serve
```

`init-demo` membuat data dan mencetak sandi acak; jalankan sekali pada direktori data baru dan simpan keluaran secara privat. Di Windows, build yang didukung memakai target GNU dan import library SQLite lokal seperti dijelaskan di [referensi Windows](docs/REFERENSI.md#build-windows-gnu-dengan-toolchain-lokal-opsional); atau gunakan WSL Ubuntu 24.04. Perintah instalasi lab dan uji WSL tertentu mengubah layanan dan data; baca skripnya dan gunakan mesin khusus sebelum menjalankannya.

## Memeriksa perubahan

Pilih tes sesuai area yang diubah. Pemeriksaan inti dan perintah CI dapat dilihat di [.github/workflows/ci.yml](.github/workflows/ci.yml):

```sh
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
npm --prefix ui run check
node tests/i18n.mjs
npm --prefix ui run build
```

Setelah `cargo build --locked`, uji API juga dapat dijalankan dengan `node tests/mfa.cjs`, `node tests/session.cjs`, `node tests/login-limits.cjs` dan `node tests/password.cjs`. Uji helper SQLite bersama dengan `python3 -B tests/dbconnect.py`. Uji browser alur MFA memakai `node tests/mfa-browser.cjs` dengan Chrome dan Playwright Core (mode `HERA_URL`/`HERA_PASSWORDS` tersedia untuk server WSL sementara). Jalankan tes agen Python yang relevan untuk perubahan `lab/`, dan tes browser saat mengubah alur antarmuka. [Nightly workflow](.github/workflows/nightly.yml) menjalankan uji peramban (termasuk MFA) dan volume ext4 terisolasi; uji lab WSL tambahan aktif bila variabel repositori `HERA_LAB_RUNNER=true` dan runner `hera-lab` tersedia. [Panduan operasional](deploy/OPERASI.md) menjelaskan beberapa uji yang memerlukan lab. Sertakan hasil dan bagian yang belum bisa diuji dalam pull request.

## Mengirim perubahan

1. Jelaskan masalah atau usulan pada issue jika cakupannya besar. Untuk keamanan, gunakan [jalur privat](SECURITY.md).
2. Buat branch, lakukan perubahan yang terfokus, dan tambahkan atau perbarui dokumentasi serta tes yang diperlukan.
3. Periksa bahwa diff tidak berisi kredensial, data pelanggan, data lab pribadi atau berkas hasil build yang tidak dimaksudkan. Bundle `ui/app.js` memang dilacak dan harus diperbarui saat UI berubah.
4. Buka pull request yang menjelaskan perubahan, cara mengujinya dan keterbatasannya. Sertakan screenshot data contoh jika tampilan berubah.

Dengan mengirim kontribusi untuk digabungkan, Anda menyatakan berhak menyerahkannya dan menerima ketentuan kontribusi di [Apache License 2.0](LICENSE). Dependensi dan materi pihak ketiga memiliki lisensi masing-masing; pertahankan pemberitahuan yang diwajibkan.
