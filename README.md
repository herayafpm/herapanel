# HeraPanel

[Rancangan](./RANCANGAN.md) · [Demo dashboard](./dashboard.html) · [Contoh dua akun dan tiga situs](./examples/sites.json)

CLI menyediakan pemeriksaan awal host dan simulasi isolasi. Dashboard React memakai API Axum dan SQLite untuk mengelola akun, paket dan situs. Belum ada pembuatan pengguna Linux, aktivasi layanan hosting, atau penegakan batas sumber daya di OS.

## Menjalankan panel lokal di workspace Windows

```powershell
.\target\debug\hera.exe init-demo
.\target\debug\hera.exe serve
```

Jalankan `init-demo` sekali dan simpan sandi acak yang dicetak di terminal pribadi. Untuk sesi berikutnya cukup jalankan `serve`. Buka [panel lokal](http://127.0.0.1:8787) dengan akun admin, studio (reseller), aksara, selaras atau bumi (pelanggan). Hentikan server dengan Ctrl+C. Gunakan direktori kerja yang sama agar database tetap berada di `data/hera.db`.

Panel ini untuk pengembangan lokal melalui HTTP loopback saja. Jangan publikasikan lewat proxy. Sesi berumur satu jam. Saat startup, akun demo versi sebelumnya otomatis mendapat paket awal. Situs awal adalah data contoh. Perubahan formulir disimpan permanen di SQLite. Prototipe lengkap di dashboard.html tetap terpisah.

## Alur pengelolaan

1. Admin membuat paket berisi jumlah slot situs dan alokasi disk dalam GB. Gunakan paket itu saat membuat akun pelanggan langsung atau reseller.
2. Reseller membuat paket sendiri dan akun pelanggan. Total slot dan disk yang dialokasikan ke pelanggan, termasuk yang ditangguhkan, tidak boleh melebihi paket induk. Alokasi disk belum mengukur isi disk aktual.
3. Admin, reseller atau pelanggan membuat situs pada akun pelanggan yang diizinkan. Gunakan nama domain tanpa protokol atau jalur. Hanya admin dapat memilih Native. Aplikasi dan isolasi adalah konfigurasi yang direncanakan. Belum ada pemeriksaan kepemilikan DNS, penerbitan TLS atau instalasi aplikasi.
4. Penangguhan akun mencabut sesi akun serta pelanggan turunannya. Penangguhan situs hanya mengubah status catatan. Hapus situs sebelum menghapus akun dan pindahkan pelanggan dari paket sebelum menghapus paket. Hapus paket milik reseller sebelum menghapus reseller.

API menerima sesi melalui cookie. GET `/api/me` mengirim ringkasan sesuai peran. POST `/api/manage` memakai JSON dengan field `action` dan header `X-Hera: 1`. Lihat [contoh uji API](tests/session.cjs) untuk operasi Plan, Account, Site, Pause, Suspend dan Delete. Setiap mutasi memeriksa ulang sesi, izin dan kuota dalam transaksi.

Untuk memperbarui bundle setelah mengubah React, jalankan `npm --prefix ui ci` lalu `npm --prefix ui run build` sebelum membangun Rust. Di workspace ini tersedia alternatif `node .tools/package/bin/npm-cli.js --prefix ui run build`. Bundle yang sudah dibuat disertakan di binary. Uji integrasi dengan `node tests/session.cjs` setelah build saat port 8787 kosong. Setel TEST_BROWSER=1 bila Playwright dan Chrome tersedia.

## Menjalankan dari source

Gunakan Rust stable dan Cargo dari direktori proyek. Linux memakai SQLite bundled dan memerlukan compiler C. Build Windows GNU di mesin ini memakai import library lokal `.tools/libsqlite3.a` untuk winsqlite3.dll serta binutils di bawah .tools. Toolchain portabel tersebut tidak disertakan dalam source.

```sh
cargo test --locked
cargo run --locked -- plan examples/sites.json
cargo run --locked -- doctor
```

Pada workspace Windows ini, versi debug juga dapat dijalankan langsung.

```powershell
.\target\debug\hera.exe plan .\examples\sites.json
```

Untuk membangun ulang dengan toolchain lokal di workspace ini, atur lingkungan sesi PowerShell.

```powershell
$env:CARGO_HOME = "$PWD\.tools\cargo"
$env:RUSTUP_HOME = "$PWD\.tools\rustup"
$env:Path = "$PWD\.tools\mingw64\bin;$env:CARGO_HOME\bin;$env:Path"
cargo test --locked
```

## Aturan simulasi

- Masukan merupakan konfigurasi operator tepercaya. ID akun dan situs memakai 1–12 huruf kecil ASCII atau angka. ID situs harus unik di dalam akun.
- Akses `internal` mengizinkan mode `native` atau `container`. Akses `managed` memerlukan Container. Akses `public` ditolak selama pilot.
- CPU 100% setara satu inti. Jumlah alokasi CPU dan RAM situs tidak boleh melebihi anggaran akun. RAM server harus mencakup reservasi sistem dan seluruh anggaran akun. Nilai 128 tugas per situs adalah usulan awal.
- Rencana yang valid menghasilkan JSON dengan `dry_run`. Kesalahan membatalkan seluruh keluaran dan mengembalikan kode 1. Nilai contoh 4096 MiB menyisakan 512 MiB di luar reservasi dan alokasi akun.

## Pemeriksaan host

`doctor` memeriksa Ubuntu 24.04 x86-64, systemd, pengendali cgroups v2 dan AppArmor. Status berkas Podman hanya informasi. Kode keluar 1 di Windows memang diharapkan. Pemeriksaan ini belum memvalidasi delegasi cgroup, jaringan, kuota disk, profil AppArmor per layanan, Quadlet, atau kesiapan Podman rootless.

Tahap berikutnya memerlukan VM Linux untuk menerapkan rencana dan membuktikan pemisahan volume, proses, jaringan dan kuota di kedua mode. Dashboard masih berdiri sendiri tanpa koneksi ke CLI.
