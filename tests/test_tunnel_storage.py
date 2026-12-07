"""Exercise the registrar's directory operations without touching system mounts."""
from contextlib import ExitStack
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from installer import tunnel_storage as storage
from installer.common import InstallError


class StorageRegistrationTests(unittest.TestCase):
    def test_full_layout_is_idempotent_and_does_not_change_existing_data(self):
        # Real directory descriptors, chmod, atomic publication and mount IDs.
        # Simulate only privileged ownership changes and the external system disk.
        value = '56f63f5c-a3d0-4667-a474-c609d92f993a'
        uid, gid = 23456, 23457
        real_fstat, real_stat, real_read = os.fstat, os.stat, Path.read_text
        ownership = {}

        def chown(fd, user, group):
            ownership[real_fstat(fd).st_ino] = user, group

        def fstat(fd):
            info = real_fstat(fd)
            fields = list(info)
            fields[stat.ST_UID:stat.ST_GID + 1] = ownership.get(info.st_ino, (info.st_uid, info.st_gid))
            return os.stat_result(fields)

        def stat_path(path, *args, **kwargs):
            if path == '/dev/disk/by-uuid/' + value:
                return SimpleNamespace(st_mode=stat.S_IFBLK, st_rdev=19)
            return real_stat(path, *args, **kwargs)

        def read(path, *args, **kwargs):
            if str(path) == '/etc/fstab':
                return f'UUID={value} /mnt/storage ext4 defaults,nofail 0 2\n'
            return real_read(path, *args, **kwargs)

        with TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp)
            stack.enter_context(patch.object(storage.os, 'geteuid', return_value=0))
            stack.enter_context(patch.object(storage.os, 'stat', side_effect=stat_path))
            stack.enter_context(patch.object(storage.os, 'fstat', side_effect=fstat))
            stack.enter_context(patch.object(storage.os, 'fchown', side_effect=chown))
            stack.enter_context(patch.object(Path, 'read_text', read))
            stack.enter_context(patch.object(storage, 'directory', side_effect=lambda _: os.open(root, storage.DIRECTORY_FLAGS)))
            stack.enter_context(patch.object(storage, '_verify_disk', side_effect=lambda fd, _: storage._mount_id(fd)))
            access = stack.enter_context(patch.object(storage, '_check_service_access'))
            access.side_effect = InstallError('access denied')
            with self.assertRaises(InstallError):
                storage.prepare_storage(value, uid, gid)
            self.assertEqual(list(root.iterdir()), [])
            access.side_effect = None
            storage.prepare_storage(value, uid, gid)
            dev = root / 'dev'
            dirs = [dev, dev / 'workspace']
            before = [real_stat(path) for path in dirs]
            self.assertFalse((dev / '.home-mcp').exists())
            (dev / '.home-mcp').mkdir()
            old_db = dev / '.home-mcp/oauth.sqlite3'
            old_db.write_text('preserve existing state')
            keep = dev / 'workspace/note.md'
            keep.write_text('preserve')
            storage.prepare_storage(value, uid, gid)
            for path, original in zip(dirs, before):
                latest = real_stat(path)
                self.assertTrue(os.path.samestat(original, latest))
                self.assertEqual(ownership[latest.st_ino], (0, 0) if path == dev else (uid, gid))
                self.assertEqual(stat.S_IMODE(latest.st_mode), 0o755 if path == dev else 0o700)
            self.assertEqual(keep.read_text(), 'preserve')
            self.assertEqual(old_db.read_text(), 'preserve existing state')
            self.assertEqual(list(root.iterdir()), [dev])

    def test_live_mount_must_be_the_whole_writable_selected_ext4_device(self):
        record = '42 20 8:17 / /mnt/storage rw,nosuid - ext4 /dev/sdb1 rw\n'
        info = SimpleNamespace(st_dev=18, st_uid=0, st_mode=0o40755)
        with (patch.object(storage.os, 'fstat', return_value=info),
              patch.object(storage.os, 'stat', return_value=SimpleNamespace(st_dev=17)),
              patch.object(storage, '_mount_id', return_value=42),
              patch.object(Path, 'read_text', return_value=record) as mounts):
            self.assertEqual(storage._verify_disk(6, 18), 42)
            with self.assertRaises(InstallError):
                storage._verify_disk(6, 17)
            for bad in (record.replace(' ext4 ', ' xfs '), record.replace(' rw,nosuid ', ' ro,nosuid '),
                        record.replace(' / /mnt/storage ', ' /subdirectory /mnt/storage '),
                        record.replace(' /mnt/storage ', ' /mnt/other '), record.replace('42 20', '43 20')):
                mounts.return_value = bad
                with self.subTest(record=bad), self.assertRaises(InstallError):
                    storage._verify_disk(6, 18)

    def test_fstab_requires_one_matching_ext4_uuid(self):
        value = '56f63f5c-a3d0-4667-a474-c609d92f993a'
        entry = f'UUID={value} /mnt/storage ext4 defaults,nofail 0 2'
        storage._check_fstab('# disk\n' + entry, value)
        for bad in (entry + '\n' + entry, entry.replace(value, 'other'), entry.replace('ext4', 'vfat'),
                    entry.replace('defaults', 'bind'), entry.replace('defaults', 'ro'),
                    entry.replace('/mnt/storage', '/mnt/other')):
            with self.subTest(entry=bad), self.assertRaises(InstallError):
                storage._check_fstab(bad, value)

    def test_safe_create_retry_and_reject_replacements(self):
        with TemporaryDirectory() as temp, ExitStack() as stack:
            path = Path(temp)
            (path / 'stage').mkdir(mode=0o700)
            root = os.open(path, storage.DIRECTORY_FLAGS)
            stage = os.open('stage', storage.DIRECTORY_FLAGS, dir_fd=root)
            stack.callback(os.close, root)
            stack.callback(os.close, stage)
            uid, gid, mount = os.getuid(), os.getgid(), storage._mount_id(root)
            def child(name):
                return storage._child(root, name, uid, gid, 0o700, stage, mount)
            with child('workspace') as fd:
                initial = os.fstat(fd)
            with child('workspace') as fd:
                self.assertTrue(os.path.samestat(initial, os.fstat(fd)))
            (path / 'ref').symlink_to('workspace')
            with self.assertRaises(OSError), child('ref'):
                pass
            with patch.object(storage, '_mount_id', return_value=mount + 1):
                with self.assertRaises(InstallError), child('workspace'):
                    pass
            (path / 'workspace').chmod(0o755)
            with self.assertRaises(InstallError), child('workspace'):
                pass
            self.assertEqual((path / 'workspace').stat().st_mode & 0o777, 0o755)
            self.assertEqual(list((path / 'stage').iterdir()), [])

    def test_publish_cannot_overwrite_existing_empty_directory(self):
        with TemporaryDirectory() as temp, ExitStack() as stack:
            root = os.open(temp, storage.DIRECTORY_FLAGS)
            stack.callback(os.close, root)
            os.mkdir('stage', dir_fd=root)
            stage = os.open('stage', storage.DIRECTORY_FLAGS, dir_fd=root)
            stack.callback(os.close, stage)
            os.mkdir('new', dir_fd=stage)
            os.mkdir('existing', dir_fd=root)
            before = os.stat('existing', dir_fd=root)
            storage._publish(stage, 'existing', root)
            self.assertTrue(os.path.samestat(before, os.stat('existing', dir_fd=root)))
