# Deploy otomatis dari GitHub

Koneksi akun sementara pada [GitHub App](GITHUB-APP.md) tidak menyimpan kredensial untuk pengambilan otomatis. Webhook berikut tetap memerlukan mirror dan akses `git fetch` yang telah dikonfigurasi terpisah.

Push ke cabang yang dipilih menerbitkan commit terbarunya ke situs. Fitur ini opt-in per situs dan hanya dapat diatur admin (tab **Git** pada dialog Kelola, bagian "Deploy otomatis dari GitHub"). Syaratnya mirror Git situs sudah dihubungkan di WSL seperti untuk penerbitan manual.

## Alur

1. GitHub mengirim `POST /hook/<id situs>` ke panel. Rute ini tidak memakai sesi dan header `X-Hera`. Yang melindunginya adalah tanda tangan HMAC-SHA256 (`X-Hub-Signature-256`) dengan rahasia per situs, ditambah pemeriksaan Host seperti rute lain.
2. Panel memeriksa: rahasia, `Content-Type: application/json`, ID pengiriman (duplikat diabaikan, disimpan 7 hari), event `push`, cabang yang dipilih, push bukan penghapusan cabang, dan `repository.full_name` sama dengan pengaturan. Event lain (`ping`, pull request, fork) diakui dan diabaikan. Yang lolos hanya diantrekan (`hook_pending`, satu per situs). Push yang lebih baru menggantikan yang belum mulai.
3. Agen memeriksa ulang saat akan bekerja: webhook masih aktif dengan rahasia dan cabang yang sama, situs `ready`, tidak dihentikan atau dihapus, tidak sedang restore dan tidak ada operasi lain. Jika situs sibuk, antrean menunggu sampai 24 jam, lalu dibuang.
4. Agen mengambil cabang lalu menerbitkan **head cabang saat itu**, bukan commit yang disebut event. Event yang terlambat tidak pernah menurunkan situs ke commit lama.
5. Setelah rilis aktif, rute dimuat ulang dan situs diperiksa lewat `127.0.0.1:18788`. Jika gagal, penunjuk rilis dikembalikan ke versi sebelumnya (kode `siteops.publish` yang sama dengan penerbitan manual).
6. Hasil (Diterbitkan, Tidak berubah, Gagal, Dilewati, Ditolak, Digantikan, Dibatalkan) tercatat, 20 terakhir per situs, dan tampil di dialog.

## Mengatur di GitHub

1. Dialog Kelola › Git: isi repositori (`pemilik/nama`) dan cabang, centang aktifkan, Simpan. Rahasia tampil **sekali**. Salin saat itu juga. "Putar rahasia" membuat yang baru dan membatalkan antrean.
2. GitHub › Settings › Webhooks: Payload URL `https://<nama panel>/hook/<id>`, Content type `application/json`, Secret dari langkah 1, event **Just the push event**.
3. `HERA_HOSTS` harus memuat nama dan port yang dipakai GitHub (lihat [HTTPS.md](HTTPS.md)). Gerbang Nginx harus meneruskan `Host` apa adanya, dan sudah demikian.

## Keamanan dan batas

- Rahasia disimpan apa adanya di database panel karena verifikasi HMAC memerlukan kuncinya. Database itu hanya dapat dibaca pengguna `hera-panel`. Siapa pun yang dapat membaca database sudah mengendalikan panel.
- Siapa pun yang memegang rahasia dapat memicu deploy cabang itu, dan siapa pun yang dapat mendorong ke cabang itu menerbitkan kode produksi. Lindungi cabang di GitHub.
- Tanda tangan salah, situs tidak dikenal, dan webhook mati semuanya dijawab sama (401). Lebih dari 20 tanda tangan salah per menit untuk satu situs menghentikan jawaban sementara (429). Maksimal 30 pengiriman sah per menit per situs dan isi paling besar 1 MiB. Push yang payload-nya lebih besar ditolak (413). Kirim ulang dari GitHub bila perlu.
- Panel tidak perlu dibuka ke internet seluruhnya. Untuk GitHub cukup teruskan jalur `/hook/` dari gerbang publik ke panel dan tolak sisanya. Contoh, pada gerbang yang menerima dari internet:

  ```
  location /hook/ { proxy_pass http://127.0.0.1:8787; proxy_set_header Host $http_host; proxy_set_header X-Forwarded-Proto https; }
  location / { return 404; }
  ```

  Konfigurasi ini sudah diuji dengan Nginx 1.24.0 asli di panel2 28 Desember 2026 (lihat Status uji); di host produksi sesuaikan nama/port publik dan firewall.
- Hanya GitHub. GitLab dan Bitbucket memakai tanda tangan dan bentuk payload berbeda dan belum didukung.

## Status uji

- CI: `tests/hooks.cjs` (biner panel asli: tanda tangan benar dan salah, filter event, cabang, repositori, duplikat, payload rusak dan besar, batas laju, rotasi, API admin), vektor uji HMAC RFC 4231 di unit test Rust, dan `tests/agent-hooks.py` (kapan push boleh jalan, yang diterbitkan adalah head, kegagalan, perubahan pengaturan di tengah jalan, serta `siteops.publish` asli dengan Git palsu: rilis yang gagal diperiksa dipulihkan).
- **Diuji 28 Desember 2026 (panel2, OLS):** mirror Git bare nyata `/var/lib/hera-git/hp_panel_5` dengan `origin` HTTPS lokal, berkas penanda `/etc/hera/hp_panel_5.fetch`, CA sementara untuk `git fetch` sebagai `hera-git` (3 permintaan fetch ke server `git-http-backend` lokal), build rilis `git archive` nyata, dan agen hidup memproses webhook: commit `89648cd2...` diterbitkan (`hook_runs` = `deployed`/`Diterbitkan.`, release `89648cd2...-61aadbfe68`) dan situs 5 langsung menyajikan penanda baru `stgols-webhook-v3`; route reload OLS terverifikasi dan staging tetap 200. Contoh konfigurasi gerbang Nginx `/hook/` diuji dengan Nginx 1.24.0 asli di port terpisah (`nginx -t` sukses): `/` dan `/api/me` 404, Host asing 403, POST `/hook/5` bertanda tangan lewat proxy diterima 202 dan diteruskan ke panel. Setelah uji konfigurasi/CA sementara dibersihkan. **Belum diuji**: GitHub asli (payload & pengiriman dari GitHub), push melalui HTTPS/domain publik dengan firewall nyata, serta GitLab/Bitbucket (tidak didukung).
