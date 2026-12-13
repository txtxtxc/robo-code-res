"""Run the repository's offline suites in separate processes, without a live stack.

Tests use substitutes and synthetic inputs. Passing this script is not hardware,
microphone, browser, model, or delivery acceptance.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
SUITES = ("language", "visual_language_agent", "ubuntu_edition", "orchestration",
          "execution", "kinematics", "motion_agent", "infrastructure", "protocol", "voice_console", "qianduan_demo1")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", action="append", choices=SUITES)
    parser.add_argument("--report", default=".audit-temp/offline-results.json")
    args = parser.parse_args()
    temporary = ROOT / ".audit-temp"
    temporary.mkdir(exist_ok=True)
    env = dict(os.environ, TEMP=str(temporary), TMP=str(temporary), PYTHONUTF8="1")
    results = []
    for suite in args.suite or SUITES:
        started = time.perf_counter()
        command = [sys.executable, "-m", "unittest", "discover", "-s", "tests/" + suite]
        try:
            run = subprocess.run(command, cwd=ROOT, env=env, capture_output=True,
                                 encoding="utf-8", errors="replace", timeout=180)
            output = run.stdout + run.stderr
            count = re.search(r"Ran (\d+) tests?", output)
            passed = run.returncode == 0 and count is not None
            entry = {"suite": suite, "tests": int(count.group(1)) if count else None,
                     "outcome": "passed" if passed else "failed", "exit_code": run.returncode}
        except subprocess.TimeoutExpired:
            output = "Suite timed out; no passing result recorded."
            entry = {"suite": suite, "tests": None, "outcome": "timeout", "exit_code": None}
        entry["elapsed_s"] = round(time.perf_counter() - started, 3)
        (temporary / (suite + ".log")).write_text(output, encoding="utf-8")
        results.append(entry)
        print(json.dumps(entry, ensure_ascii=False), flush=True)
    report = {"schema": "fullchain-offline-check/1", "kind": "offline_unit_and_mock",
              "live_hardware_called": False, "real_model_called": False,
              "total_tests": sum(entry["tests"] or 0 for entry in results), "suites": results}
    target = Path(args.report)
    if not target.is_absolute():
        target = ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0 if all(entry["outcome"] == "passed" for entry in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
