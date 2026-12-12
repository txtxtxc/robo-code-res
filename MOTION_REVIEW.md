# Prime Lite 双臂 · 运动控制代码评审包（2026-12-12）

给自己在真机上写的运动控制代码 + 所依赖的执行层/动作 SOP，收成一个自洽目录，供静态评审。
包内 **不含** 任何现场端点、令牌、标定数据、相机/深度原始帧、厂商 `lite_ws` 源码（运控层是编译好的 `.so`，不可读，只能按实测行为描述）。

## 1. 运行环境

| 项 | 值 |
|---|---|
| OS / ROS | Ubuntu 24.04，ROS 2 Jazzy |
| 工作区 | `/home/txc/lite-community/lite_ws`（`tools/env.sh` 里 source） |
| **`ROS_DOMAIN_ID=11`** | 每个 shell 都必须设，否则看不到节点（踩过：`Node not found`） |
| 现场相机 | 头 = RealSense D435i（`/camera/camera/...`，`align_depth` 开）；腕 = 两路 `usb_cam`（无深度） |
| 运控层 | `lite_move_controller`（下称 Move）+ `lite_bridge`（下称桥）+ `lite_driver` → can0/can1 |

## 2. 通道契约（实测确认，非文档抄录）

- 关节目标：话题 `/lite_move_controller/joint_target`，消息 `move_msgs/msg/MoveTargetArray`。
  每个 `MoveTarget`：`target_type = TARGET_JOINTS(1)`、`arm ∈ {left,right}`、`frame_id='world_root'`、
  `joint_positions[7]` 顺序**必须**等于 Move 参数里的 `joints_left` / `joints_right`（即
  shoulder_pitch, shoulder_roll, shoulder_yaw, elbow_pitch, wrist_yaw, wrist_roll, wrist_pitch）、
  `params_valid=false`（用启动参数里的刚度/阻尼）、`wrench_feedforward` 留空、`sequence` 递增、
  `gripper` 字段已废弃并被运控层忽略（位姿与关节目标里都是）。
- 位姿目标：`/lite_move_controller/task_target`（`tf2_msgs/TFMessage`）→ `task_target_adapter` →
  `/lite_move_controller/_internal/task_target` → `lite_ik_node`（pick_ik）→ `joint_target`。
  常规情况下 `joint_target` 的唯一发布者是 `lite_ik_node`；直投 `joint_target` 就是绕开 IK。
- 夹爪：`/lite_move_controller/gripper_command`，单指行程 `travel 0.047 m`，`gap = 2 × opening`。
- 状态：`/lite_move_controller/status`（`move_msgs/MoveStatus`：`state`、`state_name`、`bridge_authorized`），
  `/joint_states`（16 关节：14 运动 + 2 夹爪，含 `effort`）。
- 电机使能是**独立一层**：`/Lite{Left,Right}Arm/set_enabled`（`std_srvs/SetBool`）。
- 关键参数（`config/lmc_state600.yaml`，除 `state_timeout_ms` / `bridge_status_timeout_ms` 被抬到 600 之外都是官方值）：
  `control_rate_hz 100`、`ik_rate_hz 25`、`dwell_rate_hz 20`、`target_timeout_ms 200`、
  `max_joint_step_rad 0.05`、`joint_speed_rad_s 1.2`、`hold_resync_deviation_rad 0.15`、
  `default_stiffness 20 / default_damping 1`（MIT）、`auto_enable false`。

## 3. 三条必须记住的判据（每条都对应一次真实事故）

1. **桥/Move 全绿 ≠ 电机上力。** 断电复位后 Move 会报 `state=RUNNING`、`bridge_authorized=true`、100 Hz 连发，
   但 16 关节 `effort` 全 0，关节纹丝不动。唯一判据是 `effort` 非零或官方 `motor_monitor.py` 的总力矩。
   见 `evidence/qoder_repower_fault.json`、`evidence/qoder_motor_enable_diagnosis.json`。
2. **不跟就重锚，故障被掩盖。** 目标不跟随时 Move 打 `WARN 保持基准偏离实测 0.200 rad > 0.150 rad → 按步长限幅重锚实测`，
   把保持基准改写成实测位——既不报错也不动，看起来像指令被丢弃。
3. **软限位是绝对值。** `shoulder_pitch ∈ [-3.141593, 0.785398]`，上界恰好 45°。按“相对 +45°”算目标必然越界，
   直接进 FAULT。见 `evidence/qoder_raise45_fault.json`。

状态机：`STANDBY(2)` 保持待命 → `RUNNING(5)` → `DWELL(7)` 目标超时降到 20 Hz 低频保持 → `FAULT(8)`。

## 4. 目录

| 目录 | 内容 |
|---|---|
| `scripts/` | 真机上写的运动控制与诊断脚本（核心是 `qoder_raise45.py`、`qoder_fk.py`、`qoder_qsnap.py`、`qoder_move_tick_watch.py`、`qoder_ik_load.py`、`qoder_grip_probe.py`、`qoder_sched_probe.py`、`qoder_stamp_log.py`、`qoder_probe.py`、`qoder_cam.py`），`*.sh` 是栈起停/腕相机守护 |
| `execution/` | la 侧执行层（`coordinated_motion.py`、`executor.py`、`probe.py`、`health.py`、`coordinates.py`、`skills.py`、`selfcheck.py`、`drivers/`、`examples/`），是我调用的接口定义来源 |
| `runtime/` | 更早的真机最小动作脚本（`motion/min_move.py`、`motion/diag_probe.py`）与热测试 |
| `infrastructure/` | `mcp_gateway.py`、`robot_link.py`：MCP 客户端与机器人链路 |
| `skills/` | 7 个 `prime-lite-*` 动作 SOP（抓取/放置/回位/停放/挥手/点头/体检）——**动作设计的真实定义在这里** |
| `evidence/` | 故障窗口与实测快照 JSON，用来核对第 3 节三条判据 |
| `MANIFEST.json` | 每个文件的来源路径、字节数、sha256 前缀、脱敏次数 |

## 5. 请重点找这些错误

1. `scripts/qoder_raise45.py`：
   - `PITCH_LIMIT/MARGIN` 只护 `shoulder_pitch`，其余 6 个关节保持“实测值”下发，**没有任何限位核对**；
   - `absolute` 模式下若起点已接近限位，`d_arm=0` 仍会以 50 Hz 空发满全程；
   - 主循环 `while True` 的退出条件是 `t > dur + 4.0`，即到位后还要再发 4 s 保持帧，与 Move 的 `target_timeout_ms=200` 语义是否冲突；
   - 失鲜阈值自己写成 `0.30 s`，比运控层的 `state_timeout_ms=200 ms`（官方）更宽，脚本会**晚于**运控层发现掉线；
   - `mt.timeout_ms` / `sequence` 回绕与 `header.stamp`（用节点时钟）没有和单位对齐的验证。
2. `scripts/qoder_cam.py`：把静态 TF `world_root → head_camera_link` 的名义矩阵**当成** RealSense
   `camera_color_optical_frame` 的外参使用；两棵 TF 树实际未连通（`tf2_echo` 直接报 unconnected trees），
   该假设只靠“地面拟合到 z≈0.01、法线≈(0,0,1)”间接验证，`plane()` 的 ROI 会把地面和台面混在一起（已实际踩到）。
3. 订阅/发布 QoS：脚本用 `RELIABLE` 发 `joint_target`、`BEST_EFFORT` 订 `/joint_states`，与厂商节点实际
   提供的 QoS 是否一致未逐项核对（`camera_info` 就因 `TRANSIENT_LOCAL` 订 `VOLATILE` 而一条都收不到）。
4. 双臂共用一个 `MoveTargetArray` 且 `sequence` 同值递增，是否存在单臂掉帧被另一臂掩盖的情况。
5. 安全兜底不完整：只在 `state==8` 时停发，没有对 `SAFE_HOLD`/降级（level=2 来源 `lite_driver/canX`）、
   桥仲裁 `active_source` 变化、`limit_clamped` 增长做停发判断。
6. `skills/*/SKILL.md` 的判据与脚本实现是否一致（例如抓取 SOP 的 `contact_gap ∈ [0.056,0.072]` 与
   `motion_server.yaml` 的 `gripper_held_min_m / preload` 口径）。

## 6. 复现

```bash
# 前置：每个 shell 都要
source /opt/ros/jazzy/setup.bash && source /home/txc/lite-community/lite_ws/install/setup.bash
export ROS_DOMAIN_ID=11

# 关节快照（16 关节位置 + effort）
python3 scripts/qoder_qsnap.py tag

# 抬臂：相对角度 / 绝对角度（绝对模式按软限位留 0.03 rad 余量）
python3 scripts/qoder_raise45.py 41 6 abs

# 官方 20 s 左圆右方 demo（干净栈、期间不叠加其它 ROS 活动）
bash scripts/show_circle.sh
```

## 7. 已验证 / 未验证

- 已验证：官方 20 s demo 全程 `RUNNING`、100 Hz（累计 7160→8660 帧）、真实关节位移、无 FAULT；
  抬臂 41° 与落臂 33° 双臂跟随误差 ≤0.008 rad；断电复位后按 `clear_fault → enable → 逐臂 set_enabled` 一次恢复。
- 未验证：真机抓取闭环（无深度时未定位成功，已停）；`side-grasp + 压紧 + 举 5 cm` 全流程；
  长时间（>1 min）连续保持的热稳定性；腕相机守护脚本在 USB 抖动下的实际收敛时间。
