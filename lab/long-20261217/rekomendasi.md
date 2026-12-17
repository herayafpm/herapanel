# Rekomendasi pilot HeraPanel · 17 Desember 2026

**Pilih 4 GiB dan Podman rootless untuk pilot web dengan worker Laravel.** Uji ulang pada VPS tujuan sebelum menerima trafik produksi. Gunakan Native untuk kode internal tepercaya sesuai kebijakan akses. Lab dikembalikan ke hibrida dan tiga situs lulus verifikasi akhir.

## Kapasitas nominal

| RAM | Target pemakaian normal | Cadangan wajib | Sisa terendah dari tiga mode dengan worker | Ruang tambahan sebelum target | Penggunaan |
|---|---:|---:|---:|---:|---|
| 2 GiB | 1.536 MiB | 512 MiB | 1.087 MiB | 575 MiB | Lab web ringan. Hindari ClamAV lokal. |
| 4 GiB | 3.072 MiB | 1.024 MiB | 3.135 MiB | 2.111 MiB | Pilot dua WordPress, Laravel dengan satu worker dan MariaDB bersama. |
| 8 GiB | 6.144 MiB | 2.048 MiB | 7.231 MiB | 5.183 MiB | Kandidat uji email, pemindaian, backup dan penambahan situs. |

Proyeksi memakai p95 RAM host normal tertinggi antarputaran dengan worker, dibulatkan ke MiB. WSL melihat 7.624,8 MiB. Tidak ada pembatasan RAM seluruh host ke tiga ukuran VPS tersebut. Angka tidak menjamin perilaku swap atau latensi di VPS lain. Email, webmail, backup, pemindaian dan kepadatan pelanggan belum diuji. Belum ada ukuran yang dapat dinyatakan lulus seluruh kriteria produksi.

## Interpretasi 18 profil

- Tiga putaran per kombinasi mode dan status worker, masing-masing 30 menit pada 5 permintaan/detik dan 5 menit pada 10 permintaan/detik. Hanya laju WordPress A dinaikkan. Tiap situs dibatasi setengah inti. Worker menjalankan satu tugas database setiap lima detik.
- Dari 216.000 slot, 214.703 sukses. Klien melewati 1.297 slot saat delapan permintaan masih aktif pada situs yang sama. Sebanyak 1.291 terjadi pada WordPress A saat lonjakan dan enam pada Laravel Native saat normal. Tidak ada kegagalan HTTP pada permintaan terkirim, OOM atau aktivitas swap selama fase terukur.
- Dengan worker aktif, Podman melewati satu slot dari 36.000, Native 68 dan hibrida 659. Tanpa worker, jumlahnya 0, 178 dan 391. RAM p95 normal saat worker aktif lebih tinggi 40,4 MiB untuk Podman, 9,9 MiB untuk Native dan 28,3 MiB untuk hibrida. Ini selisih pemakaian host, bukan pengukuran langsung RSS worker.
- Pada hibrida dengan worker, p95 WordPress A saat lonjakan berubah dari 75 ms pada putaran pertama menjadi 2.114 dan 1.749 ms. Dua putaran tersebut mencapai CPU 50% satu inti, dengan 3.000 dan 2.999 periode throttling. Putaran terakhir tanpa worker juga mencapai 50% dan melewati 391 slot. Periksa biaya CPU per permintaan, cache halaman dan kuota sebelum menambah RAM. Mode diuji berurutan sehingga variasi host dan waktu ikut memengaruhi perbandingan.
- Jumlah pekerjaan selesai pada profil lengkap 3.780. Satu percobaan Native terputus setelah sebuah pekerjaan belum terambil. Pekerjaan diselesaikan terpisah dan worker diperbaiki untuk memeriksa ulang antrean tanpa mengirim duplikat. Tiga profil pertama dipertahankan, profil terputus diulang seluruhnya. Hanya profil lengkap masuk hasil. Antrean jobs dan failed_jobs kosong pada pemeriksaan akhir.

[Hasil gabungan](report.md) · [CSV setiap fase](summary.csv) · [Status akhir](status.json)
