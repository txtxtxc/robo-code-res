---
name: prime-lite-home
description: Prime Lite 回准备位动作流程：确认空载后，按单段关节插值逐臂把手臂从当前位姿移到已验证的 demo 准备位（tip z≈0.55 m），校验关节误差后保持 armed。用于临时让开工作区、会话中复位、给相机/人员让位；不做 HANG 收工（走 prime-lite-park-stow），不负责抓放。
when_to_use: 回准备位、回 demo、手臂让开、让出工作区、复位手臂、home、把手臂收起来一点、prime-lite 回位
---

# Prime Lite 回准备位（current → demo）

## 0. 前提与边界

- **只做关节空间单段运动**，逐臂执行（默认先左后右），另一臂保持测得位姿。
- **爪中必须无物**。持瓶 → 先 `prime-lite-place-bottle`；持物回位不在本 skill 范围。
- 目标是 demo 准备位（tip z≈0.55 m，桌面上方）；**不下到 HANG**——需要完整收工/停放走 `prime-lite-park-stow`。
- demo 数值来自 la 已上机验证的 `stack.py`（该值与 HANG 之间是已验证的收尾路径，最低指尖 z≈0.437 m，离桌约 14 mm）。
- 结束状态：停在 demo、保持 `armed=true`；不调用 `hold()`/`disarm()`/`stop()`。

## 1. 闸门（任一不过：停）

| 闸门 | 检查 | 通过条件 |
|---|---|---|
| G1 空载 | `open_gripper` 后 `get_gripper_state` + 腕图/头图 | 两臂 `opening_m ≥ 0.045`、`gap_m ≥ 0.090`；图中指间无物 |
| G2 运动链 | `get_status` | `downstream.state` 非 `FAULT`；`authorized=true`；`should_hold=false`；`active_source=lite_move_controller`；bridge mode 含 `TRACKING` |
| G3 反馈 | `get_joint_state` / `get_gripper_state` | 16 关节、`age_s<0.2`；`opening_m/gap_m` 非空；phase 非 `stale_feedback`/`no_feedback` |
| G4 无在途 | `get_status` | `plan=null`；夹爪 `phase` 非 `moving` |
| G5 现场 | 操作员确认 | 两臂扫描路径与桌面上方无障碍、无人进入范围 |
| G6 姿态 | `get_joint_state` / `get_status` | 关节值有限；`limit_clamped` 无增长 |
| G7 使能 | `get_status` | `armed=true`；未使能则操作员确认后 `arm(confirm=true)` 再复检 |

## 2. 目标关节（7 维顺序：shoulder_pitch, shoulder_roll, shoulder_yaw, elbow_pitch, wrist_yaw, wrist_roll, wrist_pitch；rad）

| 臂 | demo |
|---|---|
| left | `0.4415, -1.0514, 0.0925, -1.8148, 0.4634, 0.1796, -0.0219` |
| right | `0.441502, 1.051438, -0.092537, 1.814817, -0.463449, -0.179566, 0.021857` |

- 绑定当前 URDF/标定；la 改 demo 或重标定后必须同步。
- 若当前位姿不在 HANG/低位附近（如高位或侧向伸臂），关节插值到 demo 的扫掠范围不受本 skill 保证——G5 必须按实际路径确认，必要时先由操作员手动摆回低位。

## 3. 执行序列

### P0 只读确认
`get_status` → `get_joint_state` → `get_gripper_state` → `get_ee_state`（两臂）→ 腕图/头图。向操作员报告：将依次动哪两条臂、各段初始误差与预计用时、路径低点。

### P1 开爪 + 空载确认
`open_gripper("left")`、`open_gripper("right")`，轮询至 `phase=done`（0.2 s，8 s 超时）；确认 `opening_m ≥ 0.045`、`gap_m ≥ 0.090`、图中无物。

### P2 左臂回 demo
1. 读左臂当前 7 关节 `q_cur`，算到 demo 最大关节差 `d`；`d ≤ 0.05` 跳过。
2. `move_joints_linear(named={左臂 7 关节: demo}, speed_scale=0.2)`；右臂自动保持。
3. 0.5 s 轮询 `get_joint_state`：误差 ≤0.03 rad 完成；超时 `max(60, d/0.05 + 15)` s；5 s 内误差下降 <0.01 rad → `hold()` 回报。
4. 左臂到位（≤0.03 rad）才做右臂；否则停，不继续。

### P3 右臂回 demo
同 P2，只传右臂 7 关节；左臂保持。

### P4 终检
1. `get_joint_state`：两臂相对 demo 最大误差 ≤0.03 rad。
2. `get_ee_state`：两 tip z 在 0.50–0.60 m 量级、速度≈0。
3. `get_status`：非 FAULT、`limit_clamped` 未增长；头图确认两臂位于桌面上方、无遮挡。

### P5 结束状态
保持 `armed=true`、停在 demo；不调用 hold/disarm/stop。报告 `home_holding_demo`。

## 4. 失败与回退

| 情况 | 处理 |
|---|---|
| 爪中有物 / gap < 0.085 | 停；先 place 或人工移除 |
| 关节停滞（5 s 无进展） | `hold()`，回报；不重发目标 |
| 误差 >0.03 rad 不收敛 | 停在该段，回报；操作员确认后整段重试一次 |
| 限幅/饱和、失鲜、非 TRACKING | `hold()`，回报；恢复后从 P0 重走 |
| 他源/teleop 抢权 | 停，不抢权 |
| 现场有人/障碍 | 立即 `hold()` |
| 一臂完成、另一臂失败 | 停；保持现状回报，不自行回退已完成的臂 |

## 5. 安全红线

- 不持物回位；不双臂同时动；不把本 skill 当收工（HANG 走 park-stow）。
- 不修改 demo 值或运动参数/限位。
- `hold()` 只暂停，断电才是急停；`disarm()` 不是卸力。
- 关节通道无碰撞推理；当前位姿离 demo 较远时，G5 按实际扫掠范围确认。
- **未热测前不得声称可用**；首飞必须低速、操作员在旁。

## 6. 报告模板

```
动作：回准备位（current → demo）
结果：成功 / 失败（阶段 P_）
空载：open gap L=__ R=__ m   腕图/头图空载=是/否
左臂：初始误差 __ rad → demo 误差 __ rad   用时 __ s
右臂：初始误差 __ rad → demo 误差 __ rad   用时 __ s
终检：tip z L=__ R=__ m
结束状态：armed=__  桥 __  未调用 hold/disarm/stop
未验证：真机端到端热测、现场路径净空
异常与建议：__
```
