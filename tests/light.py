"""Host memory profile helpers for light VPS installations."""
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sysinfo

old = os.environ.get('HERA_RAM_MB')
try:
    os.environ['HERA_RAM_MB'] = '1024'
    assert sysinfo.memory_mb() == 1024 and sysinfo.profile() == 'compact' and sysinfo.light()
    assert sysinfo.php_limits() == dict(opcache_mb=16, interned_mb=4, max_files=2000, max_children=1)
    assert sysinfo.agent_workers() == 1 and sysinfo.restic_threads() == 1
    assert sysinfo.monitor_settings() == dict(interval=30, http_workers=1)
    assert sysinfo.mariadb_settings() == dict(buffer_pool_mb=32, max_connections=12)

    os.environ['HERA_RAM_MB'] = '2048'
    assert sysinfo.profile() == 'light' and sysinfo.light()
    assert sysinfo.php_limits() == dict(opcache_mb=32, interned_mb=4, max_files=5000, max_children=2)
    assert sysinfo.agent_workers() == 2 and sysinfo.restic_threads() == 1
    assert sysinfo.monitor_settings() == dict(interval=20, http_workers=2)
    assert sysinfo.mariadb_settings() == dict(buffer_pool_mb=64, max_connections=16)

    os.environ['HERA_RAM_MB'] = '4096'
    assert sysinfo.profile() == 'standard' and not sysinfo.light()
    assert sysinfo.php_limits() == dict(opcache_mb=64, interned_mb=8, max_files=10000, max_children=3)
    assert sysinfo.agent_workers() == 4 and sysinfo.restic_threads() == 2
    assert sysinfo.monitor_settings() == dict(interval=10, http_workers=4)
    assert sysinfo.mariadb_settings() == dict(buffer_pool_mb=64, max_connections=24)

    os.environ['HERA_RAM_MB'] = 'not-a-number'
    # Invalid override falls back to /proc/meminfo; every tier still yields a valid profile.
    assert sysinfo.profile(0) == 'standard' and sysinfo.profile(512) == 'compact'
finally:
    if old is None:
        os.environ.pop('HERA_RAM_MB', None)
    else:
        os.environ['HERA_RAM_MB'] = old
print('light OK')
