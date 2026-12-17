# Benchmark WSL • pilot-1217

Profil selesai **3**. Lihat [status](status.json) dan [CSV per putaran](summary.csv).

## Hasil gabungan

RAM host dalam MiB, CPU rata-rata dalam persen satu inti. Latensi p95 dalam ms. Kolom HTTP berisi jumlah respons sukses dan slot yang dilewati.

| Mode | Worker | Putaran | Beban | RAM p95 | Puncak | CPU | WP A | WP B | Laravel | Job selesai | HTTP sukses / dilewati | OOM | Swap halaman |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| native | aktif | 1 | normal | 898.8 | 898.8 | 19.7 | 276.4 | 148.3 | 58.5 | 3 | 75 / 0 | 0 | 0 |
| native | aktif | 1 | spike | 888.9 | 888.9 | 41.1 | 109.2 | 108.4 | 55.9 | 3 | 150 / 0 | 0 | 0 |
| container | aktif | 1 | normal | 948.4 | 948.4 | 14.1 | 53.9 | 135.5 | 48.6 | 3 | 75 / 0 | 0 | 0 |
| container | aktif | 1 | spike | 898.9 | 898.9 | 36.5 | 47.9 | 138.1 | 51.4 | 3 | 150 / 0 | 0 | 0 |
| hybrid | aktif | 1 | normal | 1032.2 | 1032.2 | 22.5 | 255.8 | 214.9 | 52.7 | 3 | 75 / 0 | 0 | 0 |
| hybrid | aktif | 1 | spike | 906.2 | 906.2 | 46.6 | 133.1 | 206.5 | 49.4 | 3 | 150 / 0 | 0 | 0 |

## Simulasi anggaran RAM dengan worker

Sisa nominal setelah mengurangi RAM p95 normal terburuk antarputaran. Cadangan minimum berturut-turut 512, 1.024 dan 2.048 MiB. Angka ini hanya proyeksi dari host WSL yang sama. Email dan backup belum diuji.

| Mode | 2 GiB | 4 GiB | 8 GiB |
|---|---:|---:|---:|
| native | 1149 MiB | 3197 MiB | 7293 MiB |
| container | 1100 MiB | 3148 MiB | 7244 MiB |
| hybrid | 1016 MiB | 3064 MiB | 7160 MiB |
