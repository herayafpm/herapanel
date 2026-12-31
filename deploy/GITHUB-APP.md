# Menghubungkan GitHub dari panel

Fitur ini untuk akun hosting pada panel Linux dengan agen provisioning aktif. Setiap akun memiliki GitHub App dan koneksi GitHub sendiri; situs di dalam akun memakai repositori dari koneksi akun tersebut. Koneksi ini belum diuji dengan GitHub App dan akun GitHub sungguhan.

## Struktur panel pelanggan

1. Admin membuka **Akun hosting**, lalu klik **Buka panel pelanggan** pada akun yang dituju. Panel pelanggan terbuka di tab baru sebagai sesi pelanggan sekali pakai (login-as), tanpa mengubah sesi admin di tab asal; tombol **Kembali ke panel utama** menutup sesi tersebut. Pelanggan juga dapat masuk langsung dengan akunnya dan melihat panel yang sama.
2. Panel pelanggan memiliki bagian **Ringkasan akun**, **Situs web**, **GitHub**, **Database**, **Email internal**, **Backup**, **Paket & kuota**, dan **Pengguna**.
3. **GitHub** hanya dikelola oleh pemilik akun (termasuk admin yang membuka panel pelanggan) dan admin. Reseller hanya dapat membuka panel pelanggan untuk akun anak.
4. Untuk situs, buka **Situs web → Kelola situs → Git**. Halaman ini hanya memilih repositori dari koneksi GitHub akun; pengaturan GitHub App dan koneksi GitHub tidak berada di halaman situs.

## Buat GitHub App untuk akun

1. Di panel pelanggan akun tersebut, buka bagian **GitHub**.
2. Klik **Buat GitHub App otomatis**. Panel mengirim manifest berisi nama `HeraPanel <nama akun>`, izin **Contents read-only** dan **Metadata read-only**, tanpa webhook, lalu mengarahkan peramban ke GitHub.
3. Di GitHub klik **Create GitHub App** (nama dapat diubah bila sudah dipakai). GitHub kembali ke panel; panel menukar kode sementara dan menyimpan **Client ID** serta **App slug** untuk akun tersebut. Client secret, private key, dan webhook secret dari respons GitHub tidak disimpan.
4. Karena manifest GitHub belum dapat mengaktifkan Device Flow, lakukan sekali langkah manual: buka tautan **Buka pengaturan aplikasi di GitHub** yang ditampilkan panel, aktifkan **Enable Device Flow** (biarkan **Expire user authorization tokens** aktif), lalu simpan.
5. Kembali ke panel dan klik **Hubungkan akun GitHub**. Instal aplikasi pada akun GitHub yang sesuai dan pilih hanya repositori yang hendak digunakan.

Alternatif manual: isi **Client ID** dan **App slug** dari GitHub App milik akun, lalu klik **Simpan pengaturan GitHub**. Tombol **Buat manual di GitHub** membuka formulir pendaftaran GitHub. Alur manifest memerlukan panel yang dapat dijangkau GitHub lewat URL HTTPS publik, misalnya `https://panel.heraya.my.id:8443`.

## Token dan penyimpanan

- Token akses GitHub per akun disimpan di tabel `account_github_connections` pada database panel dalam bentuk terenkripsi **ChaCha20-Poly1305** dengan AAD nomor akun. Kunci enkripsi 32 byte dibuat otomatis di `HERA_DATA/github.key` (mode `0600`, milik pengguna layanan panel) dan tidak pernah dimasukkan ke database atau respons API.
- Token tidak pernah dikembalikan ke browser, ditulis ke log, atau disimpan di konfigurasi Git. Token memiliki masa berlaku dari GitHub (maksimum 8 jam); setelah kedaluwarsa, panel menampilkan status terputus dan pemilik akun perlu menghubungkan ulang.
- Kunci enkripsi dan database berada di `/var/lib/hera-panel/data` dan ikut tercadang dalam snapshot state panel. Jika kunci hilang, token lama tidak dapat dibaca dan pengguna harus menghubungkan ulang akun GitHub.
- Pengaturan GitHub App per akun disimpan di tabel `account_github_settings`; menghapus pengaturan atau mengganti App juga menghapus token koneksi akun tersebut.
- Sesi device flow dan state manifest hanya disimpan di memori panel, terikat sesi admin/pemilik dan akun, sekali pakai, serta kedaluwarsa otomatis (state manifest 15 menit).

## Batasan

- Koneksi GitHub dan pengaturan App hanya dapat dikelola oleh **pemilik akun** (pengguna dengan ID sama dengan ID akun) atau **admin**.
- Daftar repositori diambil langsung dari GitHub saat diminta; panel tidak menyimpan daftar repositori. Repositori yang dipilih untuk situs harus dimiliki akun GitHub yang terhubung dan diizinkan untuk instalasi GitHub App akun tersebut.
- Panel menolak repositori yang ukuran metadatanya menurut GitHub melebihi 256 MiB. Angka tersebut bukan batas ruang disk total saat clone; sediakan ruang server yang cukup. Operasi clone juga memiliki batas waktu dan ukuran per berkas.
- Koneksi ini tidak mengaktifkan deploy otomatis. Webhook lama membutuhkan pengaturan terpisah dan cara `git fetch` yang sudah dikonfigurasi pada server; token sementara dari fitur ini tidak dipakai webhook. Lihat [WEBHOOK.md](WEBHOOK.md).
- Pengujian lokal memakai layanan tiruan dan repositori Git lokal; pembuatan aplikasi dan otorisasi melalui GitHub asli tetap perlu diuji oleh pemilik akun.
