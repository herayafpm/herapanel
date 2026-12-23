# HeraPanel — rancangan v0.15

**Status** Implementasi pilot mencakup [CLI dan panel lokal](./README.md), pemeriksaan host, simulasi alokasi situs, login dengan verifikasi dua faktor opsional, dashboard per peran, pengelolaan akun, paket dan situs melalui React, Axum dan SQLite, serta agen lab Python untuk provisioning, file, Git, backup, email, DNS, HTTPS dan monitoring di Ubuntu 24.04. Data awal demo memakai contoh. Dashboard menampilkan distribusi aplikasi dan profil isolasi dari database. Prototipe desain lengkap di dashboard.html masih terpisah. Provisioning, pemantauan dan isolasi baru diuji di lab WSL/VPS uji, belum sebagai layanan produksi.

## Tujuan

Setiap server menjalankan satu instalasi HeraPanel yang mandiri. Rilis pertama dipakai internal untuk WordPress, PHP, Laravel, dan email dengan webmail di server yang sama. Pengguna internal dapat menjalankan beberapa situs dengan akun berbeda. Desain akun dan kuota mendukung penjualan hosting langsung dan lewat reseller di kemudian hari.

Prioritasnya adalah menjaga batas akses per situs sambil menekan penggunaan RAM saat sepi. Teknologi di bawah adalah usulan untuk diuji. Kapasitas situs dan mailbox per server belum diketahui.

**Keputusan desain** — Gunakan isolasi hibrida per situs. Satu server dan satu akun dapat memiliki situs Native dan Container sekaligus. Mode ditentukan oleh siapa yang dapat mengubah kode dan kebutuhan aplikasi. Harga paket atau sisa RAM tidak boleh menurunkan perlindungan yang diwajibkan.

**Web server** — Admin memilih satu web server publik untuk seluruh instalasi saat memasang HeraPanel. Nginx menjadi pilihan bawaan dan implementasi pertama. OpenLiteSpeed menjadi pilihan kedua setelah lulus pengujian. Mode isolasi tetap dipilih per situs.

**Hybrid DNS** — Satu instalasi dapat mengelola zona melalui PowerDNS atau penyedia eksternal. Pilih satu sumber pengelolaan aktif per zona. Situs, DNS dan email dapat memakai penyedia berbeda. Untuk pilot satu VPS, usulan bawaan adalah DNS eksternal agar PowerDNS hanya berjalan saat dibutuhkan.

**Hybrid Security** — Panel Rust mengelola kebijakan, jadwal, status dan antrean tindakan; agen lab Python menjalankan operasi server yang diizinkan. Komponen sumber terbuka menangani firewall, pemeriksaan trafik web, analisis log dan pemindaian malware. Usulan profil Advanced untuk pilot menerapkan perlindungan dasar yang sama pada semua situs. Panel menampilkan cakupan aktual setiap kontrol, termasuk pemindaian yang belum tersedia.

**Hybrid Database** — MariaDB bersama menjadi pilihan awal untuk menghemat RAM. Akun hosting yang memerlukan pemisahan proses dapat memakai instance MariaDB khusus. Kedua pilihan tetap memisahkan database dan kredensial setiap situs. Mode database dapat dipilih terpisah dari isolasi Native atau Container.

**Hybrid Backup** — Restic menyimpan snapshot terenkripsi secara lokal untuk pemulihan cepat dan menyalinnya ke repositori terpisah di luar server untuk pemulihan bencana. Panel mencatat keberhasilan kedua tujuan secara terpisah.

**File Manager** — HeraPanel mengelola file melalui API Rust dan antarmuka React dengan CodeMirror 6. Setiap sesi bekerja di satu situs. Fitur dan batas akses berlaku pada mode Native maupun Container.

**Hybrid Deployment** — Satu instalasi mendukung publikasi manual melalui File Manager atau SFTP dan publikasi dari Git. Setiap situs memilih satu sumber kode aktif. Media, konfigurasi rahasia dan data aplikasi dikelola terpisah dari versi kode.

**Hybrid Monitoring** — Pengumpul pilot `lab/monitor.py` berjalan sebagai layanan Python terpisah dan mengumpulkan metrik serta mengevaluasi peringatan secara lokal; rencana pemindahan ke Rust ditunda sampai modul keluar dari pilot. Dashboard React dan riwayat singkat tetap berfungsi tanpa layanan eksternal. Admin dapat mengaktifkan ekspor ke Prometheus dan memakai Grafana untuk analisis lintas server.

**Multi OS** — Implementasi dimulai dari Ubuntu Server LTS, dilanjutkan Debian, lalu AlmaLinux dan Rocky Linux. Satu basis kode Rust menangani logika panel. Modul per distribusi menangani paket, layanan, firewall dan kebijakan keamanan. Status dukungan diberikan untuk kombinasi yang telah diuji.

**Modular Installation** — Admin memilih profil Minimal, Web Hosting atau Full Hosting saat instalasi. Setelah instalasi, admin dapat mengelola modul melalui Module Manager tanpa memasang ulang panel. Profil adalah pilihan awal per server. Paket hosting menentukan akses setiap akun ke fitur yang tersedia di server tersebut.

**Beranda per peran** — Admin dan Reseller memakai [Hybrid Dashboard](./dashboard.html) dengan grafik, peringatan dan akses cepat. Customer langsung masuk ke [Alat hosting](./dashboard.html#customer) dengan kelompok fitur berbasis ikon, informasi akun dan statistik, mengikuti pola [halaman Tools cPanel](https://docs.cpanel.net/cpanel/the-cpanel-interface/the-cpanel-interface/). Isi beranda mengikuti izin akun, modul aktif dan paket hosting.

**Skenario utama** — Sebuah plugin di situs A diambil alih. Anggap penyerang bisa menjalankan kode dengan hak aplikasi A. Ia mungkin bisa membaca data A. Desain harus membatasi akses ke data situs B, layanan pengelolaan, dan salinan cadangan lama. Operator perlu bisa mengarantina A sambil mempertahankan layanan B.

## Pengalaman pengguna

| Tampilan | Informasi yang langsung terlihat | Tindakan utama |
| --- | --- | --- |
| Ringkasan operator | Server bermasalah, kapasitas tersisa, sertifikat hampir habis, backup gagal, insiden terbuka | Lihat situs terdampak dan riwayat perubahan |
| Module Manager | Profil awal, modul terpasang, versi, status layanan, dependensi, pemakaian dan pembaruan | Tinjau dampak, pasang, aktifkan, perbarui atau nonaktifkan modul |
| Monitoring | Grafik penggunaan, batas paket, sumber metrik, waktu pembaruan terakhir dan insiden aktif | Pilih rentang waktu, telusuri akun atau situs, atur peringatan dan lihat riwayat pemulihan |
| Daftar situs | Domain, pemilik, server, status, penggunaan kuota, backup terakhir | Buat situs, saring menurut pemilik atau masalah |
| Halaman situs | Status HTTPS, mode isolasi yang diminta dan yang terverifikasi, alasan pemilihan, versi aplikasi, grafik penggunaan | Kelola domain, file, database, runtime, cron, log, dan pemulihan |
| File Manager | Situs aktif, lokasi folder, pemakaian kuota, izin, status transfer dan perubahan yang belum disimpan | Unggah, cari, pratinjau, edit, bandingkan versi, kelola arsip dan pulihkan file |
| Deployment | Sumber kode, lingkungan, versi aktif, riwayat rilis, status build dan hasil pemeriksaan | Hubungkan repositori, unggah rilis, uji di staging, terbitkan dan kembali ke versi sebelumnya |
| Database | Mode aktif, situs pemilik, penggunaan ruang, batas koneksi dan backup terakhir | Buat database, atur hak akses, rotasi sandi, pulihkan data dan ajukan perubahan mode |
| Backup dan pemulihan | Usia salinan lokal dan eksternal, jadwal, retensi, hasil verifikasi serta waktu uji pemulihan terakhir | Buat snapshot, pilih titik pemulihan, tinjau dampak dan pulihkan ke lokasi terpisah |
| Domain dan DNS | Penyedia, nameserver yang terdeteksi, status delegasi, sinkronisasi dan DNSSEC | Verifikasi domain, kelola record, periksa perubahan dan pindahkan zona |
| Email | Domain, mailbox, kuota, status DNS, pengiriman tertunda, status filter spam | Buat alamat, buka webmail, atur penerusan, filter dan balasan otomatis |
| Keamanan | Cakupan perlindungan per situs, versi aturan, waktu pemeriksaan terakhir, pemindaian tertunda dan insiden | Telusuri bukti, tinjau pengecualian, cabut akses, isolasi situs dan pulihkan salinan |

### Beranda Admin, Reseller dan Customer

| Beranda | Informasi utama | Akses cepat |
| --- | --- | --- |
| Admin | Kesehatan server, kapasitas, insiden dan status layanan seluruh akun | Daftar situs, akun, modul, keamanan, backup dan monitoring |
| Reseller | Kuota terhadap alokasi reseller, akun yang dikelola dan status situs pelanggan | Akun, paket, daftar situs, penggunaan, keamanan dan identitas merek |
| Customer | Direktori alat hosting, informasi akun, domain utama dan penggunaan kuota | Cari alat, buka kategori, pilih layanan dan lanjutkan ke situs milik sendiri |

**Alat hosting untuk Customer**

- Tampilkan tujuh kelompok yang bisa dibuka dan ditutup secara mandiri atau sekaligus. Urutannya adalah Email, File, Database, Domain, Keamanan, Perangkat Lunak, serta Metrik dan Lanjutan. Setiap alat memiliki ikon dan nama. Sembunyikan kelompok kosong bila tidak ada fitur yang diizinkan.
- Tombol `/` memindahkan fokus ke pencarian alat. Filter langsung berdasarkan kategori, nama atau kata kunci seperti MySQL dan DNS. Enter membuka hasil pertama. Esc membersihkan filter dan mengembalikan keadaan kelompok sebelumnya. Ctrl+K atau Cmd+K tetap tersedia untuk pencarian global.
- Kolom kanan menampilkan pengguna, domain utama, alamat IP bersama, direktori utama, paket dan statistik pemakaian. Pada ponsel, ringkasan domain di atas kelompok alat mengarah ke rincian akun di bawahnya. Menu Monitoring membuka grafik dan peringatan. Ikon lonceng membuka daftar notifikasi.
- Jika ada beberapa situs, tampilkan ringkasan per situs sebelum pengguna memilih target. Tindakan pada satu situs tetap tunduk pada batas akses situs tersebut. Login khusus email tetap menuju webmail.

Prototipe memakai data statis dan pemilih peran untuk meninjau desain. Pada produk, server menentukan peran dan cakupan data dari sesi. Terapkan otorisasi sebelum mengirim angka agregat, hasil pencarian, grafik, tautan dan notifikasi. Menu tersembunyi saja tidak melindungi objek. Akun khusus email tetap masuk melalui webmail.

1. **Navigasi.** Sidebar dapat diperkecil di desktop dan dibuka sebagai laci di ponsel. Pencarian global melalui tombol, Ctrl+K atau Cmd+K menampilkan menu dan domain yang diizinkan. Enter membuka hasil, Esc menutup dialog dan mengembalikan fokus. Modul yang tidak tersedia tidak muncul di akses cepat pelanggan.
2. **Konteks situs.** Tampilkan domain, lingkungan, status HTTPS dan isolasi aktif sebelum tindakan. Pilihan situs membatasi daftar objek dan tindakan. Tampilkan dampak dan nama target sebelum operasi berisiko. Tahan pergantian situs bila ada draf yang belum disimpan.
3. **Monitoring.** Grafik mengikuti cakupan peran dan menyertakan satuan, rentang waktu dan usia sampel. Bedakan kondisi sehat, peringatan, data kedaluwarsa dan data belum tersedia lewat teks serta ikon. Saat server bermasalah, tampilkan dampak dan tautan pemeriksaan menurut izin pengguna.
4. **Preferensi.** Sediakan bahasa Indonesia dan Inggris, tema terang dan gelap serta navigasi keyboard. Simpan preferensi per pengguna. Branding reseller dapat mengubah nama, logo dan aksen untuk akun yang dikelolanya. Validasi kontras dan gunakan aset aman tanpa skrip. Identitas server dan audit tetap sama.

### Akun, peran, dan paket

| Peran | Hak standar | Batas |
| --- | --- | --- |
| Admin server | Mengatur layanan, firewall, pembaruan, kapasitas, backup, reseller dan pelanggan langsung | Akses dukungan ke konten melalui panel dibatasi waktu dan diaudit. Pemegang root sistem operasi tetap dipercaya. |
| Reseller | Membuat paket turunan, akun hosting, mengatur kuota dan menangguhkan akun miliknya | Tidak memperoleh root, akses lintas reseller, file, log aplikasi, kredensial, atau cadangan pelanggan secara otomatis |
| Pelanggan | Mengatur situs, database, domain, file, mailbox dan pemulihan dalam akun hosting sendiri | Tidak dapat mengubah paket, konfigurasi global, atau akun lain |
| Pengguna email | Masuk langsung ke webmail atau aplikasi email, mengatur filter dan preferensi pribadi | Hanya mailbox yang ditugaskan, tanpa akses ke panel hosting |

Admin bisa membuat akun hosting langsung tanpa reseller. Akun hosting adalah satuan penjualan dan kuota. Situs adalah satuan isolasi. Satu akun boleh memiliki beberapa situs. Identitas login terpisah dari akun hosting agar kelak pelanggan bisa mengundang pengembang untuk satu situs saja. Untuk versi awal, gunakan satu tingkat reseller.

**Contoh kuota** — Admin memberikan 100 GB dan 20 akun kepada reseller. Setelah reseller mengalokasikan delapan paket 10 GB, ia masih punya 20 GB dan 12 slot akun. Paket 25 GB berikutnya ditolak. Hindari penjualan melebihi alokasi secara default. Catat alokasi dan pemakaian aktual secara terpisah. Pesan kuota secara atomik saat membuat akun, lepaskan jika gagal, dan tetap hitung data akun yang ditangguhkan. Turun paket di bawah pemakaian saat ini harus ditolak tanpa menghapus data.

Batasi jumlah situs, database, worker dan kapasitas penyimpanan sesuai paket. Hitung seluruh situs dan proses latar belakang dalam anggaran akun. Domain alias tidak membuat runtime baru. Pisahkan biaya penyimpanan backup eksternal dari kuota file aktif. Ukur pemakaian database terpisah karena kuota volume situs tidak mencakup data MariaDB.

Model ini mengambil inspirasi dari [pengaturan reseller cPanel](https://docs.cpanel.net/knowledge-base/accounts/guide-to-reseller-accounts/) dan [penugasan akses situs CloudPanel](https://www.cloudpanel.io/docs/v2/admin-area/users/).

## Jalur pengelolaan, website, dan email

```mermaid
flowchart LR
    User[Pengguna panel] --> API[Panel dan API]
    API --> State[(Data panel dan antrean)]
    Agent[Agen lokal] -->|Soket antrean privat| API
    Agent -->|Operasi terbatas| Helper[Pengelola layanan lokal]
    Helper -.-> Proxy[Nginx atau OpenLiteSpeed]
    Helper -.-> A[Runtime A]
    Helper -.-> B[Runtime B]
    Web[Pengunjung] --> Proxy
    Proxy --> A
    Proxy --> B
    A --> DBA[(Database A di MariaDB bersama)]
    B --> DBB[(Database B di MariaDB khusus akun B)]
    Helper -.-> MailConfig[Konfigurasi email lokal]
    MailConfig -.-> SMTP[Postfix dan Rspamd]
    MailConfig -.-> IMAP[Dovecot]
    Internet[Server email lain] <-->|SMTP| SMTP
    SMTP -->|LMTP| IMAP
    Reader[Pengguna email] -->|HTTPS| Roundcube[Webmail Roundcube]
    Roundcube -->|IMAP| IMAP
    Roundcube -->|SMTP terautentikasi| SMTP
    IMAP --> Box[(Penyimpanan mailbox)]
```

Garis putus-putus menunjukkan pengelolaan konfigurasi. Pengunjung mengakses situs lewat web server yang dipilih. Jika panel berhenti, situs, SMTP, IMAP dan webmail tetap bisa menggunakan konfigurasi terakhir. Jika seluruh VPS berhenti, semua layanan di VPS tersebut ikut berhenti.

Web panel dan agen berjalan tanpa hak root. Agen mengakses antrean lokal dengan izin terbatas. Ia berbicara dengan pengelola layanan berhak tinggi melalui soket Unix privat. Komponen ini hanya menerima operasi yang telah ditentukan, misalnya membuat lingkungan situs atau mengganti versi PHP. Ia memeriksa target dan parameter terhadap kebijakan lokal. Ia menolak perintah shell bebas, jalur host dari pengguna, dan konfigurasi mentah. Tidak ada layanan pusat atau kredensial SSH antarmesin.

### Usulan teknologi untuk prototipe

- Gunakan systemd dan cgroups v2 pada setiap target Linux. Web server terpilih menangani HTTPS dan pengalihan domain. Panel, webmail dan situs memakai hostname, cookie khusus host, serta sesi berbeda. Larang pelanggan mengklaim hostname layanan tersebut.
- Usulan stack untuk prototipe adalah Rust untuk API (Axum), Python untuk agen dan pengelola layanan lokal, dengan ReactJS, TypeScript dan esbuild untuk antarmuka. Sajikan hasil build sebagai aset statis. Keputusan bahasa dan framework dapat ditinjau terpisah dari kebijakan isolasi.
- Simpan metadata panel dalam SQLite lokal privat dengan antrean penulisan singkat dan terukur. Panel dan agen lab saat ini berbagi database SQLite yang sama dalam mode WAL dengan `busy_timeout` 10 detik dan izin grup `hera-data`; pemisahan agen melalui API antrean lokal tanpa membuka file database panel masih rencana. [SQLite WAL](https://www.sqlite.org/wal.html) melayani satu penulis pada satu waktu. Ukur waktu tunggu tulis dan pindahkan penyimpanan jika terjadi kemacetan. Simpan log volume tinggi terpisah dengan rotasi.
- Gunakan satu model situs untuk dua cara menjalankan aplikasi. Panel menentukan kebijakan dan agen menerapkannya melalui systemd atau Podman rootless. Web server meneruskan permintaan dinamis ke endpoint privat situs. Batasi akses baca proses bersama ke aset publik yang diperlukan. Layanan email, webmail dan panel memiliki identitas layanan tersendiri di luar kedua mode situs.
- Gunakan MariaDB bersama atau khusus per akun sesuai paket. Simpan metadata panel dalam penyimpanan privat. Ukur biaya RAM saat idle, waktu mulai, beban WordPress dan Laravel, serta latensi database sebelum menetapkan kepadatan situs.

## Dukungan Multi OS bertahap

### Kandidat pengujian

Versi berikut merupakan usulan awal untuk VM x86-64. Semua berstatus **Direncanakan**. Gunakan pembaruan keamanan terkini yang tersedia untuk rilis yang diuji dan catat versi paket aktual. Tinjau kembali masa dukungan ketika setiap tahap dimulai.

| Tahap | Target awal | Paket dan keamanan | Fokus pengujian |
| --- | --- | --- | --- |
| 1 | [Ubuntu Server 24.04 LTS](https://documentation.ubuntu.com/release-notes/24.04/) | APT, AppArmor | Bangun installer acuan dengan Nginx, kedua mode isolasi dan email. Uji OpenLiteSpeed secara terpisah. |
| 2 | [Debian 13](https://www.debian.org/releases/trixie/) | APT, AppArmor | Periksa perbedaan versi paket, konfigurasi PHP, unit layanan, email dan Podman. |
| 3a | [AlmaLinux 9](https://wiki.almalinux.org/release-notes/) | DNF, SELinux enforcing | Tambahkan dukungan RPM, pemetaan label file, layanan dan integrasi firewalld. |
| 3b | [Rocky Linux 9](https://docs.rockylinux.org/releases/) | DNF, SELinux enforcing | Uji ulang paket, kebijakan SELinux, firewall dan pemulihan pada VM Rocky tersendiri. |

Tahap 3a dan 3b termasuk satu tahap perluasan keluarga Enterprise Linux. Hasil uji satu distribusi tidak otomatis berlaku untuk distribusi lain. Ketersediaan [paket OpenLiteSpeed](https://docs.openlitespeed.org/installation/) hanya salah satu syarat untuk membuka opsi tersebut di installer.

### Pembagian tanggung jawab

- **Inti Rust** menyimpan keadaan yang diinginkan untuk akun, situs, isolasi, database, DNS, email dan backup. Alur bisnis memakai operasi yang sama di semua distribusi.
- **Modul platform** mendeteksi ID dan versi dari `/etc/os-release`, arsitektur serta kemampuan sistem. Gunakan modul paket bersama untuk APT dan DNF, dengan pemetaan per distribusi untuk nama paket, sumber tepercaya, lokasi konfigurasi, unit systemd, pemilik layanan dan prosedur validasi. Jangan memilih dukungan hanya dari nilai `ID_LIKE`.
- **Keamanan** memeriksa kebijakan yang benar-benar aktif. Uji profil [AppArmor Ubuntu](https://documentation.ubuntu.com/security/security-features/privilege-restriction/apparmor/) dan [Debian](https://wiki.debian.org/AppArmor/HowToUse/) untuk agen dan runtime. Pada SELinux enforcing, siapkan konteks persisten untuk volume, soket dan file hasil restore. Jangan menonaktifkan kebijakan host untuk meloloskan instalasi.
- **Firewall** menggunakan satu pengelola aturan utama per host. Bila [firewalld](https://docs.rockylinux.org/latest/guides/security/firewalld/) aktif dan didukung, gunakan antarmukanya. Pilih nftables langsung hanya bila tidak ada pengelola lain yang bertentangan. Jika UFW atau pengelola lain belum didukung, tampilkan konflik sebelum menulis aturan. Pertahankan akses administrasi dan aturan di luar milik HeraPanel.

### Alur installer dan pembaruan

1. **Periksa tanpa mengubah server.** Deteksi distribusi, versi, arsitektur, systemd, cgroups v2, filesystem dan kuota, kapasitas RAM serta disk. Periksa layanan yang sudah aktif, port yang dipakai, kebijakan keamanan dan asal paket. Untuk Container, periksa juga dukungan Podman rootless, Quadlet, pemetaan UID/GID dan delegasi cgroup.
2. **Tampilkan rencana instalasi.** Cantumkan komponen, sumber paket, port, perubahan konfigurasi dan alasan fitur yang belum tersedia. Tahan instalasi jika prasyarat inti gagal. Jika hanya modul opsional yang tidak kompatibel, nonaktifkan pilihan tersebut. Jangan mengganti mode isolasi atau web server tanpa keputusan admin.
3. **Terapkan bertahap.** Verifikasi tanda tangan paket, simpan konfigurasi awal, catat perubahan per langkah dan validasi sebelum memuat ulang layanan. Instalasi ulang dengan pilihan yang sama harus aman tanpa menggandakan akun, kunci atau aturan firewall. Jika gagal, hentikan tahap terkait dan pulihkan konfigurasi yang dikelola. Laporkan perubahan paket yang belum dapat dibatalkan.
4. **Verifikasi hasil.** Periksa akses panel, situs contoh, log, kuota, HTTPS dan status layanan setelah reboot. Uji layanan tambahan sesuai modul yang dipilih, termasuk pengiriman email lokal bila Mail Server aktif. Tampilkan laporan per komponen. Simpan identitas platform dan versi paket untuk diagnosis serta pemulihan.
5. **Batasi dukungan sesuai bukti.** Catat hasil per distribusi, versi mayor, arsitektur, web server dan mode isolasi dengan status Direncanakan, Uji internal atau Didukung. Pisahkan pembaruan panel dari peningkatan versi mayor OS. Untuk perpindahan distro, usulkan instalasi bersih dan pemulihan data dengan Restic. Buat ulang konfigurasi, pemetaan pengguna dan label keamanan sesuai target sebelum mengalihkan trafik.

## Modular Installation dan Module Manager

### Profil instalasi

**Bawaan** berarti dipilih oleh profil. **Opsional** dapat ditambahkan saat instalasi. **Nanti** berarti tidak disertakan saat memilih profil itu dan dapat ditambahkan setelah instalasi. Semua pilihan mengikuti dukungan OS dan hasil pemeriksaan prasyarat.

| Kelompok modul | Minimal | Web Hosting | Full Hosting |
| --- | --- | --- | --- |
| HeraPanel Core, agen Python lab, SQLite dan Module Manager | Bawaan | Bawaan | Bawaan |
| Satu web server, PHP, isolasi situs dan File Manager | Bawaan | Bawaan | Bawaan |
| Security Core, monitoring pilot Python dan backup Restic | Bawaan | Bawaan | Bawaan |
| MariaDB | Opsional | Bawaan | Bawaan |
| Git Deployment, WordPress Manager dan Laravel Manager | Opsional | Bawaan | Bawaan |
| Mail Server dan webmail Roundcube | Nanti | Opsional | Bawaan |
| PowerDNS Authoritative | Nanti | Opsional | Bawaan |
| Pengelolaan reseller | Nanti | Opsional | Bawaan |

Usulan pilot internal memakai **Web Hosting dengan Mail Server dan Roundcube**. Ini memenuhi kebutuhan website dan email sambil mempertahankan DNS eksternal. PowerDNS dan reseller dapat ditambahkan saat dibutuhkan. Gunakan Minimal sebagai pembanding biaya dasar, lalu uji Full Hosting sebelum menawarkan paket komersial.

Memasang modul tidak langsung mengaktifkan layanan publik setiap domain. Aktivasi email tetap memerlukan verifikasi domain dan pemeriksaan MX. DNS eksternal tetap bisa dipakai tanpa PowerDNS. Backup Restic tampil sebagai **Perlu konfigurasi** sampai tujuan dan kunci siap. Status perlindungan eksternal mengikuti hasil penyalinan terakhir.

### Aturan dependensi

| Pilihan admin | Perilaku yang diharapkan |
| --- | --- |
| Menambahkan Roundcube | Sertakan layanan email lokal beserta runtime PHP dan penyimpanan preferensi webmail dalam rencana perubahan. Tampilkan semua dependensi sebelum pemasangan. |
| Menambahkan WordPress Manager pada Minimal | Sertakan MariaDB bila belum terpasang. Situs PHP sederhana tetap dapat dibuat tanpa database. |
| Menonaktifkan Git Deployment | Hentikan pemicu dan selesaikan atau batalkan antrean terlebih dahulu. Pertahankan rilis aktif dan data persisten. Jangan mengubah sumber kode situs menjadi Manual secara otomatis. |
| Menonaktifkan MariaDB, email atau PowerDNS | Tahan perubahan selama masih ada database, mailbox, rute email, zona yang didelegasikan atau layanan aktif yang bergantung padanya. Tampilkan objek terdampak dan langkah migrasi. |
| Menonaktifkan reseller | Wajibkan pengalihan kepemilikan akun dan peninjauan kuota terlebih dahulu. Jangan menghapus akun pelanggan. |
| Mengganti profil | Bandingkan modul yang diminta dengan kondisi aktual. Pertahankan modul tambahan yang sudah terpasang. Penonaktifan memerlukan tindakan terpisah. Pergantian web server mengikuti alur migrasi tersendiri. |

### Siklus pengelolaan modul

1. **Inventaris.** Gunakan katalog modul resmi dengan ID, versi, kompatibilitas OS, dependensi, konflik, paket, port, kebutuhan sumber daya, lokasi data dan pemeriksaan kesehatan. Pisahkan status terpasang, diaktifkan dan sehat. Simpan profil awal serta penyesuaian admin agar pembaruan tidak mengembalikan pilihan lama.
2. **Tinjau.** Hanya admin server dapat mengubah modul. Tampilkan perubahan paket, disk, port, layanan yang perlu dimulai ulang dan akun terdampak. Tolak dependensi melingkar, konflik atau perubahan yang menghilangkan perlindungan wajib. Reseller hanya dapat membagi fitur aktif dalam batas paket.
3. **Terapkan.** Gunakan perencana yang sama untuk installer dan dashboard. Kunci perubahan paket per server, pasang dependensi terlebih dahulu dan simpan progres agar pekerjaan dapat dilanjutkan. Sebelum pembaruan berisiko, verifikasi titik pemulihan konfigurasi dan data. Periksa ulang izin dan dependensi sebelum perubahan diterapkan.
4. **Verifikasi.** Periksa layanan, rute, kuota dan aturan firewall yang terkait. Aktifkan fitur bagi akun yang berhak setelah pemeriksaan berhasil. Jika gagal, pertahankan konfigurasi terakhir yang berfungsi bila aman, tandai langkah yang gagal dan laporkan migrasi data yang memerlukan pemulihan manual.
5. **Nonaktifkan.** Hentikan hanya layanan, pemicu dan aturan akses yang khusus untuk modul itu. Pertahankan data, konfigurasi serta dependensi yang masih dipakai modul lain. Penghapusan data permanen berada di luar alur penonaktifan. Catat pelaku, versi, waktu, dampak dan hasil setiap tindakan.

## Pilihan web server saat instalasi

Installer menyimpan `web_server` sebagai `nginx` atau `openlitespeed` di konfigurasi server. Periksa dukungan versi sistem operasi, ketersediaan paket dan penggunaan port 80/443 sebelum membuat perubahan. Jika ada layanan yang sudah memakai port tersebut, hentikan instalasi dengan penjelasan konflik. Pasang dan jalankan hanya pilihan admin pada port publik. Tampilkan pilihan aktif di halaman server. Pergantian web server pada instalasi berjalan memerlukan rencana migrasi tersendiri.

| Web server | Isolasi situs | Jalur permintaan aplikasi |
| --- | --- | --- |
| Nginx | Native | FastCGI melalui soket Unix privat menuju PHP-FPM khusus situs yang dikelola systemd. |
| Nginx | Container | Reverse proxy HTTP ke layanan web privat di container situs. PHP-FPM hanya dapat diakses dari dalam lingkungan situs. |
| OpenLiteSpeed | Native | LSAPI menuju proses LSPHP dengan identitas dan soket khusus situs. Verifikasi sandbox systemd serta cgroup pada proses aktual sebelum mengaktifkan profil ini. |
| OpenLiteSpeed | Container | Reverse proxy HTTP ke lingkungan privat yang sama dengan profil Container Nginx. Pertahankan PHP-FPM di dalamnya agar image situs dapat digunakan di kedua instalasi. |

OpenLiteSpeed menyediakan konfigurasi PHP global yang dapat memakai satu identitas bersama. HeraPanel harus membuat pemetaan per virtual host dan menolak profil Native bila isolasi proses tidak dapat dibuktikan. Jangan beralih diam-diam ke konfigurasi global. Rujukan teknis mencakup [FastCGI Nginx](https://nginx.org/en/docs/http/ngx_http_fastcgi_module.html), [aplikasi PHP per virtual host OpenLiteSpeed](https://docs.openlitespeed.org/config/php/externalapp/) dan [reverse proxy OpenLiteSpeed](https://docs.openlitespeed.org/config/reverseproxy/).

### Penerapan konfigurasi

1. Simpan domain, profil aplikasi, root publik, identitas situs, versi PHP, sertifikat, batas unggahan, status karantina dan kebijakan cache dalam model bersama. Agen menentukan endpoint privat dari inventaris situs. Pelanggan tidak boleh memasukkan alamat backend atau potongan konfigurasi server mentah.
2. Modul Nginx dan OpenLiteSpeed menerjemahkan model tersebut ke konfigurasi masing-masing. Keduanya wajib mendukung HTTPS, pengalihan domain, permalink WordPress, Laravel dengan root `public/`, log per situs dan halaman karantina. Tolak domain yang tidak terdaftar. Jika fitur khusus seperti LSCache belum lolos uji pada kombinasi yang aktif, sembunyikan opsi tersebut.
3. Simpan revisi terakhir yang berfungsi. Kunci perubahan per server, uji konfigurasi kandidat dengan [pemeriksa Nginx](https://nginx.org/en/docs/switches.html) atau [pemeriksa OpenLiteSpeed](https://docs.openlitespeed.org/commands/), lalu terapkan secara bertahap. Jika validasi gagal, jangan memuat konfigurasi kandidat.
4. Verifikasi sertifikat, rute situs, panel dan webmail setelah pemuatan ulang. Bila gagal, pulihkan revisi sebelumnya sambil mempertahankan karantina dan pencabutan akses yang masih berlaku. Catat hasil dan alasan kegagalan. Pastikan cache lama tidak dapat menyajikan situs yang dikarantina atau konten privat pengguna lain.

### Cara menekan penggunaan RAM

- Untuk PHP-FPM gunakan `pm = ondemand`, batasi `pm.max_children`, lalu ukur jeda permintaan pertama dan sesuaikan `pm.process_idle_timeout`. Yang berhenti saat sepi adalah worker PHP. Proses induk PHP-FPM, layanan web internal dan proses pendukung container tetap memakai memori. Lihat [pengaturan PHP-FPM](https://www.php.net/manual/en/install.fpm.configuration.php). Untuk LSPHP, ukur jumlah proses aktif, waktu idle dan penggunaan memori dengan pengaturan khusus LSAPI.
- Aktifkan worker Laravel hanya bagi aplikasi yang membutuhkannya. Masukkan worker permanen, scheduler, tugas Composer, dan cache opcode per situs ke perhitungan kapasitas. Hindari menjalankan pekerjaan berat bersamaan.
- Pakai metrik sistem dan cgroups dengan histori lokal terbatas untuk rilis internal. Jadikan pemantauan jangka panjang dan pemindaian antivirus yang berat sebagai opsi setelah pengukuran. Filter spam dan batas pengiriman tetap aktif.
- Prioritaskan layanan sistem, database dan email. Jika memori menipis, batasi konkurensi atau kurangi jumlah situs. Pertahankan pemisahan izin dan runtime. Jangan menjadikan swap sebagai kapasitas normal.

## Isolasi hibrida per situs

### Aturan pemilihan

| Kondisi | Keputusan awal | Contoh |
| --- | --- | --- |
| Hanya tim internal yang dapat mengubah kode, dependensi dan plugin. Aplikasi cocok dengan profil standar. | Native setelah disetujui admin | Laravel internal atau WordPress dengan pemasangan plugin dibatasi ke operator |
| Aplikasi terkelola memerlukan dependensi khusus atau pengguna lain dapat mengubah plugin dalam cakupan yang diawasi | Container dengan image yang disetujui operator | WordPress klien terkelola atau aplikasi dengan ekstensi PHP khusus |
| Pengelola kode belum diketahui | Tunda publikasi dan minta admin mengklasifikasikan situs | Situs hasil impor tanpa informasi hak akses |
| Pelanggan publik bebas menjalankan kode sembarang | Di luar cakupan pilot. Evaluasi sandbox tambahan atau VM sebelum membuka layanan | Pendaftaran hosting publik dengan akses shell bebas |

Kedua mode berbagi kernel Linux host. Container memberi pemisahan tambahan untuk lingkungan proses dan dependensi. Kekuatan pemisahan tetap bergantung pada konfigurasi. [Panduan isolasi beban kerja multi-tenant](https://kubernetes.io/docs/concepts/security/multi-tenancy/#sandboxing-containers) membahas risiko kernel bersama.

### Implementasi kedua mode

| Aspek | Native | Container |
| --- | --- | --- |
| Identitas dan proses | UID/GID khusus situs, unit systemd sistem dengan pengguna non-root, PHP-FPM atau LSPHP khusus situs sesuai web server | Pengguna host khusus situs, Podman rootless dengan Quadlet per UID, proses aplikasi non-root dan PHP-FPM sendiri |
| File | Lingkungan filesystem minimal dengan direktori aplikasi dan dependensi yang diperlukan saja. Gunakan `ProtectSystem=strict`, `PrivateTmp=yes` dan izin tulis eksplisit. Lindungi data lain dari pembacaan dengan pembatasan mount dan izin Linux. | Image dipatok ke digest yang disetujui, root filesystem hanya baca, volume data situs dan direktori sementara terpisah. Jangan pasang direktori umum host atau soket Podman. |
| Hak proses | `NoNewPrivileges=yes`, hilangkan capability yang tidak diperlukan, batasi perangkat dan akses proses lain | Larang mode privileged dan namespace host, hilangkan capability, aktifkan no-new-privileges dan profil seccomp |
| Jaringan | Namespace jaringan per situs dengan aturan keluar yang dikelola host | Jaringan privat per situs dengan jalur keluar yang dapat dibatasi dan diverifikasi. Uji jalur IPv4, IPv6 serta akses host dari jaringan rootless. |
| Kuota | Kelompokkan layanan aplikasi dan pekerjaan situs dalam satu slice systemd | Batasi keseluruhan proses pada slice pengguna khusus situs, termasuk proses pendukung container. Verifikasi delegasi cgroups v2. |

Rujukan konfigurasi meliputi [sandbox systemd](https://man7.org/linux/man-pages/man5/systemd.exec.5.html), [kontrol sumber daya systemd](https://man7.org/linux/man-pages/man5/systemd.resource-control.5.html), [Quadlet rootless](https://docs.podman.io/en/latest/markdown/podman-systemd.unit.5.html), dan [opsi keamanan Podman](https://docs.podman.io/en/latest/markdown/podman-run.1.html).

### Penegakan kebijakan

1. Simpan mode yang diminta, mode yang diwajibkan, alasan, revisi kebijakan, hasil pemeriksaan terakhir dan mode aktif terverifikasi per situs. Hanya admin yang bisa menyetujui Native. Reseller dapat mewajibkan Container dalam paket. Pengguna dan reseller tidak boleh melonggarkan ketentuan admin.
2. Evaluasi ulang sebelum publikasi, setelah reboot, dan sebelum memperluas izin deployment, penulisan kode melalui SFTP atau File Manager, instalasi plugin atau akses pengembang. Tahan hak baru sampai lingkungan yang diwajibkan siap. Jalankan cron, Composer, perintah CLI dan worker dengan batas yang sama seperti proses web.
3. Gunakan batas CPU, memori dan jumlah proses per situs. Untuk akun campuran, pastikan jumlah alokasi situs dalam paket tidak melampaui anggaran akun. Terapkan kuota disk dan inode melalui filesystem. Periksa batas yang benar-benar berlaku pada proses, termasuk proses turunan.
4. Jika kontrol wajib gagal, tolak aktivasi, catat penyebab dan tampilkan tindakan perbaikan. Jika kontrol hilang pada situs aktif, isolasi situs terdampak dan beri tahu admin. Jangan mengalihkan Container ke Native secara otomatis saat Podman gagal atau RAM menipis.

### Perpindahan mode

1. Admin memilih situs dan target. Agen memeriksa kompatibilitas PHP, ekstensi, kapasitas untuk dua lingkungan sementara, pemetaan UID/GID, izin volume dan backup yang dapat dipulihkan. Perpindahan ke Native membutuhkan peninjauan kode serta pencabutan hak yang tidak sesuai.
2. Siapkan target privat dari salinan data dengan database uji, tanpa cron, worker, SMTP dan transaksi eksternal. Uji kesehatan aplikasi, batas isolasi dan kuota. Pertahankan sumber selama pemeriksaan.
3. Jadwalkan jendela pemeliharaan singkat. Hentikan penulisan dan pekerjaan lama, sinkronkan perubahan terakhir, lalu sambungkan target ke database produksi tanpa mengubah skema. Verifikasi target sebelum mengalihkan rute. Hanya satu lingkungan boleh menulis dan menjalankan scheduler.
4. Jika gagal sebelum penulisan dibuka, kembalikan rute hanya bila sumber masih memenuhi kebijakan. Setelah ada penulisan baru, sinkronkan data terbaru dan verifikasi konsistensi sebelum kembali. Jika sumber tidak lagi diizinkan, pertahankan halaman pemeliharaan. Catat hasil dan jangan sentuh mailbox, MX, atau data situs lain.

## Batas isolasi

| Area | Kebijakan awal |
| --- | --- |
| Identitas | Setiap situs mempunyai identitas sistem tersendiri, termasuk dua situs milik pelanggan yang sama. Alias domain untuk aplikasi yang sama boleh berbagi lingkungan. |
| Proses | Jalankan aplikasi dengan pengguna non-root. Pisahkan runtime, proses latar belakang, tugas terjadwal, dan direktori sementara per situs. |
| File | Pasang hanya volume yang dimiliki situs. Batasi lokasi yang bisa ditulis sesuai kebutuhan aplikasi. Pengelola file dan SFTP tunduk pada batas yang sama, termasuk saat mengikuti tautan atau mengekstrak arsip. |
| Jaringan | Tolak akses langsung antarruntime, layanan manajemen, dan metadata cloud. Izinkan koneksi yang diperlukan ke database dan layanan eksternal. Uji kebijakan IPv4 dan IPv6. |
| Database | Gunakan database dan kredensial berbeda per situs dengan hak terbatas. Pisahkan data panel dari layanan database pelanggan. Satu mesin database bersama tetap mempunyai risiko perebutan sumber daya. |
| Kapasitas | Tetapkan batas CPU, RAM, proses, kapasitas disk, jumlah file, dan rotasi log. Batasi koneksi database dan sisakan kapasitas untuk layanan inti. |
| Panel | Periksa izin di server pada setiap permintaan, unduhan, dan eksekusi tugas. Tolak jika akses tidak diberikan. Wajibkan MFA untuk operator, verifikasi ulang untuk pemulihan dan penghapusan, serta catat pelaku, target, waktu, dan hasil tanpa merekam rahasia. |

Pemisahan pool saja tidak mencukupi. [Manual PHP-FPM](https://www.php.net/manual/en/install.fpm.configuration.php) menjelaskan bahwa pool dapat berbagi OPcache. Untuk container, ikuti [panduan OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Docker_Security_Cheat_Sheet.html) dan tetapkan [batas sumber daya](https://docs.docker.com/engine/containers/resource_constraints/). Untuk pemeriksaan hak akses, gunakan [panduan otorisasi OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html).

## File Manager dan editor CodeMirror 6

### Alur pengguna

Pengguna membuka **Situs → File Manager**. Nama domain dan jalur relatif selalu terlihat agar pengguna mengenali situs yang sedang diedit. Tampilkan struktur folder di kiri, daftar file di tengah dan panel detail atau editor di kanan. Pada layar sempit, buka editor satu layar penuh dengan tombol kembali ke folder asal.

| Area | Perilaku |
| --- | --- |
| Folder dan file | Buat, unduh, salin, pindah, ubah nama, pilih banyak file dan cari berdasarkan nama. Muat isi folder besar per halaman. Batasi semua operasi pada situs aktif. |
| Transfer | Dukung seret dan lepas, indikator kemajuan, jeda, lanjut dan batal. Sediakan tombol pilih file untuk pengguna keyboard dan perangkat sentuh. |
| Editor | Buka beberapa tab dengan penanda perubahan, nomor baris, pewarnaan sintaks PHP, HTML, CSS, JavaScript dan JSON, cari dan ganti, undo/redo serta Ctrl+S atau Cmd+S. |
| Pratinjau | Tampilkan teks sebagai teks biasa dan gambar raster yang tervalidasi. Sediakan pratinjau PDF pada origin terpisah tanpa cookie panel. Tampilkan HTML, SVG dan kode sebagai sumber teks. Format tanpa pratinjau aman hanya dapat diunduh. |
| Arsip | Buat dan ekstrak ZIP, TAR dan TAR.GZ. Untuk GZIP tunggal, kompres atau dekompres satu file. Tampilkan tujuan dan konflik nama sebelum menerapkan perubahan. |
| Izin dan sampah | Tampilkan izin baca, tulis dan eksekusi. Batasi perubahan sesuai kebijakan situs. Saat dihapus, pindahkan file ke tempat sampah privat per situs dengan tanggal kedaluwarsa, ukuran dan lokasi asal. |

### Membuka dan menyimpan file

1. React memuat [CodeMirror 6](https://codemirror.net/docs/guide/) dan paket bahasa saat dibutuhkan. Usulan awal membatasi edit teks UTF-8 hingga 2 MiB per file agar tab editor tetap responsif. Batas ini tidak berlaku untuk unggahan. Berikan unduhan atau pratinjau sebagian untuk teks besar dan hindari penyuntingan biner. Pertahankan format akhir baris dan penanda encoding saat menyimpan.
2. API Rust mengirim isi dan penanda revisi kuat (ETag). Saat menyimpan, kirim [If-Match](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/If-Match). Periksa ulang izin, status karantina dan versi file. Urutkan operasi tulis dari panel per target. Jika versi berubah, kembalikan HTTP 412, pertahankan draf dan tampilkan perbedaan melalui [CodeMirror MergeView](https://github.com/codemirror/merge). Pengguna dapat memuat ulang, menggabungkan perubahan atau menyimpan salinan dalam folder yang diizinkan.
3. Tulis ke file sementara yang terlindungi di filesystem yang sama. Periksa hasil, terapkan pemilik dan izin yang disetujui, lalu ganti target secara atomik. Pertahankan file lama bila penulisan gagal. Untuk perubahan dari SFTP, deployment atau aplikasi yang tidak memakai kunci panel, periksa lagi revisi sebelum penggantian. Catat risiko perubahan serentak dari penulis eksternal dan gunakan jendela pemeliharaan untuk perubahan kritis.
4. Tampilkan konfirmasi sebelum menutup tab berisi draf atau berpindah situs. Pisahkan hak mengedit kode dan melihat rahasia seperti `.env` dan `wp-config.php`. Jangan simpan isi atau selisih file sensitif di log, penyimpanan browser persisten atau cache bersama. Catat pelaku, situs, tindakan, revisi dan hasil untuk audit.

### Unggahan, arsip dan pemulihan

- Gunakan [protokol tus](https://tus.io/protocols/resumable-upload) untuk melanjutkan unggahan dari posisi terakhir yang dikonfirmasi server. Ikat sesi ke pengguna, situs, tujuan, ukuran dan masa berlaku. Periksa izin setiap permintaan. Setelah koneksi putus, verifikasi kecocokan file sumber sebelum melanjutkan. Tulis bertahap ke lokasi privat di luar root publik tanpa memuat seluruh file ke RAM.
- Pesan kuota secara atomik saat transfer dimulai. Hitung ruang sementara, hasil ekstraksi, jumlah file dan isi tempat sampah. Hindari menghitung data dua kali ketika file sementara dipindahkan menjadi file aktif. Bersihkan sesi yang batal atau kedaluwarsa dan lepaskan reservasinya.
- Ekstrak dalam direktori sementara terisolasi. Batasi ukuran aktual setelah dekompresi, jumlah entri, kedalaman folder dan waktu kerja. Tolak jalur absolut atau keluar dari situs, symlink, hard link dan file perangkat di dalam arsip. Jangan menyalin pemilik dan bit izin khusus dari arsip. Jika pemeriksaan gagal, pertahankan direktori tujuan. Ikuti [panduan unggahan OWASP](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html).
- Periksa hasil unggahan atau ekstraksi dengan pemindai yang tersedia. Ikat hasil ke isi file yang diperiksa. Bila pemindaian diwajibkan, tahan publikasi sampai pemeriksaan selesai. Bila pemindai tidak tersedia dan kebijakan mengizinkan unggahan, tampilkan status **Belum dipindai**. Pisahkan temuan mencurigakan untuk ditinjau admin.
- Pulihkan file dari tempat sampah setelah memeriksa izin dan lokasi tujuan. Jika nama sudah dipakai, tawarkan nama baru atau batalkan. Minta konfirmasi saat mengosongkan sampah atau menghapus permanen. Pemulihan dari backup eksternal tetap tersedia terpisah.

### Batas akses

Pekerja Python non-root beroperasi dalam lingkungan terisolasi dengan volume situs yang ditugaskan. Panel tidak menerima jalur absolut host dari browser. Buka target relatif terhadap direktori situs menggunakan mekanisme seperti [openat2](https://man7.org/linux/man-pages/man2/openat2.2.html) dengan batas direktori dan larangan mengikuti symlink. Terapkan pada sumber, tujuan dan direktori induk. Tampilkan tautan seperti `public/storage` milik Laravel tanpa menelusurinya melalui File Manager. Pengguna mengelola file melalui direktori asli yang diizinkan.

Pisahkan hak membaca, mengunduh, menulis konten, mengubah kode, mengubah izin dan menghapus permanen. Periksa semua jalur penulisan termasuk penggantian nama, pemulihan, ekstraksi, dan pemindahan file. Izin unggah media tidak memberi hak menerbitkan kode. Perlakukan hak menerbitkan kode sebagai akses tepercaya ke rahasia yang dapat dibaca aplikasi, meskipun panel menyembunyikan file konfigurasi. Reseller tidak otomatis memperoleh akses file. Pencabutan akses, perpindahan mode atau karantina membatalkan otorisasi sesi lama dan menahan pekerjaan yang belum diterapkan.

## Hybrid Deployment per situs

### Memilih sumber kode

| Pilihan | Alur publikasi | Perilaku File Manager dan SFTP |
| --- | --- | --- |
| Manual | Unggah file atau arsip ke folder kerja. Tinjau daftar perubahan dan pilih **Terbitkan** untuk membuat rilis. | Pengguna berizin dapat mengedit folder kerja melalui CodeMirror dan melanjutkan transfer. Unggahan yang belum lengkap tidak masuk rilis. |
| Git dengan persetujuan | Hubungkan GitHub, GitLab atau Bitbucket, tentukan cabang dan tinjau commit yang akan dirilis. Pengguna berizin memilih **Terbitkan**. | Kode rilis hanya baca. Perubahan kode masuk melalui repositori. Pengelolaan media tetap tersedia sesuai izin. |
| Git otomatis | Setelah diaktifkan per lingkungan, push ke cabang terpilih memicu antrean deployment untuk commit terverifikasi. | Hak akses sama seperti Git dengan persetujuan. Tampilkan versi aktif dan tautan riwayat rilis. |

Usulan pilot menggunakan Manual untuk situs baru dan persetujuan produksi untuk situs yang baru dihubungkan ke Git. Contoh untuk Laravel, push ke cabang utama dapat menerbitkan versi uji ke staging. Operator memeriksa hasil sebelum mempromosikan artefak yang sama ke produksi. Auto-deploy produksi tetap tersedia sebagai pilihan eksplisit.

Saat berganti sumber, hentikan pemicu lama, selesaikan atau batalkan pekerjaan yang masih berjalan, simpan titik pemulihan, lalu tampilkan perbedaan antara rilis aktif, draf dan sumber baru. Jangan hapus draf atau menerbitkan perubahan tanpa persetujuan. Jika kembali ke Manual, isi folder kerja dari rilis aktif tanpa membawa metadata Git atau rahasia. Evaluasi ulang kebijakan isolasi sebelum memberi hak mengubah kode.

### Paket, izin dan repositori

- Admin menentukan fitur yang tersedia, jumlah lingkungan staging, batas waktu build, kuota penyimpanan rilis dan jumlah pekerjaan bersamaan. Reseller hanya dapat membagi fasilitas dalam batas paket. Pisahkan hak mengunggah draf, menghubungkan repositori, mengelola rahasia, menerbitkan produksi, menjalankan migrasi dan melakukan rollback.
- Gunakan kredensial baca terbatas ke repositori yang dipilih. Simpan di luar direktori aplikasi. Perlakukan orang yang dapat mengubah cabang auto-deploy produksi sebagai penerbit kode produksi. Verifikasi izin kembali saat pekerjaan dimulai dan sebelum aktivasi. Batalkan pekerjaan lama jika sumber atau hak akses berubah, atau situs masuk karantina.
- Terima webhook melalui HTTPS dan periksa tanda tangan sesuai penyedia, identitas repositori, jenis event dan cabang. Catat ID pengiriman untuk mengabaikan duplikat. Verifikasi commit melalui sumber tepercaya dan pasang antrean sebelum merespons. Jangan terbitkan commit lama dari event yang datang terlambat. Abaikan event dari fork dan pull request untuk produksi. Acuan integrasi meliputi [GitHub](https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks), [GitLab](https://docs.gitlab.com/user/project/integrations/webhooks/) dan [Bitbucket Cloud](https://support.atlassian.com/bitbucket-cloud/docs/manage-webhooks/).

### Siklus rilis

1. **Persiapan.** Kunci pekerjaan per situs dan lingkungan. Catat pengguna atau event pemicu, ID rilis, commit atau checksum unggahan, versi runtime dan revisi konfigurasi. Periksa kuota, ketersediaan backup dan status isolasi. Untuk VPS kecil, mulai dengan satu build berat per server.
2. **Build.** Siapkan direktori baru dari salinan draf yang konsisten atau commit yang dipilih. Jalankan pekerjaan tanpa root, dengan batas CPU, RAM, proses, disk, waktu dan jaringan. Pisahkan proses pengambilan kode dari eksekusi kode pelanggan. Jangan teruskan kunci Git, soket pengelolaan, kredensial backup atau rahasia produksi ke build. Gunakan dependensi terkunci dan profil perintah yang disetujui. Perlakukan skrip dan plugin [Composer](https://getcomposer.org/doc/faqs/how-to-install-untrusted-packages-safely.md) sebagai kode aplikasi.
3. **Uji.** Jalankan pemeriksaan sintaks, syarat runtime dan tes aplikasi di lingkungan privat. Staging memakai database, kredensial, penyimpanan media dan antrean sendiri. Gunakan data uji atau salinan tersamarkan. Batasi akses staging dan nonaktifkan pengiriman email nyata, transaksi pembayaran dan pekerjaan terjadwal produksi.
4. **Persiapan produksi.** Hubungkan hanya direktori persisten milik situs dan rahasia lingkungan yang benar melalui agen. Periksa kembali kesiapan layanan. Sebelum migrasi database atau perubahan berisiko, wajibkan titik pemulihan Restic yang lengkap. Bila skema baru tidak kompatibel dengan versi lama, gunakan jendela pemeliharaan dan hentikan proses penulis.
5. **Aktivasi.** Untuk Native, agen mengganti penunjuk rilis aktif secara atomik pada filesystem yang sama. Untuk Container, siapkan target privat dan alihkan rute setelah lulus pemeriksaan. Aplikasi tidak boleh mengubah penunjuk tersebut. Jika RAM tidak cukup untuk dua runtime, tawarkan jendela pemeliharaan. Pengalihan rute tidak membuat migrasi database ikut atomik.
6. **Verifikasi.** Periksa respons HTTPS, versi aplikasi yang dilayani, akses database dan status worker. Muat ulang proses yang menyimpan kode lama dan pastikan hanya satu scheduler produksi aktif. Simpan hasil beserta log yang telah disamarkan. Perbarui acuan integritas file setelah rilis disetujui dan terverifikasi.
7. **Pemulihan.** Jika build gagal, pertahankan rilis aktif. Setelah aktivasi, rollback otomatis hanya boleh dilakukan bila aplikasi sebelumnya tetap kompatibel dengan skema dan konfigurasi sekarang. Jika kompatibilitas tidak pasti, tahan penulisan dan minta keputusan operator. Jangan otomatis mengembalikan database, menghapus unggahan baru, atau membatalkan transaksi bisnis. Pertahankan setidaknya satu rilis terakhir yang sehat sebelum membersihkan versi lama.

### Pengaturan aplikasi

| Modul | Keputusan desain |
| --- | --- |
| Environment Manager | Pisahkan konfigurasi per situs dan lingkungan. Simpan rahasia terenkripsi, sembunyikan nilainya dari riwayat dan tolak file rahasia produksi dari artefak. Perubahan konfigurasi memiliki revisi sendiri. |
| Laravel Manager | Sediakan Composer, tindakan Artisan terpilih, pratinjau migrasi, scheduler dan pengaturan queue worker. Pertahankan unggahan pengguna di penyimpanan persisten, buat cache konfigurasi per rilis setelah injeksi rahasia, dan muat ulang worker mengikuti [panduan deployment Laravel](https://laravel.com/docs/13.x/deployment). |
| WordPress Manager | Sediakan instalasi, cloning, staging dan pembaruan terkelola. Simpan unggahan serta konfigurasi situs di luar rilis kode. Pada mode Git, perubahan plugin dan tema masuk melalui repositori. Pada mode Manual, siapkan pembaruan di folder kerja dan terbitkan setelah diuji. |
| Riwayat rilis | Tampilkan sumber, pembuat, waktu, durasi, status setiap langkah, versi aktif dan kelayakan rollback. Tandai rilis yang membutuhkan pemulihan data manual. Promosi staging hanya membawa artefak kode yang diperiksa. |

## Hybrid Database per akun hosting

Satu akun hosting bisa berisi beberapa situs. Untuk pilot, semua database situs dalam akun mengikuti satu mode agar kuota, backup dan migrasi mudah dipahami. Jika pelanggan hanya membutuhkan pemisahan khusus untuk satu aplikasi, admin dapat menempatkannya di akun hosting tersendiri.

| Aspek | Shared | Dedicated |
| --- | --- | --- |
| Layanan | Satu proses MariaDB melayani beberapa akun | Satu proses MariaDB untuk satu akun hosting pada VPS yang sama |
| Akses | Setiap situs hanya dapat mengakses database yang ditugaskan | Hak per situs tetap berlaku, termasuk antarsitus dalam akun yang sama |
| Sumber daya | Batasi koneksi per pengguna dan pantau penggunaan ruang. CPU, RAM dan I/O proses dipakai bersama. | Gunakan unit systemd, cgroup, direktori data, volume berkuota dan identitas layanan sendiri. Cadangkan RAM sebelum aktivasi. |
| Gangguan | Restart MariaDB bersama memengaruhi semua akun Shared | Restart instance khusus hanya menargetkan akun terkait. Kegagalan host tetap berdampak ke kedua mode. |

**Contoh** — Akun agensi dengan tiga situs WordPress memakai Shared dengan tiga database dan tiga kredensial terpisah. Akun toko dengan Laravel dan WordPress dapat memakai satu instance Dedicated dengan dua database dan dua kredensial. Penempatan situs di Container tidak mengharuskan pembuatan instance database baru.

### Pembuatan dan kuota

1. Admin menetapkan jumlah instance khusus yang boleh dialokasikan reseller. Saat pembuatan akun, pesan slot, anggaran memori dan ruang penyimpanan secara atomik. Jika kapasitas tidak cukup, tampilkan alasan dan tahan permintaan. Jangan otomatis menurunkan Dedicated ke Shared.
2. Agen mencatat hubungan akun, situs, instance, database dan pengguna. Untuk tiap instance, pisahkan direktori data, konfigurasi, log, soket dan port privat jika TCP digunakan. Batasi akses jaringan dari situs ke endpoint yang ditugaskan. Jangan buka MariaDB ke internet secara bawaan. Lihat [panduan menjalankan beberapa proses MariaDB](https://mariadb.com/docs/server/server-management/starting-and-stopping-mariadb/running-multiple-mariadb-server-processes).
3. Berikan hak hanya pada database situs terkait. Pisahkan izin aplikasi dari izin administrasi dan backup. Jangan berikan hak global atau kredensial pengelola instance kepada pelanggan. Lindungi rahasia dari log dan backup konfigurasi tanpa enkripsi. Reseller hanya menerima ringkasan kuota serta status.
4. Gunakan batas koneksi per pengguna seperti `MAX_USER_CONNECTIONS` dan hitung total anggaran koneksi seluruh pengguna akun. Sisakan kapasitas untuk operasi admin dan backup. Pada Shared, tampilkan ukuran database sebagai estimasi, beri peringatan dan batasi pembuatan database baru jika alokasi habis. Ini tidak menjamin batas keras untuk pertumbuhan tabel atau beban CPU per akun. Lihat [batas sumber daya akun MariaDB](https://mariadb.com/docs/server/reference/sql-statements/account-management-sql-statements/create-user).
5. Pada Dedicated, pantau ruang untuk data, log dan file sementara sebelum volume penuh. Ukur memori saat aktif dan saat backup sebelum menambah instance. Cadangkan metadata panel SQLite, email dan preferensi webmail secara terpisah. PostgreSQL dan Redis untuk aplikasi pelanggan menjadi opsi lanjutan. Redis privat milik Rspamd tetap khusus layanan email.

### Migrasi Shared dan Dedicated

1. Admin meninjau daftar situs terdampak, versi MariaDB, kompatibilitas tabel, collation, nama database tujuan, hak akses, trigger, event, routine, serta ruang sementara. Pastikan backup dapat dipulihkan. Uji pemindahan pada salinan privat dengan event dan pengiriman eksternal dinonaktifkan.
2. Saat jendela pemeliharaan, hentikan semua penulis akun terkait, termasuk worker, cron, event dan koneksi lama. Buat ekspor konsisten dari database milik akun itu saja. Sesuaikan strategi dengan jenis tabel dan cegah perubahan skema selama ekspor. Lihat [panduan mariadb-dump](https://mariadb.com/docs/server/clients-and-utilities/backup-restore-and-import-clients/mariadb-dump).
3. Impor ke target, petakan ulang pemilik objek dan buat kredensial baru per situs. Cocokkan skema, jumlah baris dan data penting aplikasi. Uji pemisahan hak akses. Alihkan koneksi semua situs dan worker terkait, lalu buka penulisan hanya di target. Pertahankan sumber dalam kondisi tanpa penulisan selama masa pemulihan.
4. Jika pemeriksaan gagal sebelum penulisan dibuka, kembalikan koneksi ke sumber. Jika target sudah menerima transaksi baru, hentikan penulisan dan rekonsiliasi perubahan sebelum kembali. Jangan memulihkan salinan lama di atas transaksi baru. Catat hasil audit dan lepaskan alokasi lama setelah masa pemulihan selesai.

Pemulihan satu situs dilakukan ke database sementara dengan kredensial terbatas. Validasi hasil sebelum pengalihan. Jangan memulihkan seluruh instance bersama untuk insiden satu situs.

## Hybrid Security

### Pembagian tugas

| Lapisan | Pelaksana | Kebijakan awal |
| --- | --- | --- |
| Kebijakan dan audit | Panel Rust dan agen Python lokal | Otorisasi per akun dan situs, MFA operator TOTP opsional (belum diwajibkan), batas percobaan login, penjadwalan, riwayat tindakan dan pemulihan konfigurasi |
| Firewall server | firewalld atau nftables sesuai profil OS | Izinkan layanan yang diaktifkan admin. Pisahkan aturan dasar dari daftar blokir sementara. Pertahankan aturan terakhir saat panel berhenti. |
| Perlindungan HTTP | ModSecurity dan OWASP Core Rule Set (CRS) | Terapkan di web server publik untuk Native dan Container. Mulai dengan pencatatan, lalu aktifkan blokir setelah uji aplikasi. |
| Analisis log | CrowdSec dan komponen pemblokiran yang sesuai | Uji dalam mode observasi. Setelah validasi, batasi durasi blokir dan cakupan dampaknya. |
| Integritas file | Agen Python dengan pekerja terbatas per situs | Bandingkan checksum file aplikasi dengan acuan dari rilis tepercaya. Bedakan perubahan deployment, cache, unggahan dan perubahan kode tak terduga. |
| Malware | ClamAV | Pindai salinan hanya baca dengan sumber daya terbatas. Catat file yang dilewati, kegagalan dan usia basis data deteksi. Jangan hapus file otomatis. |
| Email | Rspamd dan kebijakan Postfix | Pertahankan penyaringan spam dan kuota kirim. Laporkan pemindaian antivirus lampiran secara terpisah bila tersedia. |

### Hak akses dan respons insiden

- Panel menyimpan kebijakan yang diinginkan. Agen memeriksa komponen aktif, versi aturan, waktu pemeriksaan dan hasil terakhir. Tampilkan status terpisah untuk aktif memblokir, hanya mencatat, tertunda, gagal dan belum dikonfigurasi. Status lama yang melewati tenggat pemeriksaan tidak dianggap sehat.
- Hanya pengelola layanan lokal yang boleh menerapkan perubahan berhak tinggi dari daftar operasi yang disetujui. Jangan menjalankan isi log atau masukan pelanggan sebagai perintah. Batasi akses pekerja pemindai ke satu situs per tugas, tanpa kunci panel, mailbox atau kredensial backup.
- Admin mengatur kebijakan minimum, perubahan firewall, karantina dan pemulihan. Reseller melihat status ringkas untuk akun miliknya. Pelanggan melihat temuan situs sendiri dan dapat meminta peninjauan. Sembunyikan isi permintaan, cookie, kredensial, pesan dan jalur milik akun lain dari tampilan maupun log yang disimpan.
- Gabungkan temuan berulang dalam satu insiden per situs. Simpan waktu, komponen, versi aturan, identitas target, tingkat dampak, bukti yang disamarkan dan riwayat tindakan. Perubahan checksum saja tidak membuktikan infeksi. Satu peringatan tidak boleh memicu penghapusan file atau penutupan seluruh akun.
- Pada pilot, batasi otomatisasi ke pembatasan laju dan blokir sementara yang telah diuji. Karantina penuh dan pembukaan kembali situs memerlukan keputusan admin yang tercatat. Gunakan alur pemulihan di bagian **Menghadapi insiden**.

### Integrasi web dan jaringan

1. Gunakan [konektor ModSecurity untuk Nginx](https://github.com/owasp-modsecurity/ModSecurity-nginx) dan [modul yang didukung OpenLiteSpeed](https://docs.openlitespeed.org/modules/modsecurity/). Catat versi setiap pasangan modul dan web server. Uji pemuatan aturan serta penerapan kebijakan untuk masing-masing kombinasi. Jangan mengasumsikan semua direktif bekerja identik.
2. Uji kegiatan normal seperti login, penyuntingan WordPress, unggahan media, formulir Laravel dan lampiran Roundcube. Tinjau [kesalahan deteksi CRS](https://coreruleset.org/docs/concepts/false_positives_tuning/). Batasi pengecualian pada situs, rute, parameter dan aturan terkait dengan alasan serta masa berlaku. Jika pengecualian sempit tidak didukung, tahan perubahan dan beri tahu admin.
3. Pisahkan analisis log CrowdSec dari tindakan [pemblokiran di firewall](https://docs.crowdsec.net/docs/bouncers/firewall/). Untuk situs di balik CDN, validasi sumber proxy tepercaya. Jangan memblokir IP bersama milik CDN untuk insiden satu pengunjung. Terapkan pembatasan di lapisan yang mengenali klien dan situs dengan benar. Tinjau pengiriman data ke pihak luar sebelum mengaktifkan integrasi.
4. Uji pembaruan aturan di lingkungan terbatas. Simpan versi terakhir yang berfungsi dan pulihkan jika konfigurasi baru gagal. Jika kontrol wajib tidak tersedia, tahan aktivasi situs baru yang memerlukannya dan beri tahu admin tentang cakupan yang berkurang pada situs aktif.

### Anggaran RAM pemindaian

[ClamAV merekomendasikan setidaknya 3 GiB RAM untuk sistem Linux](https://docs.clamav.net/Introduction.html) dengan basis data deteksi standar. Angka itu merupakan rekomendasi sistem. Penggunaan nyata harus diukur saat pemuatan basis data, pembaruan dan pemindaian bersama layanan lain. Jadwal malam mengurangi tumpang tindih pekerjaan, tetapi tidak menjamin kebutuhan RAM puncak terpenuhi.

| RAM server | Usulan pengujian awal |
| --- | --- |
| 2 GiB | Nonaktifkan pemindai ClamAV lokal secara default. Tampilkan celah cakupan. Bila perlu, gunakan mesin pemindai internal terpisah dengan akses terbatas dan kebijakan privasi yang disetujui. |
| 4 GiB | Uji satu pemindaian terjadwal di lab. Jangan aktifkan rutin sampai pengukuran menunjukkan ruang yang cukup untuk web, email dan database. |
| 8 GiB | Bandingkan pemindaian terjadwal dengan layanan clamd menetap, termasuk saat pembaruan basis data. Pilih berdasarkan hasil pengukuran. |

Pisahkan jadwal backup, pemindaian dan pembaruan besar. Batasi CPU, RAM, I/O, durasi serta jumlah tugas bersamaan. Ketika anggaran tidak cukup, tunda pekerjaan, beri tahu operator dan tampilkan pemeriksaan terakhir yang benar-benar selesai. Kegagalan pemindai tidak boleh menghasilkan status bersih.

## Hybrid DNS per zona

Satu akun bisa memakai PowerDNS untuk `toko.example`, Cloudflare untuk `kantor.example`, serta penyedia lain untuk `blog.example`. Subdomain mengikuti zona induk kecuali ada delegasi tersendiri. Pilihan web server dan isolasi situs tidak mengubah delegasi DNS.

| Pilihan di panel | Cara kerja | Kapan dipilih |
| --- | --- | --- |
| Internal · PowerDNS Authoritative | Agen mengelola zona melalui API privat. Server primer menerbitkan perubahan ke server sekunder. | Hosting yang membutuhkan nameserver sendiri atau branding reseller |
| Eksternal · Cloudflare | Agen memakai token API dengan izin DNS terbatas untuk zona yang dipilih. | Pengguna yang ingin mengedit DNS Cloudflare dari HeraPanel |
| Eksternal · Manual | Panel menampilkan record yang perlu dipasang dan memeriksa hasil publik. Perubahan dilakukan di penyedia DNS. | Penyedia tanpa integrasi API atau pelanggan yang tidak ingin menyerahkan token |

### Delegasi dan nameserver reseller

- Tawarkan `ns1.reseller.example` dan `ns2.reseller.example` setelah memverifikasi domain merek reseller. Admin menentukan server DNS yang melayani nama tersebut. Reseller hanya bisa menerapkan profil miliknya pada zona yang diizinkan.
- Untuk produksi, tempatkan server sekunder di jaringan dan mesin terpisah. Sediakan opsi layanan secondary DNS eksternal jika hanya ada satu VPS. Dua nama yang menunjuk ke VPS yang sama memiliki satu titik kegagalan. Pantau kesamaan serial SOA, keterjangkauan UDP/TCP 53 dan masa berlaku zona sekunder.
- Tampilkan instruksi registrar untuk delegasi dan pendaftaran alamat nameserver (glue) bila diperlukan. Periksa delegasi di zona induk dan jawaban otoritatif setiap nameserver sebelum menandai zona aktif. Pembuatan zona lokal saja belum mengubah DNS publik.
- Untuk DNS eksternal ikuti nameserver yang disediakan penyedia. Tampilkan branding hanya jika penyedia dan paket mendukungnya. Lihat [opsi nameserver Cloudflare](https://developers.cloudflare.com/dns/nameservers/custom-nameservers/), [mode primer dan sekunder PowerDNS](https://doc.powerdns.com/authoritative/modes-of-operation.html) dan [RFC 2182](https://www.rfc-editor.org/rfc/rfc2182.html).

### Editor DNS dan hak akses

1. Verifikasi penguasaan domain melalui bukti TXT acak di DNS aktif atau prosedur verifikasi registrar untuk domain baru. Ikat zona ke akun dan ID penyedia yang sudah diverifikasi. Hak mengelola satu situs tidak otomatis memberi hak mengubah seluruh zona induk.
2. Sediakan editor A, AAAA, CNAME, MX, TXT, SRV, CAA dan NS untuk delegasi subdomain. Validasi TTL, prioritas dan konflik CNAME. Kelola SOA dan NS utama melalui profil penyedia. Pisahkan izin untuk mengedit record, memindahkan zona dan mengatur DNSSEC.
3. Tampilkan perbedaan sebelum menyimpan. Baca ulang record tujuan dan hentikan jika ada perubahan eksternal yang bertentangan. Simpan revisi, pelaku dan hasil. Periksa ulang status setelah kegagalan API sebelum mencoba kembali. Bedakan status tersimpan di penyedia, terverifikasi di nameserver dan masih tersimpan di cache resolver.
4. Batasi [API PowerDNS](https://doc.powerdns.com/authoritative/http-api/index.html) ke layanan pengelolaan privat. Hanya izinkan transfer zona ke secondary yang disetujui dengan autentikasi TSIG. Pisahkan [token Cloudflare](https://developers.cloudflare.com/fundamentals/api/get-started/create-token/) per pemilik dan batasi ke zona terkait. Enkripsi rahasia, lindungi kunci secara terpisah dan jangan kirim token ke log, situs, atau reseller lain.
5. Saat membuat situs, tawarkan record web yang belum ada. Pertahankan MX, SPF, DKIM, DMARC dan record verifikasi lama. Host tujuan MX di Cloudflare harus memakai DNS only sesuai [panduan email Cloudflare](https://developers.cloudflare.com/dns/manage-dns-records/how-to/email-records/). Penghapusan atau karantina situs tidak menghapus zona. Jika API gagal, pertahankan penyedia aktif dan tampilkan perubahan tertunda.

### Memindahkan zona

1. Ekspor zona dari penyedia lama atau minta daftar lengkap dari pemilik. Pemeriksaan DNS publik saja tidak menjamin semua record ditemukan. Inventarisasi subdelegasi, wildcard, email, proxy dan fitur khusus penyedia. Untuk hostname yang diproksi, gunakan alamat origin yang diverifikasi.
2. Siapkan salinan pada tujuan dengan SOA dan NS milik tujuan. Bandingkan record serta uji jawaban setiap nameserver tujuan. Bekukan perubahan singkat atau sinkronkan selisih terakhir sebelum delegasi.
3. Periksa DNSSEC dan DS di zona induk. Jika ada DS aktif, tahan perpindahan sampai tersedia rencana transisi kunci yang cocok dengan kedua penyedia. Jangan menghapus DS secara otomatis. Ikuti [panduan migrasi DNSSEC](https://developers.cloudflare.com/dns/dnssec/dnssec-active-migration/) bila didukung.
4. Setelah pemilik menyetujui perubahan, tampilkan nameserver tujuan untuk diterapkan di registrar. Pantau delegasi, DNSSEC, HTTPS serta pengiriman dan penerimaan email. Pertahankan zona lama tetap konsisten hingga TTL delegasi lama terlewati dan pemeriksaan lulus. Jika perlu kembali, verifikasi juga kecocokan DS dan kunci lama. Perubahan delegasi tidak langsung mengosongkan cache resolver.

## Email mandiri dan webmail

Satu instalasi email melayani banyak domain. Domain email terkait ke akun hosting dan dapat tetap beroperasi saat website dihapus atau dikarantina. Setiap domain mempunyai pilihan perutean lokal atau eksternal. Perubahan MX memerlukan tindakan eksplisit supaya penambahan website tidak memutus layanan email yang sudah ada.

| Komponen | Fungsi |
| --- | --- |
| Postfix | Terima dan kirim email antarpeladen, kelola antrean dan pengiriman ulang. Gunakan submission terautentikasi dengan TLS untuk pengguna dan aplikasi. Tolak relay tanpa izin. |
| Dovecot dan Pigeonhole | Simpan pesan per mailbox, autentikasi IMAP, kuota, pengiriman lokal LMTP, aturan Sieve dan balasan otomatis. POP3 melalui TLS opsional untuk klien lama. |
| Rspamd dan Redis privat | Periksa spam masuk dan keluar, tanda tangani DKIM per domain, serta batasi laju pengiriman. Batasi akses Redis untuk layanan email. |
| Roundcube | Webmail melalui HTTPS dengan inbox, folder, pencarian, kontak, identitas pengirim, tanda tangan, dan lampiran. Hubungkan pengaturan filter melalui ManageSieve. Sediakan runtime PHP dan penyimpanan preferensi tersendiri. |
| HeraPanel | Kelola mailbox, kuota, penggantian sandi, alias, forwarder, catch-all opsional, pembatasan kirim, status DNS, pelacakan pengiriman, dan informasi konfigurasi klien email. |

Rujukan fitur dan integrasi meliputi [Email cPanel](https://docs.cpanel.net/cpanel/email/), [webmail cPanel](https://docs.cpanel.net/webmail/webmail-clients/), [Roundcube](https://roundcube.net/about/), [Dovecot LMTP](https://doc.dovecot.org/main/core/config/delivery/lmtp.html), [ManageSieve](https://doc.dovecot.org/main/core/config/sieve/managesieve.html), dan [Rspamd untuk email keluar](https://docs.rspamd.com/tutorials/scanning_outbound/).

### Aktivasi domain email

1. Verifikasi kendali domain dan periksa MX lama. Pastikan penyedia VPS mengizinkan SMTP antarpeladen lewat TCP 25 masuk dan keluar, menyediakan IP publik stabil, serta mendukung pengaturan PTR. Jika pengiriman langsung diblokir, tampilkan alasan dan opsi relay keluar. Relay keluar saja tidak menyelesaikan pemblokiran penerimaan.
2. Siapkan nama host email, sertifikat TLS, kunci DKIM terpisah per domain, dan mailbox pertama. Tampilkan catatan A atau AAAA, MX, SPF, DKIM dan DMARC yang perlu dipasang. Cocokkan PTR dengan resolusi maju. Terbitkan AAAA hanya bila jalur IPv6 telah diuji. Hindari menimpa pengirim sah pada SPF saat migrasi.
3. Mulai DMARC dengan pemantauan, tinjau laporan lalu tingkatkan kebijakan setelah semua pengirim sah terverifikasi. Periksa DNS publik, login IMAP, kirim dan terima pesan uji, serta status autentikasi email. Status DNS yang benar tidak menjamin pesan masuk inbox. Lihat [pedoman pengirim Gmail](https://support.google.com/mail/answer/81126?hl=en).
4. Sediakan halaman pengaturan untuk koneksi IMAP TLS, SMTP submission dan tautan webmail. Gunakan login mailbox tersendiri pada versi internal. Hindari pemberian akses otomatis ke inbox melalui akun reseller atau dukungan.

### Membatasi dampak insiden

- Pisahkan penyimpanan mailbox, database autentikasi, kunci DKIM dan sesi webmail dari direktori situs. Berikan akses mailbox melalui layanan email. Aplikasi website hanya mendapat kredensial SMTP khusus kirim dengan daftar pengirim yang diizinkan, tanpa akses baca inbox. Tutup jalur SMTP langsung dari situs menuju internet dan arahkan pengiriman ke layanan yang dikendalikan.
- Hitung batas kirim per aplikasi, mailbox, domain dan akun. Jika terjadi lonjakan, tahan pengiriman sumber terkait, beri tahu operator dan pertahankan penerimaan email. Semua pengguna IP bersama tetap berbagi risiko reputasi.
- Pisahkan kuota mailbox dari kapasitas situs dalam paket. Sisakan ruang untuk antrean SMTP dan layanan sistem. Jika mailbox penuh, tampilkan peringatan dan status pengiriman yang jelas. Audit perubahan alias, penerusan dan reset sandi tanpa mencatat isi email atau sandi.
- Cadangkan pesan, folder, filter, alias, kontak, preferensi, metadata akun dan kunci DKIM secara terenkripsi. Uji restore satu mailbox ke lokasi terpisah tanpa menimpa pesan baru atau mengirim ulang antrean lama.

## Alur kerja

### Membuat situs

1. Pelanggan memilih domain, profil aplikasi, dan versi PHP yang tersedia dalam paket. Panel memeriksa izin, kuota, keunikan domain di server, dan bukti kendali domain. Domain tanpa verifikasi tetap menunggu dan tidak menerima trafik produksi.
2. Panel menilai hak pengelola kode, kebijakan paket dan ketersediaan modul. Agen memeriksa dukungan mode di host, menyiapkan identitas, volume, batas sumber daya, jaringan dan database jika diperlukan, lalu memverifikasi kontrol wajib. Pekerjaan mempunyai ID unik agar percobaan ulang tidak menggandakan database atau memotong kuota dua kali.
3. Terapkan profil aplikasi, validasi konfigurasi, siapkan sertifikat otomatis dan jalankan pemeriksaan lokal. Aktifkan rute publik hanya setelah lulus. Jika gagal, pertahankan konfigurasi aktif sebelumnya dan bersihkan hanya objek baru milik pekerjaan itu.

| Profil | Pengaturan awal |
| --- | --- |
| WordPress | Instalasi sekali klik, kredensial unik, blok eksekusi PHP di direktori unggahan, backup sebelum pembaruan terkelola |
| PHP | Pilihan versi dan ekstensi yang disetujui, direktori publik di dalam volume situs, batas proses dan memori |
| Laravel | Arahkan web ke `public/`, lindungi `.env`, siapkan izin tulis untuk `storage/` dan `bootstrap/cache/`, dukung Composer, scheduler dan queue worker |

### Menghadapi insiden

1. Tampilkan peringatan terkait situs, waktu, dan bukti. Mulai WAF dalam mode pencatatan dan evaluasi kesalahan deteksi sebelum memblokir otomatis. Terapkan batas laju login dan peringatan perubahan akses.
2. **Karantina situs** mengganti rute dengan halaman pemeliharaan, memutus jaringan aplikasi, mencabut kredensial SMTP situs, menghentikan worker dan cron, serta menonaktifkan akses tulis ke situs terkait. Pertahankan email pengguna jika tidak terdampak. Simpan bukti dan catatan audit. Bedakan status ini dari penangguhan karena tagihan. Reseller tidak boleh membuka karantina keamanan.
3. Pulihkan file dan database dari titik waktu yang sesuai ke lingkungan terpisah tanpa trafik publik, cron, pengiriman email, atau pembayaran aktif. Perbaiki penyebab insiden, rotasi rahasia yang terdampak, lalu periksa aplikasi sebelum mengalihkan trafik kembali. Periksa transaksi baru sebelum menimpa database produksi.

## Hybrid Backup dengan Restic

### Penyimpanan dan alur kerja

1. Agen Python menjadwalkan backup, memeriksa ruang kosong dan menyiapkan salinan data yang konsisten. Gunakan ID akun dan situs yang stabil agar pergantian domain tidak mengubah kepemilikan backup. Jalankan satu pekerjaan berat pada satu waktu untuk pilot VPS kecil. (Rencana pemindahan agen ke Rust ditunda sampai di luar pilot.)
2. Simpan snapshot Restic pada volume lokal privat di luar direktori situs. Pisahkan repositori per akun hosting dan sediakan repositori tersendiri untuk konfigurasi server. Restic menyimpan data secara inkremental dengan deduplikasi dalam setiap repositori. Hindari memasukkan repositori, cache dan direktori kerja backup ke sumber cadangan.
3. Setelah snapshot lokal lengkap, gunakan `restic copy` untuk menyalin snapshot itu ke repositori eksternal di S3-compatible, SFTP atau rest-server pada mesin terpisah. Saat inisialisasi tujuan, salin parameter pemotongan data sesuai [panduan Restic](https://restic.readthedocs.io/en/stable/045_working_with_repos.html). Gunakan rahasia berbeda untuk kedua repositori. Catat ID snapshot sumber dan tujuan dalam satu catatan pekerjaan.
4. Pastikan snapshot tujuan tersedia dan cocok dengan daftar komponen yang diharapkan. Bila penyalinan gagal, tampilkan **Lokal berhasil · Eksternal tertunda**, beri tahu operator, pertahankan sumber dan ulangi penyalinan tanpa membuat snapshot baru. Jika ada file yang gagal dibaca, tandai hasil tidak lengkap. Jangan majukan waktu backup lengkap terakhir.
5. Jika penyimpanan lokal mendekati batas, beri peringatan dan hentikan pekerjaan yang tidak muat. Jangan menghapus satu-satunya salinan yang belum terkirim. Simpan petunjuk pemulihan, lokasi repositori, kunci dan inventaris snapshot yang diperlukan untuk membangun ulang server di tempat aman di luar VPS.

### Cakupan pemulihan

| Objek | Isi dan cara pemulihan |
| --- | --- |
| File atau folder | Pilih jalur dari snapshot milik situs. Pulihkan ke direktori privat dan tampilkan konflik nama sebelum penggantian melalui File Manager. |
| Website | Pasangkan file, konfigurasi aplikasi, versi runtime dan ekspor database dalam satu titik pemulihan. Untuk aplikasi yang memerlukan konsistensi transaksi, hentikan penulisan dan worker selama pengambilan salinan konsisten. Catat cakupan bila konsistensi tidak dapat dipastikan. |
| Database | Ekspor logis per database dengan strategi sesuai mesin tabel. Pulihkan ke database sementara dan periksa sebelum pengalihan. Gunakan cara yang sama untuk Shared dan Dedicated. |
| Mailbox | Simpan pesan, folder, aturan, alias dan preferensi. Pulihkan ke lokasi terpisah, lalu gabungkan pesan yang diperlukan tanpa menimpa pesan baru atau memutar ulang antrean SMTP. |
| Akun hosting | Kelompokkan situs, database, mailbox, kuota, kepemilikan dan konfigurasi domain dalam satu inventaris. Tinjau konflik nama dan izin sebelum aktivasi. Jangan mengubah DNS publik otomatis. |
| Server | Pasang sistem bersih, pulihkan metadata panel, identitas, paket, konfigurasi layanan dan kunci, lalu data akun. Buat salinan SQLite dengan [Online Backup API](https://www.sqlite.org/backup.html). Rekonstruksi layanan dari inventaris versi dan konfigurasi. Uji sebelum mengaktifkan trafik, cron dan pengiriman email. |

### Jadwal dan retensi

Usulan awal untuk pilot adalah satu snapshot setiap malam, disalin ke luar server setelah selesai. Simpan dua titik harian lokal. Di tujuan eksternal, pertahankan semua snapshot tujuh hari terakhir, empat titik mingguan dan tiga titik bulanan. Titik mingguan dan bulanan dipilih dari backup yang ada. Sesuaikan dengan kapasitas dan toleransi kehilangan data tiap paket. Untuk toko aktif, backup harian saja dapat kehilangan hampir satu hari transaksi jika semua pekerjaan sebelumnya berhasil.

- Buat snapshot tambahan sebelum pembaruan aplikasi terkelola, perpindahan mode, migrasi database dan pemulihan yang menimpa data aktif. Tahan perubahan berisiko jika titik pemulihan yang diwajibkan gagal dibuat.
- Admin menetapkan retensi minimum dan kapasitas. Reseller memilih kebijakan dalam batas paket. Pisahkan kelompok retensi menurut objek dan jenis pekerjaan agar snapshot manual tidak menggusur cadangan rutin situs lain. Lindungi titik yang dibutuhkan untuk migrasi dan insiden hingga kasus ditutup.
- Gunakan akses harian yang tidak dapat menghapus atau menimpa data cadangan eksternal lama. Verifikasi perlindungan pada [backend yang dipilih](https://restic.readthedocs.io/en/stable/030_preparing_a_new_repo.html). S3 dan SFTP biasa tidak otomatis menyediakan mode append-only. Jika perlindungan tidak tersedia, tampilkan peringatan dan gunakan tujuan terproteksi sebelum produksi.
- Jalankan pemeliharaan eksternal dari mesin tepercaya dengan kredensial terpisah. Simulasikan `forget` terlebih dahulu, periksa waktu snapshot yang tidak wajar, lindungi rentang terbaru dengan `--keep-within` dan pastikan ada titik lengkap yang teruji. Jalankan `prune` terpisah di luar jam sibuk. Ikuti [panduan retensi Restic](https://restic.readthedocs.io/en/stable/060_forget.html).

### Otorisasi dan verifikasi

Pelanggan hanya dapat memulihkan objek dalam cakupan izin aktifnya. Panel memverifikasi kepemilikan setiap permintaan dan membatasi [pemulihan selektif Restic](https://restic.readthedocs.io/en/stable/050_restore.html) ke objek yang dipilih. Jangan memberikan kunci repositori kepada pelanggan, reseller, atau runtime situs. Pulihkan ke lingkungan privat tanpa eksekusi otomatis. Periksa data, izin dan status karantina sebelum publikasi. Pemulihan server dan perubahan retensi memerlukan hak admin serta audit.

Usulan pilot adalah pemeriksaan struktur kedua repositori setiap minggu, pemeriksaan isi dengan `restic check --read-data` setiap bulan sesuai anggaran transfer, uji pemulihan satu situs dan mailbox setiap bulan, serta simulasi kehilangan VPS setiap tiga bulan. Catat waktu sejak data terakhir yang bisa dipulihkan dan durasi pemulihan aktual. Gunakan hasilnya untuk menentukan target kehilangan data (RPO) dan waktu pemulihan (RTO) per paket. Lihat [panduan pemulihan CISA](https://www.cisa.gov/sites/default/files/2025-03/StopRansomware-Guide%20508.pdf#page=5).

## Hybrid Monitoring (pengumpul pilot Python, rencana Rust)

### Alur dan cakupan

Pengumpul `lab/monitor.py` (Python) membaca statistik sistem dan layanan dengan hak baca minimum. Pengumpul menyimpan sampel terbaru dalam memori terbatas dan menulis ringkasan secara berkelompok ke SQLite lokal khusus metrik. Pisahkan penyimpanan ini dari database akun dan antrean pekerjaan. API panel memeriksa izin sebelum mengirim ringkasan ke dashboard React. Membuka lebih banyak tab tidak menambah frekuensi pengumpulan data. Pemindahan pengumpul ke Rust ditunda sampai modul keluar dari pilot; rencana di bawah tetap menjadi acuan cakupan.

| Tampilan | Sumber dan metrik | Batas interpretasi |
| --- | --- | --- |
| Server | CPU, RAM tersedia, tekanan memori, swap, kapasitas disk, inode, I/O dan trafik antarmuka jaringan | Tampilkan beban layanan bersama dan cadangan kapasitas sistem secara terpisah. |
| Situs | [cgroups v2](https://docs.kernel.org/admin-guide/cgroup-v2.html) untuk waktu CPU, memori, proses dan I/O. Kuota filesystem untuk ruang dan inode. Log web untuk permintaan, galat, waktu respons dan volume respons. | Bedakan persentase terhadap batas paket dari persentase kapasitas host. Volume respons web tidak mencakup semua trafik jaringan atau trafik yang dilayani cache CDN. |
| Akun dan reseller | Jumlahkan pemakaian situs yang diizinkan dan tampilkan alokasi, pemakaian aktual serta sisa kuota. | Jangan menghitung cgroup induk dan turunannya dua kali. Jangan membebankan CPU atau RAM MariaDB bersama ke situs tanpa pengukuran yang mendukung. |
| PHP dan database | Baca jumlah worker dan antrean dari [status PHP-FPM](https://www.php.net/manual/en/fpm.status.php) privat. Untuk LSPHP gunakan statistik yang didukung. Ukur koneksi MariaDB per pengguna dan beban per instance. | Tandai metrik yang tidak tersedia. Jangan menampilkan detail query, URL sensitif atau data akun lain. |
| Ketersediaan dan keamanan | Pantau status layanan, pemeriksaan HTTPS, sisa masa berlaku sertifikat, antrean email, umur backup eksternal, hasil pemindaian dan insiden keamanan. | Pemeriksaan lokal mengukur akses dari VPS. Pemeriksaan publik dan deteksi VPS mati memerlukan pemantau di luar VPS. |

Admin melihat seluruh server. Reseller melihat agregat dan status akun yang dikelolanya. Pelanggan hanya melihat situs yang ditugaskan. Periksa izin untuk grafik, ekspor, riwayat dan notifikasi. Setelah perpindahan kepemilikan, pisahkan riwayat pemilik lama dan baru.

### Anggaran awal untuk pilot

| Data | Usulan interval dan retensi |
| --- | --- |
| CPU, memori, jaringan dan status proses | Ambil setiap 10 detik. Simpan 5 menit terakhir dalam buffer memori berbatas. |
| Pemeriksaan HTTPS dan antrean email | Setiap 60 detik dengan batas waktu dan jumlah pemeriksaan serentak. |
| Kuota disk, inode dan sertifikat | Baca kuota setiap 5 menit dan periksa sertifikat setiap 6 jam. Hindari menelusuri semua file setiap kali dashboard dibuka. |
| Riwayat lokal | Simpan ringkasan per menit selama 24 jam dan per jam selama 30 hari, selama anggaran disk mencukupi. Pertahankan nilai puncak selain rata-rata. |

Mulai dengan anggaran disk 256 MiB untuk histori lokal, termasuk file sementara SQLite. Ukur kebutuhan nyata pada VPS 2, 4 dan 8 GiB. Ketika mendekati batas, ringkas data lama lebih awal dan tampilkan rentang yang masih tersedia. Bila ruang kritis, hentikan penulisan histori, pertahankan evaluasi peringatan di memori dan laporkan gangguan. Jangan menghapus log audit untuk memberi ruang pada metrik.

Hitung laju dari selisih penghitung dan waktu yang benar-benar berlalu. Setelah restart atau pergantian cgroup, ambil nilai awal baru. Jika tiga interval terlewat, tandai data **Kedaluwarsa** dan tampilkan waktu sampel terakhir. Celah pengukuran tidak boleh dianggap sebagai penggunaan nol atau layanan sehat.

### Peringatan dan pemulihan terbatas

1. Gunakan kondisi yang bertahan selama beberapa sampel untuk menghindari peringatan karena lonjakan sesaat. Sebagai titik awal, beri peringatan bila disk terpakai di atas 85% selama 10 menit, HTTPS gagal tiga kali berurutan, atau sertifikat tersisa 14 hari. Sesuaikan dengan hasil pilot dan kebutuhan layanan.
2. Gabungkan kejadian berulang per objek dan kondisi. Kirim pemberitahuan awal, eskalasi bila perlu, lalu pemberitahuan pulih melalui email, Telegram atau webhook HTTPS yang dikonfigurasi admin. Batasi percobaan kirim ulang, rahasiakan token dan periksa kembali penerima sebelum mengirim. Gunakan kanal di luar layanan email lokal untuk peringatan gangguan email.
3. Aktifkan pemulihan otomatis hanya untuk layanan yang disetujui, misalnya worker Laravel yang berhenti tidak terduga. Gunakan satu pengendali restart melalui systemd dengan [batas frekuensi start](https://man7.org/linux/man-pages/man5/systemd.unit.5.html). Usulan pilot mengizinkan dua percobaan pemulihan dalam 10 menit. Verifikasi hasil, hentikan setelah batas tercapai dan eskalasikan ke admin.
4. Hormati status karantina, suspend, pemeliharaan dan deployment. Jangan me-restart layanan karena sampel hilang atau CPU tinggi saja. Untuk pilot, gangguan database bersama, DNS dan email memicu peringatan tanpa restart otomatis dari panel. Simpan pelaku, alasan, waktu dan hasil tindakan dalam audit.

### Prometheus dan Grafana opsional

Saat diaktifkan, Prometheus mengambil metrik dari endpoint privat agen yang terautentikasi. Ekspor metrik tingkat server secara bawaan. Admin dapat mengaktifkan detail per situs dengan batas jumlah deret waktu. Gunakan label stabil dan hindari URL mentah, alamat email, IP pengunjung, token, ID permintaan serta isi log. Ikuti [panduan instrumentasi](https://prometheus.io/docs/practices/instrumentation/) dan [model keamanan Prometheus](https://prometheus.io/docs/operating/security/).

Grafana dapat menggunakan Prometheus sebagai sumber data di mesin monitoring terpisah. Jika integrasi terputus, pengumpulan lokal dan notifikasi tetap berjalan. Tentukan satu pengirim per aturan agar tidak ada notifikasi ganda. Untuk memantau server yang benar-benar mati, siapkan peringatan eksternal atas kegagalan pemeriksaan publik atau hilangnya sinyal berkala dari agen.

## Perbandingan RAM dan rencana pengujian

Angka berikut adalah anggaran uji untuk VPS dengan kapasitas nominal 2, 4, dan 8 GiB. Sisakan 25% sebagai target awal untuk lonjakan. Gunakan RAM aktual yang terlihat di Linux untuk keputusan akhir. Batas di bawah mencakup sistem operasi, panel, website, database dan seluruh layanan email. Angka ini belum diukur.

| RAM | Target pemakaian normal maksimum | Cadangan | Tujuan uji |
| --- | ---: | ---: | --- |
| 2 GiB | 1.536 MiB | 512 MiB | Cari biaya minimum seluruh layanan. Perhatikan tekanan RAM saat webmail dan PHP aktif bersamaan. |
| 4 GiB | 3.072 MiB | 1.024 MiB | Kandidat pertama untuk pilot internal. Amati kinerja dengan satu worker Laravel permanen. |
| 8 GiB | 6.144 MiB | 2.048 MiB | Pembanding saat inbox, aplikasi, dan pekerjaan latar belakang aktif bersamaan. Periksa apakah CPU atau penyimpanan sudah menjadi batas. |

### Cara membandingkan secara adil

Gunakan jumlah vCPU, jenis disk, versi perangkat lunak, konfigurasi isolasi dan data sintetis yang sama. Mulai dari dua WordPress, satu Laravel, dua domain email, dan sepuluh mailbox uji. Jumlah ini hanya skenario pembanding. Gunakan penerima uji terkontrol untuk email.

Untuk setiap ukuran RAM, bandingkan tiga konfigurasi di lab internal. Mulai dengan Nginx, lalu ulangi pada instalasi OpenLiteSpeed terpisah setelah profilnya lulus uji isolasi. Total ada 18 kombinasi dasar dari dua web server, tiga ukuran RAM dan tiga konfigurasi isolasi. Semua kode uji dikelola operator dan memenuhi syarat Native. Samakan versi PHP, ekstensi, profil aplikasi dan batas sumber daya. Nonaktifkan cache halaman untuk perbandingan awal, lalu uji fitur cache secara terpisah. Catat jenis proses PHP agar perbedaan PHP-FPM dan LSPHP ikut diperhitungkan. Ukur selisih penggunaan memori per situs setelah setiap penambahan.

| Konfigurasi | WordPress A dan Laravel milik akun 1 | WordPress B milik akun 2 | Yang diperiksa |
| --- | --- | --- | --- |
| Semua Native | Native dan Native | Native | Biaya dasar systemd dan runtime tersendiri |
| Semua Container | Container dan Container | Container | Biaya lingkungan Podman per situs |
| Hibrida | Container dan Native | Native | Isolasi antarmode dalam satu akun serta antar akun |

1. Ukur sesudah boot, sesudah layanan email aktif, lalu sesudah situs dibuat dan dibiarkan sepi 15 menit. Catat selisih RAM setiap tahap dan waktu respons pertama.
2. Selama 30 menit jalankan lima permintaan web per detik secara total, dua sesi webmail aktif, enam pesan per menit dengan lampiran 256 KiB, dan satu worker Laravel dengan pekerjaan tetap. Jalankan juga profil tanpa worker untuk mengukur selisihnya.
3. Gandakan laju web dan email selama lima menit sambil menjalankan satu backup. Amati waktu pemulihan antrean. Hentikan peningkatan beban bila layanan gagal atau memori kritis. Ulangi setiap profil tiga kali.
4. Ukur pemakaian host dari MemTotal dikurangi MemAvailable. Catat p95 selama beban normal, puncak saat lonjakan, tekanan memori, aktivitas swap, penghentian proses karena kehabisan RAM, latensi p95 web, kesalahan HTTP, antrean SMTP dan waktu sampai ke mailbox. Gunakan statistik cgroups untuk menelusuri sumber beban tanpa menghitung memori bersama dua kali.
5. Pilih mesin terkecil yang lolos pengujian isolasi, memiliki sisa RAM sesuai target pada p95 normal, tidak kehabisan memori, tidak kehilangan pesan, dan bisa mengosongkan antrean uji setelah lonjakan. Tetapkan batas latensi berdasarkan aplikasi internal sebelum uji. Jika gagal, identifikasi hambatan sebelum menaikkan RAM. Ulangi dengan pola trafik nyata sebelum menjual paket.

## Urutan pengerjaan dan uji penerimaan

| Tahap | Hasil yang ingin dibuktikan |
| --- | --- |
| 1. Prototipe isolasi | Jalankan matriks tiga konfigurasi. Verifikasi dari kedua arah bahwa situs hanya bisa mengakses volume dan database sendiri, serta tidak dapat mengakses data panel, soket pengelolaan atau mailbox. Uji juga dari worker, cron, Composer dan SFTP. Catat dampak beban situs A terhadap latensi situs B. |
| 2. Panel mandiri dengan Nginx | Admin membuat akun dan situs dari panel. HTTPS, ketiga profil aplikasi, File Manager, deployment manual dan Git, log, serta backup berfungsi. Mematikan panel tidak memutus trafik situs. Mulai ulang server mengembalikan layanan dan batas kuota. |
| 3. Email untuk rilis internal | Uji kirim dan terima antardomain, login webmail dan klien IMAP, alias, filter, balasan otomatis, kuota, penolakan relay tanpa izin, pembatasan kirim, pemisahan inbox dan restore satu mailbox. Ulangi akses email saat panel mati dan satu situs dikarantina. |
| 4. Pilot internal dan Hybrid DNS | Uji zona PowerDNS, Cloudflare dan manual dalam satu panel. Simulasikan kegagalan primer, token dicabut, perubahan lintas reseller yang harus ditolak, dan perpindahan zona dengan email aktif. Bandingkan RAM dengan dan tanpa PowerDNS. Uji pemulihan server, rotasi rahasia dan pembaruan panel. |
| 5. Pilihan OpenLiteSpeed | Ulangi uji situs, isolasi, performa dan webmail. Cek pemisahan UID, soket dan batas proses setelah restart, validasi konfigurasi gagal serta pemulihan rute. Buka pilihan installer setelah kedua mode lulus. |
| 6. Persiapan komersial | Dua reseller tidak bisa melihat atau mengubah akun satu sama lain, termasuk lewat API, antrean dan unduhan. Dua permintaan bersamaan yang melebihi sisa kuota tidak bisa sama-sama berhasil. Pencabutan akses berlaku untuk tugas tertunda. Uji keamanan independen sebelum menerima kode pelanggan publik. |

### Syarat lulus beranda per peran

| Uji | Hasil yang diwajibkan |
| --- | --- |
| Customer membuka beranda, mencari alat, membuka menu Monitoring dan kembali | Direktori alat tampil sebagai halaman awal, statistik tetap mudah ditemukan dan pilihan kelompok yang dilipat dipertahankan. Tata letak Admin serta Reseller tetap menggunakan grafik dan akses cepat. |
| Tiga peran, dua reseller dan pelanggan dengan beberapa situs | Grafik, pencarian, tautan langsung, ekspor dan notifikasi hanya menyertakan data yang diizinkan. |
| Menu berubah setelah hak dicabut atau modul dinonaktifkan | Akses cepat dan hasil pencarian diperbarui. API menolak tindakan dari tab lama. |
| Ponsel dan desktop, keyboard, dua tema dan dua bahasa | Kontrol utama dapat dijangkau, fokus terlihat, label terbaca dan informasi status tidak bergantung pada warna. |
| Sumber metrik terputus atau belum ada situs | Tampilkan status dan langkah yang relevan tanpa mengarang nilai nol atau kondisi sehat. |
| Branding dan perpindahan pemilik akun | Merek mengikuti pemilik aktif. Merek dan riwayat privat pemilik lama tidak terbawa. |

### Syarat lulus Modular Installation

| Uji di lab | Hasil yang diwajibkan |
| --- | --- |
| Tiga profil pada VM bersih | Daftar paket, proses aktif, port dan menu sesuai pilihan. Ukur RAM idle, disk dan waktu instalasi untuk tiap profil. |
| Minimal ditambah WordPress dan webmail | Dependensi terlihat sebelum instalasi dan terpasang sekali. Situs PHP yang sudah ada tetap berfungsi. |
| Web Hosting dengan email dan DNS eksternal | Pengguna dapat mengirim dan menerima pesan melalui Roundcube tanpa memasang PowerDNS atau mengubah delegasi domain. |
| Modul masih dipakai atau profil diturunkan | Panel menampilkan layanan dan pelanggan terdampak. Tidak ada data, layanan aktif atau aturan akses bersama yang terhapus otomatis. |
| Pembaruan terputus, dicoba ulang dan server direboot | Pekerjaan dilanjutkan atau kegagalan dilaporkan dengan jelas. Tidak ada tugas ganda atau perubahan pilihan admin yang tidak diminta. |
| Reseller meminta perubahan modul melalui API | Permintaan ditolak dan dicatat. Hak reseller tetap terbatas pada pengelolaan paket dan akun miliknya. |

### Syarat lulus Multi OS

Jalankan tahap produk pertama pada Ubuntu. Ulangi pengujian di VM bersih setiap kali menambahkan distribusi. Catat hasil untuk setiap kombinasi web server dan isolasi yang tersedia. Kombinasi yang belum diuji tetap berstatus Direncanakan.

| Uji | Hasil yang diwajibkan |
| --- | --- |
| OS belum dikenali, port bentrok atau fitur kernel tidak tersedia | Pemeriksaan menjelaskan hambatan tanpa mengubah server. Tidak ada penurunan perlindungan otomatis. |
| Instalasi bersih, instalasi ulang, proses terputus dan reboot | Konfigurasi dapat dilanjutkan, data terjaga, layanan kembali dan tidak ada aturan atau akun ganda. |
| AppArmor atau SELinux aktif, firewall serta isolasi Native dan Container | Akses pengelolaan tetap berfungsi. Situs hanya dapat memakai data dan sumber daya yang diizinkan. |
| Nginx dan OpenLiteSpeed, aplikasi PHP, MariaDB, DNS dan email | Aktifkan hanya kombinasi yang lulus pengujian layanan, keamanan dan pemulihan masing-masing. |
| Pembaruan paket dan restore ke VM bersih | Konfigurasi lolos validasi. Hak file, label keamanan, kuota, rahasia, situs dan mailbox sesuai target. Catat pasangan OS asal dan tujuan yang diuji. |

### Syarat lulus Hybrid Monitoring

| Uji di lab | Hasil yang diwajibkan |
| --- | --- |
| Beban pada satu situs Native dan satu Container | Hasil sesuai sumber cgroup, agregat tidak dihitung ganda dan akun lain tidak dapat melihat metriknya. |
| Putuskan Prometheus atau hentikan dashboard | Agen tetap mengumpulkan data dan mengirim peringatan lokal. Saat agen berhenti, sampel lama ditandai kedaluwarsa. |
| Worker terus gagal atau situs dikarantina | Percobaan pemulihan berhenti sesuai batas. Situs yang sengaja dihentikan tidak dijalankan ulang. |
| Ruang histori hampir habis dan banyak tab terbuka | Pengumpulan tetap terbatas, audit utuh dan rentang grafik sesuai sampel yang ada. |
| VPS 2, 4 dan 8 GiB | Bandingkan CPU, RAM, penulisan disk dan latensi aplikasi tanpa pengumpul di lab, dengan pengumpul pilot Python, lalu dengan ekspor Prometheus aktif. |

### Syarat lulus Hybrid Deployment

Uji pada Native dan Container. Ulangi pemeriksaan rute untuk Nginx dan OpenLiteSpeed saat masing-masing tersedia.

| Uji di lab | Hasil yang diwajibkan |
| --- | --- |
| Transfer SFTP terputus, draf CodeMirror belum terbit dan pergantian sumber ke Git | Produksi tetap pada versi terakhir yang sehat. Draf tidak hilang atau tertimpa tanpa keputusan pengguna. |
| Webhook duplikat, salah cabang, terlambat atau tidak sah dari setiap penyedia | Hanya satu rilis untuk pengiriman sah yang relevan. Event lama tidak menggantikan versi lebih baru. |
| Build gagal, kuota habis, akses dicabut atau karantina aktif saat antrean berjalan | Rilis yang tidak memenuhi syarat tidak aktif. Karantina tetap berlaku. Log tidak memuat rahasia. |
| Promosi staging dan rollback setelah pelanggan mengunggah file dan membuat pesanan | Media, transaksi dan rahasia produksi tetap utuh. Skema yang tidak kompatibel menahan rollback otomatis. |
| Pergantian rilis dengan worker Laravel dan pembaruan plugin WordPress | Tidak ada scheduler produksi ganda, worker memakai kode baru, status rilis sesuai dengan versi yang dilayani. |

### Syarat lulus Hybrid Backup

| Uji di lab | Hasil yang diwajibkan |
| --- | --- |
| Koneksi eksternal terputus atau satu file tidak terbaca | Status lokal dan eksternal akurat. Hasil parsial tidak menggantikan titik lengkap terakhir. Penyalinan dapat diulang saat layanan kembali. |
| Dua akun berbeda dan dua situs dalam satu akun | Permintaan di luar cakupan ditolak. Pemulihan file, situs, database dan mailbox tidak mengubah data objek lain. |
| Simulasi retensi, disk penuh dan kredensial harian | Backup yang belum terkirim dan titik yang masih dilindungi tetap ada. Proses harian tidak dapat menghapus salinan eksternal lama. |
| VPS dan repositori lokal hilang | Bangun ulang server kosong dari tujuan eksternal, inventaris dan kunci di luar VPS. Verifikasi login panel, situs, transaksi uji, mailbox serta aturan akses. Catat RPO dan RTO aktual. |

### Syarat lulus File Manager

Ulangi pengujian berikut di mode Native dan Container, termasuk dua situs dalam akun yang sama.

| Uji di lab | Hasil yang diwajibkan |
| --- | --- |
| Dua tab mengubah file yang sama, lalu file diubah melalui SFTP sebelum tab menyimpan | Konflik terdeteksi, draf tetap ada dan perbedaan dapat ditinjau tanpa menimpa versi yang lebih baru. |
| Koneksi putus saat unggah file besar, lalu unggahan dilanjutkan | Isi akhir cocok dengan sumber, kuota dihitung sekali dan penggunaan RAM tidak bertambah sebanding ukuran file. |
| Kuota habis saat ekstraksi atau penyimpanan editor | Data lama tetap utuh, file sementara dibersihkan dan alasan kegagalan terlihat. |
| Pergantian situs, pencabutan akses dan karantina saat transfer berlangsung | Sesi lama tidak dapat membuka data situs lain atau menerbitkan perubahan setelah akses dicabut. |
| Pengguna khusus media, symlink Laravel, arsip dan pratinjau konten aktif | Izin tetap berlaku pada semua operasi. Konten situs tidak berjalan dalam konteks panel. |
| Pemindai tidak tersedia atau nama tujuan pemulihan sudah terpakai | Status pemindaian sesuai kondisi aktual dan file aktif tidak tertimpa tanpa keputusan pengguna. |

### Syarat lulus Hybrid Database

| Uji di lab | Hasil yang diwajibkan |
| --- | --- |
| Dua situs satu akun dan satu situs akun lain | Hak akses tetap terbatas per situs pada Shared maupun Dedicated, dari proses web, cron dan worker. |
| Dua permintaan bersamaan untuk satu slot Dedicated terakhir | Hanya satu berhasil. Permintaan gagal tidak meninggalkan proses, kredensial atau reservasi. |
| Restart instance khusus dan pemulihan satu database | Instance lain tetap melayani aplikasi. Data situs lain tidak berubah. |
| Migrasi dua arah dan kegagalan sebelum atau sesudah transaksi pertama | Hanya satu sumber menerima penulisan. Data terbaru dan izin tetap konsisten. |
| VPS 2, 4 dan 8 GiB | Mulai dengan Shared. Jika kapasitas mencukupi, pindahkan satu akun ke Dedicated pada beban yang sama. Ukur perubahan RAM, latensi, koneksi, I/O dan dampak backup terhadap situs lain serta email. |

### Syarat lulus Hybrid Security

| Uji di lab | Hasil yang diwajibkan |
| --- | --- |
| Nginx dan OpenLiteSpeed, masing-masing dengan Native dan Container | Kontrol yang dinyatakan aktif dapat diverifikasi per situs. Login, unggahan, transaksi aplikasi dan webmail yang sah tetap berjalan. |
| Perubahan file saat deployment dan di luar deployment | Perubahan tercatat dengan konteks yang sesuai. Acuan integritas tidak diganti otomatis oleh isi situs yang belum ditinjau. |
| Pemindaian gagal, melewati file atau menggunakan basis data kedaluwarsa | Panel menampilkan keterbatasan hasil. Tidak ada penghapusan otomatis. Waktu pemeriksaan sukses terakhir tetap benar. |
| Pembaruan kebijakan gagal atau panel berhenti | Aturan terakhir tetap berlaku. Pengecualian dan blokir sementara dapat berakhir tanpa bergantung pada dashboard. |
| Temuan pada situs A di belakang CDN | Situs B, mailbox dan akses pengelolaan tetap berfungsi. Reseller lain tidak mendapat data insiden A. |
| Pengukuran 2, 4 dan 8 GiB | Catat RAM puncak, tekanan memori, latensi web dan antrean email sebelum dan sesudah setiap komponen diaktifkan. Laporkan kontrol yang belum lolos uji. |

### Syarat lulus mode hibrida

| Uji | Hasil yang diwajibkan |
| --- | --- |
| Podman tidak tersedia ketika situs Container dimulai | Situs tetap nonaktif dengan alasan yang jelas. Situs Native dan layanan email tetap berfungsi. |
| Reseller mengganti paket atau meminta Native lewat API | Kebijakan minimum tetap berlaku, perubahan yang dilarang ditolak dan tercatat. |
| Hak instalasi plugin diberikan ke pengguna di luar tim operator | Hak tertahan sampai admin menyetujui klasifikasi baru dan target lulus pemeriksaan. |
| Pindah Native ke Container dan sebaliknya dengan data sintetis | File, transaksi, dan antrean konsisten. Hanya satu scheduler aktif. Pesan uji tetap diterima. |
| Perpindahan gagal sebelum atau sesudah penulisan dibuka | Tidak terjadi kehilangan perubahan baru atau aktivasi mode yang dilarang. Rekam durasi gangguan. |
| Server dimulai ulang setelah perubahan mode | Hanya mode terakhir yang disetujui dan terverifikasi yang menerima trafik. Tidak ada worker lama aktif. |

### Menyiapkan komersialisasi

Bangun identitas akun, relasi kepemilikan, kuota, audit, migrasi data dan versi API sejak awal. Simpan inventaris dependensi dan lisensi. Tunda integrasi billing, aktivasi lisensi dan white-label hingga pilot stabil. Sebelum distribusi, tinjau ketentuan distribusi komponen, siapkan pembaruan bertanda tangan dan prosedur pelaporan masalah keamanan. Jika layanan billing atau lisensi kelak terganggu, situs dan email yang aktif harus tetap berjalan.

## Keputusan yang masih terbuka

- Untuk rilis komersial, apakah akan menerima kode PHP bebas dari pelanggan publik? Pilot internal hanya menjalankan aplikasi terkelola.
- Saat mengaktifkan PowerDNS untuk produksi, apakah server sekunder akan dikelola sendiri di jaringan berbeda atau memakai layanan secondary DNS?
- Berapa jumlah situs, mailbox aktif bersamaan, ukuran lampiran, serta worker permanen saat dipakai internal? Ganti data sintetis dengan hasil pengamatan pilot.
