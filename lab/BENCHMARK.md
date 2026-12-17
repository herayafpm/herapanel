# Benchmark web HeraPanel di WSL • 16 Desember 2026

**Batas utama dalam uji ini adalah CPU WordPress A.** Saat targetnya naik dari 1 ke 6 permintaan/detik, proses A memakai sekitar 50% satu inti dan cgroup membatasi CPU sekitar 449 kali selama 45 detik per mode. P95 A naik menjadi 3,79–5,36 detik. Semua permintaan ke WordPress B (akun berbeda) dan Laravel (akun sama) tetap terkirim. Dampak latensi pada kedua situs itu bervariasi.

## Hasil tiga putaran

Setiap sel berpasangan menunjukkan normal → lonjakan. P95 dihitung dari seluruh respons sukses pada fase yang sama, dengan metode peringkat terdekat ke atas. Waktu diukur dari klien HTTP WSL hingga seluruh isi halaman diterima, termasuk pembukaan koneksi.

| Mode | WordPress A (ms) | WordPress B (ms) | Laravel (ms) | A terkirim saat lonjakan | Waktu maksimum menuntaskan antrean |
|---|---:|---:|---:|---:|---:|
| Native | 699 → 5.357 | 700 → 579 | 338 → 302 | 114/270 | 5,27 dtk |
| Podman rootless | 418 → 4.034 | 370 → 427 | 152 → 149 | 118/270 | 2,91 dtk |
| Hibrida | 418 → 3.793 | 412 → 409 | 156 → 166 | 120/270 | 3,04 dtk |

Pada Podman, p95 WordPress B meningkat 57 ms (+15,4%). Pada hibrida perubahan B sekitar −3 ms dan Laravel +10 ms. Penurunan latensi Native saat lonjakan perlu dibaca bersama variasi antarputaran. Misalnya p95 normal WordPress B Native berkisar 382–745 ms. Urutan mode tetap, cache tidak dikosongkan, dan proses WSL lain bisa berubah. Data ini belum cukup untuk menyimpulkan mode tercepat secara umum.

| Mode | RAM host sepi, MiB | RAM host p95 normal, MiB | RAM host puncak lonjakan, MiB | RAM anonim lab p95, MiB | CPU lab rata-rata, % satu inti |
|---|---:|---:|---:|---:|---:|
| Native | 803 | 995 | 1.003 | 291 → 291 | 92,4 → 101,6 |
| Podman rootless | 825 | 1.001 | 1.004 | 306 → 306 | 66,0 → 99,0 |
| Hibrida | 827 | 987 | 1.003 | 278 → 278 | 66,9 → 97,9 |

RAM host memakai MemTotal dikurangi MemAvailable. Cgroup lab mencakup Nginx, MariaDB dan tiga unit Native atau slice pengguna Podman sesuai penempatan. CPU 100% setara satu inti. Sampel diambil per detik selama pengiriman, termasuk titik akhir. CPU dan RAM saat menguras antrean tidak masuk tabel. Puncak sesaat di antara sampel bisa terlewat.

Memori anonim membantu membedakan alokasi proses dari cache. Pada hibrida, memory.current WordPress A mencapai p95 511,91 MiB dari 512 MiB saat lonjakan. Nilai itu termasuk cache yang dapat direklamasi. Cache berkas agregat lab p95 saat lonjakan sekitar 378 MiB untuk hibrida dan 759 MiB untuk semua Podman. Total cgroup dan RAM host memakai definisi berbeda dan tidak dijumlahkan. Tidak tercatat OOM selama jendela pengukuran. Hibrida mencatat 31 halaman aktivitas swap masuk dan keluar gabungan, serta 8,2 ms tekanan memori PSI some saat lonjakan di tingkat WSL. Keduanya tidak dapat diatribusikan ke situs tertentu.

## Metode dan batas hasil

- Ubuntu 24.04 WSL, 12 CPU logis, RAM 7.624 MiB, swap 2.048 MiB. Nginx loopback, PHP-FPM 8.3 tanpa OPcache, MariaDB bersama, WordPress 7.2, Laravel 12.77.0. Setiap situs mendapat 50% satu inti. Hibrida menjalankan A di Podman, B dan Laravel di Native.
- Uji pendahuluan menargetkan 2/1/2 permintaan per detik untuk A/B/Laravel, kemudian 7/1/2. Pengiriman fase dihentikan ketika satu situs mencapai delapan permintaan aktif. Empat dari sembilan fase normal dan sembilan dari sembilan lonjakan mencapai batas. Durasi ini terlalu pendek untuk membandingkan dampak antarsitus. [Data pendahuluan](results-20261216/summary.csv).
- Uji utama memakai 1/1/3 lalu 6/1/3. Tiap mode diukur sesudah jeda 18 detik dan satu permintaan awal per situs. Tiga putaran masing-masing terdiri dari 15 detik normal dan 15 detik lonjakan. Tiap fase menunggu seluruh respons selesai sebelum fase berikutnya. Ketika delapan permintaan situs masih aktif, klien melewati slot berikutnya untuk situs tersebut. Tidak ada pengiriman ulang.
- Dari 2.025 permintaan terjadwal, 675/675 normal dan 892/1.350 lonjakan selesai dengan HTTP 200 dan judul yang sesuai. Semua 458 slot yang dilewati adalah milik A. P95 hanya mencakup permintaan terkirim. Angka terkirim mencakup respons yang baru selesai setelah pengiriman berhenti.
- Ini uji web singkat. Belum mencakup kondisi sepi 15 menit, profil 30 menit dan lonjakan 5 menit, email, backup, worker, variasi RAM atau reboot. Gunakan hasil untuk diagnosis lab. Penetapan kapasitas produksi memerlukan uji panjang, pengacakan urutan mode dan batas latensi yang disepakati.
- Prioritas optimasi berikutnya adalah menguji OPcache dengan kuota dan beban yang sama, sambil memantau memori anonim serta jumlah slot yang dilewati. Jangan menaikkan kepadatan situs berdasarkan p95 host saja.

## Reproduksi

Jalankan dari root proyek pada lab khusus yang sudah berisi ketiga aplikasi. Pergantian mode menghentikan sementara situs dan menerapkan ulang konfigurasi lab termasuk izin database. Gunakan direktori keluaran baru. Tanpa opsi --fixed, skrip menjalankan profil pendahuluan.

```sh
sudo python3 -B lab/bench.py /var/cache/hera-build/debug/hera lab/ulang --fixed
sudo python3 -B lab/summarize.py lab/ulang > ringkasan.csv
```

[Ringkasan per putaran](fixed-20261216/summary.csv) · [Native](fixed-20261216/native.json) · [Podman](fixed-20261216/container.json) · [Hibrida](fixed-20261216/hybrid.json)

Dalam JSON, setiap entri cg berisi MiB total, CPU kumulatif dalam mikrodetik, jumlah periode throttling, MiB anonim dan MiB berkas. Dua kolom terakhir hanya direkam dalam uji utama. Waktu t memakai jam monoton. Kolom psi dalam CSV memakai mikrodetik dan swap memakai halaman.
