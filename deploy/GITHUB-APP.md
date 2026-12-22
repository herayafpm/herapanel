# Menghubungkan GitHub dari panel

Fitur ini untuk admin pada panel Linux dengan agen provisioning aktif. Panel menggunakan GitHub App dan device flow untuk membaca daftar repositori yang diizinkan, lalu membuat atau memperbarui mirror Git lokal situs. Koneksi ini belum diuji dengan GitHub App dan akun GitHub sungguhan.

## Daftarkan aplikasi

1. Di GitHub buka **Settings → Developer settings → GitHub Apps → New GitHub App**. Ikuti [panduan GitHub](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/registering-a-github-app).
2. Pilih nama unik dan isi Homepage URL, misalnya URL repositori proyek. Aktifkan **Enable Device Flow** dan biarkan **Expire user authorization tokens** aktif jika opsi tersebut tersedia. Callback URL tidak digunakan oleh alur ini.
3. Nonaktifkan **Webhook Active**. Pada **Repository permissions**, pilih **Contents: Read-only**; Metadata bersifat read-only. Jangan berikan izin tulis. Pilih **Only on this account** jika aplikasi hanya akan digunakan pada akun itu, lalu buat aplikasi.
4. Catat **Client ID** dan slug aplikasi (bagian terakhir alamat `github.com/apps/<slug>`). Client ID bukan client secret. Tidak perlu membuat atau mengirim client secret maupun private key untuk alur ini.
5. Instal aplikasi pada akun yang sesuai dan pilih hanya repositori yang hendak digunakan. Memasang aplikasi memberi izin baca ke repositori yang dipilih; tindakan ini tidak mengubah isi repositori.

## Konfigurasi panel

Setelah versi panel dan agen yang memuat fitur ini dipasang, tambahkan drop-in systemd pada server, misalnya dengan `sudo systemctl edit hera-panel`:

```ini
[Service]
Environment=HERA_GITHUB_CLIENT_ID=ISI_CLIENT_ID
Environment=HERA_GITHUB_APP_SLUG=ISI_SLUG
```

Ganti kedua nilai dengan milik aplikasi, simpan, kemudian jalankan `sudo systemctl restart hera-panel` saat tidak ada pekerjaan yang memerlukan panel. Restart memutus sesi GitHub sementara. Instruksi ini belum memasang versi baru pada VPS; gunakan prosedur pembaruan yang sesuai setelah siap.

## Gunakan

1. Masuk sebagai admin dan buka situs yang sudah siap, lalu **Kelola → Git → Hubungkan akun GitHub**. Git ditampilkan sebagai halaman kerja situs.
2. Buka tautan GitHub yang ditampilkan dan masukkan kode dari panel. Kembali ke panel setelah menyetujui akses.
3. Pilih akses repositori pada GitHub bila belum terpasang, kemudian **Muat repositori**, pilih repositori, dan hubungkan. Panel membuat mirror lokal. Jika situs sudah memiliki mirror dengan origin berbeda, panel menolak menggantinya.
4. Tinjau commit dan terbitkan lewat kontrol Git panel. Untuk mengambil perubahan berikutnya, hubungkan kembali jika sesi berakhir, lalu pilih **Perbarui mirror**.

Koneksi ini tidak mengaktifkan deploy otomatis. Webhook lama membutuhkan pengaturan terpisah dan cara `git fetch` yang sudah dikonfigurasi pada server; token sementara dari fitur ini tidak disimpan untuk webhook. Lihat [WEBHOOK.md](WEBHOOK.md).

## Batas dan penyimpanan

- Token akses hanya disimpan dalam memori proses panel hingga maksimum satu jam dan tidak dimasukkan ke database. Putuskan sesi menghapusnya dari panel, tetapi tidak mencabut otorisasi aplikasi di GitHub. Panel tidak menyimpan refresh token. Git menggunakan header sementara melalui lingkungan proses; root dan pengguna sistem `hera-git` dapat mengakses lingkungan proses tersebut.
- Isi repositori, termasuk repositori privat, disalin ke mirror lokal di server. Akses GitHub App hanya dapat membaca repositori yang diizinkan baik untuk pengguna maupun aplikasi.
- Panel menolak repositori yang ukuran metadatanya menurut GitHub melebihi 256 MiB. Angka tersebut bukan batas ruang disk total saat clone; sediakan ruang server yang cukup. Operasi clone juga memiliki batas waktu dan ukuran per berkas.
- Pengujian lokal memakai layanan tiruan dan repositori Git lokal. Autentikasi, daftar repositori, dan clone melalui GitHub asli masih perlu diuji setelah aplikasi didaftarkan.
