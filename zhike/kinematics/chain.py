"""Serial URDF FK and geometric spatial Jacobian, linear rows then angular."""
from pathlib import Path
import math
import hashlib
import xml.etree.ElementTree as ET
import numpy as np
from scipy.spatial.transform import Rotation


def vector(text, default):
    value = np.array([float(x) for x in (text or default).split()])
    if value.shape != (3,) or not np.isfinite(value).all():
        raise ValueError("URDF_VECTOR_INVALID")
    return value


class URDFChain:
    def __init__(self, xml, base, tip, *, effective_limits=None):
        self.model_sha256 = hashlib.sha256(xml.encode("utf-8")).hexdigest()
        robot = ET.fromstring(xml)
        if robot.tag != "robot":
            raise ValueError("URDF_ROOT_INVALID")
        links = [x.get("name") for x in robot.findall("link")]
        if base not in links or tip not in links or len(links) != len(set(links)):
            raise ValueError("URDF_LINKS_INVALID")
        parents = {}; names = set()
        for joint in robot.findall("joint"):
            name = joint.get("name")
            parent, child = joint.find("parent"), joint.find("child")
            if not name or name in names or parent is None or child is None:
                raise ValueError("URDF_JOINT_INVALID")
            names.add(name)
            key = child.get("link")
            if key in parents or key not in links or parent.get("link") not in links:
                raise ValueError("URDF_TREE_INVALID")
            parents[key] = joint
        path = []; seen = set(); link = tip
        while link != base:
            if link in seen or link not in parents:
                raise ValueError("NO_SERIAL_CHAIN")
            seen.add(link); joint = parents[link]; path.append(joint)
            link = joint.find("parent").get("link")
        self.base, self.tip = base, tip
        self.segments = []; self.names = []; lower=[]; upper=[]; velocities=[]
        limits = dict(effective_limits or {})
        for joint in reversed(path):
            kind = joint.get("type")
            if kind not in ("fixed", "revolute", "prismatic") or joint.find("mimic") is not None:
                raise ValueError("UNSUPPORTED_JOINT: " + joint.get("name"))
            origin = joint.find("origin")
            T = np.eye(4)
            T[:3, 3] = vector(None if origin is None else origin.get("xyz"), "0 0 0")
            T[:3, :3] = Rotation.from_euler("xyz", vector(None if origin is None else origin.get("rpy"), "0 0 0")).as_matrix()
            axis = np.zeros(3); index=None
            if kind != "fixed":
                item = joint.find("axis")
                axis = vector(None if item is None else item.get("xyz"), "1 0 0")
                norm = np.linalg.norm(axis)
                if norm < 1e-12:
                    raise ValueError("ZERO_JOINT_AXIS")
                axis /= norm
                item = joint.find("limit")
                if item is None:
                    raise ValueError("FINITE_LIMITS_REQUIRED")
                lo, hi, velocity = (float(item.get(k, "nan")) for k in ("lower", "upper", "velocity"))
                if not all(math.isfinite(x) for x in (lo, hi, velocity)) or lo >= hi or velocity <= 0:
                    raise ValueError("FINITE_LIMITS_REQUIRED")
                name = joint.get("name")
                if name in limits:
                    requested = limits.pop(name)
                    if len(requested) != 2 or not np.isfinite(requested).all() or requested[0] < lo or requested[1] > hi or requested[0] >= requested[1]:
                        raise ValueError("EFFECTIVE_LIMITS_MAY_ONLY_NARROW: " + name)
                    lo, hi = requested
                index = len(self.names); self.names.append(name)
                lower.append(lo); upper.append(hi); velocities.append(velocity)
            self.segments.append((T, axis, kind, index))
        if limits or not self.names:
            raise ValueError("UNKNOWN_EFFECTIVE_JOINT_OR_EMPTY_CHAIN")
        self.lower=np.array(lower); self.upper=np.array(upper); self.velocity=np.array(velocities)

    @classmethod
    def from_file(cls, path, base, tip, **kwargs):
        return cls(Path(path).read_text(encoding="utf-8"), base, tip, **kwargs)

    def validate_q(self, q):
        raw = np.asarray(q, dtype=object)
        if any(isinstance(x, (bool, np.bool_)) for x in raw.reshape(-1)):
            raise ValueError("BOOLEAN_JOINT_VALUE")
        q = np.asarray(q, dtype=float)
        if q.shape != self.lower.shape or not np.isfinite(q).all():
            raise ValueError("INVALID_JOINT_VECTOR")
        return q

    def evaluate(self, q):
        return self._evaluate(q, True)

    def _evaluate(self, q, with_jacobian):
        q = self.validate_q(q)
        T=np.eye(4); joints=[]
        for origin, axis, kind, index in self.segments:
            T = T @ origin
            if index is not None:
                if with_jacobian:
                    joints.append((index, T[:3,:3] @ axis, T[:3,3].copy(), kind))
                movement = np.eye(4)
                if kind == "revolute":
                    movement[:3,:3] = Rotation.from_rotvec(axis*q[index]).as_matrix()
                else:
                    movement[:3,3] = axis*q[index]
                T = T @ movement
        J=np.zeros((6,len(q)))
        for index, axis, origin, kind in joints:
            if kind == "revolute":
                J[:3,index] = np.cross(axis, T[:3,3]-origin)
                J[3:,index] = axis
            else:
                J[:3,index] = axis
        return T, J

    def fk(self, q):
        return self._evaluate(q, False)[0]

    def diagnose(self, q, *, orientation_weight_m=0.15):
        q=self.validate_q(q);_,J=self.evaluate(q)
        weighted=np.array([1,1,1,orientation_weight_m,orientation_weight_m,orientation_weight_m])[:,None]*J
        singular=np.linalg.svd(weighted,compute_uv=False)
        margin=np.minimum(q-self.lower,self.upper-q)
        return {"jacobian_linear_then_angular":J.tolist(),"joint_names":self.names,
                "angular_row_weight_m":orientation_weight_m,"weighted_singular_values":singular.tolist(),
                "weighted_rank":int(np.linalg.matrix_rank(weighted,tol=1e-7)),
                "weighted_condition_number":float(singular[0]/singular[-1]) if singular[-1]>1e-12 else None,
                "joint_margins":dict(zip(self.names,margin.tolist())),
                "seed_inside_hard_limits":bool(np.all(margin>=0)),"normalized_urdf_sha256":self.model_sha256}
