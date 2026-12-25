# Pemulihan setelah reboot WSL

Dua bagian: agen memperbaiki situs yang tidak kembali setelah boot, dan `tests/wsl-reboot.py` membuktikan di lab bahwa semuanya kembali.

## Perilaku agen setelah boot

Agen dan unit situs start paralel, jadi agen menunggu systemd selesai start (`is-system-running` bernilai `running` atau `degraded`, paling lama 3 menit) sebelum memeriksa. Setiap situs yang tercatat `ready` dan tidak dihentikan diperiksa: volume terpasang, unit (Native) atau unit kontainer (Container, sebagai user situs) aktif, dan soket PHP ada. Situs yang tidak lolos diantrekan ulang dengan pesan `Dipulihkan setelah boot: <alasan>` dan melewati rekonsiliasi biasa (idempoten) dengan batas percobaan ulang 1, 5, 15 menit.

Tidak disentuh: situs yang dijeda, ditangguhkan, menunggu dihapus, atau sedang restore. Pemeriksaan ini juga berjalan saat agen di-restart biasa, dan tidak berpengaruh pada situs yang sehat. Pekerjaan yang terputus tetap diperlakukan seperti sebelumnya: deployment `running` diantrekan ulang, operasi `running` ditandai `error` dengan pesan "Agen terputus", restore terjurnal dipulihkan, dan pembersihan penghapusan yang `purging` dilanjutkan.

## Verifikasi di lab

Reboot hanya bisa dipicu dari Windows, jadi skrip berfase. Semua perintah dijalankan sebagai root di root repositori. Sebelumnya lab harus sehat dan tidak ada pekerjaan aktif.

Reboot bersih:

```sh
sudo python3 -B tests/wsl-reboot.py snapshot
```

```powershell
wsl --shutdown
```

```sh
sudo python3 -B tests/wsl-reboot.py verify
```

Saat pekerjaan berjalan (jalankan `wsl --shutdown` segera setelah skrip meminta; bila pekerjaan selesai lebih dulu skrip memperingatkan bahwa skenario tidak terbukti):

```sh
sudo python3 -B tests/wsl-reboot.py busy --backup
sudo python3 -B tests/wsl-reboot.py busy --install --mode Native
```

`snapshot` dan `busy` menulis satu berkas penanda di tiap volume situs yang terpasang, mencatat keadaan ke `/root/hera-reboot-snapshot.json` (0600), dan `busy --install` membuat situs uji `reboot-xxxxxx.example` milik pelanggan aktif pertama. `verify` menunggu systemd dan agen tenang, membandingkan, menjalankan satu backup nyata untuk membuktikan repositori masih bisa dipakai, menghapus penanda, dan menghapus situs uji (dengan "Hapus sekarang", sehingga backup akhirnya ikut diuji).

Yang dibandingkan, per komponen:

| Komponen | Syarat lulus |
| --- | --- |
| unit | Semua unit `hera*` ada, status enable sama, yang tadinya aktif aktif lagi, tidak ada unit baru yang tidak diminta |
| volume | Semua mount volume kembali, satu loop device per image, tidak ada mount baru |
| akun, database | Akun `hp_*`, UID, database dan pengguna MariaDB sama, tanpa duplikat |
| port, panel | Semua port yang tadinya mendengarkan mendengarkan lagi, dashboard menjawab |
| situs | Situs `ready` kembali `ready`, merespons HTTP (bukan 5xx), generasi tidak berubah, tidak ada baris hilang atau baru |
| pekerjaan | Operasi yang terputus berakhir `done` atau `error` dengan pesan, tidak ada yang `running` setelah tenang, backup terputus tidak diulang sendiri |
| instalasi | Situs yang sedang dipasang saat reboot selesai `ready`, tanpa akun, mount, atau unit ganda |
| batas | `cpu.max`, `memory.max`, `pids.max` slice situs sama |
| data | Berkas penanda di volume utuh |
| monitoring | Pengumpul menulis denyut terbaru |

Kegagalan dicetak per komponen dan skrip keluar dengan kode 1.

## Status pengujian

Teruji tanpa lab (CI): logika pemeriksaan pasca-boot (`tests/boot-recovery.py`, `tests/agent-loop.py`), penguraian keluaran sistem dan setiap jenis kerusakan pada perbandingan, serta klien API terhadap panel asli (`tests/reboot-checks.py`).

Pada 21 Desember 2026, reboot bersih dan dua percobaan `busy` dijalankan di lab Ubuntu 24.04 WSL. Fase verifikasi lulus untuk komponen yang diperiksa. Pada percobaan backup, status pekerjaan setelah boot menunjukkan `Agen terputus`; untuk instalasi WordPress Native (fixture sebelum profil aplikasi dipensiunkan), status `running` teramati sebelum shutdown dan fixture kembali siap lalu dibersihkan. Ini menguji interleaving yang diamati, bukan setiap kemungkinan waktu gangguan. Reboot saat pembersihan permanen belum diuji.

Pada 23 Desember 2026 ketiga skenario diulang setelah stack email terpasang dan lulus. Docker dinonaktifkan sementara saat snapshot agar port containerd acak tidak memengaruhi perbandingan; layanan Docker diaktifkan kembali setelah pengujian.
