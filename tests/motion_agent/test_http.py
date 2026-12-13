"""真实本地 HTTP + 假机器人：不连接 MCP，不驱动硬件。"""
import json
import os
import sys
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests", "execution"))
import helpers
from zhike.motion_agent.server import MotionHTTPServer, MotionService, load_adapter


class HTTPTest(unittest.TestCase):
    def setUp(self):
        self.adapter, self.clock, _ = helpers.make_adapter()
        self.service = MotionService(self.adapter)
        self.server = MotionHTTPServer(("127.0.0.1", 0), self.service, token="test-token")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self, path, body=None, token="test-token", method=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        request = Request(self.url + path, data=data, method=method,
                          headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
        try:
            response = urlopen(request, timeout=3)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    def command(self, command_id="one"):
        return helpers.batch_command(command_id, [helpers.task("a", "S1", "D_LEFT", "left")])

    def test_readonly_jacobian_analysis_requires_configuration_and_never_submits(self):
        status, result = self.request("/ik/analyze", {"arm": "left"})
        self.assertEqual(status, 503)
        from zhike.kinematics import URDFChain
        import numpy as np
        from scipy.spatial.transform import Rotation
        model=os.path.join(ROOT,"zhike/kinematics/models/prime_lite.urdf")
        chain=URDFChain.from_file(model,"world_root","left_gripper_tip_middle_link")
        self.service.ik_chains["left"]=chain
        q=(chain.lower+chain.upper)/2;T=chain.fk(q)
        body={"arm":"left","units":"m","frame":"world_root","joint_coordinates":"urdf",
              "seed":dict(zip(chain.names,q.tolist())),"target":{"position_m":T[:3,3].tolist(),
              "orientation_xyzw":Rotation.from_matrix(T[:3,:3]).as_quat().tolist()}}
        status,result=self.request("/ik/analyze",body)
        self.assertEqual(status,200)
        self.assertTrue(result["success"])
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(self.adapter.journal.all_records(),{})
        self.assertEqual(self.adapter.driver.transport().submissions,[])
        self.service.ik_busy.acquire()
        try:
            self.assertEqual(self.request("/ik/analyze",body)[0],429)
        finally:
            self.service.ik_busy.release()
        body["frame"]="camera_optical"
        self.assertEqual(self.request("/ik/analyze",body)[0],400)

    def test_conflicting_resubmit_cannot_overwrite_existing_command(self):
        command = self.command("conflict")
        self.request("/commands", command)
        original = self.adapter.journal.get("conflict")["content_sha256"]
        command["tasks"][0]["drop_id"] = "D_OTHER"
        status, result = self.request("/commands", command)
        self.assertEqual(status, 409)
        self.assertEqual(result["error_code"], "COMMAND_CONFLICT")
        self.assertEqual(self.adapter.journal.get("conflict")["content_sha256"], original)
        self.assertNotEqual(self.adapter.poll("conflict")["state"], "rejected")

    def test_http_submit_poll_complete_and_duplicate_do_not_repeat(self):
        status, feedback = self.request("/commands", self.command())
        self.assertEqual(status, 200)
        self.assertEqual(feedback["state"], "accepted")
        for _ in range(500):
            self.clock.advance(100)
            time.sleep(0.001)
            _, feedback = self.request("/commands/one")
            if feedback["state"] in helpers.TERMINAL:
                break
        self.assertEqual(feedback["state"], "completed", feedback)
        count = len(self.adapter.driver.transport().submissions)
        self.assertEqual(self.request("/commands", self.command())[1]["state"], "completed")
        self.assertEqual(len(self.adapter.driver.transport().submissions), count)

    def test_busy_old_worker_rejects_new_command(self):
        self.request("/commands", self.command())
        status, data = self.request("/commands", self.command("two"))
        self.assertEqual(status, 409)
        self.assertEqual(data["error_code"], "CONTROL_BUSY")
        with self.assertRaises(ValueError):
            MotionService(self.adapter)

    def test_auth_arm_strict_and_readonly_health(self):
        self.assertEqual(self.request("/health", token="wrong")[0], 401)
        self.assertEqual(self.request("/arm", {"confirm": "true"})[0], 400)
        self.adapter.driver.disarm()
        self.assertTrue(self.request("/arm", {"confirm": True})[1]["ok"])
        before = len(self.adapter.driver.transport().submissions)
        self.assertEqual(self.request("/health")[0], 200)
        self.assertEqual(len(self.adapter.driver.transport().submissions), before)

    def test_unknown_freezes_and_stop_does_not_autoarm(self):
        transport = self.adapter.driver.transport()
        original = transport.call
        def fault(name, *args, **kwargs):
            result = original(name, *args, **kwargs)
            if name == "get_status":
                result["data"]["status"]["downstream"]["state"] = "FAULT"
            return result
        transport.call = fault
        self.request("/commands", self.command())
        final = helpers.run_until_terminal(self.adapter, self.clock, "one")
        self.assertEqual(final["state"], "unknown")
        count = len(transport.submissions)
        self.assertEqual(self.request("/arm", {"confirm": True})[0], 409)
        self.assertEqual(self.request("/commands", self.command("two"))[1]["state"], "rejected")
        self.assertEqual(len(transport.submissions), count)
        self.assertEqual(self.request("/stop", {"command_id": "one"})[0], 200)
        self.assertFalse(self.adapter.driver.armed)

    def test_invalid_requests_and_single_item_gate(self):
        self.assertEqual(self.request("/commands", raw=b"[", method="POST")[0], 400)
        self.assertEqual(self.request("/commands", raw=b"[]", method="POST")[0], 400)
        command = self.command()
        command["tasks"][0]["quantity"] = 2
        self.assertEqual(self.request("/commands", command)[0], 400)
        self.assertEqual(self.request("/missing")[0], 404)
        self.assertEqual(self.adapter.driver.transport().submissions, [])

    def test_closed_service_rejects_and_remote_bind_requires_token(self):
        self.service.close()
        self.assertEqual(self.request("/commands", self.command())[0], 503)
        with self.assertRaises(ValueError):
            MotionHTTPServer(("0.0.0.0", 0), self.service, token="")

    def test_missing_config_does_not_fall_back_to_mock(self):
        with self.assertRaises(FileNotFoundError):
            load_adapter("nonexistent-motion-config.json")


if __name__ == "__main__":
    unittest.main()
