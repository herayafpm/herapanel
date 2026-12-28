# Database khusus per akun

Secara bawaan semua situs memakai satu MariaDB bersama (`hera-db`). Admin dapat memberi sebuah akun hosting
instance MariaDB sendiri: Akun hosting → **Database** → *Pindah ke instance khusus*.

## Cara kerja
- Satu instance per akun, dipakai semua situs akun itu (staging ikut). Unit `hera-db-<id akun>.service`, pengguna
  Linux `hera-db-<id>`, data di `/var/lib/hera-lab-db-<id>`, soket di `/run/hera-db-<id>/mariadb.sock`.
- Batas RAM diterapkan systemd (`MemoryMax`), buffer pool seperempatnya. Jumlah koneksi tetap 24 dan 4 per situs.
  RAM per instance 128–2048 MiB; jumlah seluruh instance dibatasi `HERA_DB_BUDGET` (MiB, bawaan 1024). Permintaan
  yang melewati anggaran ditolak, tidak diturunkan diam-diam ke Shared.
- Sandbox situs tetap melihat `/run/db/mariadb.sock`. Hanya direktori soket yang di-*bind* yang berbeda, jadi
  `wp-config.php` dan `.env` tidak berubah.
- Hanya admin yang mengubah mode. Pelanggan dan reseller tidak melihat tombolnya.

## Pemindahan
1. Panel mencatat permintaan (`dbmodes.wanted`). Agen mengambilnya dan memesan semua situs akun itu.
2. Situs keluar dari rute dan berhenti. Akun database lama dikunci dan dihentikan koneksinya.
3. Tiap database di-dump (`mariadb-dump --single-transaction`) dan diimpor ke instance tujuan, termasuk database tambahan per situs dari `dbextra.names` beserta hak akses akun situs; pengguna database tambahan disalin dengan hash dan seluruh hak akses database utama serta tambahannya.
4. Setiap tabel dibandingkan: jumlah baris dan `CHECKSUM TABLE`. Satu saja berbeda, pemindahan dibatalkan.
5. Satu transaksi SQLite mengubah `actual` dan mengantrekan situs akun itu. Reconcile biasa menulis ulang unit
   sandbox dengan soket baru dan memulai situs.
6. Sebelum langkah 5 kegagalan hanya membuka kunci akun lama dan membuang salinan sebagian. Situs hidup lagi di
   instance semula. Setelah langkah 5 tidak ada rollback otomatis, sesuai RANCANGAN: data baru bisa sudah masuk.
7. Salinan lama tetap ada (akun terkunci; atau instance khusus yang dihentikan) sampai admin memilih
   *Hapus salinan lama*. Memindahkan lagi menimpa salinan lama di tujuan lebih dulu.

Profil sama dengan restore penuh: hanya tabel InnoDB; tanpa trigger, rutin, event, atau relasi lintas skema.
Database di luar profil membuat pemindahan gagal sebelum ada yang berubah.

## Status uji
Diuji dengan panel asli (`tests/dedicated.cjs`) dan agen dengan MariaDB palsu di memori (`tests/agent-dedicated.py`):
urutan langkah, penguncian, verifikasi, satu titik peralihan, kegagalan di tiap langkah, jalan pulang, hapus salinan
lama, pemulihan setelah agen mati, serta pemesanan semua situs oleh scheduler. Ada uji mutasi.

Uji `sudo python3 -B tests/wsl-database-move.py` menjalankan dua `mariadbd` sementara tanpa jaringan, soket di direktori sementara, dan SQLite sementara. Uji mencakup pemindahan database utama dan database tambahan per situs, `CHECKSUM TABLE`, isolasi akun lain, backup dari instance khusus, impor dump ke skema sementara, pemindahan hak pengguna database tambahan pada database utama dan tambahan, dan pembatalan saat verifikasi dibuat gagal. Tes juga menjalankan antrean agen untuk pemeriksaan metadata database dengan sesi pemilik, menolak akun lain dan parameter skema palsu, serta memeriksa pencabutan sesi. Pemeriksaan mount volume, penghentian situs dan pembaruan rute disimulasikan; tes tidak memakai layanan database lab. Database tambahan kini termasuk backup/restore penuh situs dengan profil tabel InnoDB dasar dan pengujian rollback/recovery di `tests/wsl-restore.py`; pengguna database tetap tidak ikut dipulihkan.

Uji VPS nyata 26 Desember 2026 di panel2 memigrasikan akun 4 ke instance khusus 256 MiB lewat API panel: `hera-db-4.service` aktif dengan `MemoryMax=268435456`, akun Linux `hera-db-4`, datadir `/var/lib/hera-lab-db-4` 0700, aturan tmpfiles dan soket `/run/hera-db-4/mariadb.sock` terbentuk; database situs 5/6 dan lima database tambahan berpindah dengan penanda utuh, situs 5/6 tetap HTTP 200 dan staging tetap 401/200. Backup/restore lokal mempertahankan mode khusus. Restore lintas host state panel2 tersebut ke VPS utama juga lulus: agen membangun ulang unit khusus dari `dbmodes`, verifikasi database/situs/Git/SFTP lulus, lalu state asli VPS utama dipulihkan. Kembali ke Shared lalu discard juga diuji saat pembersihan fixture panel2: akun/unit/datadir/soket dedicated terhapus dan situs kembali memakai instance bersama. Uji database besar (28 Desember 2026, panel2, situs 5 Native database bersama): tabel InnoDB `big_qa` 100.000 baris × 1024 byte acak = 97,7 MiB diisi dalam 12,4 dtk; checksum (jumlah baris, total byte, BIT_XOR CRC32) `[100000, 102400000, 662727043]`; backup `/api/ops` `backup` selesai 13,1 dtk (snapshot `19a74dc6...`); `restore_full` selesai 48,8 dtk termasuk snapshot pre-restore dan impor database bertahap; setelah restore situs kembali `ready`, HTTP 200, checksum database identik, dan berkas penanda volume ikut pulih; tabel uji kemudian dihapus. Jalur ini sama dengan restore database situs (dump/impor MariaDB) dan belum diuji ulang khusus pada instance Dedicated terpisah. Sisa yang belum diuji: alur unit systemd penuh di lab WSL (di WSL memakai unit MariaDB sementara; alur penuh kini diuji di VPS nyata).
