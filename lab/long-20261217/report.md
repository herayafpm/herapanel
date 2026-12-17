# Benchmark WSL • long-20261217

Profil selesai **18**. Lihat [status](status.json) dan [CSV per putaran](summary.csv).

## Hasil gabungan

RAM host dalam MiB, CPU rata-rata dalam persen satu inti. Latensi p95 dalam ms. Kolom HTTP berisi jumlah respons sukses dan slot yang dilewati.

| Mode | Worker | Putaran | Beban | RAM p95 | Puncak | CPU | WP A | WP B | Laravel | Job selesai | HTTP sukses / dilewati | OOM | Swap halaman |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| native | aktif | 3 | normal | 936.0 | 958.0 | 16.3 | 149.2 | 157.9 | 60.4 | 1080 | 26994 / 6 | 0 | 0 |
| native | aktif | 3 | spike | 939.1 | 950.5 | 47.6 | 1195.8 | 184.1 | 53.5 | 180 | 8938 / 62 | 0 | 0 |
| native | mati | 3 | normal | 926.1 | 1215.2 | 19.8 | 166.7 | 234.7 | 51.7 | 0 | 27000 / 0 | 0 | 0 |
| native | mati | 3 | spike | 926.4 | 959.1 | 56.4 | 1577.6 | 216.7 | 51.3 | 0 | 8822 / 178 | 0 | 0 |
| container | aktif | 3 | normal | 959.6 | 991.7 | 14.8 | 83.1 | 145.4 | 49.9 | 1080 | 27000 / 0 | 0 | 0 |
| container | aktif | 3 | spike | 962.6 | 993.5 | 44.6 | 368.2 | 213.3 | 50.9 | 180 | 8999 / 1 | 0 | 0 |
| container | mati | 3 | normal | 919.2 | 950.0 | 14.8 | 93.2 | 119.7 | 53.4 | 0 | 27000 / 0 | 0 | 0 |
| container | mati | 3 | spike | 923.5 | 925.7 | 43.4 | 204.6 | 188.7 | 53.4 | 0 | 9000 / 0 | 0 | 0 |
| hybrid | aktif | 3 | normal | 952.8 | 985.0 | 25.9 | 308.3 | 312.8 | 57.9 | 1080 | 27000 / 0 | 0 | 0 |
| hybrid | aktif | 3 | spike | 954.2 | 965.4 | 65.9 | 1914.0 | 318.3 | 60.7 | 180 | 8341 / 659 | 0 | 0 |
| hybrid | mati | 3 | normal | 924.5 | 956.7 | 19.8 | 232.5 | 209.5 | 54.3 | 0 | 27000 / 0 | 0 | 0 |
| hybrid | mati | 3 | spike | 929.1 | 948.6 | 53.3 | 1815.7 | 245.7 | 59.0 | 0 | 8609 / 391 | 0 | 0 |

## Simulasi anggaran RAM dengan worker

Sisa nominal setelah mengurangi RAM p95 normal terburuk antarputaran. Cadangan minimum berturut-turut 512, 1.024 dan 2.048 MiB. Angka ini hanya proyeksi dari host WSL yang sama. Email dan backup belum diuji.

| Mode | 2 GiB | 4 GiB | 8 GiB |
|---|---:|---:|---:|
| native | 1110 MiB | 3158 MiB | 7254 MiB |
| container | 1087 MiB | 3135 MiB | 7231 MiB |
| hybrid | 1094 MiB | 3142 MiB | 7238 MiB |
