"""Checks for the UUID guard and the tunnel profile's descriptor-pinned file tools."""
import base64
from contextlib import contextmanager, nullcontext
import errno
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from homemcp import tunnel_files as files
from homemcp.config import PolicyError


class TunnelFileTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(folder) / "workspace"
        self.root.mkdir()
        self.private = Path(folder) / "private"
        self.private.mkdir()
        self.enterContext(patch.object(files, "WORKSPACE", str(self.root)))
        self.enterContext(patch.object(os, "geteuid", return_value=1001))

    @contextmanager
    def fixture_workspace(self):
        fd = os.open(self.root, files.DIRECTORY_FLAGS)
        try:
            yield files._Files(fd, files._mount_id(fd))
        finally:
            os.close(fd)

    def enable_workspace(self):
        self.enterContext(patch.object(files, "_workspace", self.fixture_workspace))

    def test_roundtrip_and_conflict(self):
        self.enable_workspace()
        self.assertEqual(files.invoke("workspace_status", {})["workspace"], str(self.root))
        self.assertTrue(files.invoke("files_mkdir", {"path": "docs"})["ok"])
        args = {"path": "docs/memo", "content": "one"}
        result = files.invoke("files_write", args)
        self.assertTrue(result["ok"], result)
        self.assertEqual(files.invoke("files_list", {"path": "docs"})["result"]["entries"][0]["name"], "memo")
        self.assertFalse(files.invoke("files_write", args)["ok"])
        self.assertFalse(files.invoke("files_write", {**args, "expected_sha256": "0" * 64})["ok"])
        args.update(content="two", expected_sha256=result["result"]["sha256"])
        self.assertTrue(files.invoke("files_write", args)["ok"])
        self.assertEqual(files.invoke("files_read", {"path": str(self.root / "docs/memo")})["result"]["text"], "two")

    def test_atomic_replacement_preserves_permissions_and_open_previous_version(self):
        self.enable_workspace()
        target = self.root / "memo"
        target.write_bytes(b"one")
        target.chmod(0o640)
        before = target.stat()
        with target.open("rb") as old:
            args = {"path": "memo", "content": "two", "expected_sha256": hashlib.sha256(b"one").hexdigest()}
            result = files.invoke("files_write", args)
            self.assertTrue(result["ok"], result)
            self.assertEqual(old.read(), b"one")
            self.assertEqual(target.read_bytes(), b"two")
        after = target.stat()
        self.assertEqual((before.st_mode, before.st_uid, before.st_gid),
                         (after.st_mode, after.st_uid, after.st_gid))
        self.assertNotEqual(before.st_ino, after.st_ino)

    def test_atomic_write_failure_preserves_old_file_and_cleans_staging(self):
        self.enable_workspace()
        target = self.root / "memo"
        target.write_bytes(b"old")
        args = {"path": "memo", "content": "new", "expected_sha256": hashlib.sha256(b"old").hexdigest()}
        for syscall in ("fsync", "replace"):
            with self.subTest(syscall=syscall), patch.object(os, syscall, side_effect=OSError(errno.ENOSPC, "full")):
                self.assertFalse(files.invoke("files_write", args)["ok"])
                self.assertEqual(target.read_bytes(), b"old")
                self.assertEqual(list(self.root.iterdir()), [target])

    def test_atomic_create_loses_race_without_overwrite(self):
        self.enable_workspace()
        publish = os.link
        target = self.root / "race"
        def create_then_publish(*args, **kwargs):
            target.write_bytes(b"other")
            return publish(*args, **kwargs)
        with patch.object(os, "link", side_effect=create_then_publish):
            result = files.invoke("files_write", {"path": "race", "content": "ours"})
        self.assertEqual(result["error"], "PATH_EXISTS_READ_FIRST")
        self.assertEqual(target.read_bytes(), b"other")
        self.assertEqual(list(self.root.iterdir()), [target])

    def test_directory_sync_failure_reports_uncertain_durability(self):
        self.enable_workspace()
        with patch.object(os, "fsync", side_effect=[None, OSError(errno.EIO, "disk unavailable")]):
            result = files.invoke("files_write", {"path": "memo", "content": "complete"})
        self.assertEqual(result["error"], "WRITE_DURABILITY_UNKNOWN_READ_AGAIN")
        self.assertEqual((self.root / "memo").read_text(), "complete")

    def test_png_uses_pinned_workspace(self):
        self.enable_workspace()
        encoded = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jHfYAAAAASUVORK5CYII="
        (self.root / "photo.png").write_bytes(base64.b64decode(encoded))
        result = files.invoke("files_image", {"path": "photo.png"})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["result"]["data"], encoded)

    def test_private_state_requires_gateway_ownership_and_private_mode(self):
        fd = os.open(self.private, files.DIRECTORY_FLAGS)
        try:
            owner = os.fstat(fd).st_uid
            with patch.object(files, "_data_directory", return_value=nullcontext((fd, 1))):
                self.private.chmod(0o700)
                with patch.object(os, "geteuid", return_value=owner):
                    files.verify_runtime_directory()
                    self.private.chmod(0o750)
                    with self.assertRaisesRegex(PolicyError, "TUNNEL_STATE_PERMISSIONS"):
                        files.verify_runtime_directory()
                self.private.chmod(0o700)
                with patch.object(os, "geteuid", return_value=owner + 1):
                    with self.assertRaisesRegex(PolicyError, "TUNNEL_STATE_PERMISSIONS"):
                        files.verify_runtime_directory()
        finally:
            os.close(fd)

    def test_private_sibling_and_links_are_inaccessible(self):
        self.enable_workspace()
        private = self.private / "private-file"
        private.write_text("private")
        (self.root / "dirlink").symlink_to(self.private, target_is_directory=True)
        (self.root / "link").symlink_to(private)
        os.link(private, self.root / "hard")
        os.mkfifo(self.root / "fifo")
        for path in ("../private/private-file", str(private), "dirlink/private-file", "link", "hard", "fifo"):
            with self.subTest(path=path):
                self.assertFalse(files.invoke("files_read", {"path": path})["ok"])
                self.assertFalse(files.invoke("files_write", {"path": path, "content": "change"})["ok"])
        self.assertFalse(files.invoke("files_mkdir", {"path": "dirlink/folder"})["ok"])
        self.assertEqual(private.read_text(), "private")

    def test_unsupported_operation_never_runs(self):
        self.enable_workspace()
        self.assertEqual(files.invoke("terminal_run", {"command": "true"})["error"], "UNKNOWN_OPERATION")

    def test_missing_mount_never_creates_workspace_or_files(self):
        with patch.object(files, "_device", side_effect=PolicyError("STORAGE_DEVICE_UNAVAILABLE")):
            result = files.invoke("files_write", {"path": "wrong", "content": "data"})
        self.assertEqual(result, {"ok": False, "error": "STORAGE_DEVICE_UNAVAILABLE"})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_wrong_filesystem_is_rejected(self):
        with patch.object(files, "MOUNT", str(self.root)), patch.object(files, "_device", return_value=123456789):
            with self.assertRaisesRegex(PolicyError, "STORAGE_MOUNT_MISMATCH"):
                files.verify_mount()

    def test_system_disk_is_rejected(self):
        with patch.object(files, "_device", return_value=os.stat("/").st_dev):
            with self.assertRaisesRegex(PolicyError, "STORAGE_ON_SYSTEM_DISK"):
                files.verify_mount()

    def test_bind_requires_exact_filesystem_subtree_and_target(self):
        target = "/mnt/storage/dev/workspace"
        expected = "/dev/workspace"
        with patch.object(files, "_mount_id", return_value=333):
            records = {333: ["333", "22", "8:1", expected, target]}
            files._mount_root(7, records, target, expected)
            for root, mountpoint in (("/dev/.home-mcp", target), (expected, "/mnt/storage/dev/other")):
                records[333][3:5] = [root, mountpoint]
                with self.assertRaisesRegex(PolicyError, "STORAGE_MOUNT_MISMATCH"):
                    files._mount_root(7, records, target, expected)

    def test_changed_child_mount_id_blocks_content_and_creation(self):
        (self.root / "nested").mkdir()
        (self.root / "memo").write_text("text")
        descriptor = os.open(self.root, files.DIRECTORY_FLAGS)
        try:
            mounted = files._Files(descriptor, -1)
            with self.assertRaisesRegex(PolicyError, "NESTED_WORKSPACE_MOUNT_REJECTED"):
                mounted.directory(str(self.root / "nested"))
            with self.assertRaisesRegex(PolicyError, "NESTED_WORKSPACE_MOUNT_REJECTED"):
                mounted.regular(str(self.root / "memo"), os.O_RDONLY)
        finally:
            os.close(descriptor)
