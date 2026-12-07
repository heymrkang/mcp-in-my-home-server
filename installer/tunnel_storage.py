"""Prepare the already-mounted, fstab-registered Home MCP ext4 disk. Linux only."""
import ctypes
from contextlib import contextmanager, ExitStack
import errno
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
from uuid import UUID

from homemcp.config import TUNNEL_WINDOWS_DIRECTORY
from homemcp.operation import directory
from homemcp.tunnel_files import DIRECTORY_FLAGS, _mount_id
from .common import InstallError, need

MOUNT = '/mnt/storage'


def _check_fstab(text, value):
    entries = []
    for line in text.splitlines():
        fields = line.split('#', 1)[0].split()
        if len(fields) >= 4:
            target = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), fields[1])
            if os.path.normpath(target) == MOUNT:
                entries.append(fields)
    need(len(entries) == 1, 'Exactly one /mnt/storage entry is required in /etc/fstab')
    source, _, fstype, options = entries[0][:4]
    need(source in {'UUID=' + value, '/dev/disk/by-uuid/' + value} and fstype == 'ext4',
         'The /mnt/storage fstab entry must use the selected ext4 UUID')
    options = set(options.split(','))
    need(not options & {'ro', 'bind', 'rbind', 'remount', 'move'}
         and ('noauto' not in options or 'x-systemd.automount' in options),
         'A writable, administrator-managed ext4 mount is required')


def _verify_disk(fd, device):
    info = os.fstat(fd)
    need(info.st_dev == device and device != os.stat('/').st_dev,
         '/mnt/storage is not the requested separate device')
    need(info.st_uid == 0 and not info.st_mode & 0o022, 'The storage root must be administrator-owned')
    mount_id = _mount_id(fd)
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        left, right = line.split(' - ', 1)
        fields = left.split()
        if int(fields[0]) == mount_id:
            need(fields[3:5] == ['/', MOUNT] and 'rw' in fields[5].split(',') and
                 right.split()[0] == 'ext4', 'An exact, writable ext4 mount at /mnt/storage is required')
            return mount_id
    raise InstallError('The selected disk is no longer mounted')


def _check_service_access(uid, gid):
    # Check as the actual account. Mode bits alone miss POSIX ACLs. The runtime
    # opens /mnt and /mnt/storage as directory descriptors, needing read + search.
    probe = subprocess.run(['/usr/bin/test', '-r', '/mnt', '-a', '-r', MOUNT, '-a', '-x', MOUNT],
                           cwd='/', user=uid, group=gid, extra_groups=(), check=False)
    need(probe.returncode == 0, 'The gateway account needs read and traverse access to /mnt and /mnt/storage')


def _publish(stage, name, parent):
    # rename() can replace an existing empty directory; RENAME_NOREPLACE makes
    # publication safe even inside the service-owned state directory on retries.
    renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
    if renameat2(stage, b'new', parent, os.fsencode(name), 1) != 0:
        error = ctypes.get_errno()
        if error != errno.EEXIST:
            raise OSError(error, os.strerror(error))
        os.rmdir('new', dir_fd=stage)


@contextmanager
def _child(parent, name, uid, gid, mode, stage, mount_id):
    try:
        fd = os.open(name, DIRECTORY_FLAGS, dir_fd=parent)
    except FileNotFoundError:
        # Initialize permissions in a root-only staging directory. Never chown
        # or chmod an existing directory supplied by a previous installation.
        os.mkdir('new', 0o700, dir_fd=stage)
        new = os.open('new', DIRECTORY_FLAGS, dir_fd=stage)
        try:
            os.fchown(new, uid, gid)
            os.fchmod(new, mode)
            _publish(stage, name, parent)
        finally:
            os.close(new)
            try:
                os.rmdir('new', dir_fd=stage)
            except FileNotFoundError:
                pass
        fd = os.open(name, DIRECTORY_FLAGS, dir_fd=parent)
    try:
        info = os.fstat(fd)
        need(_mount_id(fd) == mount_id, f'Nested mount rejected at {name}')
        need((info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (uid, gid, mode),
             f'Unexpected owner or mode on {name}; existing permissions were preserved')
        yield fd
        need(os.path.samestat(info, os.stat(name, dir_fd=parent, follow_symlinks=False)),
             f'Directory changed while preparing {name}')
    finally:
        os.close(fd)


def prepare_storage(uuid: str, uid: int, gid: int, *, primary=False, windows=False) -> None:
    """Verify the mount before creating the HDD workspace."""
    need(os.geteuid() == 0 and uid > 0 and gid > 0, 'Root installer and a dedicated service user are required')
    try:
        need(isinstance(uuid, str) and str(UUID(uuid)) == uuid, 'Use the canonical lowercase filesystem UUID')
    except ValueError as exc:
        raise InstallError('Invalid ext4 filesystem UUID') from exc
    _check_fstab(Path('/etc/fstab').read_text(), uuid)
    disk = os.stat('/dev/disk/by-uuid/' + uuid)
    need(stat.S_ISBLK(disk.st_mode), 'The UUID must resolve to a block device')
    with ExitStack() as stack:
        root = directory(MOUNT)
        stack.callback(os.close, root)
        mount_id = _verify_disk(root, disk.st_rdev)
        _check_service_access(uid, gid)
        stage_name = '.home-mcp-setup-' + secrets.token_hex(12)
        os.mkdir(stage_name, 0o700, dir_fd=root)
        stack.callback(os.rmdir, stage_name, dir_fd=root)
        stage = os.open(stage_name, DIRECTORY_FLAGS, dir_fd=root)
        stack.callback(os.close, stage)
        if windows:
            stack.enter_context(_child(root, TUNNEL_WINDOWS_DIRECTORY, uid, gid, 0o700, stage, mount_id))
        elif primary:
            stack.enter_context(_child(root, 'dev', uid, gid, 0o700, stage, mount_id))
        else:
            dev = stack.enter_context(_child(root, 'dev', 0, 0, 0o755, stage, mount_id))
            stack.enter_context(_child(dev, 'workspace', uid, gid, 0o700, stage, mount_id))
        live = directory(MOUNT)
        stack.callback(os.close, live)
        need(_verify_disk(live, disk.st_rdev) == mount_id and os.path.samestat(os.fstat(root), os.fstat(live)),
             'Disk changed during setup; reconnect the selected disk and retry')
