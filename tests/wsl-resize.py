"""Exercise the live loop/ext4 grow routine on a disposable image only."""
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lab'))
import siteops

def run(*command):
    subprocess.run(command,check=True)

with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)
    image=base/'scratch.ext4'
    mount=base/'mount'
    mount.mkdir()
    run('truncate','-s','1G',image)
    run('mkfs.ext4','-q','-m0',image)
    run('mount','-o','loop,noexec,nosuid,nodev',image,mount)
    try:
        (mount/'marker').write_text('original')
        db=sqlite3.connect(':memory:')
        db.executescript('CREATE TABLE deployments(site INTEGER,disk INTEGER);INSERT INTO deployments VALUES(1,1);')
        with patch.object(siteops,'ROOT',base), patch.object(siteops,'backup',return_value={}) as backup:
            siteops.grow(db,dict(linux_user='scratch',volume=str(mount)),dict(disk=1),
                         dict(site=1,requested_disk=2),lambda:None)
            backup.assert_called_once()
        assert db.execute('SELECT disk FROM deployments').fetchone()[0]==2
        assert image.stat().st_size==2*1024**3
        assert (mount/'marker').read_text()=='original'
        print('PASS ext4 1 to 2 GiB with marker intact')
    finally:
        run('umount',mount)
