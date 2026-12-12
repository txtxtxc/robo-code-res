import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from ubuntu_edition.config import PhysBrainConfig
from ubuntu_edition.physbrain import MAX_IMAGE_BYTES, PhysBrainClient, PhysBrainError


def jpeg_bytes(width=4, height=3):
    payload = (b"\x08" + height.to_bytes(2, "big") + width.to_bytes(2, "big")
               + b"\x03" + b"\x00" * 9)
    segment = b"\xff\xc0" + (len(payload) + 2).to_bytes(2, "big") + payload
    return b"\xff\xd8" + segment + b"\xff\xd9"


class FakeTransport:
    def __init__(self, tools=None, responses=None):
        self.tools = list(tools) if tools is not None else ["pb_capabilities", "pb_locate"]
        self.responses = dict(responses or {})
        self.calls = []

    def list_tools_sync(self):
        self.calls.append(("list_tools", None))
        return list(self.tools)

    def call_tool_sync(self, name, arguments):
        self.calls.append((name, dict(arguments)))
        if name in self.responses:
            return self.responses[name]
        if name == "pb_capabilities":
            return {"ok": True, "data": {"ok": True, "capability": {"tool": "pb_locate"}},
                    "text": "", "image_blocks": 0}
        if name == "pb_locate":
            return {"ok": True, "data": {"ok": True, "point_pixels": {"x": 1.0, "y": 2.0}},
                    "text": "", "image_blocks": 0, "images": []}
        return {"ok": False, "data": None, "text": "", "image_blocks": 0}


def live_config(token=""):
    return PhysBrainConfig(url="http://127.0.0.1:8800/mcp", token=token, dry_run=False)


def ready_goal(**overrides):
    goal = {
        "status": "task_ready",
        "item": {"item_id": "sprite", "display_name": "雪碧", "english_name": "sprite"},
        "quantity": 2,
        "target": {"target_id": "T1", "source_label_en": "left supply area S2"},
        "instruction_zh": "目标：领取两瓶雪碧。",
        "instruction_en": "Pick up two Sprite bottles.",
    }
    goal.update(overrides)
    return goal


class PhysBrainTests(unittest.TestCase):
    def test_dry_run_locate_does_not_call(self):
        transport = FakeTransport()
        client = PhysBrainClient(PhysBrainConfig(dry_run=True), transport=transport)
        data = jpeg_bytes()
        result = client.locate("the sprite", image_bytes=data)
        self.assertTrue(result["dry_run"])
        self.assertFalse(result["submitted"])
        self.assertEqual(transport.calls, [])
        self.assertEqual(result["arguments_preview"]["image_sha256"],
                         client.locate("the sprite", image_bytes=data)["arguments_preview"]["image_sha256"])
        self.assertNotIn("image_base64", json.dumps(result))

    def test_live_locate_sends_base64(self):
        transport = FakeTransport()
        client = PhysBrainClient(live_config(), transport=transport)
        data = jpeg_bytes()
        result = client.locate("the sprite", image_bytes=data)
        self.assertTrue(result["submitted"])
        self.assertFalse(result["execution_authorized"])
        name, arguments = transport.calls[0]
        self.assertEqual(name, "pb_locate")
        self.assertEqual(arguments["target"], "the sprite")
        self.assertEqual(base64.b64decode(arguments["image_base64"]), data)
        self.assertEqual(result["result"]["point_pixels"], {"x": 1.0, "y": 2.0})

    def test_live_locate_reads_local_path_and_sends_base64(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "frame.jpg"
            path.write_bytes(jpeg_bytes())
            transport = FakeTransport()
            client = PhysBrainClient(live_config(), transport=transport)
            result = client.locate("the sprite", image_path=path)
            _, arguments = transport.calls[0]
            self.assertNotIn("image_path", arguments)
            self.assertEqual(base64.b64decode(arguments["image_base64"]), path.read_bytes())
            self.assertEqual(result["image"]["form"], "base64_from_local_file")

    def test_server_image_path_is_an_explicit_separate_contract(self):
        transport = FakeTransport()
        client = PhysBrainClient(live_config(), transport=transport)
        result = client.locate("the sprite", server_image_path="/tmp/frame.jpg")
        _, arguments = transport.calls[0]
        self.assertEqual(arguments["image_path"], "/tmp/frame.jpg")
        self.assertNotIn("image_base64", arguments)
        self.assertEqual(result["image"]["form"], "server_path")
        with self.assertRaises(PhysBrainError):
            client.locate("the sprite", server_image_path="relative/frame.jpg")
        with self.assertRaises(PhysBrainError):
            client.locate("the sprite", image_bytes=jpeg_bytes(),
                          server_image_path="/tmp/frame.jpg")

    def test_image_limit_matches_official_12mb(self):
        self.assertEqual(MAX_IMAGE_BYTES, 12_000_000)
        client = PhysBrainClient(PhysBrainConfig(dry_run=True), transport=FakeTransport())
        at_limit = b"x" * MAX_IMAGE_BYTES
        preview = client.locate("the sprite", image_bytes=at_limit)
        self.assertEqual(preview["arguments_preview"]["image_bytes"], MAX_IMAGE_BYTES)
        with self.assertRaisesRegex(PhysBrainError, "12MB"):
            client.locate("the sprite", image_bytes=at_limit + b"x")

    def test_annotated_image_is_saved_and_not_embedded_in_json(self):
        payload = b"\x89PNG\r\n\x1a\nannotated"
        response = {"ok": True, "data": {"ok": True, "point_pixels": {"x": 1.0, "y": 2.0}},
                    "text": "", "images": [{"data": base64.b64encode(payload).decode("ascii"),
                                            "mime_type": "image/png"}]}
        transport = FakeTransport(responses={"pb_locate": response})
        with tempfile.TemporaryDirectory() as temp:
            client = PhysBrainClient(live_config(), transport=transport)
            result = client.locate("the sprite", image_bytes=jpeg_bytes(), annotated_dir=temp)
            self.assertEqual(result["image_blocks"], 1)
            saved = result["annotated_images"]
            self.assertEqual(len(saved), 1)
            self.assertEqual(Path(saved[0]["path"]).read_bytes(), payload)
            self.assertEqual(saved[0]["sha256"], hashlib.sha256(payload).hexdigest())
            self.assertTrue(saved[0]["path"].endswith(".png"))
            self.assertNotIn(payload.decode("latin-1"), json.dumps(result))
            self.assertNotIn(base64.b64encode(payload).decode("ascii"), json.dumps(result))

    def test_annotated_image_without_dir_is_reported(self):
        response = {"ok": True, "data": {"ok": True},
                    "text": "", "images": [{"data": base64.b64encode(b"png").decode("ascii"),
                                            "mime_type": "image/png"}]}
        client = PhysBrainClient(live_config(), transport=FakeTransport(responses={"pb_locate": response}))
        result = client.locate("the sprite", image_bytes=jpeg_bytes())
        self.assertEqual(result["annotated_images"], [])
        self.assertIn("未落盘", result["annotated_note"])

    def test_busy_response_exposes_retry_after(self):
        response = {"ok": False, "data": {"ok": False, "reason": "busy",
                                          "retry_after_s": 2.5},
                    "text": "", "images": []}
        client = PhysBrainClient(live_config(), transport=FakeTransport(responses={"pb_locate": response}))
        result = client.locate("the sprite", image_bytes=jpeg_bytes())
        self.assertFalse(result["ok"])
        self.assertTrue(result["submitted"])
        self.assertTrue(result["busy"])
        self.assertEqual(result["retry_after_s"], 2.5)
        self.assertFalse(result["execution_authorized"])

    def test_locate_requires_exactly_one_image(self):
        client = PhysBrainClient(PhysBrainConfig(dry_run=True), transport=FakeTransport())
        with self.assertRaises(PhysBrainError):
            client.locate("the sprite")
        with self.assertRaises(PhysBrainError):
            client.locate("the sprite", image_bytes=jpeg_bytes(),
                          image_path=Path("both.jpg"))

    def test_submit_ready_goal_uses_english_item_name(self):
        transport = FakeTransport()
        client = PhysBrainClient(live_config(), transport=transport)
        result = client.submit_goal(ready_goal(), image_bytes=jpeg_bytes())
        self.assertTrue(result["ok"])
        self.assertTrue(result["submitted"])
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(result["instruction_en"], "Pick up two Sprite bottles.")
        self.assertTrue(result["locates_one_instance"])
        self.assertEqual(transport.calls[0][1]["target"], "the sprite")

    def test_submit_goal_prefers_explicit_target_description(self):
        transport = FakeTransport()
        client = PhysBrainClient(live_config(), transport=transport)
        goal = ready_goal(target={"target_description": "the red cup"})
        client.submit_goal(goal, image_bytes=jpeg_bytes())
        self.assertEqual(transport.calls[0][1]["target"], "the red cup")

    def test_not_ready_goal_is_not_submitted(self):
        transport = FakeTransport()
        client = PhysBrainClient(live_config(), transport=transport)
        result = client.submit_goal(ready_goal(status="waiting_target"), image_bytes=jpeg_bytes())
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "TASK_NOT_READY")
        self.assertEqual(transport.calls, [])

    def test_ready_goal_without_image_is_not_submitted(self):
        transport = FakeTransport()
        client = PhysBrainClient(live_config(), transport=transport)
        result = client.submit_goal(ready_goal())
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "IMAGE_REQUIRED")
        self.assertEqual(transport.calls, [])

    def test_probe_dry_run_does_not_call(self):
        transport = FakeTransport()
        client = PhysBrainClient(PhysBrainConfig(dry_run=True), transport=transport)
        result = client.probe()
        self.assertTrue(result["dry_run"])
        self.assertEqual(transport.calls, [])

    def test_probe_live_lists_tools(self):
        transport = FakeTransport()
        client = PhysBrainClient(live_config(), transport=transport)
        result = client.probe()
        self.assertTrue(result["ok"])
        self.assertEqual(result["tools"], ["pb_capabilities", "pb_locate"])
        self.assertEqual([name for name, _ in transport.calls], ["pb_capabilities", "list_tools"])

    def test_call_tool_dry_run_is_preview_only(self):
        transport = FakeTransport()
        client = PhysBrainClient(PhysBrainConfig(dry_run=True), transport=transport)
        result = client.call_tool("pb_locate", {"target": "x"}, live=True)
        self.assertTrue(result["dry_run"])
        self.assertFalse(result["submitted"])
        self.assertEqual(transport.calls, [])

    def test_call_tool_unknown_is_rejected_without_call(self):
        transport = FakeTransport(tools=["pb_capabilities"])
        client = PhysBrainClient(live_config(), transport=transport)
        result = client.call_tool("pb_locate", {}, live=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "TOOL_NOT_AVAILABLE")
        self.assertEqual([name for name, _ in transport.calls], ["list_tools"])

    def test_call_tool_live_uses_discovered_tool(self):
        transport = FakeTransport()
        client = PhysBrainClient(live_config(), transport=transport)
        result = client.call_tool("pb_locate", {"target": "x"}, live=True)
        self.assertTrue(result["ok"])
        self.assertTrue(result["submitted"])
        self.assertEqual([name for name, _ in transport.calls], ["list_tools", "pb_locate"])

    def test_token_is_not_echoed(self):
        transport = FakeTransport()
        client = PhysBrainClient(live_config(token="top-secret"), transport=transport)
        result = client.locate("the sprite", image_bytes=jpeg_bytes())
        self.assertNotIn("top-secret", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
