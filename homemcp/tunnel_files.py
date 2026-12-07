"""File tools confined to the selected, descriptor-pinned workspace."""
from contextlib import ExitStack, contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import secrets
import stat
from uuid import UUID

from . import operation
from .config import TUNNEL_SSD_WORKSPACE, TUNNEL_WORKSPACE as WORKSPACE, PolicyError, admin_file, require
from .config import WORKSPACE as HDD_ROOT, within

MOUNT = "/mnt/storage"
UUID_FILE = "/etc/home-mcp/storage-uuid"
PRIMARY_FILE = "/etc/home-mcp/storage-workspace"
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _mount_id(fd):
    # st_dev alone cannot distinguish a bind mount from its source.
    for line in Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines():
        key, _, value = line.partition(":")
        if key == "mnt_id":
            return int(value)
    raise PolicyError("MOUNT_ID_UNAVAILABLE")


def _device():
    try:
        value = admin_file(UUID_FILE).decode("ascii").strip()
        require(str(UUID(value)) == value.lower(), "STORAGE_UUID_INVALID")
        device = os.stat("/dev/disk/by-uuid/" + value)
        require(stat.S_ISBLK(device.st_mode), "STORAGE_DEVICE_UNAVAILABLE")
        return device.st_rdev
    except (OSError, ValueError):
        raise PolicyError("STORAGE_DEVICE_UNAVAILABLE") from None


def primary_enabled():
    try:
        value = admin_file(PRIMARY_FILE).strip()
    except FileNotFoundError:
        return False
    require(value == HDD_ROOT.encode(), "HDD_WORKSPACE_CONFIG_INVALID")
    return True


def _mount_root(fd, records, mountpoint, root):
    # Only the mount in view through the pinned fd is relevant, even on an
    # overmounted path. These fixed path names need no mountinfo unescaping.
    fields = records.get(_mount_id(fd), ())
    require(len(fields) >= 5 and fields[3:5] == [root, mountpoint], "STORAGE_MOUNT_MISMATCH")


@contextmanager
def _disk():
    device = _device()
    require(device != os.stat("/").st_dev, "STORAGE_ON_SYSTEM_DISK")
    try:
        disk = operation.directory(MOUNT)
    except OSError:
        raise PolicyError("STORAGE_NOT_MOUNTED") from None
    try:
        records = {}
        for row in Path("/proc/self/mountinfo").read_text().splitlines():
            fields = row.split()
            records[int(fields[0])] = fields
        info = os.fstat(disk)
        require(info.st_dev == device, "STORAGE_MOUNT_MISMATCH")
        require(info.st_uid == 0 and not info.st_mode & 0o022, "STORAGE_NOT_ADMIN_OWNED")
        _mount_root(disk, records, MOUNT, "/")
        yield disk, records
    finally:
        os.close(disk)


def verify_mount():
    """Raise on a missing/wrong disk before opening workspace or runtime files."""
    with _disk():
        pass


@contextmanager
def _data_directory(name):
    with _disk() as (disk, records):
        # Only the root-controlled parent can replace the HDD workspace.
        parent = os.open("dev", DIRECTORY_FLAGS, dir_fd=disk)
        try:
            info = os.fstat(parent)
            require(info.st_uid == 0 and not info.st_mode & 0o022,
                    "WORKSPACE_PARENT_NOT_ADMIN_OWNED")
            require(_mount_id(parent) == _mount_id(disk), "NESTED_WORKSPACE_MOUNT_REJECTED")
            fd = os.open(name, DIRECTORY_FLAGS, dir_fd=parent)
            try:
                require(os.fstat(fd).st_dev == info.st_dev, "WORKSPACE_DEVICE_MISMATCH")
                root_id = _mount_id(fd)
                if root_id != _mount_id(disk):
                    # systemd ReadWritePaths can bind this exact subtree back as writable.
                    _mount_root(fd, records, f"{MOUNT}/dev/{name}", f"/dev/{name}")
                yield fd, root_id
            finally:
                os.close(fd)
        finally:
            os.close(parent)


@contextmanager
def _ssd_workspace():
    fd = operation.directory(TUNNEL_SSD_WORKSPACE)
    try:
        info = os.fstat(fd)
        require(info.st_uid == os.geteuid() and not info.st_mode & 0o077,
                "SSD_WORKSPACE_PERMISSIONS")
        yield _Files(fd, _mount_id(fd), root=TUNNEL_SSD_WORKSPACE)
    finally:
        os.close(fd)


@contextmanager
def _workspace():
    with _data_directory("workspace") as (fd, root_id):
        yield _Files(fd, root_id)


@contextmanager
def _primary_workspace():
    with _disk() as (disk, records):
        fd = os.open("dev", DIRECTORY_FLAGS, dir_fd=disk)
        try:
            info = os.fstat(fd)
            require(info.st_dev == os.fstat(disk).st_dev, "WORKSPACE_DEVICE_MISMATCH")
            require(info.st_uid == os.geteuid() and not info.st_mode & 0o077,
                    "HDD_WORKSPACE_PERMISSIONS")
            root_id = _mount_id(fd)
            if root_id != _mount_id(disk):
                _mount_root(fd, records, HDD_ROOT, "/dev")
            yield _Files(fd, root_id, root=HDD_ROOT)
        finally:
            os.close(fd)


class _Files:
    def __init__(self, root_fd, mount_id, *, root=None):
        self.root_fd = root_fd
        self.mount_id = mount_id
        self.root = WORKSPACE if root is None else root

    def _same_mount(self, fd):
        require(_mount_id(fd) == self.mount_id, "NESTED_WORKSPACE_MOUNT_REJECTED")

    def directory(self, path):
        # operation.target already validates the original input. Keep the same
        # boundary here since these descriptors are opened in the gateway itself.
        require(path == self.root or path.startswith(self.root + "/"), "PATH_NOT_ALLOWED")
        relative = path[len(self.root):].strip("/")
        fd = os.dup(self.root_fd)
        try:
            for part in relative.split("/") if relative else ():
                require(part not in {"", ".", ".."}, "PATH_TRAVERSAL_REJECTED")
                child = os.open(part, DIRECTORY_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = child
                self._same_mount(fd)
            return fd
        except BaseException:
            os.close(fd)
            raise

    def regular(self, path, flags):
        parent = self.directory(os.path.dirname(path))
        try:
            return self._existing(parent, os.path.basename(path), flags)
        finally:
            os.close(parent)

    def _existing(self, parent, name, flags):
        pinned = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
        try:
            self._same_mount(pinned)
            info = os.fstat(pinned)
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                    "REGULAR_SINGLE_LINK_FILE_REQUIRED")
            # Reopen the verified inode, never a replacement path or special file.
            return os.open(f"/proc/self/fd/{pinned}", flags | os.O_CLOEXEC)
        finally:
            os.close(pinned)

    def write(self, args):
        path = operation.target(args.get("path"), [], writing=True, root=self.root)
        require(path != self.root, "INVALID_FILE_PATH")
        data, expected = operation.write_data(args)
        name = os.path.basename(path)
        with ExitStack() as opened:
            parent = self.directory(os.path.dirname(path))
            opened.callback(os.close, parent)
            # Serialize this service's create/compare/replace operations, including
            # multiple independently opened handles to the same directory.
            fcntl.flock(parent, fcntl.LOCK_EX | fcntl.LOCK_NB)
            original = None
            if expected is not None:
                original = self._existing(parent, name, os.O_RDWR)
                opened.callback(os.close, original)
                fcntl.flock(original, fcntl.LOCK_EX | fcntl.LOCK_NB)
                before = os.fstat(original)
                current = os.pread(original, operation.MAX_FILE + 1, 0)
                require(len(current) <= operation.MAX_FILE and hashlib.sha256(current).hexdigest() == expected,
                        "FILE_CHANGED_READ_AGAIN")
            # Ubuntu/ext4 supports unnamed staging in this exact directory. A failed
            # write or file fsync discards the new inode without touching the target.
            fd = os.open(".", os.O_TMPFILE | os.O_RDWR | os.O_CLOEXEC, 0o600, dir_fd=parent)
            staged = opened.enter_context(os.fdopen(fd, "wb"))
            staged.write(data)
            staged.flush()
            if original is not None:
                metadata = os.fstat(fd)
                require(metadata.st_uid == before.st_uid and not (before.st_mode & 0o7000),
                        "FILE_METADATA_REQUIRES_LOCAL_EDIT")
                if metadata.st_gid != before.st_gid:
                    os.fchown(fd, -1, before.st_gid)
                os.fchmod(fd, stat.S_IMODE(before.st_mode))
                # Never silently drop an ACL, capability, or other extended attribute.
                original_attrs = {k: os.getxattr(original, k) for k in os.listxattr(original)}
                staged_attrs = {k: os.getxattr(fd, k) for k in os.listxattr(fd)}
                require(original_attrs == staged_attrs, "FILE_METADATA_REQUIRES_LOCAL_EDIT")
            os.fsync(fd)
            source = f"/proc/self/fd/{fd}"
            if original is None:
                # linkat into the final name atomically refuses existing files or links.
                os.link(source, name, dst_dir_fd=parent, follow_symlinks=True)
            else:
                temporary = ".home-mcp-write-" + secrets.token_hex(16)
                os.link(source, temporary, dst_dir_fd=parent, follow_symlinks=True)
                try:
                    observed = os.stat(name, dir_fd=parent, follow_symlinks=False)
                    require(os.path.samestat(before, observed) and before.st_ctime_ns == observed.st_ctime_ns
                            and observed.st_nlink == 1, "FILE_CHANGED_READ_AGAIN")
                    os.replace(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
                except BaseException:
                    os.unlink(temporary, dir_fd=parent)
                    raise
            try:
                os.fsync(parent)
            except OSError:
                # Publication succeeded; a retry must first read the destination.
                raise PolicyError("WRITE_DURABILITY_UNKNOWN_READ_AGAIN") from None
        return {"path": path, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def invoke(operation_name, arguments, *, ssd=False, primary=False):
    """Return the same result envelope as the legacy runner, without running a shell."""
    try:
        require(os.geteuid() != 0, "ROOT_GATEWAY_FORBIDDEN")
        require(isinstance(arguments, dict), "INVALID_ARGUMENTS")
        open_workspace = _ssd_workspace if ssd else _primary_workspace if primary else _workspace
        with open_workspace() as files:
            root = files.root
            if operation_name == "workspace_status":
                return {"ok": True, "workspace": root, "storage_ready": True}
            if primary and not ssd:
                path = operation.target(arguments.get("path", "."), [], root=root)
                require(not within(HDD_ROOT + "/.home-mcp", path), "PATH_NOT_ALLOWED")
            if operation_name == "files_list":
                result = operation.list_files(arguments, [], root=root, open_directory=files.directory)
            elif operation_name == "files_mkdir":
                result = operation.mkdir(arguments, [], root=root, open_directory=files.directory)
            elif operation_name == "files_read":
                result = operation.read_file(arguments, [], root=root, open_regular=files.regular)
            elif operation_name == "files_image":
                result = operation.read_image(arguments, [], root=root, open_regular=files.regular)
            elif operation_name == "files_write":
                result = files.write(arguments)
            else:
                raise PolicyError("UNKNOWN_OPERATION")
            return {"ok": True, "result": result}
    except (PolicyError, operation.Denied) as exc:
        return {"ok": False, "error": str(exc)}
    except FileExistsError:
        return {"ok": False, "error": "PATH_EXISTS_READ_FIRST"}
    except FileNotFoundError:
        return {"ok": False, "error": "PATH_NOT_FOUND"}
    except PermissionError:
        return {"ok": False, "error": "PERMISSION_DENIED"}
    except (OSError, TypeError, ValueError):
        return {"ok": False, "error": "FILE_OPERATION_REJECTED"}
