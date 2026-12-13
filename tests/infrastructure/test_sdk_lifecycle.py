"""SDK compatibility for the shared motion/camera raw transport, without IO."""
from contextlib import asynccontextmanager
import unittest

from zhike.infrastructure.mcp_gateway import McpSdkTransport


class SdkLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def check_contract(self, sdk2, fail=False):
        events = []
        class Session:
            def __init__(self, *streams):
                pass
            async def __aenter__(self):
                return self
            async def __aexit__(self, *exc):
                events.append("session_closed")
            async def initialize(self):
                events.append("initialized")
        @asynccontextmanager
        async def old(url, *, headers=None):
            events.append(headers)
            try:
                yield ("read", "write")
            finally:
                events.append("connection_closed")
        @asynccontextmanager
        async def new(url, *, http_client=None):
            events.append(http_client)
            try:
                yield ("read", "write")
            finally:
                events.append("connection_closed")
        class Transport(McpSdkTransport):
            async def _open(self):
                return Session, new if sdk2 else old
            @asynccontextmanager
            async def _http_client(self):
                events.append(self._headers())
                try:
                    yield "authenticated-client"
                finally:
                    events.append("client_closed")
        async def operation(session):
            if fail:
                raise ValueError("synthetic failure")
            return "raw-response"
        transport = Transport("http://unused.test/mcp", token="test-only")
        if fail:
            with self.assertRaisesRegex(ValueError, "synthetic"):
                await transport._run(operation)
        else:
            self.assertEqual(await transport._run(operation), "raw-response")
        self.assertIn({"Authorization": "Bearer test-only"}, events)
        if sdk2:
            self.assertIn("authenticated-client", events)
            self.assertEqual(events[-3:], ["session_closed", "connection_closed", "client_closed"])
        else:
            self.assertEqual(events[-2:], ["session_closed", "connection_closed"])

    async def test_sdk1_headers_and_cleanup(self):
        await self.check_contract(False)

    async def test_sdk2_client_and_cleanup(self):
        await self.check_contract(True)

    async def test_sdk2_error_closes_resources(self):
        await self.check_contract(True, fail=True)
