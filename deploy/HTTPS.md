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

## Sertifikat

- Bila `/etc/hera-gate/tls/server.crt` dan `server.key` sudah ada (misalnya sertifikat Anda sendiri), skrip memakainya apa adanya.
- Bila belum, skrip membuat CA pilot (RSA 3072, 10 tahun) dan sertifikat server (397 hari). Percayai `/etc/hera-gate/tls/ca.crt` di peramban. Perpanjangan tidak otomatis: hapus `server.crt` dan jalankan ulang, atau tukar file sendiri lalu `systemctl reload hera-gate`. Tidak ada ACME untuk panel.

## Yang berubah di panel

Dengan `HERA_HTTPS=1` panel menolak bind non-loopback. Permintaan dianggap lewat HTTPS hanya bila peer-nya loopback dan `X-Forwarded-Proto: https`. Gerbang selalu menimpa header itu. Untuk permintaan seperti itu cookie sesi diberi `Secure` dan HSTS dikirim (bila diaktifkan). Semua respons memakai `X-Content-Type-Options: nosniff` dan `Referrer-Policy: no-referrer`. Proses lokal lain di mesin yang sama dapat memalsukan header itu, tetapi proses lokal sudah dipercaya sampai loopback.

`HERA_ALLOW_REMOTE` tetap ada untuk HTTP polos dan tidak bisa dipakai bersama `HERA_HTTPS`.

## Status uji

- CI: parsing konfigurasi, tabel kebenaran `via_https`, dan `tests/https.cjs` (biner panel asli di belakang proxy TLS Node yang meniru gerbang: cookie `Secure`, HSTS, header, Host dan CSRF tetap berlaku, akses langsung tanpa `Secure`).
- Pembuatan sertifikat pilot: perintah `openssl` pemasang dijalankan terpisah dan sertifikat lolos `openssl verify` dengan SAN yang benar.
- **Belum diuji**: Nginx asli, `nginx -t` atas konfigurasi ini, unit systemd, skrip pemasang utuh, dan peramban sungguhan. Itu menunggu lab WSL.
