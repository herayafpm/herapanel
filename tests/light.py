"""Host memory profile helpers for light VPS installations."""
import os
import sys
import tempfile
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

    # Container cgroup limits cap detected host RAM (Docker/Kubernetes memory limits).
    with tempfile.TemporaryDirectory() as tmp:
        info = Path(tmp) / 'meminfo'
        info.write_text('MemTotal:       16384000 kB\n')
        cg = Path(tmp) / 'memory.max'
        v1 = Path(tmp) / 'memory.limit_in_bytes'
        old_info, old_cg, old_v1 = sysinfo.PROC_MEMINFO, sysinfo.CGROUP_MAX, sysinfo.CGROUP_V1_MAX
        try:
            os.environ['HERA_RAM_MB'] = ''
            sysinfo.PROC_MEMINFO, sysinfo.CGROUP_MAX, sysinfo.CGROUP_V1_MAX = info, cg, v1
            cg.write_text('1073741824\n')
            assert sysinfo.memory_mb() == 1024 and sysinfo.profile() == 'compact'
            cg.write_text('2147483648\n')
            assert sysinfo.memory_mb() == 2048 and sysinfo.profile() == 'light'
            cg.write_text('max\n')
            assert sysinfo.memory_mb() == 16000 and sysinfo.profile() == 'standard'
            v1.write_text('2147483648\n')
            assert sysinfo.memory_mb() == 2048 and sysinfo.profile() == 'light'
            v1.write_text('9223372036854771712\n')
            assert sysinfo.memory_mb() == 16000
        finally:
            sysinfo.PROC_MEMINFO, sysinfo.CGROUP_MAX, sysinfo.CGROUP_V1_MAX = old_info, old_cg, old_v1
finally:
    if old is None:
        os.environ.pop('HERA_RAM_MB', None)
    else:
        os.environ['HERA_RAM_MB'] = old
print('light OK')
