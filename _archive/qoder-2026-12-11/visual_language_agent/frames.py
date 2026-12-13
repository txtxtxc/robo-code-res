"""Bind ml's existing result to one immutable image, without acquiring another."""
from copy import deepcopy
import hashlib
import math
import re


def bind_frame(frame, image_bytes=None):
    if not isinstance(frame, dict):
        raise ValueError("FRAME_INVALID: frame must be a dictionary")
    result = {}
    for key in ("frame_id", "camera_id"):
        value = frame.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > 128:
            raise ValueError("FRAME_INVALID: " + key)
        result[key] = value
    digest = frame.get("image_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        raise ValueError("FRAME_INVALID: image_sha256")
    result["image_sha256"] = digest.lower()
    for key in ("width", "height"):
        value = frame.get(key)
        if type(value) is not int or not 0 < value <= 16384:
            raise ValueError("FRAME_INVALID: " + key)
        result[key] = value
    result["content_verification"] = "metadata_only"
    if image_bytes is not None:
        if not isinstance(image_bytes, bytes) or not 0 < len(image_bytes) <= 16 * 1024 * 1024:
            raise ValueError("FRAME_INVALID: expected 1..16MiB immutable bytes")
        if hashlib.sha256(image_bytes).hexdigest() != result["image_sha256"]:
            raise ValueError("FRAME_CONTENT_MISMATCH")
        result["content_verification"] = "sha256_verified"
    return result


def observation_from_ml(raw_result, frame, context):
    """Wrap judge_by_fingertip output. No extra inference or camera access.

    Frame/context MUST be the ones actually supplied to ml for that request.
    This wrapper does not independently verify the origin of raw_result.
    """
    if not isinstance(raw_result, dict) or not isinstance(context, dict):
        raise ValueError("VISION_INVALID")
    anchor = bind_frame(frame)
    result = {key: context[key] for key in
              ("request_id", "session_id", "turn_id", "order_version")}
    result.update({"frame_id": anchor["frame_id"],
                   "image_sha256": anchor["image_sha256"],
                   "result": deepcopy(raw_result)})
    return result


def validate_point(point, frame):
    if point is None:
        return
    if not isinstance(point, (list, tuple)) or len(point) != 2:
        raise ValueError("VISION_POINT_INVALID")
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in point):
        raise ValueError("VISION_POINT_INVALID")
    if not (0 <= point[0] < frame["width"] and 0 <= point[1] < frame["height"]):
        raise ValueError("VISION_POINT_OUT_OF_IMAGE")
