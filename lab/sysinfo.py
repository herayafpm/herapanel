"""Detected host memory and conservative runtime profiles for small VPS installations."""
import os
from pathlib import Path

PROC_MEMINFO = Path('/proc/meminfo')


def memory_mb():
    """Total host RAM in MiB. HERA_RAM_MB overrides detection for tests and dry runs."""
    override = os.environ.get('HERA_RAM_MB')
    if override:
        try:
            value = int(override)
        except ValueError:
            value = 0
        if value > 0:
            return value
    try:
        for line in PROC_MEMINFO.read_text().splitlines():
            if line.startswith('MemTotal:'):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def profile(total=None):
    """`compact` <=1 GiB, `light` <=2 GiB, otherwise `standard`. Unknown memory stays standard."""
    total = memory_mb() if total is None else total
    if not total:
        return 'standard'
    if total <= 1024:
        return 'compact'
    if total <= 2048:
        return 'light'
    return 'standard'


def light(total=None):
    return profile(total) in ('compact', 'light')


def php_limits(total=None):
    """OPcache and PHP-FPM worker limits scaled to the host RAM."""
    kind = profile(total)
    if kind == 'compact':
        return dict(opcache_mb=16, interned_mb=4, max_files=2000, max_children=1)
    if kind == 'light':
        return dict(opcache_mb=32, interned_mb=4, max_files=5000, max_children=2)
    return dict(opcache_mb=64, interned_mb=8, max_files=10000, max_children=3)


def agent_workers(total=None):
    kind = profile(total)
    if kind == 'compact':
        return 1
    if kind == 'light':
        return 2
    return 4


def restic_threads(total=None):
    return 1 if light(total) else 2


def monitor_settings(total=None):
    kind = profile(total)
    if kind == 'compact':
        return dict(interval=30, http_workers=1)
    if kind == 'light':
        return dict(interval=20, http_workers=2)
    return dict(interval=10, http_workers=4)


def mariadb_settings(total=None):
    kind = profile(total)
    if kind == 'compact':
        return dict(buffer_pool_mb=32, max_connections=12)
    if kind == 'light':
        return dict(buffer_pool_mb=64, max_connections=16)
    return dict(buffer_pool_mb=64, max_connections=24)
