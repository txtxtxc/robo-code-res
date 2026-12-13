# 运动 Agent 操作顺序与验收指南

给机器人电脑上的运动 Agent 使用。请逐阶段执行、记录证据；不把整份文档拼成一条无人值守脚本。本文是操作指南，本次编写没有连接或操作机器人。

## 1. 任务、版本与当前事实

你的目标依次是：确认实际加载版本 → 建立唯一控制链 → 验证目标与反馈持续新鲜 → 单关节试动 → 单臂短路径 → 抓瓶、提起 5 cm、放回 → 接入控制面板。上一阶段未通过，不进入下一阶段。

| 内容 | 已核对的代码版本 | 实际含义 |
| --- | --- | --- |
| 控制台与听觉/视觉/执行链 | `codex/fullchain-audit-fixes`，代码提交 `e532668` | 控制台确认清单，再向主运动 HTTP 服务逐份提交 |
| 雅克比分析器 | `codex/jacobian-ik`，`4721007` | 只读分析原型，未默认替换实际 IK |
| 执行可靠性 | `codex/motion-reliability`，`499e046` | 幂等账本、唯一执行实例、未知结果隔离、全阶段静态预检 |
| 目标调度补丁 | `codex/target-stream-scheduling`，代码提交 `70c1477`，PR #16 | 发布、TF、遥测分开调度；真实发布统计；工作线程所有权 |
| 官方 session 更新参照 | `qoder_ik_speed_fix`，`fc27bb4` | 模式切换、重新 arm、实测保持帧播种与 hold 生命周期 |
| 节点补丁官方基线 | `0be6999330e383554560574daef8e5dd85d2cb24` | node/runtime 的来源，不代表现场一定是此版本 |

以上评审分支有继承关系，目标调度分支包含前述 Codex 提交；**不要把四个分支分别启动成四个运动服务，也不要重复应用同一修复**。先检查 ancestry 和文件差异。各草稿 PR 尚不能当作已合并 main 或已部署的证明。

已收到的现场汇总仍判失败：310 秒内 16 次 DWELL、1 次 FAULT；目标约 16.92 Hz、最大间隔 332.7 ms；joint_states 最大接收间隔 15.9 ms。未取得原始采样和 `motion_server_scheduled.py`，不得把这些数字写成本补丁已经复测通过。

## 2. 先统一三条规则

### 2.1 一次只允许一个任务写入方

验收期间暂停控制台的自动派发、其他成员的写入客户端、遥操、示例和旧调试脚本。相机和只读监测可以保留，仍要登记它们的负载和进程。

两种工作阶段二选一：

- **底层验收阶段**：运动 Agent 直接使用官方 MCP，团队主运动 HTTP 服务及其他写入客户端不运行。
- **项目运行阶段**：控制台 → 主运动 HTTP 服务 → 一个 RobotAdapter → 官方 MCP。运动 Agent 做监视和人工处置，不另发直接运动 MCP 指令。HTTP 需要的那个官方 motion_server 仍应运行。

两个阶段切换时先结束/处置在途任务，再移交，不边跑边接管。文件锁仅约束同机且使用共同锁路径的合作进程，不阻止另一台电脑或直接 ROS/MCP 写入。

### 2.2 分清授权所在层

| 层 | 接口或状态 | 能证明什么 |
| --- | --- | --- |
| 任务确认 | 控制台确认清单 | 用户认可物料、数量与任务版本 |
| MCP 接受运动 | `arm(confirm=true)` | MCP 会话允许下发；不等于 Move 已接管 |
| 运控接管 | `/lite_move_controller/enable` | 请求 Move 接管；必须回读实际结果 |
| 桥仲裁 | `SourceStatus.state=ACTIVE`，源为 `lite_move_controller` | 当前源的命令可被转发 |
| MIT 控制器 | `tracking_controller` 真正 active | 跟踪控制器确实运行；仍须核对源、保护状态和反馈 |
| 机械完成 | 新鲜实测达到目标 | 才能判断这段动作到位 |

不能用某层 `ok=true` 代替其他层。启动尚未接管时，不要求所有运行期条件已成立；完成 enable/arm 并建立保持流后，才用完整运行期条件验收。不要把“必须先 ACTIVE 才允许播种首帧”写成循环依赖。

### 2.3 坐标与控制器以实机回读为准

- 米、弧度、四元数 `xyzw`；笛卡尔默认 `world_root`，关节使用 ROS/URDF 坐标。
- 每次依关节名映射，不直接复用电机原始角度、数组下标、方向符号或 homing offset。官方 MCP 内部 16 维顺序与底层可能不同；未指定维度优先使用 `named` 从当前反馈补齐。
- MIT 三个控制器是 `zero_torque_controller`、`hold_controller`、`tracking_controller`。不要把 ZERO_TORQUE 叫成“只读控制器”，它仍在写 MIT 接口。MIT 与 CSP 的模式编号、行为不同，不混用。
- `hold()` 工具和底层 `hold_controller` 是不同概念。工具 hold 冻结输出并继续发送；底层安全降级可能是纯阻尼，不承诺支撑手臂。

## 3. 阶段 A：只读盘点，先确认到底运行了什么

在机器人 Ubuntu 上进行。下列路径是历史部署位置，先确认存在；团队仓库路径以现场为准。不要在原地 `reset --hard` 或覆盖未提交实验。

```bash
cd /home/txc/lite-community
source tools/env.sh
printf 'ROS_DOMAIN_ID=%s\nRMW=%s\n' "$ROS_DOMAIN_ID" "${RMW_IMPLEMENTATION:-default}"
git status --short
git rev-parse HEAD
ros2 node list
ros2 topic list -t
ros2 service list -t
ros2 pkg prefix lite_mcp_server
python3 -c 'import service_as_policy.node as n; print(n.__file__)'
```

`tools/env.sh` 可能设置 `set -u`；后续命令注意未定义变量。不要为了排障临时更改 ROS 域、RMW 或 DDS 传输，使新终端与旧进程进入不同网络环境。沿用经过确认的现场配置，并记录是否使用 `FASTDDS_BUILTIN_TRANSPORTS=UDPv4`。

必须记录：

1. 当前官方底层、Move、motion_server、规划器、团队主运动服务的 PID、父 PID、启动时刻、命令及实际解释器。
2. 正在运行的模块真实路径、Git 提交/未提交差异、配置文件路径及摘要。新 shell 的 `__file__` 只能证明该 shell 的解析路径，不能单独证明已有进程加载了它。
3. 是否有旧 motion_server、`motion_server_scheduled.py`、`min_move.py`、圆方示例、重启守护进程或其他自动写入任务。读取 PID/命令时遮蔽可能存在的命令行凭据，不上传完整环境。
4. 通过 `ros2 topic info -v /lite_move_controller/joint_target`、`ros2 node info /motion_server` 检查实际发布者。节点同名不等于进程唯一；结合 PID、DDS publisher GID 与 topic info 判断。
5. CAN 接口、相机负载和反馈现状。没有新证据时不再沿用“CAN 硬件掉线”或“SAFE_HOLD 永久自锁”的旧定性。

只读版本检查，在**团队仓库根目录**执行：

```bash
python3 scripts/check_target_stream_overlay.py \
  --package /home/txc/lite-community/lite_ws/src/lite_mcp_server
```

退出 0 仅代表源码基线匹配；退出 2 表示不匹配或缺文件，不等于硬件故障。若为现场 scheduled 实验，保留源码、diff 和日志，先审查再移植；不要改检查器让未知文件通过。

**A 通过条件**：版本与进程清楚、唯一写入方明确、没有未解释的旧实验。否则保持只读，报告阻塞项。

## 4. 阶段 B：检查消息类型，再安排源码合入

已核对的 node.py 为 task_target 与 joint_target 都创建 `move_msgs/msg/MoveTargetArray` 发布者；官方根 README 的 Move 示例则用 `task_target_format:=tf2`。这两者在 **task_target** 上不能直接互通。关节 topic 独立，不代表位姿 topic 也兼容。

先看现场参数与类型：

```bash
ros2 topic info -v /lite_move_controller/task_target
ros2 topic info -v /lite_move_controller/joint_target
ros2 param get /lite_move_controller task_target_format
```

如果节点名或参数不存在，用实际节点及 `ros2 param list` 查证，不臆造成功。两种消息类型可能出现在同名 topic 上，必须核对每个 publisher/subscriber，而不是只看 `topic type` 的一行。

- 对本补丁的 `MoveTargetArray` 发布端，采用该官方发行支持的 **legacy 接收格式**；先用 `ros2 launch lite_move_controller move_controller.launch.py --show-args` 和实际 README 核对。
- 若现场只能/必须用 TFMessage，先解决发布适配与测试，再使用位姿直通；本文不包含 TFMessage 适配补丁。
- MCP 重新 arm 会在当前模式播种保持帧；不能假设“我稍后只发关节目标，所以启动时 pose 消息不匹配没关系”。

源码合入安排：

1. 备份并记录正在用的 node/runtime/session/scheduled 实验及配置。备份留机器人本地，不上传凭据、私有运行日志。
2. 正式停旧实例后，才把补丁的 `node.py`、`runtime.py`、`target_stream.py` 合入**完整官方包**，保留已核对的 fc27bb4 session 修复。
3. 团队 `lite_ws/src/lite_mcp_server/` 是部分覆盖层，不是完整 ROS 包；不能在它里面直接 colcon build 充当完整驱动。
4. 下列构建命令留到 **C1 停旧实例并合入文件后**执行；本阶段先核对依赖与构建路径：

```bash
cd /home/txc/lite-community/lite_ws
colcon build --packages-select lite_mcp_server
source install/setup.bash
python3 -c 'import service_as_policy.node as n; print(n.__file__)'
```

5. 编译、来源检查或依赖导入失败即停止，不回退 mock 冒充真机；新进程启动后再次核对实际模块来源。

**B 通过条件**：发布/订阅类型和匹配方案已明确，源码合入方案可追溯，没有覆盖未经审查的现场实验。实际替换与构建在 C1 完成后进行。

## 5. 阶段 C：收掉旧栈，再启动唯一官方链

这是有物理影响的阶段。开始前确认当前现场人员已准备好停止措施、手臂与物品得到妥善支撑、活动区清空。之前会话的现场确认不是对任意未来时刻的状态证明。

### C1. 停旧实例

先冻结任务派发、记录在途 command_id 和状态，再按官方停止流程处置。官方脚本预览：

```bash
cd /home/txc/lite-community
./tools/safe_stop.sh --dry-run
```

正式收栈用官方 `./tools/safe_stop.sh`。它会停止 Move、桥降安全档、再优雅退出；MIT 降级/停止发目标后手臂可能下沉，不能当成主动保持。不要用 `kill -9`、脚本 `--force`、断 CAN 或反复上下电替代诊断。

另行确认团队 HTTP 服务、旧自定义 scheduled 进程及守护进程已结束；官方脚本不保证找到仓库外的自定义进程。残留线程/进程没退出就不要启动第二份，不删除锁文件绕过占用。

旧实例完整退出后，执行 B 中已审查的三文件合入与构建步骤，确认成功及模块来源，再进入 C2。若有未退出实例或未知源码差异，停在此处。

### C2. 启底层

新终端执行 `source /home/txc/lite-community/tools/env.sh`，然后：

```bash
ros2 launch lite_bringup lite_bringup.launch.py \
  use_fake_hardware:=false mode:=arms_grippers \
  can_interface_left:=can0 can_interface_right:=can1 \
  controller:=modes control_mode:=mit \
  source_names:=lite_move_controller
```

CAN 名称须与现场一致。保留实际标定文件，不用空标定或重新标定来绕过故障。

在诊断终端等待：

```bash
cd /home/txc/lite-community
source tools/env.sh
./tools/wait_stack_ready.sh --timeout 90
ros2 service call /controller_manager/list_controllers \
  controller_manager_msgs/srv/ListControllers '{}'
```

要求 MIT 三个控制器都已加载、关节反馈满足官方脚本要求。初始 `zero_torque_controller` active、另两个 inactive 可以是正常启动状态；不要求此时 tracking 已 active。不要用 `--no-state` 跳过反馈检查。

### C3. 启 Move

**以下示例仅用于 B 阶段已经确认支持 legacy 且 MCP 发布 MoveTargetArray 的组合**：

```bash
ros2 launch lite_move_controller move_controller.launch.py \
  mode:=regular joint_mode:=arms_grippers task_target_format:=legacy
```

这是针对当前 MCP 消息类型的格式选择，不是更换电机控制器。现场若采用其他已验证适配，以实际匹配配置为准；不能把本文的 legacy 与原 tf2 两套订阅同时起。

```bash
ros2 topic echo /lite_move_controller/status --once
ros2 service call /lite_bridge/get_status robstride_msgs/srv/GetBridgeStatus '{}'
```

应通过官方启动自检，并进入可接管状态，通常是 STANDBY，桥能识别/授权 `lite_move_controller`。若 FAULT，先记录 `state_detail`、桥拒绝原因与反馈年龄，停止推进；不要连发 clear_fault/enable。

### C4. 准备新的 MCP 会话，保持未 arm

只启动一个新 motion_server。先做无规划的关节基线：

```bash
ros2 launch lite_mcp_server motion_server.launch.py \
  planner:=none enable_moveit_planner:=false
```

此配置暂不提供全局规划；后面开启规划时需要一次受控重启并复验。正式项目需规划时选官方 `planner:=moveit`，不要同时再开 `planner_autostart:=true` 或第二个 move_group，也不要重复 robot_state_publisher。

MCP 默认本机 `http://127.0.0.1:8765/mcp`，使用现有受控环境中的 token，不打印或提交。连接要用 MCP 客户端，不把 MCP 当成普通 `POST /arm` REST 服务。`/arm` 是团队 HTTP 8877 的接口。

此时先调用只读工具：`capabilities`、`get_status`、`get_joint_state`、`get_ee_state`、`get_gripper_state`。确认 `target_stream` 字段存在，目标线程 alive 且无 error，尚未 arm 时发布计数不增长是允许的。

准备好 MCP 连接再进行下一阶段的 enable/arm，避免把依赖安装、模型启动与网络建连耗时插入正式接管窗口。这里是“先准备未授权服务”；不提前执行运动。

**C 通过条件**：底层、Move、新 MCP 都来自确定路径且只有一份；启动未报错；消息兼容；会话尚未被其他写入方接管。

## 6. 阶段 D：一次接管与零位移保持基线

在现场已经授权本轮试验、未发现故障的前提下：

1. 确认 16 个关节实测有限、名称齐全、年龄新鲜，TF/夹爪反馈符合此次操作需要；不要把缺失年龄当成 0。
2. 调官方 Move enable，一次：

```bash
ros2 service call /lite_move_controller/enable std_srvs/srv/Trigger '{}'
```

3. 检查返回；若失败或出现 FAULT，不继续 arm。满足接管条件后通过既有 MCP 客户端调用 `arm(confirm=true)` 一次，并马上回读。
4. fc27bb4 session 会根据当前模式的实测状态重建保持帧。确认无旧目标恢复、无非预期动作。若要进入关节基线，读取最新命名关节，用 `move_joints_linear(named=当前实测臂关节映射, speed_scale=0.1)` 建立零位移目标；其他维度从同次新鲜反馈补齐。不使用示例固定角度，不附加夹爪开合，不重复周期性提交。
5. 启动下述监测前，确认已建立 joint_target 流；将这一时点作为运行期验收起点。若启动过渡产生 DWELL/FAULT，也必须解释和处置，不能通过删日志当成通过。

运行期必须同时成立：

| 层 | 判据 |
| --- | --- |
| MCP | armed=true、stopped=false；目标 worker alive、无 error、未请求停止 |
| 实际发布 | `publish_calls_returned` 持续增加；`last_publish_age_s` 未失鲜 |
| Move | RUNNING、bridge_authorized=true；无 DWELL/FAULT/SUSPENDED |
| 桥 | ACTIVE，active_source 为 lite_move_controller，安全状态正常 |
| 控制器 | MIT 的 tracking_controller 确实 active；其余互斥控制器不同时 active |
| 机械/反馈 | 关节反馈持续新鲜，保持目标与实测接近，无持续漂移或非预期动作 |

通过 ROS topic 与桥回读交叉核对，不能只看 MCP 缓存的 downstream。字段 `controller_active=true` 和 `active_controller=tracking_controller` 是实际控制器证据；源码里的参数名不算。

### D1. 310 秒三路同时采样

启动目标流只读监测，路径改成已核对的团队仓库：

```bash
python3 scripts/monitor_target_stream.py --duration 310 --warmup 10
```

如果目标发布者与监测程序在**同一台机器、同一系统时钟**，可加 `--same-host`。保存 JSON 到本地证据目录，记录测量开始/结束及当前代码配置摘要。不要把凭据和完整私人图像上传。

同时用经过验证的现有监测器记录：

- `/joint_states` 接收和源时间间隔、反馈年龄、关节数量/NaN；
- `/lite_move_controller/status` 的状态迁移、target_timeouts/frames_rejected/limit_clamped 增量、饱和与 IK 残差；
- `/lite_bridge/source_status` 的源、仲裁状态及拒绝变化；关联 `target_stream` 分阶段耗时。

本次补丁只提供 target topic 监测脚本；它不会自动监测其他流。其余采样器先核对可用性、QoS、元数据字段与结果文件，不能说“后台启动了”就算完成采样。`topic hz` 和手工 `echo --once` 不足以证明 310 秒零短暂 FAULT。

判定：

1. 前 10 秒是脚本 warmup，统计窗口约 300 秒。保护状态仍须覆盖完整试验，不能借 warmup 隐藏故障。
2. 原定零 DWELL、零 FAULT；当前 60 ms 目标超时不放宽，源/接收超过该间隔必须解释并按未通过处理，平均 30 Hz 不能抵消尖峰。
3. 拒绝、限位裁剪、目标超时看**本轮计数差**，同时保留累计值；不要求历史累计自动清零。
4. `measurement_valid=true`、脚本退出 0 只说明接收数据形成有效测量，不表示机器人验收通过。无流、单帧、多发布者、GID 缺失不能冒充通过。
5. 必须联合看尾部无流时长；源时间回退、负传输估计或跨时钟不可比较时，先判测量问题，不伪造可靠传输结论。

**D 未通过**：结束本轮验证，按阶段 J 处置；不恢复抓瓶，不循环清障。

## 7. 阶段 E：单关节小幅试动，再扩展到单臂

只在 D 通过后执行；继续保持监视，先空载。

### E1. 单关节

1. 取实时关节值、有效限位与当前位置附近几何；选一个离限位足够远、不会碰桌/自身/另一臂的关节。
2. 本指南建议首步幅度不超过 **0.02 rad**、`speed_scale=0.1`。它是本次试验的保守操作建议，不是官方保证安全的万能幅度。若有效配置不允许该速度或该方向，不提高速度或硬改阈值，报告原因。
3. MCP 输入是**绝对目标**：`q_target=q_measured+delta`，不是把 delta 当绝对角度。由 Agent 使用最新测量计算后，复核数值与限位。
4. 示例是语义模板，不是可直接照抄的固定目标：

```text
move_joints_linear(
    named={已核实的关节名: 本次实测值 + 本次已批准的小增量},
    speed_scale=0.1
)
```

5. 初次不指定 `duration_s`，由已有速度限制形成时长。它是最小时长，并不能强制加速；不要靠不断加长/缩短它掩盖调度故障。
6. 受理后不重发，只读轮询。看到真实位移方向正确、其余维度无非预期变化、误差满足判据且保护正常，才记为成功。正常完成后的返回运动是新动作，也先重读实测并核对环境。

### E2. 单臂短路径

先关节预位姿，再做一个经模型、场景与现场确认的小段路径。选择原则：

| 接口 | 适用条件 | 不能忽略的边界 |
| --- | --- | --- |
| move_joints_linear | 已知命名关节目标/受验证的关节路点 | 不做碰撞规划；终点限位合格不等于途中安全 |
| move_pose_linear | TF 新鲜、消息兼容、近距离末端调整 | 0.15 m / 0.60 rad 是现有软件范围上界，不是推荐首步或无碰撞保证 |
| move_pose_global | 已正确启动 MoveIt、规划场景与机器人模型有效 | 规划成功不等于执行/到位，仍核对实测及保护 |

在途计划不能直接切换 pose/joints。需要更换接口时，先完成当前计划，或在确认正常跟踪且可安全保持的条件下调用官方 `hold()`，回读保持完成，再提交新计划。hold 冻结的是当前输出目标，若目标与实测相差较大，不用它盲目追赶。

**E 通过条件**：单关节与单臂均有明确起点、目标、实测终点、间隔/状态证据；`ok=true`、进度 100% 或 plan=null 均不单独证明到位。

## 8. 阶段 F：雅克比只读分析与 IK 失败处置

分析器可以在前面各阶段只读运行，但不能抢占发布线程。CPU 密集分析安排在独立进程或不影响控制的时段；HTTP 分析口一次只允许一个请求，不持续高频压测。

输入来自实际 URDF 模型、当前命名关节 seed、`world_root` 米制目标、单位 xyzw 四元数；不把仓库合成 example.json 当现场目标。

看这些输出：模型摘要、关节顺序、初始/最终误差、6×7 雅克比、奇异值/条件数、关节限位余量、求解耗时和失败原因。局部失败不等于全局不可达；接近奇异或限位时，重新评估目标/姿态与可用路径，不改保护阈值。

成功输出仍有 `execution_authorized=false`、`collision_checked=false`。分析候选不是可直接发送的下一拍命令；它没有替代实际控制器的 IK、轨迹重定时、碰撞或速度/加速度约束。

不能以本机解析/数值差分对照约 3 倍改善，宣称现场预编译 IK 已加速 3 倍。

## 9. 阶段 G：抓瓶、提起 5 cm、放回

先用单臂和单个易抓物，不在首次闭环就做双臂并发、拧盖或直接递到人手中。

| 步骤 | 执行与必须取得的证据 |
| --- | --- |
| G1 观察 | 取新鲜图像/定位，核对 frame_id、摘要、坐标系、目标身份、基准平面与标定版本 |
| G2 预抓取 | 有间距的预抓位，核对目标可达、路径与桌面/另一臂无冲突 |
| G3 接近 | 保持姿态，按经验证的小段接近；每段用新鲜实测确认 |
| G4 闭爪 | 使用已校验的开度/接触接口，检查斜坡、反馈年龄、contact/held/aborted；开度不是抓力 |
| G5 持物确认 | 结合夹爪反馈和视觉确认物体随爪；仅电流变化或目标开度到达不能证明拿到瓶子 |
| G6 提起 | 从**抓取后实际末端位姿**计算，在已核对方向上提 0.05 m；验证路径及物体跟随 |
| G7 保持检查 | 目标流与反馈稳定，物体未滑落；失败不反复加力 |
| G8 放回 | 回到重新核实的放置区域并支撑物体，检查接触/位置，再开爪 |
| G9 撤离与复核 | 先安全撤离，再确认物体已放置、夹爪无持物，记录闭环证据 |

只在物体被可靠支撑/释放区安全时开爪；丢失持物证据、视野或新鲜反馈时停止推进，不在未知负载下盲目自动回原位。

EE `age_s=null` 时，现有执行器不会把 pose 完成当成已证明；需要修复/提供可信新鲜证据，而不是补 0、降低验证或用 plan.progress 代替。基础 PLA 夹爪、电流环与柔性材料的能力应实测，不承诺力传感精度。

**G 通过条件**：九步证据齐全，本轮无保护退化，实际抓瓶—提 5 cm—放回成功。完成搬运也不等于顾客已经拿走。

## 10. 阶段 H：移交团队主运动服务，再接面板

先结束直接 MCP 试动并明确移交。此后直接 MCP 写入与主运动服务不能并行。

现场真实配置应包含：

- 显式 real/mcp/organizer 模式，真实 MCP URL 与环境凭据；不得回退 mock。
- 已实测的 skills.profiles、validated_skill_profiles、routes、标定/布局/平面版本；空白真机模板不能直接用于执行。
- 持久 journal.path。对同一机器人，合作进程使用同一本地绝对 `control_owner_lock`，不删除账本/锁绕过恢复。
- limits 的既有新鲜度/容差与速度范围。低于允许下限的请求会拒绝，不能偷偷调高速度。

从团队仓库根目录，用**本地已完成并审查的真机配置**启动：

```bash
python3 -m zhike.motion_agent --config /绝对路径/已核验的真机配置.json --port 8877
```

示例路径是占位符。不要把 config.mcp.json 或 mock.json 换个文件名就当作现场配置。若跨主机才显式开放监听，并按 README 配置 `ATLAS_MOTION_TOKEN`；MCP token 与团队 HTTP token 是两套凭据，不互换。

| 团队 HTTP 接口 | 操作 |
| --- | --- |
| GET /health | 看唯一执行实例、未知隔离、在途状态及底层快照 |
| POST /arm | 现场决定后发送布尔 `{"confirm":true}`，不能字符串替代 |
| POST /commands | 一个 1.1 RobotCommand，每次一份物料；回复直接为 RobotFeedback |
| GET /commands/{command_id} | 受理后持续查询，直到明确终态或 unknown |
| POST /stop | 指定真实活跃 command_id；不等于机械急停 |

`POST /ik/analyze` 是只读分析，需要另外配置实际模型；与 /commands 执行不同。

命令规则：

1. 一次物理任务绑定一个 command_id；内容相同的重提返回已有状态，不重放。
2. 同 ID 不同内容是 COMMAND_CONFLICT；不得改 ID 强行绕开未解决的在途/未知动作。
3. 网络回复丢失先查原 ID；未登记或无法查询不等于未执行。RPC timeout 按 unknown 处置，不盲目补发。
4. 409 CONTROL_BUSY 表示当前任务/隔离/所有权问题，不是启动第二个 HTTP 服务的理由。
5. accepted/running 不是完成；终态 completed 仍不自动设置 placement_verified 或 safe_for_pickup。
6. 对已终态旧命令 request_stop 会返回 STOP_NOT_ACTIVE，不会停止另一条活跃命令；要查清当前 command_id，不能拿旧 ID 假装停了现任务。

面板流程必须是：同一 JPEG 的视觉结果 → 同一会话/轮次/输入版本/帧/计划摘要 → 确认清单 → 单独现场授权 → 逐份下发 → 每份后重新观察。用户说“红杯和绿杯”在当前 HTTP 服务中先展开两份顺序任务。

**双臂亮点不是两个线程同时调用 move_pose_linear**：官方会话是一条整机目标流，后一次目标可能替换前一次。当前主运动 HTTP 服务仍每次接收单份任务；双臂协调须使用已实现并实测的统一协调关节轨迹与资源检查，不能靠 max_parallel_tasks 改成 2 开通能力。拧盖同样不能只改 capability=true，需要真实技能、扭转/持物约束与验证。

## 11. 阶段 J：暂停、停止、故障与 unknown

### J1. 先选对动作

| 情况 | 处理 |
| --- | --- |
| 链路健康、想暂停正常计划 | 可使用官方 hold 冻结当前输出并持续保持；回读确认，不视作急停 |
| 结束任务、下发停止 | stop 会取消计划/撤 arm 并停流，可能引起下沉；结合实际负载和现场停止流程 |
| 已发生异常/非预期运动或人员进入危险区 | 现场人员优先实施设备停止措施；Agent 不等待远程日志采完再处置 |
| DWELL/FAULT/饱和/限位裁剪/失鲜 | 停止后续任务、保留现场状态与短窗口证据，查根因；不盲目 hold、反复 clear 或自动回零 |
| 工作线程 error 或停止未完成 | 不能在原实例重启第二条线程；确认旧进程完整退出后再受控重启 |

### J2. 按证据定位，不先贴原因标签

| 证据组合 | 下一步 |
| --- | --- |
| source gap 与 receive gap 同时大，传输估计小 | 优先查发布端；看 runtime_tick、target_message_and_publish、gripper_publish 与调度 lateness |
| runtime_tick 最大耗时显著 | 继续在 session/轨迹采样/规划结果采用/记录器路径细分；本次指标还没有证明其中哪个函数阻塞 |
| target_message_and_publish 大 | 分开查消息转换、DDS publish 与资源争用，不增加“旧目标心跳”遮住问题 |
| callback 迟到大，但 callback 本身短 | 查 GIL、系统调度、其他线程/进程负载及时间基准 |
| pose_cache_refresh/status_build 慢 | 记录 TF/遥测问题；它们已分线程仍可能通过 GIL 或 ROS 内部锁影响其他工作 |
| 发布源间隔好，接收间隔大 | 查 DDS/QoS、接收器 executor 与时钟/测量，不能直接判 CAN 故障 |
| joint_states 同时失鲜 | 查反馈链/驱动/调度，并核对 CAN 错误增量，不只看历史累计错误 |
| Move RUNNING 但桥非 ACTIVE/源不对/控制器不对 | 查实际接管路径；不得把 MCP ok 当电机执行 |
| 没有新的 publish 但 callback_calls 在长 | 查未 arm、源无输出、仲裁/feedback 拒绝；不要把线程空转当 30 Hz 发布 |

保留 source/receive 同窗数据。跨主机时未校准的时间戳不能支持绝对传输时延结论；本地发布返回计数也不能替代远端接收。

### J3. 恢复分清三种状态

- **底层/Move/桥 FAULT**：使用现场版本明确的官方恢复接口。先 `ros2 service list -t` 与 `ros2 interface show` 确认服务类型、参数、副作用；不要把驱动电机的 clear_fault 当 Move clear_fault。根因未解决不清障；单次受控恢复失败即停止。
- **MCP 发布线程异常**：本补丁锁存停止，不能靠再次 arm 或 runtime.start 复活。先使旧目标妥善停止、退出旧实例，修复原因后新建节点；不放宽保护阈值。
- **团队账本 unknown**：不是底层 clear_fault 能解除的业务隔离。保留原账本，旧实例退出后新建唯一 Adapter；现场复核旧物理动作，按 `MOTION_COMPLETION.md` 调用 `confirm_dispatch_recovery(confirm=True, command_ids=[全部未复核ID], review_note=复核编号与结论)`。它要求 stopped=true、armed=false、新鲜关节反馈，无在途动作。HTTP 没有自动恢复端点，不临时新建第二 Adapter 绕锁。

账本恢复只追加复核证据并解除后续派发隔离：旧记录仍 unknown，不自动 arm、不重放、不改 completed。之后的新动作重新走授权与验收。

## 12. 每个检查点给操作者的固定回报

简报即可，不持续输出整段日志；真实故障立即报告，不等周期结束。

```text
阶段：A/B/C/D/E/F/G/H/J
版本：团队代码SHA / 官方包路径与摘要 / 配置版本 / 实际进程PID
写入方：当前唯一写入客户端；是否有未知发布者
接管：MCP armed；Move state；桥 state/source；active_controller
流：实际发布次数增量；源/接收最大间隔；>60ms次数；尾部无流时间
反馈：joint age/max gap；EE age；饱和/裁剪/超时本轮增量
本轮动作：command_id（如有）、起点/目标/实测终点、是否有持物
结论：通过 / 未通过 / 测量无效 / 等待指定信息
后续：下一阶段或明确阻塞项；本轮是否已停止后续派发
证据：本地文件路径与时间窗；可公开的脱敏摘要
```

不得以测试通过代替现场通过。已有 72 项离线检查、607 项执行链检查与合成 IK 基准分别是不同范围的证据，不能相加后称为真机验收。

## 13. 开始执行时可以直接给 Agent 的指令

> 按本指南先执行 A/B 的只读盘点，报告实际运行版本、唯一写入方、task_target 消息类型、现场 scheduled 实验差异及补丁兼容性。保留当前故障与未知账本，不自动清障或发送运动。信息闭合后，在本轮现场已授权的范围内按 C→D→E→G→H 分阶段推进，任一阶段失败就转 J 并停止后续派发。始终以实际接管、新鲜反馈、目标间隔和机械证据判定结果；不通过放宽阈值、删除账本、改 mock/validated 标签或并发另起写入方消除报错。先完成单臂抓瓶—提 5 cm—放回的闭环，再评估双臂与拧盖。

相关依据：[调度补丁](../TARGET_STREAM_SCHEDULING.md)、[执行可靠性](../zhike/execution/MOTION_RELIABILITY.md)、[完成与恢复](../zhike/execution/MOTION_COMPLETION.md)、[主运动 HTTP](../zhike/motion_agent/README.md)、[IK 分析](../zhike/kinematics/README.md)、[面板链路](../voice_console/TASK_CHAIN.md)。
