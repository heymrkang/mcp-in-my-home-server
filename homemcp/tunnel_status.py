"""Unprivileged, read-only Linux inventory for the tunnel bootstrap service."""
from pathlib import Path
import re


_BLOCK = Path('/sys/block')
_MEMINFO = Path('/proc/meminfo')
_UPTIME = Path('/proc/uptime')
_DISK_NAME = re.compile(r'(?:sd[a-z]+|hd[a-z]+|vd[a-z]+|xvd[a-z]+|mmcblk[0-9]+|nvme[0-9]+n[0-9]+)')


def _read(path, limit):
    try:
        with path.open('r', encoding='ascii', errors='replace') as stream:
            return stream.read(limit)
    except OSError:
        return ''


def _size_bytes(entry):
    # Linux exports the block size attribute in units of 512-byte sectors.
    sectors = _read(entry / 'size', 64).strip()
    return int(sectors) * 512 if sectors.isdecimal() else None


def _disks():
    try:
        candidates = sorted(_BLOCK.iterdir())
    except OSError:
        return None
    disks = []
    for disk in candidates:
        if not _DISK_NAME.fullmatch(disk.name):
            continue
        # Partition names are kernel-assigned: sda1, nvme0n1p1, mmcblk0p1.
        suffix = 'p' if disk.name[-1].isdigit() else ''
        partition_name = re.compile(re.escape(disk.name + suffix) + r'[0-9]+')
        try:
            partitions = [{'name': part.name, 'size_bytes': _size_bytes(part)}
                          for part in sorted(disk.iterdir()) if partition_name.fullmatch(part.name)]
        except OSError:  # A USB drive can disappear while it is being enumerated.
            continue
        model = _read(disk / 'device' / 'model', 128)
        model = ' '.join(re.sub(r'[^a-zA-Z0-9 ._()+/-]', ' ', model).split())[:80]
        disks.append({'name': disk.name, 'model': model or None,
                      'size_bytes': _size_bytes(disk), 'partitions': partitions})
    return disks


def host_status() -> dict:
    """Return uptime, aggregate memory and local disk inventory; unknown values are null."""
    meminfo = _read(_MEMINFO, 8192)
    memory = {name: int(kib) * 1024 for name, kib in re.findall(
        r'^(MemTotal|MemAvailable):[ \t]+([0-9]+)[ \t]+kB$', meminfo, re.MULTILINE)}
    uptime = re.match(r'^([0-9]+)(?:\.[0-9]+)?\s', _read(_UPTIME, 128))
    return {'uptime_seconds': int(uptime[1]) if uptime else None,
            'memory_total_bytes': memory.get('MemTotal'),
            'memory_available_bytes': memory.get('MemAvailable'),
            'disks': _disks()}
