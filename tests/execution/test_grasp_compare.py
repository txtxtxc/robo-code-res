"""抓取策略对比：记录校验、统计口径与报告生成（不产生运动）。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402  (确保仓库根在 sys.path)

from zhike.execution import grasp_compare as gc  # noqa: E402


def success_record(**overrides) -> dict:
    record = gc.make_record(
        mode="real", item_id="cup", strategy="two_step_approach",
        grasp_profile="cup_iso_demo", phase="contact", held=True,
        opening_m=0.012, contact_gap_m=0.024, lifted=True, placed=True,
        outcome="success", recorded_at_ms=1000,
    )
    record.update(overrides)
    return record


class ValidateRecordTest(unittest.TestCase):
    def test_success_record_is_accepted(self):
        normalized = gc.validate_record(success_record())
        self.assertEqual(normalized["outcome"], "success")
        self.assertEqual(normalized["result"]["phase"], "contact")

    def test_success_without_visual_lift_is_rejected(self):
        record = success_record()
        record["verification"]["lifted"] = None
        with self.assertRaises(ValueError) as ctx:
            gc.validate_record(record)
        self.assertIn("lifted", str(ctx.exception))

    def test_success_with_scaled_missing_held_is_rejected(self):
        record = success_record()
        record["result"]["held"] = False
        with self.assertRaises(ValueError):
            gc.validate_record(record)

    def test_done_phase_cannot_be_success(self):
        record = success_record()
        record["result"]["phase"] = "done"
        with self.assertRaises(ValueError):
            gc.validate_record(record)

    def test_empty_needs_done_or_aborted(self):
        record = gc.make_record(
            mode="real", item_id="cup", strategy="one_step_close",
            grasp_profile="cup_iso_demo", phase="contact", held=True,
            opening_m=0.02, outcome="empty", recorded_at_ms=1000,
        )
        with self.assertRaises(ValueError) as ctx:
            gc.validate_record(record)
        self.assertIn("empty", str(ctx.exception))

    def test_aborted_outcome_must_match_phase(self):
        record = gc.make_record(
            mode="real", item_id="cup", strategy="one_step_close",
            grasp_profile="cup_iso_demo", phase="done", held=False,
            opening_m=0.001, outcome="aborted", recorded_at_ms=1000,
        )
        with self.assertRaises(ValueError):
            gc.validate_record(record)

    def test_bad_strategy_and_phase_are_rejected(self):
        record = success_record()
        record["strategy"] = "three_step"
        with self.assertRaises(ValueError):
            gc.validate_record(record)
        record = success_record()
        record["result"]["phase"] = "moving"
        with self.assertRaises(ValueError):
            gc.validate_record(record)

    def test_opening_cannot_exceed_travel(self):
        record = success_record()
        record["result"]["opening_m"] = 0.05
        with self.assertRaises(ValueError):
            gc.validate_record(record)

    def test_missing_required_key_is_rejected(self):
        record = success_record()
        record.pop("verification")
        with self.assertRaises(ValueError):
            gc.validate_record(record)

    def test_mock_record_cannot_claim_visual_evidence(self):
        record = success_record()
        record["mode"] = "mock"
        record["verification"]["visual_evidence_ref"] = "head_f0001.jpg"
        with self.assertRaises(ValueError):
            gc.validate_record(record)


class FileTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="zhike-grasp-")
        self.path = os.path.join(self.tmpdir, "records.jsonl")

    def test_append_and_load_roundtrip(self):
        gc.append_record(self.path, success_record())
        gc.append_record(self.path, gc.make_record(
            mode="mock", item_id="cup", strategy="one_step_close",
            grasp_profile="cup_iso_demo", phase="done", held=False,
            opening_m=0.001, outcome="empty", recorded_at_ms=2000,
        ))
        records = gc.load_records(self.path)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["outcome"], "success")
        self.assertEqual(records[1]["outcome"], "empty")

    def test_load_rejects_broken_line(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{not json}\n")
        with self.assertRaises(ValueError):
            gc.load_records(self.path)

    def test_load_missing_file_returns_empty(self):
        self.assertEqual(gc.load_records(os.path.join(self.tmpdir, "nope.jsonl")), [])


class SummarizeTest(unittest.TestCase):
    def _records(self) -> list[dict]:
        return [
            success_record(recorded_at_ms=1000),
            success_record(recorded_at_ms=1100),
            gc.make_record(mode="real", item_id="cup", strategy="one_step_close",
                           grasp_profile="cup_iso_demo", phase="done", held=False,
                           opening_m=0.001, outcome="empty", recorded_at_ms=1200),
            gc.make_record(mode="mock", item_id="cup", strategy="one_step_close",
                           grasp_profile="cup_iso_demo", phase="contact", held=True,
                           opening_m=0.012, contact_gap_m=0.024, lifted=True,
                           outcome="success", recorded_at_ms=1300),
        ]

    def test_modes_are_not_merged(self):
        summary = gc.summarize(self._records())
        self.assertEqual(summary["total"], 4)
        self.assertEqual(summary["modes"]["real"]["attempts"], 3)
        self.assertEqual(summary["modes"]["real"]["success"], 2)
        self.assertEqual(summary["modes"]["real"]["empty"], 1)
        self.assertAlmostEqual(summary["modes"]["real"]["success_rate"], 0.667)
        self.assertEqual(summary["modes"]["mock"]["attempts"], 1)
        self.assertEqual(summary["modes"]["mock"]["success"], 1)

    def test_strategy_comparison(self):
        summary = gc.summarize(self._records())
        self.assertIn("two_step_approach", summary["strategies"])
        self.assertIn("one_step_close", summary["strategies"])
        self.assertIn("real|two_step_approach", summary["by_mode_strategy"])
        self.assertEqual(summary["strategies"]["two_step_approach"]["attempts"], 2)

    def test_median_contact_gap(self):
        summary = gc.summarize(self._records())
        self.assertAlmostEqual(summary["modes"]["real"]["median_contact_gap_m"], 0.024)

    def test_empty_summary_is_explicit(self):
        summary = gc.summarize([])
        self.assertEqual(summary["total"], 0)
        self.assertIn("没有记录", summary["note"])

    def test_markdown_report_has_honesty_notes(self):
        markdown = gc.render_markdown(gc.summarize(self._records()))
        self.assertIn("抓取策略对比报告", markdown)
        self.assertIn("不是力或牢固证明", markdown)
        self.assertIn("real / two_step_approach", markdown)
        self.assertIn("mock", markdown)


class CliTest(unittest.TestCase):
    def test_add_and_summarize(self):
        tmpdir = tempfile.mkdtemp(prefix="zhike-grasp-cli-")
        records = os.path.join(tmpdir, "records.jsonl")
        record_file = os.path.join(tmpdir, "one.json")
        with open(record_file, "w", encoding="utf-8") as handle:
            json.dump(success_record(), handle, ensure_ascii=False)

        self.assertEqual(gc.main(["--records", records, "add", "--record", record_file]), 0)
        self.assertEqual(gc.main(["--records", records, "validate"]), 0)
        out = os.path.join(tmpdir, "report.md")
        self.assertEqual(gc.main(["--records", records, "summarize", "--out", out]), 0)
        with open(out, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("success", text)
        self.assertIn("real", text)


class DigestTest(unittest.TestCase):
    def _records(self, strategy: str, successes: int, total: int) -> list[dict]:
        records = []
        for index in range(total):
            if index < successes:
                records.append(gc.make_record(
                    mode="real", item_id="cup", strategy=strategy,
                    grasp_profile="cup_iso_demo", phase="contact", held=True,
                    opening_m=0.012, contact_gap_m=0.024, lifted=True,
                    outcome="success", recorded_at_ms=1000 + index))
            else:
                records.append(gc.make_record(
                    mode="real", item_id="cup", strategy=strategy,
                    grasp_profile="cup_iso_demo", phase="done", held=False,
                    opening_m=0.001, outcome="empty", recorded_at_ms=2000 + index))
        return records

    def test_small_sample_forbids_conclusion(self):
        records = self._records("one_step_close", 1, 3) + \
            self._records("two_step_approach", 2, 3)
        digest = gc.render_digest(gc.summarize(records))
        self.assertIn("样本不足", digest)
        self.assertIn("初步观察", digest)
        self.assertNotIn("成功率更高", digest)

    def test_enough_sample_allows_comparison(self):
        records = self._records("one_step_close", 5, 10) + \
            self._records("two_step_approach", 8, 10)
        digest = gc.render_digest(gc.summarize(records))
        self.assertIn("成功率更高", digest)
        self.assertIn("two_step_approach", digest)
        self.assertIn("0.8", digest)
        self.assertIn("不要外推", digest)

    def test_digest_cli_writes_file(self):
        tmpdir = tempfile.mkdtemp(prefix="zhike-digest-")
        records = os.path.join(tmpdir, "records.jsonl")
        for record in self._records("one_step_close", 5, 10):
            gc.append_record(records, record)
        out = os.path.join(tmpdir, "digest.md")
        self.assertEqual(gc.main(["--records", records, "digest", "--out", out]), 0)
        with open(out, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("抓取对比摘要", text)
        self.assertIn("口径", text)


if __name__ == "__main__":
    unittest.main()
