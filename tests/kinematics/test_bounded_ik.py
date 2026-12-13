import math
from pathlib import Path
import unittest
import numpy as np
from scipy.spatial.transform import Rotation
from zhike.kinematics import URDFChain, BoundedIK, IKOptions

MODEL = Path(__file__).resolve().parents[2]/"zhike/kinematics/models/prime_lite.urdf"


class KinematicsTests(unittest.TestCase):
    def chain(self, arm="left"):
        return URDFChain.from_file(MODEL,"world_root",arm+"_gripper_tip_middle_link")

    def test_known_planar_fk_and_jacobian(self):
        xml = """<robot><link name="base"/><link name="a"/><link name="b"/><link name="tip"/>
        <joint name="q1" type="revolute"><parent link="base"/><child link="a"/><axis xyz="0 0 1"/><limit lower="-3" upper="3" velocity="1"/></joint>
        <joint name="q2" type="revolute"><parent link="a"/><child link="b"/><origin xyz="1 0 0"/><axis xyz="0 0 1"/><limit lower="-3" upper="3" velocity="1"/></joint>
        <joint name="end" type="fixed"><parent link="b"/><child link="tip"/><origin xyz="1 0 0"/></joint></robot>"""
        c=URDFChain(xml,"base","tip");T,J=c.evaluate([0,math.pi/2])
        np.testing.assert_allclose(T[:3,3],[1,1,0],atol=1e-12)
        np.testing.assert_allclose(J[:3],[[-1,-1],[1,0],[0,0]],atol=1e-12)

    def test_analytic_jacobian_matches_spatial_finite_differences_both_arms(self):
        rng=np.random.default_rng(42)
        for arm in ("left","right"):
            c=self.chain(arm)
            for _ in range(4):
                q=rng.uniform(c.lower+.1,c.upper-.1);T,J=c.evaluate(q);numeric=np.zeros_like(J);h=1e-6
                for j in range(7):
                    a=q.copy();b=q.copy();a[j]+=h;b[j]-=h;A=c.fk(a);B=c.fk(b)
                    numeric[:3,j]=(A[:3,3]-B[:3,3])/(2*h)
                    numeric[3:,j]=Rotation.from_matrix(A[:3,:3]@B[:3,:3].T).as_rotvec()/(2*h)
                np.testing.assert_allclose(J,numeric,atol=1e-7)

    def test_known_reachable_local_goals_converge_without_limit_violations(self):
        rng=np.random.default_rng(7)
        for arm in ("left","right"):
            c=self.chain(arm);solver=BoundedIK(c,IKOptions(time_budget_s=2))
            for _ in range(5):
                seed=rng.uniform(c.lower+.25,c.upper-.25);goal=seed+rng.uniform(-.08,.08,7)
                result=solver.solve(c.fk(goal),seed,frame="world_root")
                self.assertTrue(result["success"], result)
                q=np.array(result["candidate"])
                self.assertTrue(np.all(q>=c.lower+.015-1e-12));self.assertTrue(np.all(q<=c.upper-.015+1e-12))
                self.assertTrue(np.all(abs(q-seed)<=.35+1e-12))
                self.assertTrue(all(x["min_hard_limit_margin"]>=.015-1e-12 for x in result["trace"]))
                self.assertFalse(result["execution_authorized"]);self.assertFalse(result["collision_checked"])

    def test_left_elbow_uses_the_actual_negative_limit_interval(self):
        c=self.chain();i=c.names.index("left_elbow_pitch")
        self.assertEqual(c.upper[i],0)
        seed=(c.lower+c.upper)/2;seed[i]=.1
        r=BoundedIK(c).solve(c.fk(seed),seed,frame="world_root")
        self.assertEqual(r["status"],"SEED_OUTSIDE_LIMITS");self.assertIsNone(r["candidate"])

    def test_far_target_fails_without_an_executable_candidate(self):
        c=self.chain();seed=(c.lower+c.upper)/2;target=c.fk(seed);target[:3,3]+=[4,4,4]
        r=BoundedIK(c,IKOptions(time_budget_s=1)).solve(target,seed,frame="world_root")
        self.assertFalse(r["success"]);self.assertIsNone(r["candidate"])
        q=np.array(r["best_candidate_analysis_only"])
        self.assertTrue(np.all(q>=c.lower));self.assertTrue(np.all(q<=c.upper))

    def test_zero_orientation_error_is_finite(self):
        c=self.chain();seed=(c.lower+c.upper)/2;r=BoundedIK(c).solve(c.fk(seed),seed,frame="world_root")
        self.assertTrue(r["success"]);self.assertEqual(r["iterations"],0)

    def test_pi_rotation_does_not_produce_nan(self):
        c=self.chain();seed=(c.lower+c.upper)/2;T=c.fk(seed)
        T[:3,:3]=Rotation.from_rotvec([math.pi,0,0]).as_matrix()@T[:3,:3]
        r=BoundedIK(c,IKOptions(time_budget_s=1)).solve(T,seed,frame="world_root")
        self.assertTrue(math.isfinite(r["orientation_error_rad"]))

    def test_wrong_frame_and_nonfinite_inputs_rejected(self):
        c=self.chain();q=(c.lower+c.upper)/2;s=BoundedIK(c);T=c.fk(q)
        with self.assertRaises(ValueError):s.solve(T,q,frame="camera_optical")
        for value in (float("nan"),float("inf")):
            bad=T.copy();bad[0,3]=value
            with self.assertRaises(ValueError):s.solve(bad,q,frame="world_root")
        bad=T.copy();bad[0,0]=3
        with self.assertRaises(ValueError):s.solve(bad,q,frame="world_root")

    def test_effective_limits_cannot_be_widened(self):
        with self.assertRaises(ValueError):
            URDFChain.from_file(MODEL,"world_root","left_gripper_tip_middle_link",effective_limits={"left_elbow_pitch":[-3,1]})
        c=URDFChain.from_file(MODEL,"world_root","left_gripper_tip_middle_link",effective_limits={"left_elbow_pitch":[-2,-.1]})
        self.assertEqual(c.upper[c.names.index("left_elbow_pitch")],-.1)

    def test_invalid_solver_options_rejected(self):
        for kwargs in ({"time_budget_s":float("nan")},{"max_iterations":False},{"joint_margin":-1}):
            with self.assertRaises(ValueError):IKOptions(**kwargs)

    def test_timeout_never_claims_convergence(self):
        c=self.chain();q=(c.lower+c.upper)/2;T=c.fk(q)
        r=BoundedIK(c,IKOptions(time_budget_s=1e-12)).solve(T,q,frame="world_root")
        self.assertEqual(r["status"],"TIME_BUDGET");self.assertIsNone(r["candidate"])

    def test_boolean_angles_rejected(self):
        c=self.chain();q=((c.lower+c.upper)/2).tolist();q[0]=True
        with self.assertRaises(ValueError):c.fk(q)

    def test_full_jacobian_diagnostic_has_explicit_order_and_model_hash(self):
        c=self.chain();d=c.diagnose((c.lower+c.upper)/2)
        self.assertEqual(np.shape(d["jacobian_linear_then_angular"]),(6,7))
        self.assertEqual(d["joint_names"],c.names)
        self.assertEqual(len(d["normalized_urdf_sha256"]),64)
        self.assertTrue(d["seed_inside_hard_limits"])
