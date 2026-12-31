# HTTPS untuk panel

Panel tetap melayani HTTP di loopback (`127.0.0.1:8787`). Gerbang Nginx terpisah (`hera-gate`) mengakhiri TLS dan meneruskan ke panel. Cara ini sama dengan webmail internal.

## Pasang

Jalankan sebagai root dari akar repo, setelah `deploy/install-wsl.sh`:

```bash
HERA_GATE_LISTEN=127.0.0.1:8443 HERA_GATE_NAMES=localhost,127.0.0.1 deploy/install-gate-wsl.sh
```

- `HERA_GATE_LISTEN`: alamat dan port gerbang (bawaan `127.0.0.1:8443`). Alamat non-loopback membuka panel ke jaringan lewat TLS. Itu keputusan Anda, dan panel tetap tidak boleh ke internet.
- `HERA_GATE_NAMES`: nama atau IP yang diketik pengguna di peramban. Dipakai sebagai SAN sertifikat dan `HERA_HOSTS` panel (dengan port gerbang).
- `HERA_HSTS_SECONDS`: bawaan 0. Naikkan hanya setelah HTTPS terbukti stabil.

Skrip menulis `/etc/hera-gate/nginx.conf`, unit `hera-gate`, dan drop-in `/etc/systemd/system/hera-panel.service.d/https.conf` (`HERA_HTTPS=1`, `HERA_HOSTS`), lalu menjalankan `nginx -t` dan memulai ulang panel dan gerbang.

**Instans VPS utama (31 Desember 2026):** gateway dipasang manual dengan `listen 0.0.0.0:8443 ssl` karena port publik 80/443 tidak dapat dijangkau dari luar pada jaringan penyedia (TCP timeout), sedangkan 8443 terbuka. DNS Cloudflare `panel.heraya.my.id` A ke VPS utama (DNS only); sertifikat Let's Encrypt diterbitkan lewat DNS-01, disalin ke `/etc/hera-gate/tls/server.crt|server.key`, dan hook `/etc/letsencrypt/renewal-hooks/deploy/hera-gate.sh` menyalin ulang serta reload `hera-gate` saat renewal. Drop-in panel berisi `HERA_HTTPS=1`, `HERA_HOSTS=panel.heraya.my.id:8443`, `HERA_HSTS_SECONDS=86400`; panel tetap loopback `127.0.0.1:8787`. Verifikasi: `https://panel.heraya.my.id:8443/` HTTP 200 dengan TLS valid dari Windows dan panel2; login admin menghasilkan cookie `Secure`/`HttpOnly`, HSTS `max-age=86400`, `/api/me` 200, `/api/github` status 200, lalu logout 204. Tetap disarankan mengaktifkan MFA admin dan meninjau audit independen sebelum produksi.

## Sertifikat

- Bila `/etc/hera-gate/tls/server.crt` dan `server.key` sudah ada (misalnya sertifikat Anda sendiri), skrip memakainya apa adanya.
- Bila belum, skrip membuat CA pilot (RSA 3072, 10 tahun) dan sertifikat server (397 hari). Percayai `/etc/hera-gate/tls/ca.crt` di peramban. Perpanjangan tidak otomatis: hapus `server.crt` dan jalankan ulang, atau tukar file sendiri lalu `systemctl reload hera-gate`. Tidak ada ACME untuk panel.

## Yang berubah di panel

Dengan `HERA_HTTPS=1` panel menolak bind non-loopback. Permintaan dianggap lewat HTTPS hanya bila peer-nya loopback dan `X-Forwarded-Proto: https`. Gerbang selalu menimpa header itu. Untuk permintaan seperti itu cookie sesi diberi `Secure` dan HSTS dikirim (bila diaktifkan). Semua respons memakai `X-Content-Type-Options: nosniff` dan `Referrer-Policy: no-referrer`. Proses lokal lain di mesin yang sama dapat memalsukan header itu, tetapi proses lokal sudah dipercaya sampai loopback.

`HERA_ALLOW_REMOTE` tetap ada untuk HTTP polos dan tidak bisa dipakai bersama `HERA_HTTPS`.

## Status uji

- CI: parsing konfigurasi, tabel kebenaran `via_https`, dan `tests/https.cjs` (biner panel asli di belakang proxy TLS Node yang meniru gerbang: cookie `Secure`, HSTS, header, Host dan CSRF tetap berlaku, akses langsung tanpa `Secure`).
- Pembuatan sertifikat pilot: perintah `openssl` pemasang dijalankan terpisah dan sertifikat lolos `openssl verify` dengan SAN yang benar.
- **Diuji 28 Desember 2026 (panel2, VPS Ubuntu 24.04.5):** `deploy/install-gate-wsl.sh` dijalankan utuh dengan `HERA_GATE_LISTEN=127.0.0.1:18448`, `HERA_GATE_NAMES=localhost,127.0.0.1,hera.test`, `HERA_HSTS_SECONDS=3600`. Hasil: sertifikat pilot CA/server dibuat dan lolos `openssl verify` (SAN `DNS:localhost`, `DNS:hera.test`, `IP:127.0.0.1`), `/etc/hera-gate/nginx.conf` lolos `nginx -t` dengan Nginx 1.24.0 asli, unit `hera-gate.service` dan drop-in `hera-panel.service.d/https.conf` aktif. Login lewat HTTPS 204 dengan cookie `Secure`/`HttpOnly`/`SameSite=Strict`, HSTS `max-age=3600`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, CSP `frame-ancestors 'none'`; `/api/me` 200; Host asing ditolak 403; HTTP polos ke port TLS ditolak 400; HTTP loopback langsung tetap tanpa `Secure`/HSTS. Chrome Windows 159.0.8154.113 nyata (lewat tunnel SSH) membuka `https://localhost:18448/`, `isSecureContext=true`, login admin, `/api/me` 200, cookie `hera` `Secure`+`HttpOnly`, reload dan tab Monitoring tampil tanpa error halaman. Rantai sertifikat diverifikasi terpisah dengan CA pilot; konteks Playwright memakai `ignoreHTTPSErrors` karena CA pilot tidak diimpor ke profil Chrome. Setelah uji, gerbang, drop-in, user, dan direktori `/etc/hera-gate` dibersihkan dan panel kembali melayani HTTP loopback.
- **Belum diuji**: eksposur non-loopback ke jaringan publik, pembaruan sertifikat otomatis, dan pemakaian domain publik/ACME untuk panel.
