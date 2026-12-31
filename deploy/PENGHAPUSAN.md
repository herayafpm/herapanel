# Menghapus situs permanen dan percobaan ulang instalasi

## Menghapus situs

Situs yang sudah dipasang di WSL tidak langsung dihapus. Pemiliknya, reseller atau admin meminta penghapusan di dashboard dengan mengetik ulang domain dan kata sandi sendiri (diperiksa ulang di server).

| Tahap | Yang terjadi |
| --- | --- |
| Menunggu (7 hari) | Situs dihentikan dan rutenya dilepas. Data, database, akun Linux dan volume tetap ada. Pemilik, reseller yang berwenang atau admin dapat **Batalkan penghapusan**, lalu situs berjalan kembali. File Manager, Kelola, kuota, dan jeda/aktifkan dikunci selama menunggu. Slot paket tetap terpakai. |
| Pembersihan | Setelah batas waktu, agen menghentikan situs, membuat **backup akhir**, lalu menghapus unit systemd/Podman, mount dan image volume, database dan penggunanya, root PHP, soket, aturan tmpfiles, akun Linux, berkas redirect `/etc/hera/<nama>.redirects`, sertifikat `/etc/hera/tls/<nama>`, lineage Certbot `/etc/letsencrypt/live|archive|renewal/<nama>`, dan mirror Git `/var/lib/hera-git/<nama>`. Tahap ini tidak bisa dibatalkan. Baris `sites` dan `deployments` dihapus paling akhir. |
| Gagal | Bila satu langkah gagal, panel menampilkan langkahnya. Backup akhir yang sudah dibuat tidak diulang dan tidak ada yang dihapus tanpa backup. Admin menekan **Ulangi pembersihan**. Langkah yang sudah selesai dilewati dengan aman. |

Admin dapat memilih **Hapus sekarang** untuk melewati masa tunggu. Backup akhir tetap dibuat. Reseller dan pelanggan tidak dapat melewati masa tunggu. Situs yang belum dipasang (tanpa penerapan di WSL) langsung dihapus dari panel setelah konfirmasi yang sama.

Yang sengaja **tidak** dihapus: backup situs di `/var/backups/hera/<nama>` (termasuk backup akhir, dengan retensi biasa), pengaturan repositori eksternal di `/etc/hera`, domain email dan zona DNS. Pemulihan situs yang sudah dihapus tidak ada di dashboard. Pemulihan dilakukan manual dengan `restic` dari repositori itu.

Pengaman agen (`lab/sitepurge.py`, berjalan sebagai root): nama dan jalur dihitung dari ID bilangan bulat dan dicocokkan ketat. Symlink tidak diikuti. Direktori volume hanya dihapus dengan `rmdir`, bukan rekursif. Volume yang masih terpasang tidak disentuh. Restore yang sedang berjalan menolak pembersihan. Akun Linux hanya dihapus bila UID dan direktori home cocok. Jurnal `/var/lib/hera-agent/<nama>.purge` menyimpan id snapshot akhir, sehingga agen yang mati di tengah jalan melanjutkan tanpa backup ulang.

## Instalasi yang gagal

Instalasi yang terputus karena agen mati atau WSL reboot dilanjutkan otomatis saat agen mulai (perilaku lama). Instalasi yang *gagal* kini diulang otomatis: percobaan pertama ditambah tiga percobaan ulang, berjarak 1, 5 dan 15 menit. Pesan di dashboard menyebut percobaan ke berapa dan kapan berikutnya. Setelah percobaan ulang ketiga gagal, status tetap Gagal dengan pesan untuk mencoba manual. Tombol manual (kuota/terapkan) memulai generasi baru dengan hitungan penuh. Situs yang dijeda, ditangguhkan, atau menunggu dihapus tidak diulang. Hitungan disimpan di tabel `retries`, jadi restart agen tidak mengulang hitungan.

Kegagalan yang bersifat tetap (misalnya kuota tidak valid) ikut diulang tiga kali sebelum berhenti. Itu tidak berbahaya tetapi tidak berguna. Pembedaan jenis kegagalan belum dibuat.

## Pengujian

Tanpa root dan tanpa layanan: `python3 -B tests/site-purge.py` (termasuk pembersihan redirect, TLS, lineage Certbot dan mirror Git), `python3 -B tests/agent-delete.py` dan `cargo test` (aturan peran, konfirmasi dan batal ada di `management_tests.rs`).

Pada 21 Desember 2026, `tests/wsl-purge.py` lulus di lab WSL untuk fixture PHP Native dan Container: masa tunggu dan pembatalan, backup akhir Restic, penghapusan akun dan database, mount, image dan unit, serta ID situs yang berbeda setelah penghapusan. Tes membuat situs dan menghapusnya permanen; jalankan hanya pada lab khusus yang diizinkan. Repositori backup fixture tetap disimpan.

**Cloudflare/ACME live (31 Desember 2026, panel2):** penghapusan situs uji dengan sertifikat ACME nyata menghapus record Cloudflare bertanda situs, `/etc/hera/<nama>.ini/.json`, dan situs; ditemukan lineage `/etc/letsencrypt/live|archive|renewal/<nama>` yang tertinggal sehingga timer renewal dapat mencoba sertifikat situs terhapus. `lab/sitepurge.py` kini menghapus ketiganya dan `tests/site-purge.py` memeriksa pembersihan itu.

**Reboot tepat di tengah pembersihan (28 Desember 2026, panel2):** fixture Native sementara (situs 8, volume diisi ~80 MiB) dihapus dengan `now=true`; watcher systemd menunggu fase `purging` dan jurnal `hp_panel_<id>.purge` (backup akhir selesai), lalu menjalankan `systemctl reboot`. Setelah boot, agen melanjutkan `purge`; percobaan pertama mengungkap bug idempotensi: `stop()` menjalankan `systemctl disable --now` pada unit yang sudah terhapus oleh langkah pembersihan sebelumnya sehingga purge gagal pada langkah `berhenti`. `lab/agent.py` diperbaiki agar `stop()` menoleransi unit/akun yang sudah hilang (tetap gagal bila unit masih ada), dan `tests/agent-volume.py` menambah regresinya. Uji ulang dengan fixture baru (situs 8) berhasil: reboot terjadi saat `purging` dengan jurnal backup ada, setelah boot pembersihan selesai otomatis tanpa intervensi (`PURGE_REBOOT_OK`): akun, volume, image ext4, unit, database, dan jurnal hilang; snapshot backup akhir tetap ada di `/var/backups/hera/hp_panel_<id>`; layanan inti dan situs 3/4/5 200. Uji ini juga menemukan dan memperbaiki bug terpisah: restore state yang menghilangkan situs dengan ID tertentu dapat meninggalkan direktori mount kosong `/srv/hera/sites/hp_panel_<id>`; `volume()` kini menghapus hanya direktori kosong biasa (bukan symlink/mount) sebelum membuat volume baru, sedangkan direktori berisi data tetap ditolak dengan `Existing volume` (`tests/agent-volume.py`).

Pengujian menemukan bahwa ID situs yang dihapus sebelumnya dapat dipakai ulang sedangkan backup dan konfigurasi eksternal dipertahankan. Kini ID yang dihapus dicatat, agen memesan ID yang ditemukan pada backup atau konfigurasi lokal saat startup, dan provisioning tanpa penanda identitas ditolak jika artefak lama masih ada. Data lama tidak otomatis dipisahkan atau diperbaiki: pada instalasi yang sudah pernah memakai ulang ID, audit identitas backup dan tujuan eksternal sebelum operasi lanjutan. Arsip yang hanya berada di luar host dan tidak memiliki konfigurasi lokal tidak dapat ditemukan oleh pemeriksaan ini.
