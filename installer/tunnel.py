"""Install the unprivileged, path-scoped gateway from a root-owned checkout."""
from __future__ import annotations

import argparse
import fcntl
import grp
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import stat
import sys
import time
import tempfile
from urllib import error, request
from uuid import UUID

from .common import (ETC, ROOT, InstallError, directory, link, need, read_json,
                     root_owned, run, sha256, write, write_json)
from .main import snapshot
from .tunnel_storage import prepare_storage
from homemcp import __version__
from homemcp.bootstrap import create_owner
from homemcp.config import TUNNEL_SOURCE, TUNNEL_SSD_WORKSPACE, TUNNEL_WORKSPACE, WORKSPACE, PolicyError, load_config

SOURCE = Path(TUNNEL_SOURCE)
ACTIVE = ROOT / "tunnel-release"
UNIT = "home-mcp-tunnel.service"
SYSTEMD = Path("/etc/systemd/system")
UNIT_PATH = SYSTEMD / UNIT
BROKER_SERVICE = "home-mcp-tunnel-root.service"
BROKER_SOCKET = "home-mcp-tunnel-root.socket"
MOUNT_CONF = Path(str(UNIT_PATH) + ".d/20-storage.conf")
UUID_FILE = ETC / "storage-uuid"
PRIMARY_FILE = ETC / "storage-workspace"
RULE = Path("/etc/udev/rules.d/90-home-mcp-storage.rules")
MARK = "# Managed by the Home MCP tunnel installer\n"
ORIGIN = "https://mcp.12190529.xyz"
PREFIX = "/home-mcp"
ACCOUNT = "home-mcp"


def previous_managed(path):
    if path.exists() or path.is_symlink():
        content = root_owned(path).read_text()
        need(content.startswith(MARK), f"Unmanaged file already exists: {path}")
        return content
    return None


def managed(path, content):
    previous_managed(path)
    write(path, MARK + content, 0o644)


def account():
    try:
        user = pwd.getpwnam(ACCOUNT)
    except KeyError:
        run(["useradd", "--system", "--user-group", "--no-create-home", "--home-dir",
             "/nonexistent", "--shell", "/usr/sbin/nologin", ACCOUNT])
        user = pwd.getpwnam(ACCOUNT)
    need(user.pw_uid != 0 and grp.getgrgid(user.pw_gid).gr_name == ACCOUNT
         and user.pw_shell in {"/usr/sbin/nologin", "/sbin/nologin", "/bin/false"}
         and set(os.getgrouplist(ACCOUNT, user.pw_gid)) == {user.pw_gid},
         "Tunnel account must be unprivileged with a dedicated group")
    return user


def prepare_ssd_workspace(user):
    path = Path(TUNNEL_SSD_WORKSPACE)
    root_owned(path.parent, directory=True)
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass
    info = path.lstat()
    # Recover an empty directory if installation stopped before setting its owner.
    if stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o700 \
            and not any(path.iterdir()):
        os.chown(path, user.pw_uid, user.pw_gid, follow_symlinks=False)
        info = path.lstat()
    need(stat.S_ISDIR(info.st_mode) and (info.st_uid, info.st_gid) == (user.pw_uid, user.pw_gid)
         and stat.S_IMODE(info.st_mode) == 0o700, "Unexpected SSD workspace owner or permissions")


def verify_local_operations():
    probe = """
import asyncio
from homemcp.broker_client import TUNNEL_BROKER_SOCKET, call
from homemcp.tunnel_files import invoke
workspace = invoke("workspace_status", {}, ssd=True)
if not workspace.get("ok"):
    raise SystemExit("SSD workspace verification failed: " + workspace["error"])
command = ('test "$(/usr/bin/readlink /proc/self/ns/mnt)" = "$(/usr/bin/readlink /proc/1/ns/mnt)"'
           ' && /usr/bin/id -u')
result = asyncio.run(call("host_run", {"command": command, "timeout_seconds": 5},
                          socket_path=TUNNEL_BROKER_SOCKET))
raise SystemExit(0 if result.get("ok") and result.get("stdout", "").strip() == "0" else 1)
"""
    run(["/usr/sbin/runuser", "-u", ACCOUNT, "--", ACTIVE / "venv/bin/python", "-B", "-s", "-c", probe],
        cwd=ACTIVE / "app", timeout=20)
    print("Verified SSD workspace and local command broker: UID 0 and host mount namespace")


def verify(public=False, attempts=1):
    config = load_config()
    origin = config.origin if public else f"http://127.0.0.1:{config.port}"
    routes = [config.public_prefix + "/health", "/.well-known/oauth-protected-resource" + config.mcp_path,
              "/.well-known/oauth-authorization-server" + config.public_prefix]
    opener = request.build_opener(request.ProxyHandler({}))
    opener.addheaders = [("User-Agent", f"Home-MCP-Verifier/{__version__}")]
    for attempt in range(attempts):
        try:
            for index, path in enumerate(routes):
                with opener.open(origin + path, timeout=8) as response:
                    data = json.load(response)
                if index == 0:
                    need(data.get("application") == "home-mcp" and data.get("alive") is True, "Invalid health response")
                if index == 1:
                    need(data.get("resource") == config.resource and data.get("authorization_servers") == [config.issuer],
                         "Resource metadata mismatch")
                if index == 2:
                    need(data.get("issuer") == config.issuer and data.get("token_endpoint") == config.resource + "/oauth/token",
                         "Issuer metadata mismatch")
            try:
                with opener.open(request.Request(origin + config.mcp_path, method="POST", data=b"{}",
                                 headers={"Content-Type": "application/json"}), timeout=8):
                    raise InstallError("MCP accepted an unauthenticated request")
            except error.HTTPError as exc:
                need(exc.code == 401 and config.origin + routes[1] in exc.headers.get("WWW-Authenticate", ""),
                     "Expected HTTP 401 with the matching resource metadata URL")
                exc.close()
            print(f"Verified {origin}{config.mcp_path}: health, OAuth discovery, HTTP 401 challenge")
            if not public:
                verify_local_operations()
            return
        except (error.URLError, TimeoutError, ConnectionError):
            if attempt + 1 == attempts:
                raise
            time.sleep(0.5)


def install_dependencies(release, previous):
    """Keep wheel hashes for updates without keeping a second copy of the wheels."""
    requirements = release / "app/requirements.txt"
    signature = {"requirements": sha256(requirements), "python": list(sys.version_info[:2]),
                 "machine": os.uname().machine}
    venv = release / "venv"
    run(["/usr/bin/python3", "-B", "-m", "venv", venv])
    pip = [venv / "bin/python", "-I", "-m", "pip", "--isolated", "install", "--no-cache-dir",
           "--only-binary=:all:", "--disable-pip-version-check", "--index-url", "https://pypi.org/simple"]
    lock = release / "requirements.lock"
    if previous and read_json(previous / "platform.json") == signature:
        write(lock, root_owned(previous / "requirements.lock").read_bytes(), 0o644)
        run([*pip, "--require-hashes", "-r", lock], timeout=900)
    else:
        report = release / "pip-report.json"
        run([*pip, "--ignore-installed", "--report", report, "-r", requirements], timeout=900)
        locked = []
        for item in json.loads(root_owned(report).read_bytes())["install"]:
            metadata = item["metadata"]
            name, version = metadata["name"], metadata["version"]
            digest = item["download_info"]["archive_info"]["hashes"]["sha256"]
            need(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name) and
                 re.fullmatch(r"[a-zA-Z0-9.!+_-]+", version) and re.fullmatch(r"[a-f0-9]{64}", digest),
                 "Invalid wheel metadata in pip report")
            locked.append(f"{name}=={version} --hash=sha256:{digest}\n")
        need(locked, "No dependency wheels found")
        write(lock, "".join(sorted(locked)), 0o644)
        report.unlink()
    write_json(release / "platform.json", signature, 0o644)
    return venv


def activate(release, previous):
    paths = [SYSTEMD / BROKER_SERVICE, SYSTEMD / BROKER_SOCKET, UNIT_PATH]
    saved = {path: previous_managed(path) for path in [*paths, MOUNT_CONF]}
    deploy = release / "app/deploy"
    new_units = {path: (deploy / path.name).read_text() for path in paths}
    try:
        if saved[SYSTEMD / BROKER_SOCKET] is not None:
            run(["systemctl", "stop", UNIT, BROKER_SERVICE, BROKER_SOCKET])
        for path, content in new_units.items():
            managed(path, content)
        MOUNT_CONF.unlink(missing_ok=True)
        link(ACTIVE, release)
        run(["systemctl", "daemon-reload"])
        # Remove old mnt-storage.mount.wants links when upgrading storage mode.
        run(["systemctl", "reenable", UNIT])
        run(["systemctl", "restart", UNIT])
        verify(attempts=30)
    except BaseException:
        run(["systemctl", "stop", UNIT, BROKER_SERVICE, BROKER_SOCKET], check=False)
        run(["systemctl", "disable", UNIT], check=False)
        for path, content in saved.items():
            if content is None:
                path.unlink(missing_ok=True)
            else:
                write(path, content, 0o644)
        if previous:
            link(ACTIVE, previous)
        elif ACTIVE.is_symlink() and ACTIVE.resolve() == release:
            ACTIVE.unlink()
        run(["systemctl", "daemon-reload"])
        if saved[UNIT_PATH] is not None:
            run(["systemctl", "enable", UNIT])
            run(["systemctl", "start", UNIT])
        raise


def prune_releases(keep):
    for path in (ROOT / "releases").iterdir():
        if path in keep or not re.fullmatch(r"tunnel-[a-f0-9]{12}-[a-z0-9_]+", path.name):
            continue
        try:
            root_owned(path, directory=True)
            commit = root_owned(path / "source-commit").read_text().strip()
            if re.fullmatch(r"[a-f0-9]{40}", commit) and path.name.startswith("tunnel-" + commit[:12] + "-"):
                shutil.rmtree(path)
        except (InstallError, OSError) as exc:
            print(f"Could not remove old tunnel release {path.name}: {exc}", file=sys.stderr)


def install():
    need(Path("/run/systemd/system").is_dir(), "Install on the Ubuntu systemd host")
    need(Path(__file__).resolve().parents[1] == root_owned(SOURCE, directory=True), "Use /opt/home-mcp/src")
    need(not Path("/var/lib/home-mcp-installer/current.json").exists() and
         not Path("/etc/systemd/system/home-mcp.service").exists(), "A legacy installation already exists")
    directory(ETC)
    config_path = ETC / "config.json"
    if config_path.exists():
        config = load_config()
        need(config.origin == ORIGIN and config.public_prefix == PREFIX, "Existing config uses another profile")
    else:
        policy = json.loads((SOURCE / "config/config.example.json").read_text())
        policy.update(public_origin=ORIGIN, public_prefix=PREFIX, workspace=TUNNEL_WORKSPACE,
                      source_checkout=TUNNEL_SOURCE, read_only_paths=[])
        write_json(config_path, policy, 0o644)
        load_config()
    if not UNIT_PATH.exists():
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", load_config().port))
    user = account()
    base = directory("/var/lib/home-mcp", 0o711)
    if not (base / "private/owner.json").is_file():
        create_owner(user)
    prepare_ssd_workspace(user)
    directory(ROOT / "releases")
    sha = run(["git", "-C", SOURCE, "rev-parse", "--verify", "HEAD^{commit}"], capture=True).strip()
    need(re.fullmatch(r"[a-f0-9]{40}", sha), "Invalid checkout")
    previous = ACTIVE.resolve(strict=True) if ACTIVE.is_symlink() else None
    if previous:
        need(previous.is_relative_to(ROOT / "releases"), "Active release is outside the installation")
        root_owned(previous, directory=True)
    if previous and root_owned(previous / "source-commit").read_text().strip() == sha:
        activate(previous, previous)
        print(f"Already installed {sha}")
        return
    # Use a fresh candidate. An interruption leaves the previous live code intact.
    release = directory(tempfile.mkdtemp(prefix="tunnel-" + sha[:12] + "-", dir=ROOT / "releases"))
    try:
        snapshot(release, sha, source=SOURCE)
        venv = install_dependencies(release, previous)
        write(release / "source-commit", sha + "\n", 0o644)
        run([venv / "bin/python", "-B", "-s", "-c",
             "import homemcp.server, homemcp.tunnel_runtime; from homemcp.config import load_config; load_config()"],
            cwd=release / "app")
        run(["/usr/bin/python3", "-B", "-s", "-c", "import homemcp.tunnel_broker"], cwd=release / "app")
        activate(release, previous)
    except BaseException:
        if not ACTIVE.is_symlink() or ACTIVE.resolve() != release:
            shutil.rmtree(release)
        raise
    prune_releases({release, previous})
    print(f"Installed {sha}. SSD mode. Reconnect OAuth if upgrading from the old tunnel profile.")


def enable_storage(value, *, primary=False):
    try:
        uuid = str(UUID(value))
    except ValueError:
        raise InstallError("Provide the ext4 filesystem UUID displayed by lsblk -f") from None
    need(UNIT_PATH.is_file() and ACTIVE.is_symlink(), "Install the tunnel service first")
    if UUID_FILE.exists():
        need(root_owned(UUID_FILE).read_text().strip() == uuid, "A different disk is already registered")
    if PRIMARY_FILE.exists() or PRIMARY_FILE.is_symlink():
        need(root_owned(PRIMARY_FILE).read_text().strip() == WORKSPACE, "Invalid HDD workspace configuration")
        primary = True
    previous_managed(RULE)
    user = account()
    prepare_storage(uuid, user.pw_uid, user.pw_gid, primary=primary)
    write(UUID_FILE, uuid + "\n", 0o644)
    managed(RULE, f'ACTION=="add", SUBSYSTEM=="block", ENV{{DEVTYPE}}=="partition", ENV{{ID_FS_UUID}}=="{uuid}", '
            'TAG+="systemd", ENV{SYSTEMD_WANTS}+="mnt-storage.mount"\n')
    run(["udevadm", "control", "--reload"])
    if primary:
        write(PRIMARY_FILE, WORKSPACE + "\n", 0o644)
    print(f"HDD workspace registered: {WORKSPACE if primary else TUNNEL_WORKSPACE}")


def windows(command, device):
    need(UNIT_PATH.is_file() and ACTIVE.is_symlink(), "Install the tunnel service first")
    release = root_owned(ACTIVE.resolve(strict=True), directory=True)
    need(release.is_relative_to(ROOT / "releases"), "Active release is outside the installation")
    need((command in {"enroll", "revoke"}) == bool(device), "Provide a device ID for enroll or revoke")
    if command in {"init", "enroll"}:
        user = account()
        uuid = root_owned(UUID_FILE).read_text().strip()
        prepare_storage(uuid, user.pw_uid, user.pw_gid, windows=True)
    arguments = ["/usr/sbin/runuser", "-u", ACCOUNT, "--", release / "venv/bin/python",
                 "-B", "-s", "-m", "homemcp.windows_bridge", "--tunnel", command]
    if device:
        arguments.append(device)
    run(arguments, cwd=release / "app", timeout=20)


def main():
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest="action", required=True)
    subs.add_parser("install")
    storage = subs.add_parser("enable-storage")
    storage.add_argument("uuid")
    storage.add_argument("--primary", action="store_true", help="Use /mnt/storage/dev as the default workspace")
    check = subs.add_parser("verify")
    check.add_argument("--public", action="store_true")
    bridge = subs.add_parser("windows")
    bridge.add_argument("command", choices=("init", "list", "enroll", "revoke"))
    bridge.add_argument("device", nargs="?")
    args = parser.parse_args()
    try:
        need(os.geteuid() == 0, "Run this command with sudo")
        os.umask(0o022)
        if args.action == "verify":
            verify(args.public)
            return
        directory(ROOT)
        with (ROOT / ".tunnel-install.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.action == "install":
                install()
            elif args.action == "windows":
                windows(args.command, args.device)
            else:
                enable_storage(args.uuid, primary=args.primary)
    except (InstallError, PolicyError, OSError, ValueError) as exc:
        print(f"Home MCP: {exc}", file=sys.stderr)
        raise SystemExit(1)
