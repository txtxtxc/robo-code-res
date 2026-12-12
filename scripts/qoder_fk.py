"""对给定 joint_states 快照做 FK，输出两臂 gripper tip 在 world_root 下的位置。
用法: python3 qoder_fk.py <snapshot.json>
"""
import json
import sys

import pinocchio as pin

URDF = '/home/txc/lite-community/lite_ws/install/lite_ik_node/share/lite_ik_node/config/model/lite_000_asm.urdf'
TIPS = ['left_gripper_tip_middle_link', 'right_gripper_tip_middle_link']

model, _, _ = pin.buildModelsFromUrdf(URDF)
data = model.createData()
snap = json.load(open(sys.argv[1]))
pos = snap['pos']
q = pin.neutral(model)
for name in pos:
    if name in model.names:
        jid = model.getJointId(name)
        jnt = model.joints[jid]
        if jnt.nq == 1:
            q[jnt.idx_q] = pos[name]
pin.forwardKinematics(model, data, q)
pin.updateFramePlacements(model, data)
out = {}
for t in TIPS:
    fid = model.getFrameId(t)
    p = data.oMf[fid].translation
    out[t] = [round(float(x), 4) for x in p]
print(json.dumps({'tag': snap['tag'], 'tip': out}, ensure_ascii=False))
