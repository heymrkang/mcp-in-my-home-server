"""Exercise upgrade and rollback of the former HDD-bound gateway."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from installer import tunnel
from installer.common import InstallError


class TunnelInstallerTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        systemd = folder / "systemd"
        systemd.mkdir()
        self.unit = systemd / tunnel.UNIT
        self.mount = systemd / (tunnel.UNIT + ".d") / "20-storage.conf"
        self.mount.parent.mkdir()
        self.active = folder / "active"
        self.previous = folder / "previous"
        self.previous.mkdir()
        self.active.symlink_to(self.previous)
        self.release = Path(__file__).resolve().parents[1]
        self.old_unit, self.old_mount = tunnel.MARK + "[Service]\n", tunnel.MARK + "[Unit]\n"
        self.unit.write_text(self.old_unit)
        self.mount.write_text(self.old_mount)
        self.enterContext(patch.multiple(tunnel, SYSTEMD=systemd, UNIT_PATH=self.unit, MOUNT_CONF=self.mount,
                                        ACTIVE=self.active, root_owned=lambda path: path))
        self.enterContext(patch.object(tunnel, "write", side_effect=lambda path, text, mode: path.write_text(text)))
        self.enterContext(patch.object(tunnel, "link", side_effect=self.replace_link))
        self.run = self.enterContext(patch.object(tunnel, "run"))
        self.verify = self.enterContext(patch.object(tunnel, "verify"))

    @staticmethod
    def replace_link(path, target):
        path.unlink(missing_ok=True)
        path.symlink_to(target)

    def test_upgrade_removes_hdd_dependency_and_reenables_gateway(self):
        release = Path(self.enterContext(TemporaryDirectory()))
        (release / "app").mkdir()
        (release / "app/deploy").symlink_to(self.release / "deploy", target_is_directory=True)
        tunnel.activate(release, self.previous)
        self.assertFalse(self.mount.exists())
        self.assertEqual(self.active.resolve(), release)
        self.assertIn("HOME_MCP_TUNNEL_MODE=ssd", self.unit.read_text())
        self.run.assert_any_call(["systemctl", "reenable", tunnel.UNIT])
        self.verify.assert_called_once_with(attempts=30)

    def test_failed_upgrade_restores_hdd_dropin_and_release(self):
        release = Path(self.enterContext(TemporaryDirectory()))
        (release / "app").mkdir()
        (release / "app/deploy").symlink_to(self.release / "deploy", target_is_directory=True)
        self.verify.side_effect = InstallError("probe failed")
        with self.assertRaisesRegex(InstallError, "probe failed"):
            tunnel.activate(release, self.previous)
        self.assertEqual(self.unit.read_text(), self.old_unit)
        self.assertEqual(self.mount.read_text(), self.old_mount)
        self.assertEqual(self.active.resolve(), self.previous)
        self.assertFalse((self.unit.parent / tunnel.BROKER_SOCKET).exists())
