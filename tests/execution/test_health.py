"""健康快照：只读、只建议；不得自动 hold/stop/arm，也不得重发命令。"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402

from zhike.execution.health import (  # noqa: E402
    DEFAULT_HEALTH,
    build_snapshot,
    evaluate_alerts,
)

ALLOWED_ACTIONS = {
    "manual_review",
    "manual_rearm",
    "hold_or_stop_manual",
    "check_feedback_link_no_retry",
    "check_planner_no_retry_loop",
    "manual_review_no_replay",
}


def rules(**overrides) -> dict:
    cfg = dict(DEFAULT_HEALTH)
    cfg.update(overrides)
    return cfg


def healthy_status(**overrides) -> dict:
    status = {
        "armed": True,
        "stopped": False,
        "mode": "joints",
        "planning": {},
        "last_plan_error": None,
        "plan": {"progress": 0.42, "remaining_s": 1.8},
        "downstream": {"available": True, "state": "TRACKING"},
    }
    status.update(overrides)
    return status


def alerts_for(**kwargs):
    params = dict(status=healthy_status(), grippers={"arms": {}}, in_flight=[],
                  unknown_commands=0, progress_stalled_s=None, config=rules(),
                  now_ms=1000)
    params.update(kwargs)
    return evaluate_alerts(**params)


class AlertRulesTest(unittest.TestCase):
    def test_healthy_status_has_no_alerts(self):
        self.assertEqual(alerts_for(), [])

    def test_unreachable_is_critical(self):
        result = alerts_for(status=None)
        self.assertEqual(result[0]["code"], "DRIVER_UNREACHABLE")
        self.assertEqual(result[0]["severity"], "critical")

    def test_plan_error_is_critical(self):
        result = alerts_for(status=healthy_status(last_plan_error="planner_unavailable"))
        codes = [item["code"] for item in result]
        self.assertIn("PLAN_ERROR", codes)
        self.assertEqual(result[0]["severity"], "critical")

    def test_stopped_is_info_and_needs_manual_rearm(self):
        result = alerts_for(status=healthy_status(stopped=True, armed=False))
        codes = [item["code"] for item in result]
        self.assertIn("STOPPED", codes)
        stopped = [item for item in result if item["code"] == "STOPPED"][0]
        self.assertEqual(stopped["suggested_action"], "manual_rearm")

    def test_not_armed_while_running_is_critical(self):
        result = alerts_for(status=healthy_status(armed=False),
                            in_flight=[{"command_id": "c1", "state": "running",
                                        "age_ms": 500}])
        self.assertEqual(result[0]["code"], "NOT_ARMED_WITH_RUN")
        self.assertEqual(result[0]["severity"], "critical")

    def test_planning_stuck_is_warn(self):
        result = alerts_for(status=healthy_status(planning={"arm": "left",
                                                            "elapsed_s": 12.0}))
        codes = [item["code"] for item in result]
        self.assertIn("PLANNING_STUCK", codes)
        self.assertEqual(result[0]["severity"], "warn")

    def test_planning_below_threshold_is_quiet(self):
        result = alerts_for(status=healthy_status(planning={"arm": "left",
                                                            "elapsed_s": 3.0}))
        self.assertEqual(result, [])

    def test_progress_stalled_is_warn(self):
        result = alerts_for(in_flight=[{"command_id": "c1", "state": "running",
                                        "age_ms": 2000}],
                            progress_stalled_s=12.0)
        self.assertEqual(result[0]["code"], "PROGRESS_STALLED")
        self.assertEqual(result[0]["suggested_action"], "hold_or_stop_manual")

    def test_long_running_is_info(self):
        result = alerts_for(in_flight=[{"command_id": "c1", "state": "running",
                                        "age_ms": 200_000}])
        codes = [item["code"] for item in result]
        self.assertIn("LONG_RUNNING", codes)

    def test_gripper_stale_is_warn(self):
        result = alerts_for(grippers={"arms": {"left": {"phase": "stale_feedback"}}})
        self.assertEqual(result[0]["code"], "GRIPPER_STALE")
        self.assertEqual(result[0]["suggested_action"], "check_feedback_link_no_retry")

    def test_gripper_aborted_is_critical(self):
        result = alerts_for(grippers={"arms": {"left": {"phase": "aborted",
                                                        "aborted": "effort over cap"}}})
        self.assertEqual(result[0]["code"], "GRIPPER_ABORTED")
        self.assertEqual(result[0]["severity"], "critical")

    def test_unknown_commands_is_warn(self):
        result = alerts_for(unknown_commands=2)
        codes = [item["code"] for item in result]
        self.assertIn("UNKNOWN_IN_FLIGHT", codes)

    def test_alerts_are_sorted_by_severity(self):
        result = alerts_for(status=healthy_status(stopped=True, armed=False,
                                                  last_plan_error="planner_unavailable"),
                            grippers={"arms": {"left": {"phase": "stale_feedback"}}})
        severities = [item["severity"] for item in result]
        self.assertEqual(severities[0], "critical")
        order = {"critical": 0, "warn": 1, "info": 2}
        self.assertEqual(severities, sorted(severities, key=lambda s: order[s]))

    def test_every_alert_is_advisory_only(self):
        result = alerts_for(status=healthy_status(last_plan_error="x"), unknown_commands=1)
        self.assertTrue(result)
        for item in result:
            self.assertIs(item["advisory_only"], True)
            self.assertIn(item["suggested_action"], ALLOWED_ACTIONS)


class SnapshotTest(unittest.TestCase):
    def test_snapshot_accepts_ok_status_wrapper(self):
        snapshot = build_snapshot(
            status_probe={"available": True,
                          "status": {"ok": True, "status": healthy_status()}},
            grippers={"arms": {}},
            in_flight=[],
            unknown_commands=0,
            progress_stalled_s=None,
            mode="mock",
            config=rules(),
            now_ms=1234,
        )
        self.assertEqual(snapshot["checked_at_ms"], 1234)
        self.assertTrue(snapshot["available"])
        self.assertEqual(snapshot["mode"], "mock")
        self.assertAlmostEqual(snapshot["plan_progress"], 0.42)
        self.assertEqual(snapshot["alerts"], [])
        self.assertIs(snapshot["advisory_only"], True)

    def test_snapshot_unavailable_keeps_detail(self):
        snapshot = build_snapshot(
            status_probe={"available": False, "detail": "connection refused"},
            grippers={"arms": {}},
            in_flight=[],
            unknown_commands=0,
            progress_stalled_s=None,
            mode="real",
            config=rules(),
            now_ms=10,
        )
        self.assertFalse(snapshot["available"])
        self.assertIn("connection refused", snapshot["detail"])
        self.assertEqual(snapshot["alerts"][0]["code"], "DRIVER_UNREACHABLE")


class AdapterHealthTest(unittest.TestCase):
    def setUp(self):
        self.adapter, self.clock, self.config = helpers.make_adapter()

    def tearDown(self):
        self.adapter.close()

    def test_health_on_idle_mock(self):
        snapshot = self.adapter.health(1000)
        self.assertTrue(snapshot["available"])
        self.assertEqual(snapshot["mode"], "mock")
        self.assertTrue(snapshot["advisory_only"])
        self.assertEqual(snapshot["alerts"], [])
        self.assertIn("grippers", snapshot)

    def test_health_reports_in_flight_and_progress(self):
        adapter, clock, config = self.adapter, self.clock, self.config
        adapter.submit(helpers.batch_command(
            "cmd_health", [helpers.task("task_a", "S1", "D_LEFT", "left")]), 1000)
        clock.advance(100)
        clock.advance(100)
        snapshot = adapter.health(clock.now_ms())
        self.assertEqual(len(snapshot["in_flight"]), 1)
        self.assertEqual(snapshot["in_flight"][0]["command_id"], "cmd_health")
        self.assertGreaterEqual(snapshot["in_flight"][0]["age_ms"], 0)
        for alert in snapshot["alerts"]:
            self.assertIs(alert["advisory_only"], True)

    def test_health_after_stop_reports_stopped(self):
        adapter, clock, config = self.adapter, self.clock, self.config
        adapter.submit(helpers.batch_command(
            "cmd_stop_health", [helpers.task("task_a", "S1", "D_LEFT", "left")]), 1000)
        clock.advance(100)
        adapter.request_stop("cmd_stop_health")
        helpers.run_until_terminal(adapter, clock, "cmd_stop_health", max_steps=4000)
        snapshot = adapter.health(clock.now_ms())
        codes = [item["code"] for item in snapshot["alerts"]]
        self.assertIn("STOPPED", codes)
        self.assertIs(snapshot["armed"], False)

    def test_health_reports_unknown_commands(self):
        tmpdir = self.adapter.journal.path.rsplit(os.sep, 1)[0]
        journal_path = os.path.join(tmpdir, "journal_health.jsonl")
        if os.path.isfile(journal_path):
            os.remove(journal_path)
        from zhike.execution.journal import Journal

        command = helpers.batch_command(
            "cmd_unknown_health", [helpers.task("t", "S1", "D_LEFT", "left")])
        journal = Journal(journal_path, fsync=False)
        journal.reserve_command("cmd_unknown_health", command, 1000, "s_test")
        journal.close()

        from zhike.execution import RobotAdapter

        config = helpers.example_config()
        config["clock"] = self.clock
        config["journal"] = {"path": journal_path, "fsync": False,
                             "recover_on_startup": True}
        adapter = RobotAdapter(config)
        try:
            snapshot = adapter.health(5000)
            self.assertGreaterEqual(snapshot["unknown_commands"], 1)
            codes = [item["code"] for item in snapshot["alerts"]]
            self.assertIn("UNKNOWN_IN_FLIGHT", codes)
        finally:
            adapter.close()


if __name__ == "__main__":
    unittest.main()
