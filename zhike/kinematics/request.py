"""Strict analysis request parsing, shared by CLI and the motion agent."""
import numpy as np
from scipy.spatial.transform import Rotation
from .solver import BoundedIK


def analyze_request(chain, request, *, solver=None):
    if request.get("units") != "m" or request.get("joint_coordinates") != "urdf":
        raise ValueError("EXPLICIT_METRES_AND_URDF_JOINT_COORDINATES_REQUIRED")
    if request.get("frame") != chain.base:
        raise ValueError("TARGET_FRAME_MISMATCH")
    target=request.get("target", {})
    for key in ("position_m", "orientation_xyzw"):
        values=target.get(key)
        if not isinstance(values, list) or any(type(v) not in (int,float) for v in values):
            raise ValueError("NUMERIC_TARGET_LIST_REQUIRED")
    position=np.asarray(target.get("position_m"),dtype=float)
    quaternion=np.asarray(target.get("orientation_xyzw"),dtype=float)
    if position.shape != (3,) or quaternion.shape != (4,) or not np.isfinite(position).all() or not np.isfinite(quaternion).all():
        raise ValueError("INVALID_TARGET_POSE")
    if np.max(np.abs(position)) > 10:
        raise ValueError("TARGET_POSITION_UNIT_OR_RANGE_ERROR")
    if abs(np.linalg.norm(quaternion)-1)>1e-6:
        raise ValueError("UNIT_QUATERNION_REQUIRED")
    seed=request.get("seed")
    if not isinstance(seed,dict) or not set(chain.names)<=set(seed):
        raise ValueError("NAMED_ARM_SEED_REQUIRED")
    T=np.eye(4);T[:3,3]=position;T[:3,:3]=Rotation.from_quat(quaternion).as_matrix()
    ordered=[seed[name] for name in chain.names]
    result=(solver or BoundedIK(chain)).solve(T,ordered,frame=request["frame"])
    result["seed_analysis"]=chain.diagnose(ordered)
    return result
