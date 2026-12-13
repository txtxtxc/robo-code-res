"""Configured visual and motion services; no credentials reach the browser."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request


class TaskIOError(RuntimeError):
    pass


def request_json(url, *, body=None, token="", timeout=15):
    request = urllib.request.Request(url, data=None if body is None else json.dumps(body, allow_nan=False).encode("utf-8"),
                                     headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TaskIOError("SERVICE_UNAVAILABLE: " + type(exc).__name__) from exc
    if len(raw) > 8 * 1024 * 1024:
        raise TaskIOError("SERVICE_RESPONSE_TOO_LARGE")
    result = json.loads(raw)
    if not isinstance(result, dict) or result.get("ok") is False:
        raise TaskIOError("SERVICE_REJECTED: " + str(result.get("error") if isinstance(result, dict) else "invalid object"))
    return result


class MotionClient:
    def __init__(self, url, token_env="ATLAS_MOTION_TOKEN"):
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise TaskIOError("MOTION_URL_REQUIRED")
        self.url = url.rstrip("/")
        self.token_env = token_env

    def _call(self, path, body=None):
        return request_json(self.url + path, body=body, token=os.environ.get(self.token_env, ""))

    def submit(self, command):
        return self._call("/commands", command)

    def poll(self, command_id):
        from urllib.parse import quote
        return self._call("/commands/" + quote(command_id, safe=""))

    def stop(self, command_id):
        return self._call("/stop", {"command_id": command_id})

    def arm(self, confirm=False):
        if confirm is not True:
            raise TaskIOError("EXPLICIT_OPERATOR_CONFIRMATION_REQUIRED")
        return self._call("/arm", {"confirm": True})


class VisionProvider:
    """HTTP ml provider or the team's existing menu_locator CLI, on identical JPEG."""
    def __init__(self, config):
        self.config = dict(config)

    def analyze(self, frame, context):
        raw = frame.get("_image")
        if not isinstance(raw, bytes) or hashlib.sha256(raw).hexdigest() != frame["image_sha256"]:
            raise TaskIOError("FRAME_CONTENT_MISMATCH")
        anchor = {k: frame[k] for k in ("frame_id", "image_sha256", "width", "height", "captured_at_ms")}
        if self.config.get("backend") == "http":
            result = request_json(self.config["url"], body={"context": context, "frame": anchor,
                "image_base64": base64.b64encode(raw).decode("ascii")},
                token=os.environ.get(self.config.get("token_env", "ATLAS_VISION_TOKEN"), ""))
        elif self.config.get("backend") == "menu_locator":
            # All recognition is performed once on this saved copy. Never ask a
            # second camera/model to silently replace the analyzed frame.
            root = Path(__file__).resolve().parents[1]
            with tempfile.TemporaryDirectory(prefix="atlas-vision-") as directory:
                image = Path(directory) / "frame.jpg"
                image.write_bytes(raw)
                command = [self.config.get("python") or sys.executable,
                    str(root / "voice_console/vision_worker.py"), "--image", str(image)]
                if self.config.get("calibration"):
                    command += ["--calib", self.config["calibration"]]
                run = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
                if run.returncode:
                    raise TaskIOError("ML_PROCESS_FAILED")
                decoder = json.JSONDecoder()
                candidates = []
                for index, char in enumerate(run.stdout):
                    if char == "{":
                        try:
                            value, end = decoder.raw_decode(run.stdout[index:])
                            if not run.stdout[index + end:].strip():
                                candidates.append(value)
                        except ValueError:
                            pass
                if not candidates:
                    raise TaskIOError("ML_RESULT_INVALID")
                payload = candidates[0]
                ml = payload["result"]
                observations = []
                # Only live detections count. Calibrated boxes alone are not
                # evidence that an object is present in the current image.
                for detected in payload.get("stickers", []):
                    route = self.config.get("detector_labels", {}).get(str(detected.get("id")))
                    if route and detected.get("bbox") and detected.get("found") is not False:
                        observations.append(dict(route, target_id=str(detected["id"]), reliable=True,
                                                 frame_id=anchor["frame_id"], image_sha256=anchor["image_sha256"],
                                                 captured_at_ms=anchor["captured_at_ms"]))
                result = dict(anchor, context=context, result=ml, observations=observations)
        else:
            raise TaskIOError("VISION_BACKEND_NOT_CONFIGURED")
        if result.get("context") != context:
            raise TaskIOError("VISION_TURN_CONTEXT_MISMATCH")
        for key in ("frame_id", "image_sha256"):
            if result.get(key) != anchor[key]:
                raise TaskIOError("VISION_CONTEXT_MISMATCH: " + key)
        if not isinstance(result.get("observations"), list):
            raise TaskIOError("VISION_OBSERVATIONS_REQUIRED")
        return result
