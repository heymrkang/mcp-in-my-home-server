"""Bootstrap must not touch a workspace, SQLite file or log on the host disk."""
import unittest
from unittest.mock import patch

from homemcp.config import PolicyError
from homemcp.tunnel_runtime import TunnelRuntime


class TunnelRuntimeTests(unittest.TestCase):
    def test_diskless_operations(self):
        with (patch("homemcp.tunnel_files.invoke") as files,
              patch("homemcp.tunnel_runtime.RotatingFileHandler") as log,
              patch("homemcp.tunnel_runtime.host_status", return_value={"disks": []})):
            runtime = TunnelRuntime("bootstrap")
            self.assertEqual(runtime.database, ":memory:")
            self.assertEqual(runtime.invoke("host_status", {})["result"]["disks"], [])
            self.assertFalse(runtime.invoke("workspace_status", {})["storage_ready"])
            for name in ("files_write", "files_mkdir", "files_image", "files_read", "files_list"):
                self.assertEqual(runtime.invoke(name, {})["error"], "HDD_NOT_ENABLED")
            files.assert_not_called()
            log.assert_not_called()

    def test_wrong_disk_fails_before_opening_state(self):
        with (patch("homemcp.tunnel_files.verify_runtime_directory", side_effect=PolicyError("WRONG_DISK")),
              patch("homemcp.tunnel_runtime.RotatingFileHandler") as log):
            with self.assertRaisesRegex(PolicyError, "WRONG_DISK"):
                TunnelRuntime("storage")
            log.assert_not_called()
