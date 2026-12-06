"""One-time credential creation for the phase-3 installer; never called by MCP tools."""
import json
import os
import pwd
import stat
import tempfile
from pathlib import Path

from .auth_store import digest, new_secret, password_hash
from .config import STATE, require


def exclusive_json(path, value, uid, gid):
    # Publish a complete file without overwriting an existing credential.
    parent = Path(path).parent
    fd, stage = tempfile.mkstemp(prefix=".bootstrap-", dir=parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(json.dumps(value, ensure_ascii=False, indent=2).encode() + b"\n")
            handle.flush()
            os.fchown(handle.fileno(), uid, gid)
            os.fsync(handle.fileno())
        os.link(stage, path)
    finally:
        os.unlink(stage)
    directory = os.open(parent, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def main():
    require(os.geteuid() == 0, "BOOTSTRAP_REQUIRES_LOCAL_ADMIN")
    gateway, runner = pwd.getpwnam("home-mcp"), pwd.getpwnam("home-mcp-runner")
    require(gateway.pw_uid != 0 and runner.pw_uid != 0 and gateway.pw_uid != runner.pw_uid, "SERVICE_USERS_REQUIRED")
    create_owner(gateway)


def create_owner(gateway):
    base = Path("/var/lib/home-mcp")
    base.mkdir(mode=0o711, parents=False, exist_ok=True)
    require(base.resolve() == base and base.stat().st_uid == 0 and base.stat().st_mode & 0o022 == 0, "STATE_PARENT_UNSAFE")
    # mkdir(mode=0711) under umask 0077 actually creates 0700.
    # Allow path traversal only; secrets stay in the 0700 private directory.
    os.chmod(base, 0o711)
    state = Path(STATE)
    require(not state.is_symlink(), "STATE_SYMLINK_REJECTED")
    state.mkdir(mode=0o700, exist_ok=True)
    require(not (state / "owner.json").exists(), "ALREADY_INITIALIZED")
    os.chmod(state, 0o700)
    os.chown(state, gateway.pw_uid, gateway.pw_gid)
    setup = base / "setup-credentials.json"
    if setup.exists() or setup.is_symlink():
        # A previous run can be interrupted between writing the two credential files.
        info = setup.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
                and not info.st_mode & 0o077 and info.st_size <= 4096, "SETUP_FILE_UNSAFE")
        saved = json.loads(setup.read_text())
        password, client_secret, client_id = (saved[k] for k in ("owner_password", "client_secret", "client_id"))
        require(all(isinstance(x, str) and len(x) >= 20 for x in (password, client_secret, client_id)),
                "SETUP_FILE_INVALID")
    else:
        password, client_secret = new_secret(), new_secret()
        client_id = "home-" + new_secret()[:24]
        exclusive_json(str(setup), {"owner_password": password, "client_id": client_id, "client_secret": client_secret,
            "note": "관리자 비밀번호와 client_secret은 채팅/Git에 보내지 말고 안전하게 보관 후 이 파일을 삭제하세요."}, 0, 0)
    exclusive_json(str(state / "owner.json"), {"version": 1, "password_hash": password_hash(password),
        "client_id": client_id, "client_secret_hash": digest(client_secret)}, gateway.pw_uid, gateway.pw_gid)
    print("초기 인증 정보를 /var/lib/home-mcp/setup-credentials.json 에 생성했습니다. 원문을 로그로 출력하지 않습니다.")


if __name__ == "__main__":
    os.umask(0o077)
    main()
