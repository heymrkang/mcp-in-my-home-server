import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from homemcp import tunnel_status


class TunnelStatusTests(unittest.TestCase):
    def test_read_only_host_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            block = root / 'block'
            (block / 'nvme0n1/device').mkdir(parents=True)
            (block / 'nvme0n1/nvme0n1p1').mkdir()
            (block / 'nvme0n1/device/model').write_text('Example SSD\x00\x1b\n')
            (block / 'nvme0n1/device/serial').write_text('PRIVATE')
            (block / 'nvme0n1/size').write_text('4096\n')
            (block / 'nvme0n1/nvme0n1p1/size').write_text('2048\n')
            (block / 'sda/sda1').mkdir(parents=True)
            (block / 'loop0').mkdir()
            (root / 'uptime').write_text('72.94 358.02\n')
            (root / 'meminfo').write_text('MemTotal: 16384 kB\nMemAvailable: 1024 kB\nMemFree: 512 kB\n')
            with patch.object(tunnel_status, '_BLOCK', block), \
                 patch.object(tunnel_status, '_MEMINFO', root / 'meminfo'), \
                 patch.object(tunnel_status, '_UPTIME', root / 'uptime'):
                result = tunnel_status.host_status()
            self.assertEqual(result, {
                'uptime_seconds': 72, 'memory_total_bytes': 16384 * 1024,
                'memory_available_bytes': 1024 * 1024, 'disks': [
                    {'name': 'nvme0n1', 'model': 'Example SSD', 'size_bytes': 4096 * 512,
                     'partitions': [{'name': 'nvme0n1p1', 'size_bytes': 2048 * 512}]},
                    {'name': 'sda', 'model': None, 'size_bytes': None,
                     'partitions': [{'name': 'sda1', 'size_bytes': None}]}]})
