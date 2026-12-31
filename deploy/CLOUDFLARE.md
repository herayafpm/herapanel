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

Uji palsu di memori (`tests/agent-cloudflare.py`, dengan uji mutasi) dan dialog UI di Chromium dengan `/api/ops` palsu tetap berlaku.

**Cloudflare nyata (31 Desember 2026, panel2):** diuji dengan zona Cloudflare aktif milik operator dan subdomain situs `uji.<domain>` pada panel2 (1 vCPU/4 GB, OpenLiteSpeed) memakai alur panel/agen `dns_setup`, `dns`, `dns_list`, `dns_change`, `https`, dan hapus situs permanen.

- Koneksi memakai token API nyata dengan izin DNS:Edit; token disimpan di `/etc/hera/hp_panel_6.ini` root 0600 dan profil `hp_panel_6.json` 0600 tanpa token. Token tidak muncul di `/api/me`, hasil operasi, SQLite panel, atau jurnal. `Zone → Zone → Read` bersifat opsional.
- Record A situs terbit di Cloudflare (proxy nonaktif, komentar `hera:hp_panel_6`), jawaban resolver publik (DoH) cocok dengan IPv4 panel2, penerbitan ulang idempoten, dan record yang bertentangan tidak ditimpa.
- Editor record dapat menambah, mengubah, dan menghapus TXT milik HeraPanel. Nama di luar domain, IP privat, CNAME berdampingan, dan TXT berproxy ditolak. Record asing tanpa komentar `hera:hp_panel_6` tetap hanya-baca dan tidak dapat diubah atau dihapus dari panel.
- HTTPS otomatis Let's Encrypt via DNS-01 berhasil: sertifikat diterbitkan untuk domain uji, `fullchain.pem`/`privkey.pem` mode 0640 root:hera-nginx, listener lokal 18443 menjawab HTTP 200 dengan verifikasi klien; percobaan ulang mempertahankan sertifikat yang sama.
- Mode proxy Cloudflare diuji: reconnect dengan proxy aktif, record A diubah lewat editor menjadi proxied, publikasi ulang idempoten, dan HTTPS tetap. DoH publik mengembalikan IP Cloudflare, bukan IP panel2. Akses HTTP melalui proxy belum diuji karena origin publik/panel sengaja tidak dibuka.
- Hapus situs permanen menghapus record bertanda `hera:hp_panel_6` di Cloudflare, kredensial `.ini`/`.json`, situs, dan akun; zona kembali kosong. Ditemukan sisa lineage Certbot (`/etc/letsencrypt/live|archive|renewal`) yang tidak ikut terhapus; `lab/sitepurge.py` kini membersihkannya dan `tests/site-purge.py` menguji pembersihan itu.
- Catatan host: rute IPv6 panel2 tidak berfungsi dan permintaan API Cloudflare sempat menggantung di SYN-SENT; `/etc/gai.conf` diberi `precedence ::ffff:0:0/96 100` agar IPv4 diutamakan sebelum pengujian berhasil.
- Delegasi subdomain: API Cloudflare juga menerima record NS `pdns.<domain>` ke `ns1`/`ns2.<domain>` dan record A nameserver; delegasi PowerDNS publik diuji 31 Desember 2026 (lihat SERVER-UJI.md). Record email A/SPF/DKIM/DMARC untuk `mail.<domain>` juga diterbitkan lewat API pada pengujian yang sama. Setelah pengujian selesai (31 Desember 2026), record delegasi PowerDNS (A `ns1`/`ns2` dan NS `pdns`) dihapus lagi; record email tetap.

**Batasan:** belum diuji beban/rate limit Cloudflare nyata, token tanpa izin Zone:Read di API nyata, pengalihan HTTP publik, pemulihan IP pengunjung asli di balik proxy, atau penerapan di VPS utama.
