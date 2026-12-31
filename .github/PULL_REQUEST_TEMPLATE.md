## Ringkasan

Jelaskan masalah yang diselesaikan dan pendekatan yang dipakai.

## Pemeriksaan

- [ ] Perubahan terfokus dan tidak memuat kredensial, data pelanggan, data lab pribadi, atau berkas build yang tidak relevan.
- [ ] `cargo fmt --check`, `cargo clippy --locked --all-targets -- -D warnings`, dan `cargo test --locked` lulus (atau dijelaskan bila tidak berlaku).
- [ ] `npm --prefix ui run check` dan `npm --prefix ui run build` lulus bila UI berubah; bundle `ui/app.js`/`ui/assets` ikut diperbarui.
- [ ] Tes relevan di `tests/` dijalankan dan hasilnya dicantumkan.
- [ ] Dokumentasi diperbarui bila perilaku operator, keamanan, atau batasan berubah.
- [ ] Screenshot (bila ada) memakai data contoh.

## Hasil uji dan batasan

Sertakan perintah yang dijalankan, hasilnya, dan bagian yang belum bisa diuji. Untuk perubahan terkait layanan root atau integrasi eksternal, jelaskan lingkungan uji dan aset yang belum tersedia.
