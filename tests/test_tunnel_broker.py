"""Verify the Unix broker accepts host commands from the gateway UID only."""
import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from homemcp.runner import read_frame, write_frame
from homemcp.tunnel_broker import handle


class TunnelBrokerTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, request, trusted_uid):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "broker.sock"
            server = await asyncio.start_unix_server(lambda r, w: handle(r, w, trusted_uid), path)
            async with server:
                reader, writer = await asyncio.open_unix_connection(path)
                try:
                    await write_frame(writer, request)
                    return await asyncio.wait_for(read_frame(reader), 2)
                finally:
                    writer.close()
                    await writer.wait_closed()

    async def test_peer_and_dispatch(self):
        args = {"command": "id -u"}
        request = {"operation": "host_run", "arguments": args}
        with patch("homemcp.tunnel_broker.run_host", new_callable=AsyncMock) as run:
            run.return_value = {"ok": True, "stdout": "0\n"}
            result = await self.request(request, os.getuid())
            self.assertEqual(result, run.return_value)
            run.assert_awaited_once_with(args, temporary_directory="/run/home-mcp-tunnel-root")
            run.reset_mock()
            self.assertEqual((await self.request(request, os.getuid() + 1))["error"], "BROKER_PEER_REJECTED")
            self.assertEqual((await self.request(dict(request, operation="admin_execute"), os.getuid()))["error"],
                             "BROKER_OPERATION_REJECTED")
            run.assert_not_awaited()
