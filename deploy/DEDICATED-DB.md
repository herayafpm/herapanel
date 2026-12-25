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

Belum diuji sebagai alur penuh di lab WSL: unit instance kedua, `MemoryMax` systemd, bind mount baru setelah reconcile, serta dump dan impor database besar.
