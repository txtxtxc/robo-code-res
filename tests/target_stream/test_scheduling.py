"""Offline scheduling/monitor regressions; no ROS, CAN or robot required."""
import ast
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import threading
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "lite_ws/src/lite_mcp_server/service_as_policy"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stream = load(PACKAGE / "target_stream.py", "stream_under_test")
monitor = load(ROOT / "scripts/monitor_target_stream.py", "monitor_under_test")


def method(name):
    tree = ast.parse((PACKAGE / "node.py").read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
    fn = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name)
    module = ast.Module(body=[fn], type_ignores=[])
    namespace = {}
    exec(compile(ast.fix_missing_locations(module), "node-extracted", "exec"), namespace)
    return namespace[name]


def test_cache_read_does_not_wait_for_slow_tf_refresh():
    entered, release = threading.Event(), threading.Event()

    def slow_tf():
        entered.set()
        release.wait(2)
        return {"left": "pose"}

    cache = stream.CachedPoseReader(slow_tf)
    worker = threading.Thread(target=cache.refresh)
    worker.start()
    try:
        assert entered.wait(1)
        assert cache.read() is None  # The refresh still has not completed.
        assert worker.is_alive()
    finally:
        release.set()
        worker.join(2)
    assert cache.read() == {"left": "pose"}


def test_cache_expiry_failure_and_copy():
    clock = [0.]
    cache = stream.CachedPoseReader(lambda: {"left": 1}, now=lambda: clock[0])
    cache.refresh()
    value = cache.read()
    value.clear()
    assert cache.read() == {"left": 1}
    clock[0] = .201
    assert cache.read() is None
    cache.reader = lambda: (_ for _ in ()).throw(ValueError("TF unavailable"))
    cache.refresh()
    assert cache.read() is None
    assert cache.snapshot()["error"] == "ValueError"


def test_blocked_telemetry_cannot_own_target_scheduler():
    entered, release, published = threading.Event(), threading.Event(), threading.Event()
    telemetry = stream.DeadlineLoop(lambda: (entered.set(), release.wait(2)), 1., name="telemetry")
    target = stream.DeadlineLoop(published.set, 30., name="target")
    telemetry.start()
    try:
        assert entered.wait(1)
        target.start()
        assert published.wait(1)
        assert not release.is_set()
    finally:
        release.set()
        assert target.stop()
        assert telemetry.stop()


def test_deadline_skips_expired_slots_without_queueing_old_samples():
    clock = [0.]
    samples = []
    worker = None

    def callback():
        samples.append(clock[0])
        if len(samples) == 1:
            clock[0] += .35
        else:
            worker.stop_event.set()

    worker = stream.DeadlineLoop(callback, 10., name="deterministic", now=lambda: clock[0])
    def fake_wait(delay):
        clock[0] += delay
        return worker.stop_event.is_set()

    worker._wait = fake_wait
    worker._run()
    assert samples == [0., .4]
    assert worker.snapshot()["skipped_periods"] == 3


def test_exception_latches_and_restart_cannot_add_second_thread():
    called = threading.Event()

    def failed():
        called.set()
        raise RuntimeError("publish failed")

    worker = stream.DeadlineLoop(failed, 30., name="failure")
    worker.start()
    assert called.wait(1)
    assert worker.stop()
    assert "publish failed" in worker.snapshot()["error"]
    assert worker.snapshot()["callback_calls"] == 0
    with pytest.raises(RuntimeError):
        worker.start()


def test_stop_does_not_forget_a_blocked_thread():
    entered, release = threading.Event(), threading.Event()
    worker = stream.DeadlineLoop(lambda: (entered.set(), release.wait(2)), 30., name="blocked")
    worker.start()
    try:
        assert entered.wait(1)
        assert worker.stop(timeout=.001) is False
        assert worker.thread.is_alive()
        with pytest.raises(RuntimeError):
            worker.start()
    finally:
        release.set()
        assert worker.stop()


@pytest.mark.parametrize("rate", [0, -1, float("nan"), float("inf")])
def test_invalid_rates(rate):
    with pytest.raises(ValueError):
        stream.DeadlineLoop(lambda: None, rate, name="invalid")


def test_metrics_count_returned_publish_not_callback_entry():
    clock = [0.]
    metrics = stream.StreamMetrics(now=lambda: clock[0])
    node = SimpleNamespace(_closing=False, _stream_metrics=metrics)
    publish = method("_publish_target")
    publisher = SimpleNamespace(publish=lambda payload: (_ for _ in ()).throw(ValueError("DDS error")))
    with pytest.raises(ValueError):
        publish(node, publisher, lambda p: p, {})
    assert metrics.snapshot()["publish_calls_returned"] == 0
    publisher.publish = lambda p: None
    publish(node, publisher, lambda p: p, {})
    clock[0] = .1
    publish(node, publisher, lambda p: p, {})
    result = metrics.snapshot()
    assert result["publish_calls_returned"] == 2
    assert result["max_publish_gap_ms"] == pytest.approx(100)
    assert result["publish_gaps_over_60ms"] == 1


def test_actual_node_tick_never_reads_tf_or_builds_status():
    calls = []
    node = SimpleNamespace(_closing=False, _stream_metrics=stream.StreamMetrics(),
                           runtime=SimpleNamespace(tick=lambda: calls.append("tick")),
                           session=SimpleNamespace(tick_errors=0),
                           _publish_gripper_command=lambda: calls.append("gripper"))
    method("_on_tick")(node)
    assert calls == ["tick", "gripper"]
    node.runtime.tick = lambda: (_ for _ in ()).throw(ValueError("sample"))
    with pytest.raises(ValueError):
        method("_on_tick")(node)
    assert node.session.tick_errors == 1


def test_teardown_refuses_destroying_a_publisher_with_live_worker():
    node = SimpleNamespace(_target_loop=SimpleNamespace(stop=lambda: False))
    with pytest.raises(RuntimeError, match="has not exited"):
        method("destroy_node")(node)
    assert node._closing


def info(src=1., seq=1, gid=(1,)):
    return {"source_timestamp": int(src*1e9), "publication_sequence_number": seq,
            "publisher_gid": gid}


def test_monitor_stores_source_and_supports_object_metadata():
    m = monitor.TargetMonitor(warmup_s=0, same_host=True)
    m.observe(info(), elapsed=0., wall=1.001)
    m.observe(SimpleNamespace(**info(1.1, 2)), elapsed=.1, wall=1.101)
    result = m.result(.2)
    assert result["measurement_valid"]
    assert result["src_gap_ms"]["max"] == pytest.approx(100.)
    assert result["rx_gap_ms"]["max"] == pytest.approx(100.)
    assert result["transport_ms"]["max"] == pytest.approx(1.)
    assert result["tail_silence_s"] == pytest.approx(.1)


@pytest.mark.parametrize("frames", [0, 1])
def test_monitor_empty_or_single_frame_is_not_a_pass(frames):
    m = monitor.TargetMonitor(warmup_s=0)
    for _ in range(frames):
        m.observe(info(), elapsed=.1, wall=1.)
    result = m.result(1.)
    assert not result["measurement_valid"]
    assert result["src_gap_ms"]["max"] is None
    assert result["transport_ms"] is None


def test_monitor_does_not_cross_publishers_or_hide_clock_regression():
    m = monitor.TargetMonitor(warmup_s=0)
    m.observe(info(), elapsed=0., wall=1.)
    m.observe(info(1.1, 2, (2,)), elapsed=.1, wall=1.1)
    m.observe(info(.9, 0), elapsed=.2, wall=1.2)
    result = m.result(.3)
    assert result["publisher_count"] == 2
    assert not result["measurement_valid"]
    assert result["source_timestamp_nonincreasing"] == 1
    assert result["sequence_nonincreasing"] == 1
    assert result["src_gap_ms"]["samples"] == 0


def test_monitor_warmup_no_traffic_and_invalid_metadata():
    m = monitor.TargetMonitor(warmup_s=10)
    m.observe(info(), elapsed=1., wall=1.)
    m.observe({}, elapsed=10.1, wall=1.)
    m.observe({}, elapsed=10.2, wall=1.)
    result = m.result(11.)
    assert result["source_timestamp_invalid"] == 2
    assert not result["measurement_valid"]
    assert result["head_silence_s"] == pytest.approx(.1)
    assert result["tail_silence_s"] == pytest.approx(.8)


def runtime_method(name):
    tree = ast.parse((PACKAGE / "runtime.py").read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
    fn = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name)
    fn.decorator_list = []
    namespace = {}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[fn], type_ignores=[])), "runtime-extracted", "exec"), namespace)
    return namespace[name]


def test_runtime_cannot_start_a_second_owner():
    node_owned = SimpleNamespace(target_stream_diagnostics=lambda: {}, _running=False)
    with pytest.raises(RuntimeError, match="second publisher"):
        runtime_method("start")(node_owned)


@pytest.mark.parametrize("alive,stopped,error,expected", [
    (True, False, None, True), (True, True, None, False),
    (False, False, None, False), (True, False, "DDS error", False),
])
def test_runtime_running_reports_actual_worker(alive, stopped, error, expected):
    node_owned = SimpleNamespace(target_stream_diagnostics=lambda: {"publisher": {
        "thread_alive": alive, "stop_requested": stopped, "error": error}})
    assert runtime_method("running")(node_owned) is expected


def test_node_starts_workers_only_after_http_binding():
    text = (PACKAGE / "node.py").read_text(encoding="utf-8")
    assert text.index("self._start_mcp_http()") < text.index("self._target_loop.start()")
    assert "create_timer(1.0 / self.cfg.rate_hz" not in text


@pytest.mark.parametrize("age", [0, -1, float("nan"), float("inf")])
def test_cache_rejects_invalid_expiry(age):
    with pytest.raises(ValueError):
        stream.CachedPoseReader(lambda: None, max_age_s=age)


def test_baseline_checker_is_readonly_and_rejects_unknown_deployed_code(tmp_path):
    checker = load(ROOT / "scripts/check_target_stream_overlay.py", "checker")
    pkg = tmp_path / "lite_mcp_server"
    (pkg / "service_as_policy").mkdir(parents=True)
    (pkg / "package.xml").write_text("<package/>", encoding="utf-8")
    for name in ("node.py", "runtime.py", "target_stream.py"):
        (pkg / "service_as_policy" / name).write_bytes((PACKAGE / name).read_bytes())
    # Real latest session is not bundled in this partial overlay. Inject its
    # recorded digest so this fixture tests rejection of independently changed code.
    expected = checker.json.loads((checker.OVERLAY / "PATCH_BASELINE.json").read_text(encoding="utf-8"))["session_tested_sha256"]
    original_digest = checker.digest
    checker.digest = lambda path: expected if path.name == "session.py" else original_digest(path)
    assert checker.check(pkg)["compatible"]
    before = (pkg / "service_as_policy/node.py").read_bytes() + b"\n# unseen on-robot experiment\n"
    (pkg / "service_as_policy/node.py").write_bytes(before)
    result = checker.check(pkg)
    assert not result["compatible"]
    assert result["writes_performed"] == 0
    assert (pkg / "service_as_policy/node.py").read_bytes() == before


def test_a_slow_target_callback_remains_visible_without_synthetic_heartbeat():
    clock = [0.]
    metrics = stream.StreamMetrics(now=lambda: clock[0])
    frames = []
    worker = None

    def callback():
        with metrics.measure("runtime_tick"):
            clock[0] += .066
            frames.append(clock[0])
            metrics.published()
        if len(frames) == 3:
            worker.stop_event.set()

    worker = stream.DeadlineLoop(callback, 30., name="slow", now=lambda: clock[0])

    def fake_wait(delay):
        clock[0] += delay
        return worker.stop_event.is_set()

    worker._wait = fake_wait
    worker._run()
    assert len(frames) == 3
    assert metrics.snapshot()["publish_calls_returned"] == 3
    assert metrics.snapshot()["publish_gaps_over_60ms"] == 2
    assert metrics.snapshot()["phases"]["runtime_tick"]["max_ms"] == pytest.approx(66.)
    assert worker.snapshot()["skipped_periods"] >= 2
