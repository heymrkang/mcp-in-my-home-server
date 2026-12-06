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
import socket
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
from homemcp.config import TUNNEL_SOURCE, TUNNEL_WORKSPACE, PolicyError, load_config

SOURCE = Path(TUNNEL_SOURCE)
ACTIVE = ROOT / "tunnel-release"
UNIT = "home-mcp-tunnel.service"
UNIT_PATH = Path("/etc/systemd/system") / UNIT
MOUNT_CONF = Path(str(UNIT_PATH) + ".d/20-storage.conf")
UUID_FILE = ETC / "storage-uuid"
RULE = Path("/etc/udev/rules.d/90-home-mcp-storage.rules")
MARK = "# Managed by the Home MCP tunnel installer\n"
ORIGIN = "https://mcp.12190529.xyz"
PREFIX = "/home-mcp"
ACCOUNT = "home-mcp"


def managed(path, content):
    if path.exists() or path.is_symlink():
        need(root_owned(path).read_text().startswith(MARK), f"Unmanaged file already exists: {path}")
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
    directory(ROOT / "releases")
    sha = run(["git", "-C", SOURCE, "rev-parse", "--verify", "HEAD^{commit}"], capture=True).strip()
    need(re.fullmatch(r"[a-f0-9]{40}", sha), "Invalid checkout")
    existed = UNIT_PATH.exists()
    previous = ACTIVE.resolve(strict=True) if ACTIVE.is_symlink() else None
    if previous:
        need(previous.is_relative_to(ROOT / "releases"), "Active release is outside the installation")
        root_owned(previous, directory=True)
    if existed:
        need(root_owned(UNIT_PATH).read_text().startswith(MARK), "An unmanaged tunnel unit already exists")
    if previous and existed and (previous / "source-commit").read_text().strip() == sha:
        run(["systemctl", "enable", "--now", UNIT])
        verify(attempts=30)
        print(f"Already installed {sha}")
        return
    # Use a fresh candidate. An interruption leaves the previous live code intact.
    release = directory(tempfile.mkdtemp(prefix="tunnel-" + sha[:12] + "-", dir=ROOT / "releases"))
    snapshot(release, sha, source=SOURCE)
    venv = install_dependencies(release, previous)
    write(release / "source-commit", sha + "\n", 0o644)
    # Preflight all runtime imports on the installed interpreter before selecting the release.
    run([venv / "bin/python", "-B", "-s", "-c",
         "import homemcp.server, homemcp.tunnel_runtime; from homemcp.config import load_config; load_config()"],
        cwd=release / "app")
    unit_text = (release / "app/deploy" / UNIT).read_text()
    previous_unit = root_owned(UNIT_PATH).read_text() if existed else None
    try:
        managed(UNIT_PATH, unit_text)
        link(ACTIVE, release)
        run(["systemctl", "daemon-reload"])
        run(["systemctl", "enable", UNIT])
        run(["systemctl", "restart", UNIT])
        verify(attempts=30)
    except BaseException:
        if previous and previous_unit:
            link(ACTIVE, previous)
            write(UNIT_PATH, previous_unit, 0o644)
            run(["systemctl", "daemon-reload"])
            run(["systemctl", "restart", UNIT])
        else:
            run(["systemctl", "disable", "--now", UNIT], check=False)
        raise
    print(f"Installed {sha}. Mode: {'storage' if MOUNT_CONF.exists() else 'bootstrap'}")


def enable_storage(value):
    try:
        uuid = str(UUID(value))
    except ValueError:
        raise InstallError("Provide the ext4 filesystem UUID displayed by lsblk -f") from None
    need(UNIT_PATH.is_file() and ACTIVE.is_symlink(), "Install the tunnel service first")
    if UUID_FILE.exists():
        need(root_owned(UUID_FILE).read_text().strip() == uuid, "A different disk is already registered")
    user = account()
    prepare_storage(uuid, user.pw_uid, user.pw_gid)
    write(UUID_FILE, uuid + "\n", 0o644)
    directory(MOUNT_CONF.parent)
    managed(MOUNT_CONF, (ACTIVE / "app/deploy/tunnel-storage.conf").read_text())
    managed(RULE, f'ACTION=="add", SUBSYSTEM=="block", ENV{{ID_FS_UUID}}=="{uuid}", '
            'TAG+="systemd", ENV{SYSTEMD_WANTS}+="mnt-storage.mount"\n')
    run(["udevadm", "control", "--reload"])
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "reenable", UNIT])
    run(["systemctl", "restart", UNIT])
    verify(attempts=30)
    print("HDD storage enabled. Reconnect OAuth once to create a persistent grant.")


def main():
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest="action", required=True)
    subs.add_parser("install")
    storage = subs.add_parser("enable-storage")
    storage.add_argument("uuid")
    check = subs.add_parser("verify")
    check.add_argument("--public", action="store_true")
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
            else:
                enable_storage(args.uuid)
    except (InstallError, PolicyError, OSError, ValueError) as exc:
        print(f"Home MCP: {exc}", file=sys.stderr)
        raise SystemExit(1)
