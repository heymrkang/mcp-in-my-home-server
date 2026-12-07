"""HDD loss must leave Home MCP's SSD state and workspace available."""
import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from homemcp import tunnel_files, tunnel_runtime
from homemcp.config import PolicyError


class TunnelRuntimeTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.state, self.workspace = root / "private", root / "workspace"
        self.state.mkdir()
        self.workspace.mkdir(mode=0o700)
        self.uid = os.getuid() or 1001
        if os.getuid() == 0:
            os.chown(self.workspace, self.uid, os.getgid())
        self.enterContext(patch.object(tunnel_runtime, "DATA", self.state))
        self.enterContext(patch.object(tunnel_runtime, "TUNNEL_SSD_WORKSPACE", str(self.workspace)))
        self.enterContext(patch.object(tunnel_files, "TUNNEL_SSD_WORKSPACE", str(self.workspace)))
        self.enterContext(patch.object(os, "geteuid", return_value=self.uid))
        self.hdd = self.enterContext(patch.object(tunnel_files, "_device",
                                                 side_effect=PolicyError("STORAGE_DEVICE_UNAVAILABLE")))
        self.runtime = tunnel_runtime.TunnelRuntime()
        self.addCleanup(self.runtime.log.handlers[0].close)

    def test_ssd_tools_work_with_hdd_unavailable(self):
        # The installer gives the workspace parent search permission only.
        parent = self.workspace.parent
        parent.chmod(0o111)
        self.addCleanup(parent.chmod, 0o700)
        self.hdd.assert_not_called()
        self.assertEqual(self.runtime.database, str(self.state / "tunnel-oauth.sqlite3"))
        status = self.runtime.invoke("workspace_status", {})
        self.assertEqual(status["workspace"], str(self.workspace))
        self.assertTrue(status["workspace_ready"])
        self.assertFalse(status["storage_ready"])
        self.assertTrue(self.runtime.invoke("host_status", {})["ok"])
        self.assertTrue(self.runtime.invoke("files_mkdir", {"path": "docs"})["ok"])
        self.assertTrue(self.runtime.invoke("files_write", {"path": "docs/note", "content": "SSD"})["ok"])
        result = self.runtime.invoke("files_read", {"path": str(self.workspace / "docs/note")})
        self.assertEqual(result["result"]["text"], "SSD")
        self.assertTrue((self.state / "operations.log").is_file())

    def test_explicit_hdd_write_never_falls_back_to_ssd(self):
        path = tunnel_runtime.TUNNEL_WORKSPACE + "/memo"
        result = self.runtime.invoke("files_write", {"path": path, "content": "HDD"})
        self.assertEqual(result, {"ok": False, "error": "STORAGE_DEVICE_UNAVAILABLE"})
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_primary_hdd_disconnect_keeps_relative_paths_on_hdd(self):
        with patch.object(tunnel_files, "primary_enabled", return_value=True):
            status = self.runtime.invoke("workspace_status", {})
            self.assertEqual(status["workspace"], "/mnt/storage/dev")
            self.assertFalse(status["workspace_ready"])
            self.assertTrue(status["ssd_ready"])
            args = {"path": "memo", "content": "HDD"}
            self.assertEqual(self.runtime.invoke("files_write", args)["error"], "STORAGE_DEVICE_UNAVAILABLE")
            self.assertEqual(list(self.workspace.iterdir()), [])
            self.assertTrue(self.runtime.invoke("files_write", {**args, "path": str(self.workspace / "memo")})["ok"])

    def test_primary_hdd_relative_paths_use_dev_root(self):
        disk_root = self.workspace.parent / "hdd"
        disk_root.mkdir()
        dev = disk_root / "dev"
        dev.mkdir(mode=0o700)
        if os.getuid() == 0:
            os.chown(dev, self.uid, os.getgid())

        @contextmanager
        def disk():
            fd = os.open(disk_root, tunnel_files.DIRECTORY_FLAGS)
            try:
                yield fd, {}
            finally:
                os.close(fd)

        with (patch.object(tunnel_files, "_disk", disk),
              patch.object(tunnel_files, "primary_enabled", return_value=True),
              patch.object(tunnel_files, "HDD_ROOT", str(dev)),
              patch.object(tunnel_runtime, "WORKSPACE", str(dev))):
            status = self.runtime.invoke("workspace_status", {})
            self.assertEqual(status["workspace"], str(dev))
            self.assertTrue(status["workspace_ready"])
            self.assertTrue(self.runtime.invoke("files_write", {"path": "memo", "content": "HDD"})["ok"])
            self.assertEqual((dev / "memo").read_text(), "HDD")
            self.assertEqual(list(self.workspace.iterdir()), [])
            self.assertEqual(self.runtime.invoke("files_mkdir", {"path": ".home-mcp"})["error"], "PATH_NOT_ALLOWED")
