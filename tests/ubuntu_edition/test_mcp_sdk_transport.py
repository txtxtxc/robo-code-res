"""Exercise both MCP transport contracts with in-memory async contexts only."""
from contextlib import asynccontextmanager
from types import SimpleNamespace
import unittest

from ubuntu_edition.physbrain import McpSdkTransport, PhysBrainError


class McpSdkTransportTests(unittest.IsolatedAsyncioTestCase):
    def make_transport(self, *, sdk2=False, reply=None):
        events = []
        reply = reply or SimpleNamespace(content=[], isError=False)

        class Session:
            def __init__(self, read, write):
                self.assert_streams = (read, write)

            async def __aenter__(self):
                events.append("session_open")
                return self

            async def __aexit__(self, *exc):
                events.append("session_close")

            async def initialize(self):
                events.append("initialize")

            async def call_tool(self, name, arguments):
                events.append((name, arguments))
                return reply

        @asynccontextmanager
        async def old_connect(url, headers=None):
            events.append(("sdk1", url, headers))
            try:
                yield ("read", "write", None)
            finally:
                events.append("connection_close")

        @asynccontextmanager
        async def new_connect(url, *, http_client=None):
            events.append(("sdk2", url, http_client))
            try:
                yield ("read", "write", None)
            finally:
                events.append("connection_close")

        class Transport(McpSdkTransport):
            async def _open(self):
                return Session, new_connect if sdk2 else old_connect

            @asynccontextmanager
            async def _http_client(self):
                events.append(("client_headers", self._headers()))
                try:
                    yield "authenticated-client"
                finally:
                    events.append("client_close")

        return Transport("http://unused.test/mcp", token="test-only"), events

    async def test_sdk1_passes_headers_directly(self):
        transport, events = self.make_transport()
        result = await transport.call_tool("pb_locate", {"target": "cup"})
        self.assertTrue(result["ok"])
        self.assertIn(("sdk1", transport.url, {"Authorization": "Bearer test-only"}), events)
        self.assertNotIn("client_close", events)
        self.assertEqual(events[-2:], ["session_close", "connection_close"])

    async def test_sdk2_uses_authenticated_http_client_and_closes_it_last(self):
        transport, events = self.make_transport(sdk2=True)
        result = await transport.call_tool("pb_locate", {})
        self.assertTrue(result["ok"])
        self.assertIn(("client_headers", {"Authorization": "Bearer test-only"}), events)
        self.assertIn(("sdk2", transport.url, "authenticated-client"), events)
        self.assertEqual(events[-3:], ["session_close", "connection_close", "client_close"])

    async def test_tool_error_overrides_payload_success_and_keeps_diagnostic(self):
        for flag in ("isError", "is_error"):
            reply = SimpleNamespace(content=[SimpleNamespace(text='{"ok":true,"error":"busy"}')],
                                    **{flag: True})
            transport, _ = self.make_transport(reply=reply)
            result = await transport.call_tool("pb_locate", {})
            self.assertFalse(result["ok"])
            self.assertTrue(result["is_error"])
            self.assertEqual(result["data"]["error"], "busy")

    async def test_plain_text_tool_error_is_not_success(self):
        transport, _ = self.make_transport(
            reply=SimpleNamespace(content=[SimpleNamespace(text="not authorized")], isError=True))
        result = await transport.call_tool("pb_locate", {})
        self.assertFalse(result["ok"])
        self.assertEqual(result["text"], "not authorized")

    async def test_payload_failure_still_fails_without_protocol_flag(self):
        transport, _ = self.make_transport(
            reply=SimpleNamespace(content=[SimpleNamespace(text='{"ok":false}')], isError=False))
        self.assertFalse((await transport.call_tool("pb_locate", {}))["ok"])

    async def test_sdk2_closes_resources_when_operation_raises(self):
        transport, events = self.make_transport(sdk2=True)

        async def fail(session):
            raise ValueError("synthetic protocol failure")

        with self.assertRaisesRegex(PhysBrainError, "TEST_FAILED"):
            await transport._run(fail, "TEST_FAILED")
        self.assertEqual(events[-3:], ["session_close", "connection_close", "client_close"])


if __name__ == "__main__":
    unittest.main()
