"""Deterministic offline comparison; NOT a benchmark of the closed IK binary."""
import argparse
import json
from pathlib import Path
import sys
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from zhike.kinematics import URDFChain, BoundedIK, IKOptions


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples-per-arm",type=int,default=30)
    parser.add_argument("--output",required=True)
    args=parser.parse_args()
    if args.samples_per_arm<1:parser.error("samples-per-arm must be positive")
    model=Path(__file__).resolve().parents[1]/"zhike/kinematics/models/prime_lite.urdf"
    rng=np.random.default_rng(20261213); records=[]
    for arm in ("left","right"):
        chain=URDFChain.from_file(model,"world_root",arm+"_gripper_tip_middle_link")
        solver=BoundedIK(chain,IKOptions(time_budget_s=.25))
        mid=(chain.lower+chain.upper)/2
        solver.solve(chain.fk(mid),mid,frame="world_root")
        for sample in range(args.samples_per_arm):
            seed=rng.uniform(chain.lower+.25,chain.upper-.25)
            goal=seed+rng.uniform(-.12,.12,len(seed));target=chain.fk(goal)
            # Alternate order to reduce systematic warm-cache bias.
            modes=("analytic","finite_difference") if sample%2 else ("finite_difference","analytic")
            for mode in modes:
                r=solver.solve(target,seed,frame="world_root",jacobian_mode=mode)
                q=None if r["candidate"] is None else np.array(r["candidate"])
                violation=q is not None and (np.any(q<chain.lower) or np.any(q>chain.upper))
                records.append({"arm":arm,"sample":sample,"mode":mode,"success":r["success"],
                                "status":r["status"],"elapsed_ms":r["elapsed_ms"],"iterations":r["iterations"],
                                "position_error_m":r["position_error_m"],"orientation_error_rad":r["orientation_error_rad"],
                                "limit_violation":bool(violation)})
    summary={}
    for mode in ("analytic","finite_difference"):
        values=[r for r in records if r["mode"]==mode];times=[r["elapsed_ms"] for r in values]
        summary[mode]={"attempts":len(values),"converged":sum(r["success"] for r in values),
                       "median_ms":float(np.median(times)),"p95_ms":float(np.percentile(times,95)),
                       "max_ms":float(max(times)),"limit_violations":sum(r["limit_violation"] for r in values)}
    report={"kind":"synthetic_model_only","seed":20261213,"hardware_called":False,
            "baseline":"same bounded optimizer with central finite-difference Jacobian; NOT deployed pick_ik",
            "time_budget_ms":250,"summary":summary,"records":records}
    output=Path(args.output);output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding="utf-8")
    print(json.dumps(summary))


if __name__=="__main__":main()
