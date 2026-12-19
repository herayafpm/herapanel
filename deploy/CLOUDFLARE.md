# DNS Cloudflare dari panel

Admin menghubungkan situs ke zona Cloudflare dari **Kelola → DNS & HTTPS**, tanpa membuat berkas di server.

## Menghubungkan
Isi ID zona, IPv4 publik server, email ACME, dan token API (izin `Zone → DNS → Edit` untuk zona itu saja; `Zone → Zone → Read`
boleh ditambahkan agar nama zona ikut dicocokkan). Agen memeriksa token dengan membaca record zona, menyimpan token di
`/etc/hera/hp_panel_ID.ini` (root, 0600) dan pengaturan di `hp_panel_ID.json`. Token tidak pernah dikembalikan ke browser,
tidak ada di hasil operasi, log, atau pesan galat. Token berada di antrean operasi SQLite hanya sampai agen mengambilnya
(isi antrean dikosongkan saat pekerjaan dimulai atau sesi dicabut). Situs dengan profil PowerDNS atau manual tidak
diganti diam-diam.

## Record
- **Terbitkan record A** dan **HTTPS otomatis** (DNS-01) bekerja seperti sebelumnya. Record A kini diberi komentar
  `hera:hp_panel_ID` dan mengikuti pilihan proxy.
- **Editor record** mengelola A, AAAA, CNAME, TXT, dan MX untuk domain situs dan subdomainnya saja.
- Hanya record bertanda `hera:hp_panel_ID` yang bisa diubah atau dihapus. Record lain, termasuk MX, SPF, DKIM, DMARC dan
  record situs lain, hanya tampil dan tidak disentuh. Agen memutuskan itu dari data Cloudflare, bukan dari permintaan browser.
- Penolakan sebelum menulis: nama di luar domain situs, wildcard, IP non-publik, CNAME berdampingan dengan record lain,
  duplikat, MX atau TXT yang diproxy, TTL di luar 1 atau 60–86400. Setiap tulis didahului pemeriksaan ulang sesi admin
  dan diikuti pembacaan ulang daftar.
- **Proxy Cloudflare** (awan oranye) opsional untuk A, AAAA, dan CNAME. Dengan proxy, server melihat alamat Cloudflare
  sebagai klien dan pemeriksaan jawaban publik dilewati (API menjadi sumber kebenaran). Nginx belum memulihkan IP pengunjung asli.

## Hapus situs dan memutus
Hapus situs permanen menghapus record bertanda situs itu lalu semua kredensial DNS situs (`.json`, `.ini`, `.key`). Bila Cloudflare
tidak dapat dihubungi, kredensial tetap dihapus dan jurnal agen mencatat `dns cleanup FAILED`; record sisa harus dihapus manual di
Cloudflare. **Putuskan Cloudflare** hanya menghapus token dan profil; record DNS tidak diubah.

## Status uji
Diuji dengan Cloudflare palsu di memori yang memeriksa bearer token (`tests/agent-cloudflare.py`, dengan uji mutasi) dan dialog di
Chromium dengan `/api/ops` palsu. Belum diuji dengan Cloudflare nyata: format balasan sebenarnya (misalnya isi TXT, filter
`name.endswith`, kolom `comment` pada paket gratis), batas laju, token dengan izin terbatas, dan penerbitan ACME dengan proxy.
