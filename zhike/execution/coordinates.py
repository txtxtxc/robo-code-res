"""三维目标与坐标系的执行侧契约。

边界（指南 §3.4/§3.6 与团队协议）：
- `move_pose_linear` / `move_pose_global` 需要 **world_root** 下的位姿；
- `get_point_at_pixel` 返回的是 **camera_optical**（x 右、y 下、z 前），必须标定变换后才能用；
- 单像素 = 一次测量，window 跨边缘会混两个表面；二维 trace / 像素坐标不能冒充三维轨迹；
- la 不改协议字段：这里只做“输入是否可执行”的判断与解析，不产生关节角。

本模块与 `artifact_parser.validate_coordinates` 的分工：
- 本模块处理**场景/TaskStep 里的三维目标**（world_root 位姿、标定版本、像素→世界变换）；
- artifact_parser 处理 **PhysBrain 原始文件**（payload 字段抽取、格式版本、sha）。
两边都遵守同一口径（world_root、米、单位四元数、标定版本必须一致），用测试交叉验证。
"""

from __future__ import annotations

import math

from .errors import (
    CALIBRATION_REVISION_MISMATCH,
    COORDINATE_FRAME_UNSUPPORTED,
    COORDINATE_INVALID,
    TRANSFORM_UNAVAILABLE,
    CalibrationMissing,
    CoordinatesError,
)

EXECUTABLE_FRAMES = ("world_root",)
NON_EXECUTABLE_FRAMES = {
    "camera_optical": "相机光学坐标系（x 右 / y 下 / z 前），必须经标定变换",
    "image_uv": "图像像素坐标系，二维信息不能直接变成三维运动目标",
    "pixel": "图像像素坐标系，二维信息不能直接变成三维运动目标",
}
MAX_COORDINATE_M = 10.0
QUATERNION_TOLERANCE = 1e-3
DEFAULT_MAX_SPREAD_M = 0.01


def _check_number_list(values, length: int, where: str) -> list[float]:
    if not isinstance(values, (list, tuple)) or len(values) != length:
        raise CoordinatesError(f"{where} 必须是长度 {length} 的序列，收到 {values!r}")
    result = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise CoordinatesError(f"{where} 含非数值元素: {value!r}")
        number = float(value)
        if not math.isfinite(number):
            raise CoordinatesError(f"{where} 含非有限数: {value!r}")
        result.append(number)
    return result


def validate_quaternion(orientation, where: str = "orientation_xyzw") -> list[float]:
    values = _check_number_list(orientation, 4, where)
    norm = math.sqrt(sum(value * value for value in values))
    if abs(norm - 1.0) > QUATERNION_TOLERANCE:
        raise CoordinatesError(f"{where} 模长 {norm:.4f} 不是单位四元数")
    return values


def normalize_calibration_revision(value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise CoordinatesError("calibration_revision 必须是非空字符串或 null")
    return value.strip()


def validate_target(target: dict, config: dict | None = None, *,
                    accepted_frames: tuple[str, ...] = EXECUTABLE_FRAMES,
                    require_calibration: bool = True) -> dict:
    """校验一个可执行三维目标；不满足就抛 CoordinatesError / CalibrationMissing。

    返回规范化副本：{"coordinate_frame", "position_m", "orientation_xyzw",
    "calibration_revision"}。绝不返回可直接灌进电机的关节角。
    """

    if not isinstance(target, dict):
        raise CoordinatesError("三维目标必须是对象")
    cfg = dict(config or {})
    frame = target.get("coordinate_frame")
    if not isinstance(frame, str) or not frame:
        raise CoordinatesError("缺少 coordinate_frame：内部统一要求显式坐标系")
    if frame in NON_EXECUTABLE_FRAMES:
        raise CoordinatesError(
            f"坐标系 {frame} 不可直接执行：{NON_EXECUTABLE_FRAMES[frame]}",
            code=COORDINATE_FRAME_UNSUPPORTED,
        )
    if frame not in accepted_frames:
        raise CoordinatesError(
            f"坐标系 {frame!r} 不在可接受集合 {list(accepted_frames)}",
            code=COORDINATE_FRAME_UNSUPPORTED,
        )

    position = _check_number_list(target.get("position_m"), 3, "position_m")
    if any(abs(value) > MAX_COORDINATE_M for value in position):
        raise CoordinatesError(
            f"position_m {position} 超出 ±{MAX_COORDINATE_M} m，疑似单位错误（内部统一米）"
        )

    orientation = target.get("orientation_xyzw")
    if orientation is not None:
        orientation = validate_quaternion(orientation)

    revision = normalize_calibration_revision(target.get("calibration_revision"))
    if require_calibration:
        deployed = normalize_calibration_revision(
            (cfg.get("hardware_profile") or {}).get("calibration_revision")
        )
        if revision is None:
            raise CalibrationMissing(
                "三维目标缺少 calibration_revision：未标定不能产生可执行三维目标"
            )
        if deployed is None:
            raise CalibrationMissing(
                "部署配置 hardware_profile.calibration_revision 为空：先完成标定再执行三维目标"
            )
        if revision != deployed:
            raise CoordinatesError(
                f"标定版本不一致：目标 {revision!r} vs 部署 {deployed!r}；"
                "桌面/相机/安装变化后旧标定失效，必须重新核对",
                code=CALIBRATION_REVISION_MISMATCH,
            )

    return {
        "coordinate_frame": frame,
        "position_m": position,
        "orientation_xyzw": orientation,
        "calibration_revision": revision,
    }


def rotate_vector(quaternion: list[float], vector: list[float]) -> list[float]:
    """用单位四元数 (qx,qy,qz,qw) 旋转三维向量（罗德里格斯公式的等价形式）。"""

    x, y, z, w = validate_quaternion(quaternion, "calibration.orientation_xyzw")
    vx, vy, vz = _check_number_list(vector, 3, "vector")
    # t = 2 * cross(q.xyz, v)
    tx = 2.0 * (y * vz - z * vy)
    ty = 2.0 * (z * vx - x * vz)
    tz = 2.0 * (x * vy - y * vx)
    return [
        vx + w * tx + (y * tz - z * ty),
        vy + w * ty + (z * tx - x * tz),
        vz + w * tz + (x * ty - y * tx),
    ]


def apply_transform(point_cam: list[float], calibration: dict) -> dict:
    """把一个相机光学坐标点变换到 world_root；只做数学，不猜标定。

    calibration 需要显式给出：
      {"translation_m": [x,y,z], "orientation_xyzw": [qx,qy,qz,qw],
       "calibration_revision": "..."}
    缺失任何一项就拒绝，不用"大概 2 cm"填坑。
    """

    if not isinstance(calibration, dict):
        raise CoordinatesError(
            "缺少相机→world_root 标定：单像素/相机坐标不能直接变成运动目标",
            code=TRANSFORM_UNAVAILABLE,
        )
    translation = calibration.get("translation_m")
    orientation = calibration.get("orientation_xyzw")
    revision = normalize_calibration_revision(calibration.get("calibration_revision"))
    if translation is None or orientation is None or revision is None:
        raise CoordinatesError(
            "标定对象必须包含 translation_m、orientation_xyzw、calibration_revision",
            code=TRANSFORM_UNAVAILABLE,
        )
    rotated = rotate_vector(orientation, point_cam)
    translation = _check_number_list(translation, 3, "calibration.translation_m")
    return {
        "coordinate_frame": "world_root",
        "position_m": [rotated[i] + translation[i] for i in range(3)],
        "calibration_revision": revision,
    }


def pixel_to_target(pixel: dict, calibration: dict | None, config: dict | None = None,
                    *, max_spread_m: float | None = None) -> dict:
    """`get_point_at_pixel` 结果 → world_root 目标（需要显式标定）。

    pixel 需要：u, v（原彩色图像像素）、x/y/z（camera_optical，米）、depth_m、
    spread_m、valid_pixels。二维点（只有 u/v 或 depth 缺失）一律拒绝。
    """

    if not isinstance(pixel, dict):
        raise CoordinatesError("pixel 必须是对象")
    cfg = dict(config or {})
    if pixel.get("frame") == "image_uv" or ("x" not in pixel and "u" in pixel):
        raise CoordinatesError(
            "这是像素坐标而不是三维点：先用 get_point_at_pixel 取 depth 并完成标定",
            code=COORDINATE_FRAME_UNSUPPORTED,
        )
    for key in ("x", "y", "z"):
        if key not in pixel:
            raise CoordinatesError(
                f"pixel 缺少 {key}（相机光学坐标，米）；没有深度就不能生成三维目标"
            )
    point = _check_number_list([pixel["x"], pixel["y"], pixel["z"]], 3, "pixel.xyz")

    spread = pixel.get("spread_m")
    limit = float(max_spread_m if max_spread_m is not None
                  else (cfg.get("coordinates") or {}).get("max_spread_m", DEFAULT_MAX_SPREAD_M))
    if spread is not None:
        if isinstance(spread, bool) or not isinstance(spread, (int, float)):
            raise CoordinatesError("pixel.spread_m 必须是数字")
        if float(spread) > limit:
            raise CoordinatesError(
                f"spread_m={float(spread):.4f} 超过 {limit} m：窗口可能跨物体边缘，"
                "缩小 window 或移动后重测，不要直接执行"
            )
    valid = pixel.get("valid_pixels")
    if valid is not None and (not isinstance(valid, int) or valid <= 0):
        raise CoordinatesError("pixel.valid_pixels 必须为正整数；0 表示该点无效")

    target = apply_transform(point, calibration or {})
    target["orientation_xyzw"] = None
    return validate_target(target, cfg)


def describe_contract() -> dict:
    """给 ml/txc 的机器可读契约摘要（不含密钥、不含厂商私货）。"""

    return {
        "executable_frames": list(EXECUTABLE_FRAMES),
        "non_executable_frames": dict(NON_EXECUTABLE_FRAMES),
        "units": {"position": "m", "angle": "rad", "quaternion": "unit (qx,qy,qz,qw)"},
        "limits": {"max_coordinate_m": MAX_COORDINATE_M,
                   "quaternion_tolerance": QUATERNION_TOLERANCE,
                   "default_max_spread_m": DEFAULT_MAX_SPREAD_M},
        "requires": ["coordinate_frame", "position_m", "calibration_revision"],
        "rejects": ["2D/pixel-only", "camera_optical without calibration",
                    "missing or mismatched calibration_revision", "non-unit quaternion"],
    }
