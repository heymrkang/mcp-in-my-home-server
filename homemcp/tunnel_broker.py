"""Socket-activated host execution for the authenticated tunnel gateway."""
import asyncio
import os
import pwd
import socket
import struct

from .config import PolicyError, require
from .host_exec import run_host
from .runner import read_frame, write_frame


async def handle(reader, writer, gateway_uid):
    try:
        peer = writer.get_extra_info("socket")
        _pid, uid, _gid = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        require(uid == gateway_uid, "BROKER_PEER_REJECTED")
        request = await asyncio.wait_for(read_frame(reader), 5)
        require(isinstance(request, dict) and set(request) == {"operation", "arguments"}
                and request["operation"] == "host_run", "BROKER_OPERATION_REJECTED")
        result = await run_host(request["arguments"], temporary_directory="/run/home-mcp-tunnel-root")
    except PolicyError as exc:
        result = {"ok": False, "error": str(exc)}
    except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError):
        result = {"ok": False, "error": "HOST_RUN_FAILED_CHECK_EFFECTS"}
    try:
        await asyncio.wait_for(write_frame(writer, result), 5)
    except (OSError, asyncio.TimeoutError):
        pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass


async def serve():
    require(os.geteuid() == 0, "ROOT_BROKER_REQUIRED")
    gateway_uid = pwd.getpwnam("home-mcp").pw_uid
    require(gateway_uid != 0, "GATEWAY_IDENTITY_REQUIRED")
    require(os.environ.get("LISTEN_PID") == str(os.getpid()) and os.environ.get("LISTEN_FDS") == "1",
            "SYSTEMD_SOCKET_REQUIRED")
    listener = socket.socket(fileno=3)
    require(listener.family == socket.AF_UNIX, "UNIX_SOCKET_REQUIRED")
    server = await asyncio.start_unix_server(lambda r, w: handle(r, w, gateway_uid), sock=listener)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(serve())
