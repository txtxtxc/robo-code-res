---
name: prime-lite-wave
description: Prime Lite 单臂挥手示意动作流程：空载确认后，先把指定臂移到已验证的 demo 准备位（tip z≈0.55 m），在腕关节上做小幅往复摆动 3 次，最后回到 demo 保持 armed。用于打招呼、挥手示意、wave、问候访客；不持物、不双臂同时动、不负责抓取或收工（收工走 prime-lite-park-stow）。
when_to_use: 挥手、打招呼、示意、问好、wave、挥一下手、问候访客、展示动作、prime-lite 挥手
---

# Prime Lite 挥手示意（demo 位小幅腕摆）

## 0. 前提与边界

- **只做单臂**（默认 `left`），另一臂保持当前位姿不动；双臂不在同批次运动。
- **爪中必须无物**。持瓶 → 先 `prime-lite-place-bottle`；不确定 → 按 G1 空载检查，不过就不挥。
- 摆动只在 **demo 准备位**上进行，只允许动远端腕关节（`wrist_roll` 默认 / `wrist_yaw`），禁止在肩/肘大幅摆动。
- 结束状态：停在 demo、保持 `armed=true`；不调用 `hold()`/`disarm()`/`stop()`。要收工另走 `prime-lite-park-stow`。
- demo/HANG 数值来自 la 已上机验证的 `stack.py`；**摆动参数（振幅/次数）是提案值，尚未真机热测**，第一次上机必须先低速单周期试摆。

## 1. 闸门（任一不过：停）

| 闸门 | 检查 | 通过条件 |
|---|---|---|
| G1 空载 | `open_gripper` 后 `get_gripper_state` + 腕图/头图 | 两臂 `opening_m ≥ 0.045`、`gap_m ≥ 0.090`；图中指间无物 |
| G2 运动链 | `get_status` | `downstream.state` 非 `FAULT`；`authorized=true`；`should_hold=false`；`active_source=lite_move_controller`；bridge mode 含 `TRACKING` |
| G3 反馈 | `get_joint_state` / `get_gripper_state` | 16 关节、`age_s<0.2`；`opening_m/gap_m` 非空；phase 非 `stale_feedback`/`no_feedback` |
| G4 无在途 | `get_status` | `plan=null`；夹爪 `phase` 非 `moving` |
| G5 现场 | 操作员确认 | 挥手臂的 demo 位与摆动范围无障碍、桌面清空、无人进入范围 |
| G6 姿态 | `get_joint_state` / `get_status` | 关节值有限；`limit_clamped` 无增长；异常先查 la |
| G7 使能 | `get_status` | `armed=true`；未使能则操作员确认后 `arm(confirm=true)` 再复检 |

## 2. 目标关节（7 维顺序：shoulder_pitch, shoulder_roll, shoulder_yaw, elbow_pitch, wrist_yaw, wrist_roll, wrist_pitch；rad）

demo（两臂）：

| 臂 | demo |
|---|---|
| left | `0.4415, -1.0514, 0.0925, -1.8148, 0.4634, 0.1796, -0.0219` |
| right | `0.441502, 1.051438, -0.092537, 1.814817, -0.463449, -0.179566, 0.021857` |

- 这些值绑定当前 URDF/标定；la 改 demo 或重标定后必须同步再演练。
- HANG→demo 是已验证的收尾路径（最低指尖 z≈0.437 m，离桌约 14 mm）；挥手只取 **HANG/低位 → demo** 这一段，到达后不再做大关节运动。

## 3. 摆动参数（提案值，首次上机先单周期试摆）

| 参数 | 默认 | 允许范围 |
|---|---|---|
| 挥手臂 | `left` | `left` / `right` |
| 摆动关节 | `wrist_roll` | `wrist_roll` / `wrist_yaw` |
| 振幅 | 0.18 rad | 0.10–0.25 rad |
| 次数 | 3 | 1–5 |
| 速度 | `speed_scale=0.2`（每半周期 `duration_s=1.0` 作最小时长） | 0.15–0.3 |

## 4. 执行序列

### P0 只读确认
按闸门采集 `get_status` → `get_joint_state` → `get_gripper_state` → `get_ee_state`（两臂记 tip）→ 腕图/头图。向操作员报告：挥哪条臂、当前位姿距 demo 多远、摆动关节/振幅/次数、预计用时、路径低点。

### P1 开爪 + 空载确认
1. `open_gripper("left")`、`open_gripper("right")`，轮询至 `phase=done`（0.2 s 间隔，超时 8 s）。
2. 确认 `opening_m ≥ 0.045`、`gap_m ≥ 0.090`，腕图/头图指间无物；否则停，不挥手。

### P2 移往 demo（只动挥手臂）
1. 读挥手臂当前 7 关节 `q_cur`，算到 demo 的最大关节差 `d`；`d ≤ 0.05` 直接跳 P3。
2. `move_joints_linear(named={该臂 7 个关节: demo 值}, speed_scale=0.2)`；只传该臂 7 维，另一臂自动取测得值保持。
3. 每 0.5 s `get_joint_state` 轮询：到 demo 最大误差 ≤0.03 rad 即完成；超时 `max(60, d/0.05 + 15)` s。5 s 内误差下降 <0.01 rad → `hold()` 并回报。

### P3 挥手（逐半周期）
1. 记 `demo_q`（P2 实测到位值）；基准摆动关节 `j`，振幅 `a`，次数 `n`。
2. 第 k 个半周期目标 = `demo_q`，`j` 分量 = demo 值 ± a（奇偶交替）；`move_joints_linear(named={该臂 7 关节: 目标}, speed_scale=0.2, duration_s=1.0)`。
3. 每段 `get_joint_state` 等摆动关节误差 ≤0.05 rad（每段超时 4 s）；停滞（5 s 内误差不降）→ `hold()`，回报失败。
4. 全部半周期后回到 `demo_q` 精确值，终端误差 ≤0.03 rad。

### P4 终检
1. `get_joint_state`：挥手臂相对 demo 最大误差 ≤0.03 rad；另一臂相对 P0 基线漂移 ≤0.01 rad。
2. `get_ee_state`：挥手臂 tip z 在 0.50–0.60 m 量级、速度≈0。
3. 头图确认手臂已停稳；`get_status` 确认无 FAULT、`limit_clamped` 未增长。

### P5 结束状态
- 保持 `armed=true`，停在 demo；不调用 `hold()`/`disarm()`/`stop()`。报告 `waved_holding_demo`。

## 5. 失败与回退

| 情况 | 处理 |
|---|---|
| 爪中有物 / gap < 0.085 | 停；先 place 或人工移除，不挥手 |
| 关节停滞（5 s 误差无下降） | `hold()`，回报；不反复重发目标 |
| 到 demo 误差 >0.03 rad 不收敛 | 停在该段，回报；允许操作员确认后整段重试一次 |
| 限幅/饱和、反馈失鲜、非 TRACKING | `hold()`，回报；恢复后从 P0 重走 |
| 他源/teleop 抢权 | 停，不抢权；操作员交还控制权后从 P0 重走 |
| 现场有人/障碍进入范围 | 立即 `hold()`；清除后从 P0 重走 |
| 摆动中出现异常声响/抖动 | `hold()`，回报，不再继续摆动 |

## 6. 安全红线

- 不持物挥手；不双臂同时动；不在肩/肘大关节上做"挥手"。
- 不修改 demo 值、振幅上限或运动参数/限位。
- `hold()` 只暂停，`stop()` 不是急停，`disarm()` 不是卸力；断电才是急停。
- 关节通道无碰撞推理，G5 现场确认不可省。
- **未热测前不得声称挥手已可用**；首次上机必须单周期、低速、操作员站旁。

## 7. 报告模板

```
动作：挥手示意（wave）
结果：成功 / 失败（阶段 P_）
挥手臂：left/right   空载：open gap L=__ R=__ m   腕图/头图空载=是/否
到 demo：初始误差 __ rad → 终点误差 __ rad   用时 __ s
摆动：关节=__  振幅=__ rad  次数=__  每段耗时≈__ s
终检：demo 误差 __ rad  另一臂漂移 __ rad  tip z=__ m
结束状态：armed=__  桥 __  未调用 hold/disarm/stop
未验证：真机端到端热测、摆动幅度观感、现场路径净空
异常与建议：__
```
