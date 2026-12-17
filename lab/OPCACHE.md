# PHP OPcache di WSL • 16 Desember 2026

**Seluruh 2.025 permintaan berhasil setelah OPcache diaktifkan.** Sebelumnya klien melewati 458 slot WordPress A saat batas delapan permintaan aktif tercapai. Seluruh permintaan yang terkirim pada kedua pengujian mendapat HTTP 200 dengan judul yang diharapkan.

## Perbandingan sebelum → sesudah

| Mode | CPU normal (%) | CPU lonjakan (%) | RAM host normal p95 (MiB) | RAM host puncak lonjakan (MiB) | Terkirim saat lonjakan |
|---|---:|---:|---:|---:|---:|
| Native | 92,4 → 13,0 | 101,6 → 36,3 | 995 → 907 | 1.003 → 914 | 294 → 450 |
| Podman rootless | 66,0 → 12,9 | 99,0 → 36,1 | 1.001 → 914 | 1.004 → 915 | 298 → 450 |
| Hibrida | 66,9 → 12,9 | 97,9 → 35,9 | 987 → 907 | 1.003 → 909 | 300 → 450 |

CPU rata-rata mencakup cgroup situs, Nginx dan MariaDB. 100% setara satu inti. RAM memakai MemTotal dikurangi MemAvailable seluruh WSL, sehingga proses lain juga memengaruhi hasil. Tidak ada OOM atau aktivitas swap yang tercatat selama fase terukur setelah optimasi.

### Latensi p95 per situs dalam milidetik

| Mode | Beban | WordPress A | WordPress B | Laravel |
|---|---|---:|---:|---:|
| Native | Normal | 699 → 56 | 700 → 59 | 338 → 50 |
| Native | Lonjakan | 5.357 → 53 | 579 → 53 | 302 → 39 |
| Podman | Normal | 418 → 63 | 370 → 52 | 152 → 40 |
| Podman | Lonjakan | 4.034 → 51 | 427 → 47 | 149 → 32 |
| Hibrida | Normal | 418 → 89 | 412 → 64 | 156 → 59 |
| Hibrida | Lonjakan | 3.793 → 49 | 409 → 49 | 166 → 52 |

P95 dihitung dari gabungan respons sukses, termasuk waktu tunggu setelah pengiriman berhenti. Saat beban A naik, p95 B dan Laravel sesudah optimasi tetap di bawah 65 ms di ketiga mode. Urutan fase tetap dan cache sudah hangat, sehingga latensi yang lebih rendah saat lonjakan tidak membuktikan bahwa penambahan trafik mempercepat aplikasi.

## Pengaturan dan metode

- OPcache terpisah per master PHP-FPM dengan 64 MiB per situs, interned strings 8 MiB, maksimum 10.000 berkas, validasi timestamp setiap dua detik dan JIT nonaktif. Kuota tetap 50% CPU, 128 tugas, RAM 512 MiB untuk A dan Laravel serta 384 MiB untuk B. Tidak ada cache halaman tambahan.
- Probe PHP-FPM di akhir setiap mode menunjukkan cache aktif dan belum penuh. Rasio hit kumulatif sekitar 99,68% untuk A, 98,91% untuk B dan 99,63% untuk Laravel. Penggunaan sekitar 30 MiB per WordPress dan 22,5 MiB untuk Laravel. Rasio mencakup pemanasan dan pemeriksaan.
- Profil tetap [uji awal](BENCHMARK.md) diulang tiga kali per mode. Tiap putaran mengirim 5 permintaan/detik selama 15 detik lalu 10/detik selama 15 detik. Hanya A naik dari 1 ke 6/detik. B tetap 1 dan Laravel 3. Verifikasi aplikasi sebelum pengukuran ikut menghangatkan OPcache. Waktu pertama setelah jeda 18 detik bukan waktu kompilasi dari cache kosong.
- Hasil ini berlaku untuk halaman utama lab. Uji berurutan tidak mengisolasi perubahan beban host. Selisih kecil antarmode belum cukup untuk menentukan pemenang. Profil panjang bersama email, backup dan worker belum diuji.

## Data dan pengulangan

[Selisih per metrik](opcache-20261216/comparison.csv) · [Hasil per putaran](opcache-20261216/summary.csv) · [Data awal](fixed-20261216/summary.csv) · [Native](opcache-20261216/native.json) · [Podman](opcache-20261216/container.json) · [Hibrida](opcache-20261216/hybrid.json)

Jalankan dari root proyek di lab khusus. Pergantian mode menghentikan situs sementara. Gunakan direktori hasil baru.

```sh
sudo python3 -B lab/bench.py /var/cache/hera-build/debug/hera lab/ulang-opcache --fixed
python3 -B lab/compare.py lab/fixed-20261216 lab/ulang-opcache > perbandingan.csv
```
