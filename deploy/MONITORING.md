# Monitoring lokal

Tahap pertama dari [Hybrid Monitoring](../RANCANGAN.md#hybrid-monitoring-pengumpul-pilot-python-rencana-rust). Pengumpul `lab/monitor.py` berjalan sebagai layanan `hera-monitor` terpisah dari panel dan agen provisioning. Panel hanya membaca hasilnya, jadi panel atau dashboard yang mati tidak menghentikan pengumpulan. Pengumpul berbahasa Python seperti agen lab. Pemindahan ke Rust ditunda sampai modul keluar dari pilot.

## Yang diukur

| Cakupan | Metrik | Interval |
| --- | --- | --- |
| Server | CPU, RAM tersedia, tekanan memori (PSI), swap, disk, inode, trafik jaringan | 10 detik |
| Situs | CPU (persen satu inti, sama dengan satuan batas paket), memori, jumlah proses dari cgroup v2 | 10 detik |
| Situs | Penggunaan volume ext4, kapasitas filesystem, dan inode terpakai | 10 detik |
| Situs | Permintaan `GET /` lewat Nginx lokal `127.0.0.1:18788` dengan Host situs, status dan waktu respons | 60 detik, maksimal 4 serentak, batas waktu 3 detik |

Laju dihitung dari selisih penghitung dan waktu nyata. Pembacaan pertama dan penghitung yang turun (restart, cgroup baru) tidak menghasilkan nilai. Sumber yang tidak terbaca berarti data tidak ada, bukan nol. Situs yang dijeda, ditangguhkan, atau belum `ready` tidak diperiksa dan tidak memicu peringatan.

Kapasitas adalah kapasitas filesystem yang terpasang, bukan alokasi paket atau ukuran berkas image. Jika volume tidak terpasang, metrik tidak diperbarui dan nilai lama akan ditandai kedaluwarsa. Tidak tersedianya metrik memutus hitungan berturut-turut, tetapi tidak menutup peringatan yang sudah terbuka.

## Riwayat dan anggaran

`metrics.db` terpisah dari `hera.db`: ringkasan per menit selama 24 jam dan per jam selama 30 hari, masing-masing dengan rata-rata dan puncak. Anggaran 256 MiB. Di atas 90% riwayat dipangkas lebih awal (6 jam dan 7 hari). Di atas 100% penulisan riwayat berhenti dan dashboard menampilkannya, sementara nilai terbaru dan peringatan tetap berjalan. Log audit tidak disentuh.

## Peringatan

| Kondisi | Dibuka | Ditutup |
| --- | --- | --- |
| Disk server di atas 85% | 60 sampel berturut-turut (10 menit) | 6 sampel normal |
| Volume atau inode situs di atas 85% | 60 sampel berturut-turut (10 menit) | 6 sampel normal |
| HTTP situs gagal (tanpa respons atau status 5xx) | 3 pemeriksaan berturut-turut | 2 pemeriksaan berhasil |

Kejadian berulang digabung dalam satu peringatan per objek dan jenis. Tahap ini hanya menampilkan peringatan di dashboard. Pengumpul tidak me-restart apa pun.

## Hak akses dan status data

`GET /api/monitor` (opsi `scope=server|site:<id>` dan `range=day|month`) memakai pemeriksaan peran yang sama dengan dashboard. Admin melihat server dan semua situs. Reseller dan pelanggan hanya melihat situs dalam cakupannya. Meminta `scope` di luar cakupan dijawab 403.

Dashboard membedakan Sehat, Peringatan, Dihentikan, Belum siap, Belum tersedia dan Kedaluwarsa dengan teks dan simbol. Nilai lebih tua dari tiga interval (30 detik, atau 180 detik untuk HTTP) ditandai Kedaluwarsa dengan waktu sampel terakhir dan tidak dihitung dalam total. Heartbeat pengumpul yang lebih tua dari 30 detik menandai seluruh tampilan Kedaluwarsa. Database yang belum ada dilaporkan sebagai Belum tersedia. Dashboard utama menampilkan ringkasan pemakaian volume aktual (total MiB terpakai/kapasitas dari metrik volume terbaru yang tidak kedaluwarsa) dan jumlah situs terukur; ringkasan diperbarui setiap 30 detik selama halaman utama terbuka dan bukan pengganti riwayat di menu Monitoring.

## Menjalankan

`deploy/install-wsl.sh` memasang `hera-monitor.service` dan direktori `/var/lib/hera-monitor` (root:hera-panel, setgid). Pengumpul berjalan sebagai root dengan hanya `CAP_DAC_READ_SEARCH` untuk membaca `hera.db`, dan hanya boleh menulis ke direktorinya sendiri. Panel membaca lewat `HERA_METRICS` (bawaan `<HERA_DATA>/metrics.db`; unit panel mengaturnya ke direktori pengumpul).

Uji tanpa root dan tanpa layanan: `python3 -B tests/monitor.py`, `node tests/monitoring-ui.mjs`, dan `cargo test` (batas peran di `management_tests.rs`).

## Belum ada

Belum dikerjakan: notifikasi email, Telegram atau webhook, pemulihan otomatis worker, ekspor Prometheus, metrik log web, I/O disk, kuota filesystem, masa berlaku sertifikat, antrean email dan umur backup. Belum diuji di lab WSL: unit systemd (sandbox dan kapabilitas), pembacaan cgroup situs Native dan Container yang sebenarnya, serta beban nyata.
