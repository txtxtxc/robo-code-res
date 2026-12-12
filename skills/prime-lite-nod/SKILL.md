---
name: prime-lite-nod
description: Prime Lite 单臂点头/致意动作流程：空载确认后把指定臂移到已验证的 demo 准备位（tip z≈0.55 m），在腕俯仰关节上做小幅下-上点头 2 次，最后回到 demo 保持 armed。用于点头致意、确认、nod；不持物、不双臂同时动、不负责抓取或收工（收工走 prime-lite-park-stow）。
when_to_use: 点头、点头致意、致意、确认示意、nod、点个头、prime-lite 点头
---

# Prime Lite 点头致意（demo 位小幅腕俯仰）

## 0. 前提与边界

- **只做单臂**（默认 `left`），另一臂保持当前位姿不动。
- **爪中必须无物**。持瓶先走 `prime-lite-place-bottle`；不确定按 G1 检查，不过就不做。
- 动作只发生在 **demo 准备位**，只动 `wrist_pitch`（点点头）或 `wrist_roll`（侧向致意），禁止肩/肘大幅度运动。
- 结束状态：停在 demo、保持 `armed=true`；不调用 `hold()`/`disarm()`/`stop()`。收工另走 `prime-lite-park-stow`。
- demo 数值来自 la 已上机验证的 `stack.py`；**点头参数是提案值，尚未真机热测**，首次上机先做 1 次低速点头。

## 1. 闸门（任一不过：停）

| 闸门 | 检查 | 通过条件 |
|---|---|---|
| G1 空载 | `open_gripper` 后 `get_gripper_state` + 腕图/头图 | 两臂 `opening_m ≥ 0.045`、`gap_m ≥ 0.090`；图中指间无物 |
| G2 运动链 | `get_status` | `downstream.state` 非 `FAULT`；`authorized=true`；`should_hold=false`；`active_source=lite_move_controller`；bridge mode 含 `TRACKING` |
| G3 反馈 | `get_joint_state` / `get_gripper_state` | 16 关节、`age_s<0.2`；`opening_m/gap_m` 非空；phase 非 `stale_feedback`/`no_feedback` |
| G4 无在途 | `get_status` | `plan=null`；夹爪 `phase` 非 `moving` |
| G5 现场 | 操作员确认 | demo 位与点头范围无障碍、桌面清空、无人进入范围 |
| G6 姿态 | `get_joint_state` / `get_status` | 关节值有限；`limit_clamped` 无增长 |
| G7 使能 | `get_status` | `armed=true`；未使能则操作员确认后 `arm(confirm=true)` 再复检 |

## 2. 目标关节（7 维顺序：shoulder_pitch, shoulder_roll, shoulder_yaw, elbow_pitch, wrist_yaw, wrist_roll, wrist_pitch；rad）

| 臂 | demo |
|---|---|
| left | `0.4415, -1.0514, 0.0925, -1.8148, 0.4634, 0.1796, -0.0219` |
| right | `0.441502, 1.051438, -0.092537, 1.814817, -0.463449, -0.179566, 0.021857` |

- 绑定当前 URDF/标定；la 改 demo 或重标定后须同步。
- 只使用 HANG/低位 → demo 的已验证路径段（最低指尖 z≈0.437 m），到达后不再做大关节运动。

## 3. 点头参数（提案值，首次上机先 1 次低速）

| 参数 | 默认 | 允许范围 |
|---|---|---|
| 点头臂 | `left` | `left` / `right` |
| 俯仰关节 | `wrist_pitch` | `wrist_pitch` / `wrist_roll` |
| 振幅 | 0.15 rad | 0.08–0.20 rad |
| 次数 | 2 | 1–4 |
| 速度 | `speed_scale=0.2`（每半段 `duration_s=1.0` 最小时长） | 0.15–0.3 |

## 4. 执行序列

### P0 只读确认
`get_status` → `get_joint_state` → `get_gripper_state` → `get_ee_state` → 腕图/头图。向操作员报告：点头臂、距 demo 多远、关节/振幅/次数、预计用时。

### P1 开爪 + 空载确认
`open_gripper("left")`、`open_gripper("right")`，轮询至 `phase=done`（0.2 s，8 s 超时）；确认 `opening_m ≥ 0.045`、`gap_m ≥ 0.090`、图中无物。

### P2 移往 demo（只动点头臂）
1. 算当前 7 关节到 demo 的最大差 `d`；`d ≤ 0.05` 跳 P3。
2. `move_joints_linear(named={该臂 7 关节: demo}, speed_scale=0.2)`；另一臂自动保持。
3. 0.5 s 轮询，误差 ≤0.03 rad 完成；超时 `max(60, d/0.05 + 15)` s；5 s 无进展 → `hold()` 回报。

### P3 点头（逐半段）
1. 记 `demo_q`；俯仰关节 `j`、振幅 `a`、次数 `n`。
2. 半段目标 = `demo_q`，`j` 分量按 下/上 交替 ± a（先下后上）；`move_joints_linear(named={7 关节: 目标}, speed_scale=0.2, duration_s=1.0)`。
3. 每段等 `j` 误差 ≤0.05 rad（4 s 超时）；停滞 → `hold()` 回报。
4. 结束回 `demo_q` 精确值，误差 ≤0.03 rad。

### P4 终检
1. `get_joint_state`：点头臂相对 demo ≤0.03 rad；另一臂漂移 ≤0.01 rad。
2. `get_ee_state`：tip z 在 0.50–0.60 m 量级、速度≈0。
3. `get_status`：非 FAULT、`limit_clamped` 未增长；头图确认停稳。

### P5 结束状态
保持 `armed=true`、停在 demo；不调用 hold/disarm/stop。报告 `nodded_holding_demo`。

## 5. 失败与回退

| 情况 | 处理 |
|---|---|
| 爪中有物 / gap < 0.085 | 停；先 place 或人工移除 |
| 关节停滞 | `hold()`，回报；不重发目标 |
| 到 demo 不收敛 | 停在该段，回报；操作员确认后整段重试一次 |
| 限幅/失鲜/非 TRACKING | `hold()`，恢复后从 P0 重走 |
| 他源/teleop 抢权 | 停，不抢权 |
| 有人/障碍进入范围 | 立即 `hold()` |
| 异常声响/抖动 | `hold()`，停止动作 |

## 6. 安全红线

- 不持物点头；不双臂同时动；不在肩/肘大关节上做点头。
- 不修改 demo 值、参数上限或限位。
- `hold()` 只暂停，断电才是急停；`disarm()` 不是卸力。
- 关节通道无碰撞推理，G5 现场确认不可省。
- **未热测前不得声称可用**；首飞必须低速单次、操作员在旁。

## 7. 报告模板

```
动作：点头致意（nod）
结果：成功 / 失败（阶段 P_）
点头臂：left/right   空载：open gap L=__ R=__ m   腕图/头图空载=是/否
到 demo：初始误差 __ rad → 终点误差 __ rad   用时 __ s
点头：关节=__  振幅=__ rad  次数=__  每段耗时≈__ s
终检：demo 误差 __ rad  另一臂漂移 __ rad  tip z=__ m
结束状态：armed=__  桥 __  未调用 hold/disarm/stop
未验证：真机端到端热测、点头幅度观感、现场路径净空
异常与建议：__
```
