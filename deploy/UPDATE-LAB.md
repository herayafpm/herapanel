# Memperbarui panel dan agen di lab WSL

Prosedur ini untuk lab Ubuntu tepercaya, bukan deployment produksi. Panel dan agen akan berhenti sebentar; situs memakai runtime masing-masing. Kerjakan saat tidak ada pengguna lain, backup, restore, instalasi atau pekerjaan agen yang sedang berjalan. Pemeriksaan antrean di bawah tidak membuktikan bahwa backup terjadwal atau proses eksternal sudah berhenti; periksa juga aktivitas agen dan log sebelum melanjutkan.

## Build dari working tree yang akan dipasang

Di PowerShell dari root repositori, periksa perubahan dan bangun UI. Perintah ini memasang dependensi yang terkunci jika belum tersedia dan memperbarui `ui/app.js` beserta chunk/aset di `ui/assets/` pada working tree.

```powershell
git status --short
npm.cmd --prefix ui ci
npm.cmd --prefix ui run check
npm.cmd --prefix ui run build
```

Di Ubuntu, buka shell root dengan `wsl -d Ubuntu-24.04 -u root`, lalu masuk ke root working tree pada `/mnt/d`. Bangun dan uji binary Linux dari working tree yang sama:

```sh
cd /mnt/d/kerja/codex-orchestra/projects/herapanel
/root/.cargo/bin/cargo test --locked
/root/.cargo/bin/cargo build --locked
```

Sesuaikan path dan lokasi Cargo pada mesin lain. Pemeriksaan error, tes gagal atau build gagal berarti berhenti dan jangan memasang hasilnya.

## Periksa pekerjaan dan pasang

Masih dari shell root di root repositori, tinjau `journalctl -u hera-agent -n 100` dan pastikan tidak ada pekerjaan aktif. Hentikan panel agar permintaan baru tidak masuk, lalu periksa database secara read-only:

```sh
systemctl stop hera-panel
python3 - <<'PY'
import sqlite3
db = sqlite3.connect('file:/var/lib/hera-panel/data/hera.db?mode=ro', uri=True)
for table, column in [('deployments', 'state'), ('operations', 'state'), ('deletions', 'phase')]:
    print(table, db.execute(f'SELECT {column}, count(*) FROM {table} GROUP BY {column}').fetchall())
PY
```

Jika ada `queued`, `running`, atau `purging`, atau ada aktivitas agen lain, jalankan kembali `systemctl start hera-panel` dan tunggu sampai benar-benar tenang. Jika sudah tenang, hentikan agen dan salin binary serta modul agen dari working tree yang baru dibangun:

```sh
systemctl stop hera-agent
install -m 755 target/debug/hera /opt/hera/hera.new
mv -T /opt/hera/hera.new /opt/hera/hera
install -m 644 lab/*.py lab/*.php lab/*.json /opt/hera/lab/
for name in mail-admin.py mailbox-backup.py mail-rate.py mailmilter.py; do install -m 755 "lab/$name" "/opt/hera/$name"; done
if systemctl is-active --quiet hera-mail-admin; then systemctl restart hera-mail-admin; fi
systemctl start hera-panel
systemctl start hera-agent
systemctl is-active hera-panel hera-agent
journalctl -u hera-agent -n 50 --no-pager
python3 -B tests/wsl-panel.py
```

Jika langkah pemasangan gagal, periksa error dan status kedua layanan; jangan menganggap pembaruan selesai. Binary baru menjalankan migrasi database saat panel dimulai, jadi jangan menurunkan versi tanpa meninjau kompatibilitas data. Prosedur ini tidak memperbarui unit systemd, template deploy, atau konfigurasi HTTPS; perubahan pada bagian itu perlu ditinjau dan dipasang dengan prosedur terkait. Helper front controller generik di root runtime situs dan migrasi atribut routing disinkronkan agen saat dimulai, sedangkan konfigurasi frontend Nginx/OLS ditulis ulang oleh agen. Shell script yang di-checkout dengan akhir baris Windows perlu dinormalisasi di salinan Linux sebelum dijalankan; jangan mengubah diam-diam source pengguna.
