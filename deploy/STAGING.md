# Staging per situs

**Catatan publikasi:** alamat IP publik, hostname penyedia, PTR, dan fingerprint host key di dokumen ini telah disensor dengan placeholder atau alamat dokumentasi (TEST-NET); hasil dan angka pengujian tidak diubah.

Admin dapat membuat satu situs staging untuk setiap situs produksi (tab Git).

## Cara kerja
- Staging adalah situs biasa (domain, deployment, database, dan volume sendiri) yang dihubungkan lewat tabel `stagings`. Ia memakai slot dan alokasi disk pemilik situs produksi. Domain bawaannya `staging.<domain>`.
- Staging mulai kosong; data produksi tidak disalin.
- Satu staging per situs produksi. Situs produksi tidak bisa dihapus selama stagingnya ada.
- Staging dilindungi Basic Auth (pengguna `staging`) dan header `X-Robots-Tag: noindex, nofollow`. Kata sandi 32 heksadesimal ditampilkan sekali; panel hanya menyimpannya sampai agen membuat hash `openssl passwd -6` di `/var/lib/hera-agent/<situs>.htpasswd`, lalu kolomnya dikosongkan. Jika berkas htpasswd hilang, Nginx menjawab 403 (gagal tertutup).
- Pemeriksaan agen dan monitoring melewati Basic Auth dengan header rahasia `X-Hera-Probe` (`/var/lib/hera-agent/probe.key`). Header itu dikosongkan sebelum sampai ke PHP.

## Promosi
Tombol "Promosikan ke produksi" membuat produksi menerbitkan commit yang sedang aktif di staging, dari mirror Git produksi sendiri. Commit selalu diambil dari staging, bukan dari permintaan, dan harus leluhur dari kepala cabang produksi; jika tidak, promosi ditolak ("Gabungkan dulu."). Kegagalan pemeriksaan rute mengembalikan rilis sebelumnya (perilaku `publish`).

## Status uji
Diuji: `tests/staging.cjs` (panel asli), `tests/agent-staging.py` (teks Nginx, htpasswd, header probe, promosi dengan Git palsu), dengan uji mutasi; `tests/agent-ols.py`, `tests/wsl-ols-staging.py`, dan `tests/wsl-ols-staging-php.py` menguji render OLS serta OpenLiteSpeed asli di Docker untuk staging: tanpa/salah kredensial → 401 `Basic realm="Staging"`, header `X-Hera-Probe` tidak membuka login, kredensial benar lolos ke gateway (503 tanpa PHP-FPM) dan ke PHP-FPM situs nyata (200, JSON PHP, `X-Robots-Tag: noindex, nofollow`), listener probe `127.0.0.1:18789` tanpa login/rahasia, dan staging tertutup tanpa htpasswd → 403. Berbeda dengan Nginx, OLS tidak mengirim/memakai header rahasia di listener publik (probe lewat listener terpisah), sehingga `X-Hera-Probe` dari klien terautentikasi tetap menjadi header biasa.
Staging OLS end-to-end pada instalasi VPS penuh dengan situs Native + PHP-FPM + login Basic auth sudah diuji di panel2 27 Desember 2026 (tanpa login 401 + `WWW-Authenticate: Basic realm="Staging"`, kredensial benar 200, probe 18789 200, `X-Robots-Tag: noindex, nofollow`).

**Promosi Git dan restore staging aktif (28 Desember 2026, panel2 OLS):** dengan dua bare mirror lokal nyata (`/var/lib/hera-git/hp_panel_5` dan `hp_panel_6`; situs 6 = `staging.hera.203.0.113.10.nip.io` untuk situs 5), commit `fbafe0e9...` diterbitkan sebagai v1 produksi lewat `/api/ops` `publish`; commit anak `724cf9fe...` (v2) diterbitkan di staging lalu dipromosikan lewat `/api/ops` `promote`. Hasil: staging tanpa kredensial 401 `Basic realm="Staging"`, kredensial salah/header `X-Hera-Probe: fake` 401, kredensial benar 200 dengan penanda v2 + `X-Robots-Tag: noindex, nofollow`, probe 18789 200 tanpa login; promosi menerbitkan commit staging (`724cf9fe...-05e42d7998`) ke produksi dan situs 5 menyajikan v2 (`/release.txt` = `stgols-v2`). Snapshot state `b810174feb35c8d78dc4361bacb84055a6615fcb7b5b18b65fdcbaa1ea07b46a` dibuat lalu panel2 dikembalikan ke base `ad181...` (tanpa staging/mirror); restore snapshot tersebut ke target OLS mengembalikan situs 3/4/5/6 siap, htpasswd staging, mirror Git dan release pointer; produksi tetap menyajikan commit hasil promosi dan staging kembali 401/200 + probe 200 dengan kredensial lama (`STAGING_OLS_PROMOTE_OK`, `STAGING_OLS_RESTORE_OK`). Sumber Git publik/GitHub tetap memerlukan uji eksternal terpisah.
