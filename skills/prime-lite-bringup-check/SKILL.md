---
name: prime-lite-bringup-check
description: Prime Lite 开机后或动作前的只读体检与分级恢复流程。逐项检查 MCP 可达性、服务契约、运动链 RUNNING/授权、控制权归属、16 关节与夹爪反馈鲜活度、规划器、头/腕相机服务，给出可直接执行/需降级/阻断的结论；发现 FAULT、SAFE_HOLD、teleop 抢权、相机掉线、夹爪无反馈时给出需操作员确认的恢复步骤与复检顺序。主责 la（运动链/桥），相机判据由 ml 提供，bridge 授权口径由 txc 维护。
when_to_use: 开机体检、机器人能不能跑、抓取前检查、prime-lite 状态检查、FAULT、SAFE_HOLD、相机掉线、夹爪没反馈、运动链不 RUNNING、收工前确认
---

# Prime Lite 开机体检与分级恢复

## 0. 定位与原则

- 本 skill 是 **agent 侧 SOP**：默认全程只读，输出"能做什么/不能做什么"的结论；恢复动作单独成节，必须先取得操作员确认。
- 体检通过 ≠ 可以动：动作 skill（pick/place/park）各自的闸门仍要逐条执行。
- 站点已有 la 的栈级健康检查（`stack.health()` / `up`）；本 skill 从 MCP 与动作视角补一层，不负责拉起整套栈，也不重复它的检查。
- 归属：运动链与桥恢复归 la；相机可用性口径归 ml；bridge 授权/模式语义归 txc。MCP 工具集只有 `arm`/`disarm`/`hold`/`stop`，**没有** `clear_fault`/`enable`/`set_mode`——桥级恢复一律交由 la 的脚本，不得虚构工具。

## 1. 采集序列（固定顺序，全部只读）

1. `capabilities()`
2. `get_status()`
3. `get_joint_state()`
4. `get_gripper_state()`
5. `get_ee_state(arm="left")`、`get_ee_state(arm="right")`
6. `get_camera_image(camera="head", max_width=640)`（只验证链路，不判读内容）
7. 需要时补腕图 `wrist_left` / `wrist_right`（pick/place 前必查）

可选只读 shell 佐证：`ss -ltn | grep 8765`、`ps -eo pid,cmd | grep -E 'motion_server|lite_bringup|move_controller'`。不要重启任何进程。

## 2. 判据表（B0–B9）

| 项 | 检查点 | 通过 | 不通过归类 |
|---|---|---|---|
| B0 MCP 可达 | `capabilities` 有返回 | 返回 ok | 8765 拒连 → **阻断** |
| B1 服务契约 | `pose_frame`、`joint_dim`、`rate_hz` | `world_root`、16、≈30 | 非 world_root / 14 → **阻断**（压紧不可执行） |
| B2 运动链 | `downstream.state_name`、`authorized`、`should_hold` | `RUNNING`、`true`、`false` | `FAULT`/`SAFE_HOLD`/未授权 → **阻断** |
| B3 控制权 | `bridge_mode_name`、`downstream.active_source`、`runtime.mode_slot` | 含 `TRACKING`；来源指向本次控制源；非 `teleop` 占位 | 他源/teleop 占权、`active_source` 为空 → **阻断**（指令可能被拒） |
| B4 关节反馈 | `get_joint_state` | 16 关节齐全，`age_s < 0.2`，数值有限 | 失鲜/缺关节 → **阻断** |
| B5 夹爪反馈 | `get_gripper_state` | `opening_m`/`gap_m` 非空；`command[arm].phase` 非 `stale_feedback`/`no_feedback` | 无反馈 → **阻断**抓取；`measured_m=null` 在 idle 属正常，不算失败 |
| B6 规划器 | `planning.ready`、`last_plan_error` | ready、无错误 | 未就绪 → 全局位姿移动不可用（关节移动/停车仍可，降级） |
| B7 相机 | `capabilities.cameras` + 实拍 | 服务可用；头图可拍；腕图有发布者 | 腕图缺失 → pick/place **阻断**、停车不阻断；头图 fps < 2 或 age > 1.5 s → **降级**（视觉对准不可靠） |
| B8 姿态安全 | `stopped`、`get_ee_state` | `stopped=false`；tip 有限；两臂不在低位可疑区 | `stopped=true` → 需操作员后重新 arm；`limit_clamped` 增长 → 降级并排查 |
| B9 计数面 | `counters`（rejects/timeouts） | 不持续增长 | 拒绝/超时递增 → 降级，先查 B2/B3 |

结论分三档，报告里必须明确是哪一档：

- **可执行动作**：B0–B8 全通过（pick/place 另要求腕相机与 B6）。
- **仅可停车/关节移动**：B0–B5、B8 通过，B6/B7 降级。
- **阻断**：B2/B3/B4/B5 任一失败——只能做只读检查与现场排查。

## 3. 报告模板

```
时间/来源：__（哪次调用）
B0 MCP 可达：pass/block   证据：__
B1 契约：__（pose_frame/joint_dim/rate）
B2 运动链：__（state/authorized/should_hold/active_source）
B3 控制权：__（bridge_mode/arbiter/mode_slot）
B4 关节：__（数量/age_s）
B5 夹爪：__（left/right opening/gap/phase）
B6 规划：__（ready/last_plan_error）
B7 相机：head __ / wrist_left __ / wrist_right __（fps/age）
B8 姿态/安全：__（stopped/tip/limit_clamped）
B9 计数：__
结论：可执行动作 / 仅可停车 / 阻断
下一步：__
未验证：__
```

## 4. 恢复手册（每条都需操作员确认，一次只动一项，动完复检）

### 4.1 MCP 8765 拒连
- 只读确认：`ss -ltn | grep 8765`；`ps` 里是否有 `motion_server`。
- 恢复：仅当确认没有实例时，用已验证命令拉起（以现场脚本为准，禁止双开）：
  `ros2 launch lite_mcp_server motion_server.launch.py mcp_host:=127.0.0.1 mcp_port:=8765 pose_frame:=world_root planner:=moveit enable_moveit_planner:=true planner_autostart:=false`
- 复检：B0、B1。

### 4.2 运动链 FAULT / SAFE_HOLD / 未授权
- 先查 `/joint_states` 是否失鲜、是否有其它节点抢核、桥日志是否有 FAULT 记录。
- 恢复属于 la 侧：用站点的 `stack` 恢复/使能流程（`relax("enable")` 一类），判据是 `mode_name=TRACKING` 且 arbitration ACTIVE。MCP 没有该接口，**不得用反复 arm 硬顶**。
- 复检：B2 必须 `RUNNING + authorized=true + should_hold=false`，再走 arm 闸门。

### 4.3 控制权被他源/teleop 占用
- `runtime.mode_slot=teleop`、`active_source` 为空或指向他源时，MCP 指令可能被拒或无法授权。
- 恢复：请操作员退出 teleop/交还控制权，再复检 B2/B3。不得并行抢权。

### 4.4 相机不可用
- 头相机：查发布者与帧服务；本次实测头相机走 `/camera/camera/color/image_raw/compressed`（1280×720），低帧率（≈0.7 fps）只能算"链路可用、对准降级"。
- 腕相机：无发布者时 pick/place 直接阻断；相机栈归 ml，按其启动脚本处理，本 skill 不提供未经核实的相机 launch 命令。
- 复检：实拍一张 + `capabilities.cameras` 状态。

### 4.5 夹爪无反馈 / `opening_m=null`
- 确认 16 关节模式与关节广播器在跑；idle 时 `command.measured_m=null` 正常，看 `opening_m/gap_m`。
- 可用 `open_gripper` 作探针（空载、指间无人）；仍无反馈 → 阻断，不得抓取。

### 4.6 规划器未就绪
- 等 `planning.ready`；或按站点脚本重启 move_group。期间只允许关节通道动作（停车）与 `move_pose_linear` 小步修正，不做全局规划。

### 4.7 `stopped=true`
- 先确认现场与急停状态；操作员确认后 `arm(confirm=true)`，再复检 B2/B4。`stop()` 不是急停，断电才是。

## 5. 边界与禁止

- 恢复动作不包含修改运动参数/限位、不绕过 `arm(confirm=true)`、不双开栈、不 kill 不知名进程。
- 只读体检不得声称"可以抓/可以放"，只能说"闸门通过"。
- 报告必须列出未验证项；未做真机端到端热测就不得声称任何动作已验证。
