---
name: prime-lite-park-stow
description: Prime Lite 会话收工/停放流程：确认空载后，按已验证的"当前位姿→demo→HANG"两段式逐臂把手臂降到停放位，校验关节误差、夹爪全开与图像空载，保持 armed 由服务端持续保持，或按现场规则移交站点 down 脚本做零力收工。用于收工、停放、回 HANG、park/stow、结束会话前收臂；不负责放下手中瓶子（先走 prime-lite-place-bottle）。
when_to_use: 收工、停放手臂、回 HANG、park、stow、把手臂收起来、结束会话前归位、prime-lite 收工
---

# Prime Lite 收工停放（demo → HANG）

## 0. 前提与边界

- **爪中必须无物**。持瓶 → 先 `prime-lite-place-bottle`；不确定 → 先空载检查（第 1 节 G1），不得直接 park。
- HANG 是"两臂卸力后自然停住"的低位（tip z≈0.24 m，贴身体、在桌面/标定板禁区外）；demo 是桌面上方的准备位（tip z≈0.55 m）。
- 路径固定为 **当前 → demo → HANG**，逐臂执行。该两段式来自 la 已上机验证的收尾流程（`stack.py` 的 `_park_via_mcp`）；不要直接跳 HANG，也不要在两姿态间用笛卡尔替代——HANG↔demo 插值路径最低指尖 z≈0.437 m，离桌仅约 14 mm，属已知低点。
- 本 skill 只做运动与验证；**零力（ZERO_TORQUE）只由站点 down 脚本发**，MCP 工具集没有该接口。主责 la，txc 触发。

## 1. 闸门（任一不过：停）

| 闸门 | 检查 | 通过条件 |
|---|---|---|
| G1 空载 | `open_gripper` 后 `get_gripper_state` + 腕图/头图 | 两臂 `opening_m ≥ 0.045`、`gap_m ≥ 0.090`；图中指间无物 |
| G2 运动链 | `get_status` | `downstream.state_name=RUNNING`；`authorized=true`；`should_hold=false`；bridge mode 含 `TRACKING`；无他源/teleop 占权 |
| G3 反馈 | `get_joint_state` / `get_gripper_state` | 16 关节、`age_s<0.2`；`opening_m/gap_m` 非空；phase 非 `stale_feedback`/`no_feedback` |
| G4 无在途 | `get_status` | `plan=null`；规划进度已结束；夹爪 `phase` 非 `moving` |
| G5 现场 | 操作员确认 | 两臂扫描路径无障碍、桌面清空、无人进入范围 |
| G6 姿态 | `get_joint_state` | 关节值有限；`limit_clamped` 无明显增长；异常先查 la |
| G7 使能 | `get_status` | 已 `armed=true`；未使能则操作员确认后 `arm(confirm=true)` 再复检 |

## 2. 目标关节（顺序：shoulder_pitch, shoulder_roll, shoulder_yaw, elbow_pitch, wrist_yaw, wrist_roll, wrist_pitch；rad）

| 臂 | demo | HANG |
|---|---|---|
| left | `0.4415, -1.0514, 0.0925, -1.8148, 0.4634, 0.1796, -0.0219` | `0.000, -1.554, 0.381, -0.201, -0.560, 0.346, 0.157` |
| right | `0.441502, 1.051438, -0.092537, 1.814817, -0.463449, -0.179566, 0.021857` | `0.012, 1.514, -0.164, 0.211, -1.569, -0.138, -0.380` |

这些值绑定当前 URDF/标定。la 若改 demo/肩肘或重标定，必须重新同步并重跑 HANG↔demo 净空检查后再用。

## 3. 执行序列

### P0 只读确认
按闸门采集 `get_status` → `get_joint_state` → `get_gripper_state` → `get_ee_state`（两臂，记录 tip）→ 腕图/头图。向操作员报告：将动哪条臂、两段目标、预计用时、路径低点。

### P1 开爪 + 空载确认
1. `open_gripper("left")`、`open_gripper("right")`，各自轮询至 `phase=done`（0.2 s 间隔，超时 8 s）。
2. 确认 `opening_m ≥ 0.045`、`gap_m ≥ 0.090`；腕图/头图指间无物。任一不满足 → 停，按 G1 处理，不 park。

### P2 左臂 park（逐臂，另一臂保持在当前测得位置）
1. 读当前左臂关节 `q_cur`，算到 demo 的最大关节差 `d_demo`；`d_demo ≤ 0.05` 可跳过该段。
2. `move_joints_linear(named={left_shoulder_pitch:…, left_shoulder_roll:…, left_shoulder_yaw:…, left_elbow_pitch:…, left_wrist_yaw:…, left_wrist_roll:…, left_wrist_pitch:…}, speed_scale=0.2)`；只传左臂 7 个关节，其它维度自动取测得值。
3. 每 0.5 s `get_joint_state` 轮询：到 demo 的误差 ≤0.03 rad 即完成；超时取 `max(60, d_demo/0.05 + 15)` s。5 s 内误差下降 <0.01 rad → `hold()` 并回报。
4. demo 到位后，用同样方法到 HANG（`speed_scale=0.15`，超时 `max(60, d_hang/0.05 + 15)` s）。
5. 左臂 HANG 误差 ≤0.05 rad 才算停好；否则停，不继续右臂。

### P3 右臂 park
同 P2，只传右臂 7 个关节；左臂维度自动保持测得值。

### P4 终检
1. `get_joint_state`：两臂相对 HANG 最大误差 ≤0.05 rad。
2. `get_ee_state`：两 tip z 在 0.20–0.30 m 量级且稳定（HANG 设计 tip z≈0.24 m）。
3. `get_gripper_state`：`gap_m ≥ 0.090`（仍全开），phase `done`。
4. 头图确认两臂在低位、无遮挡；腕图确认空爪。

### P5 结束状态（按现场规则三选一）
- **默认（只结束动作）**：保持 `armed=true`，不调用 `hold()`/`disarm()`/`stop()`；服务端持续保持 HANG。报告 `parked_holding`。
- **断开 MCP 控制**：仅在现场作业书要求时，按 la 的流程执行；不得用 `disarm()` 冒充卸力。
- **零力收工**：移交站点 down 脚本（`stack.down()` 或 `grasp_home(hang=true)`）发 ZERO_TORQUE，需操作员确认；验收看 bridge `mode_name=ZERO_TORQUE`。本 skill 只保证移交前已停在 HANG。

## 4. 失败与回退

| 情况 | 处理 |
|---|---|
| 爪中有物 / gap < 0.085 | 停；先 place 或人工移除，不 park |
| 关节停滞（5 s 误差无下降） | `hold()`，回报；不反复重发目标 |
| 误差 >0.05 rad 不收敛 | 停在该段，回报；允许操作员确认后整段重试一次，不拆段硬凑 |
| 限幅/饱和、反馈失鲜、非 RUNNING | `hold()`，回报；恢复后从 P0 重走 |
| 他源/teleop 抢权 | 停，不抢权；由操作员交还控制权后从 P0 重走 |
| 规划在途 | 等 `plan=null`；不打断在途规划 |
| 路径/桌面干涉风险 | 立即 `hold()`；不得自行绕行或换笛卡尔路径 |

## 5. 安全红线

- 不持瓶 park；不双臂同时运动；不修改 HANG/demo 值或运动参数/限位。
- `hold()` 只暂停，`stop()` 不是急停，`disarm()` 不是卸力；断电才是急停。
- 不把"关节到位"当成"已零力"；不声称 `unloaded_verified`，除非有 gap + 图像证据且站点流程确认。
- HANG 与 demo 之间是已知低点路径（最低指尖 z≈0.437 m），现场必须清空该区域。

## 6. 报告模板

```
动作：收工停放（demo → HANG）
结果：成功 / 失败（阶段 P_）
空载：open gap L=__ R=__ m   腕图/头图空载=是/否
左臂：demo 误差 __ rad → HANG 误差 __ rad   用时 __ s
右臂：demo 误差 __ rad → HANG 误差 __ rad   用时 __ s
终检：tip z L=__ R=__ m   gap L/R=__ m
结束状态：armed=__  桥 __  未调用 hold/disarm/stop
零力：未执行 / 站点 down 已执行（mode_name=ZERO_TORQUE）
未验证：真机端到端热测、现场路径净空
异常与建议：__
```
