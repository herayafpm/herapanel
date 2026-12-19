# Module Manager

Katalog modul HeraPanel (`lab/modules.json`), perencana, dan pemasang dalam satu program: `lab/modules.py`.
Dashboard (menu **Module Manager**, hanya admin, mode WSL) hanya **merencanakan**. Perubahan nyata dijalankan admin di
server dengan perintah yang ditampilkan dashboard.

## Profil

| Profil | Dipasang | Opsional |
| --- | --- | --- |
| Minimal | modul wajib saja | MariaDB, Git, WordPress, Laravel |
| Web Hosting | Minimal + MariaDB, Git, WordPress, Laravel | Mail, Roundcube, PowerDNS, Reseller |
| Full Hosting | Web Hosting + Mail, Roundcube, PowerDNS, Reseller | — |

Modul wajib (Core, Nginx, PHP, Isolasi, Backup, Monitoring) tidak bisa dinonaktifkan. Memilih profil menambah
modulnya tanpa mencopot modul lain yang sudah ada.

## Aturan rencana

- Dependensi dipasang lebih dulu dan diberi alasan ("dependensi X").
- Modul yang `available: false` ditahan beserta alasannya; modul `experimental` (OpenLiteSpeed) boleh direncanakan tetapi membawa peringatan.
- Web server dipilih dengan `--web-server nginx|openlitespeed` saat instalasi baru ([OPENLITESPEED.md](OPENLITESPEED.md)). Pilihan itu mengganti modul wajib dan dependensinya. Pergantian pada instalasi yang sudah berjalan ditolak.
- Konflik (Nginx vs OpenLiteSpeed) menahan rencana.
- Modul tidak bisa dinonaktifkan selama modul aktif lain membutuhkannya atau masih dipakai (situs WordPress, domain email, akun reseller, hook Git aktif, zona PowerDNS).
- Menonaktifkan menghentikan layanan modul dan **mempertahankan semua data**. Penghapusan permanen tidak ada di alat ini.
- Rencana yang berisi modul bertanda manual (Core, Monitoring, WordPress, Laravel, PowerDNS) tidak dijalankan; pasang manual lalu `modules.py detect`.

## Menjalankan

```bash
sudo python3 /opt/hera/lab/modules.py status
sudo python3 /opt/hera/lab/modules.py plan  --profile web
sudo python3 /opt/hera/lab/modules.py apply --profile web --dry-run
sudo python3 /opt/hera/lab/modules.py apply --profile web
sudo python3 /opt/hera/lab/modules.py detect
```

`apply` memakai kunci (satu proses sekaligus), memasang satu modul per langkah, memeriksa kesehatannya sebelum mencatat,
dan menyimpan status (`/var/lib/hera-agent/modules.json`, 0600) setelah tiap modul. Bila gagal ia berhenti di modul itu;
jalankan lagi setelah memperbaikinya, rencana dihitung ulang dari yang tercatat.

## Cara kerja dengan dashboard

Agen melaporkan status modul tiap 30 detik ke tabel `modules` dan menjawab permintaan di `module_plans`. Panel tidak
pernah mengubah server. Satu permintaan rencana per admin menunggu jawaban pada satu waktu.

## Status pengujian

Teruji tanpa server: perencana, urutan, konflik, alasan penahan, penerapan dengan pelari palsu (gagal, lanjut, dry run,
kunci, mode berkas), sisi agen dengan skema nyata (`tests/modules.py`), API panel asli (`tests/modules.cjs`).

**Belum teruji di lab:** `apt-get`, `systemctl`, `deploy/install-mail-wsl.py` lewat Module Manager, pemeriksaan
kesehatan pada layanan nyata. **Belum ada:** titik pulih yang diverifikasi sebelum perubahan berisiko, penggantian web
server pada instalasi berjalan, dan penerapan langsung dari dashboard.
