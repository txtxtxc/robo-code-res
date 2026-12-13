"""Read-only compatibility check before applying the partial ROS source overlay."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "lite_ws/src/lite_mcp_server"


def digest(path):
    return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest() if path.is_file() else None


def check(package):
    package = Path(package).resolve()
    manifest = json.loads((OVERLAY / "PATCH_BASELINE.json").read_text(encoding="utf-8"))
    rows = {}
    for name in ("node.py", "runtime.py"):
        actual = digest(package / "service_as_policy" / name)
        baseline = manifest[name]["baseline_sha256"]
        patched = digest(OVERLAY / "service_as_policy" / name)
        rows[name] = {"sha256": actual, "compatible": actual in (baseline, patched)}
    actual = digest(package / "service_as_policy/session.py")
    rows["session.py"] = {"sha256": actual,
                          "compatible": actual == manifest["session_tested_sha256"]}
    rows["package.xml"] = {"compatible": (package / "package.xml").is_file()}
    existing_helper = package / "service_as_policy/target_stream.py"
    rows["target_stream.py"] = {"compatible": not existing_helper.exists() or
                              digest(existing_helper) == digest(OVERLAY / "service_as_policy/target_stream.py")}
    return {"package": str(package), "compatible": all(r["compatible"] for r in rows.values()),
            "files": rows, "writes_performed": 0,
            "scope": "file baseline check only; does not identify the running Python module or stop/restart anything"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    result = check(args.package)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["compatible"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
