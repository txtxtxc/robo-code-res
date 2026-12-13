"""Bounded damped Jacobian IK. Iterations are optimization, NOT control ticks."""
from dataclasses import dataclass
import math
import time
import numpy as np
from scipy.optimize import lsq_linear
from scipy.spatial.transform import Rotation


@dataclass(frozen=True)
class IKOptions:
    max_iterations: int = 60
    time_budget_s: float = 0.05
    position_tolerance_m: float = 0.001
    orientation_tolerance_rad: float = 0.01
    orientation_weight_m: float = 0.15
    damping_min: float = 0.002
    damping_max: float = 0.05
    singular_value_threshold: float = 0.025
    joint_margin: float = 0.015
    optimizer_step_max: float = 0.12
    solution_radius: float = 0.35

    def __post_init__(self):
        if type(self.max_iterations) is not int or self.max_iterations < 1:
            raise ValueError("INVALID_ITERATION_LIMIT")
        for key, value in vars(self).items():
            if key != "max_iterations" and (type(value) not in (float,int) or not math.isfinite(value) or value <= 0):
                raise ValueError("INVALID_IK_OPTION: " + key)
        if self.damping_max < self.damping_min:
            raise ValueError("INVALID_DAMPING_RANGE")


class BoundedIK:
    def __init__(self, chain, options=None):
        self.chain=chain; self.options=options or IKOptions()
        if np.any(chain.upper-chain.lower <= 2*self.options.joint_margin):
            raise ValueError("JOINT_MARGIN_EXCEEDS_RANGE")

    def solve(self, target, seed, *, frame, jacobian_mode="analytic"):
        start=time.perf_counter(); o=self.options
        if frame != self.chain.base:
            raise ValueError("TARGET_FRAME_MISMATCH")
        if jacobian_mode not in ("analytic","finite_difference"):
            raise ValueError("UNKNOWN_JACOBIAN_MODE")
        target=np.asarray(target,dtype=float); seed=self.chain.validate_q(seed).copy()
        if target.shape != (4,4) or not np.isfinite(target).all() or not np.allclose(target[3],[0,0,0,1]):
            raise ValueError("INVALID_TARGET_TRANSFORM")
        R=target[:3,:3]
        if not np.allclose(R.T@R,np.eye(3),atol=1e-7) or abs(np.linalg.det(R)-1)>1e-7:
            raise ValueError("INVALID_TARGET_ROTATION")
        history=[]; status="MAX_ITERATIONS"; q=seed.copy(); iterations=0; sigma=None
        def error(T):
            return np.r_[target[:3,3]-T[:3,3],Rotation.from_matrix(R@T[:3,:3].T).as_rotvec()]
        def output(success, state):
            e=error(self.chain.fk(q))
            return {"success":bool(success),"status":state,"joint_names":list(self.chain.names),
                    "candidate":q.tolist() if success else None,
                    "best_candidate_analysis_only":q.tolist() if np.isfinite(q).all() else None,
                    "position_error_m":float(np.linalg.norm(e[:3])),"orientation_error_rad":float(np.linalg.norm(e[3:])),
                    "iterations":iterations,"elapsed_ms":1000*(time.perf_counter()-start),
                    "sigma_min_weighted":sigma,"trace":history,
                    "execution_authorized":False,"collision_checked":False,"frame":frame}
        if np.any(seed<self.chain.lower) or np.any(seed>self.chain.upper):
            return output(False,"SEED_OUTSIDE_LIMITS")
        lower=np.maximum(self.chain.lower+o.joint_margin,seed-o.solution_radius)
        upper=np.minimum(self.chain.upper-o.joint_margin,seed+o.solution_radius)
        weights=np.array([1.,1.,1.,o.orientation_weight_m,o.orientation_weight_m,o.orientation_weight_m])
        for iterations in range(o.max_iterations+1):
            if time.perf_counter()-start >= o.time_budget_s:
                status="TIME_BUDGET"; break
            T,J=self.chain.evaluate(q); e=error(T)
            if (np.linalg.norm(e[:3])<=o.position_tolerance_m and np.linalg.norm(e[3:])<=o.orientation_tolerance_rad
                    and np.all(q>=lower-1e-12) and np.all(q<=upper+1e-12)):
                if time.perf_counter()-start < o.time_budget_s:
                    return output(True,"CONVERGED")
                status="TIME_BUDGET"; break
            if iterations == o.max_iterations: break
            if jacobian_mode == "finite_difference":
                # Comparison reference only: same optimizer, replace analytic J.
                epsilon=1e-6
                for j in range(len(q)):
                    plus=q.copy(); minus=q.copy(); plus[j]+=epsilon; minus[j]-=epsilon
                    Tp=self.chain.fk(plus); Tm=self.chain.fk(minus)
                    J[:3,j]=(Tp[:3,3]-Tm[:3,3])/(2*epsilon)
                    J[3:,j]=Rotation.from_matrix(Tp[:3,:3]@Tm[:3,:3].T).as_rotvec()/(2*epsilon)
            A=weights[:,None]*J; b=weights*e
            sigma=float(np.linalg.svd(A,compute_uv=False)[-1])
            damping=o.damping_min+(o.damping_max-o.damping_min)*max(0.,1-sigma/o.singular_value_threshold)**2
            lo=np.maximum(lower-q,-o.optimizer_step_max); hi=np.minimum(upper-q,o.optimizer_step_max)
            if np.any(lo>=hi):
                status="NO_FEASIBLE_LOCAL_STEP"; break
            solution=lsq_linear(np.vstack([A,damping*np.eye(len(q))]),np.r_[b,np.zeros(len(q))],
                                bounds=(lo,hi),method="bvls",tol=1e-8,max_iter=30)
            if not solution.success or not np.isfinite(solution.x).all():
                status="BOUNDED_SUBPROBLEM_FAILED"; break
            step=solution.x; cost=float(np.dot(weights*e,weights*e)); accepted=False
            for alpha in (1.,.5,.25,.125,.0625):
                trial=q+alpha*step
                if np.any(trial<lower-1e-12) or np.any(trial>upper+1e-12): continue
                trial_error=weights*error(self.chain.fk(trial)); new_cost=float(trial_error@trial_error)
                if new_cost < cost-1e-14:
                    q=trial; accepted=True
                    history.append({"iteration":iterations,"cost":new_cost,"max_step":float(np.max(abs(alpha*step))),
                                    "min_hard_limit_margin":float(np.min(np.minimum(q-self.chain.lower,self.chain.upper-q)))})
                    break
            if not accepted:
                status="STALLED_OR_OUTSIDE_LOCAL_WORKSPACE"; break
        return output(False,status)
