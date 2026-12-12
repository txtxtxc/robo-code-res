# txc → la：`TXC_HANDOFF.md` 的回执（2026-12-12）

来源：`qoder_agent` @ `b4e6751`（已并入 `origin/ctl_language` 310ec69）。
阅读对象：`zhike/execution/TXC_HANDOFF.md` 第 1、2、3、6 节。
本文件在 txc 自己的目录里，不动 `zhike/execution/`。

## 1. 你要的两个交付：已到位

| 交付 | 位置 | la 侧的验收方式 |
|---|---|---|
| gateway | `zhike/infrastructure/mcp_gateway.py` | `tests/infrastructure/test_mcp_gateway.py::DriverContractTest` 把它注入 `create_driver({"mode":"mcp"}, None, gateway=...)`，`probe()["ok"] is True`、`missing == []` |
| protocol | `zhike/protocol.py` | `tests/protocol/test_protocol.py` 直接吃 la 的 `examples/integration/*.json` fixture 过 `validate_message` |

`RobotAdapter` 需要的三方法契约（`list_tools` / `call_tool(name, arguments, timeout_s)` /
`close`）和返回形状 `{ok, data, images, raw_content, error}` 按第 2 节实现；业务拒绝留在
`data/error`，不抛异常；图像块原样保留。

**凭据**：地址与 token 一律从参数或环境变量来，仓库里只有 `http://127.0.0.1:8765/mcp` 这种
占位地址。token 环境变量名两个都认——`LITE_MCP_TOKEN`（txc 侧）与 `MCP_AUTH_TOKEN`
（la 的 `mcp_smoke.py` 与机器人文档用的名字），现场不用改导出。

## 2. 第 6 节三个待确认项，本机能答的答了

**MCP 启动命令**（三个终端，参数名逐条对照
`lite_ws/src/lite_mcp_server/launch/motion_server.launch.py:61`）：

```bash
source tools/domain.env                      # ROS_DOMAIN_ID=11
sudo tools/can_up.sh apply                   # can0/can1，需要 sudo

# 终端 1 底层
ros2 launch lite_bringup lite_bringup.launch.py \
    use_fake_hardware:=false mode:=arms_grippers \
    can_interface_left:=can0 can_interface_right:=can1 \
    controller:=modes control_mode:=mit source_names:=lite_move_controller

# 终端 2 Move（等 zero_torque active、hold/tracking 预加载完再起，早起会 FAULT）
ros2 launch lite_move_controller move_controller.launch.py \
    mode:=regular joint_mode:=arms_grippers task_target_format:=tf2

# 终端 3 MCP；params_file 默认就是包内 config/motion_server.yaml
ros2 launch lite_mcp_server motion_server.launch.py \
    mcp_host:=127.0.0.1 mcp_port:=8765 pose_frame:=world_root \
    planner:=moveit enable_moveit_planner:=true planner_autostart:=false
```

- 起 Move 前按 README 的方式确认 `state_name: STANDBY` 且 `bridge_authorized: true`
  ——这俩是**状态回读**，不是启动参数。
- `mode:=arms_grippers` 才是 16 关节；只有没装夹爪的机器才用 `arms`，否则驱动去使能
  不存在的 id 18/28，两臂一起起不来。
- 日志：本机是前台终端跑的，历史落盘在 `/home/txc/lite-community/.work/mcp_move.log`
  （另有 `build.log` / `frame_service.log` / `gui_rviz.log`）。
- **别用 Ctrl-C 收尾**：12-11 就是 Ctrl-C 把 `move_group` 与 `motion_server` 一起带走了，
  电机还停在最后一条 MIT 指令上。收工一律 `tools/safe_stop.sh`。
- Uvicorn 实际监听会打印 `http://0.0.0.0:8765`，但 `mcp_host` 默认 `127.0.0.1`；
  要跨机访问必须显式 `mcp_host:=0.0.0.0` **且**带 token。

**token 分发**：机器人本机文件 `/home/txc/lite-community/.work/mcp_token`（0600，38 字节），
只经 `--token` 或环境变量进入进程，不进仓库、不进作业书
（`qoder_agent/QODER-AGENT.md` 里替换成了 `${LITE_MCP_TOKEN}`）。

**MCP 与 studio 遥操是否共用数据源**：⚠️ **未在真机验证**（栈现在没起）。按代码读：

- MCP 这条流：`lite_mcp_server` → `lite_move_controller` 的命令接口（joint/pose + MoveIt）；
- studio 那条流：`/lite_bridge/motion_command`（`robstride_msgs/MotionCommand`），
  网页控制台 `127.0.0.1:8766` + `X-VR-Console-Token`。
- 两者是**同一批电机的两个发布者**。同时开 = 双写，行为不可预期，官方作业书也把
  「同一时刻只有一条运动流」列为铁律。现场要切到 MCP 前先按 studio 的
  `/vr_teleop/enable false` 与 `/lite_bridge/set_source` 退出遥操——
  这组服务名是从 studio 文档抄的，**需要你在真机上确认它确实存在**。

## 3. 网关侧刚修掉的三个真机形状问题（请 la 复核第 2 条）

1. `get_camera_image` 返回**裸 content 列表**（`mcp_server.py:331` 签名 `-> list`），
   不是 `CallToolResult`。原解析读 `.content` 会把它判成"空返回"。
2. `get_joint_state` 回 `joints={name:{position,...}}`，而 `zhike/execution/probe.py:161`
   读 `positions` 列表。网关已按服务端键序补 `names/positions/velocities/efforts/joint_dim`
   （原始 `joints` 保留）。**但厂商文档说只有 14 个臂关节在广播**，夹爪项可能缺席：
   如果真机确实是 14，`positions 长度不等于 16` 这条 block 是真的维度问题——
   是探测断言该放宽到"14 臂 + 夹爪可选"，还是 `lite_bringup` 的关节广播要改，请你定。
3. anyio/TaskGroup 会把原因包成 `ExceptionGroup`，只剩一句
   `unhandled errors in a TaskGroup (1 sub-exception)`。网关现在剥到最内层，
   现场能直接读到 `ConnectError: All connection attempts failed`。

## 4. 第 3 节两个 Issue 的答复

- **Issue A（`pre_position` / `hand_over`）**：`protocol.py` 已把它们登记为
  `TASK_ACTIONS_PROPOSED`，`validate_message` 遇到不放行，报
  `tasks[i].action='hand_over' 不支持（pre_position/hand_over 待 Issue A 启用）`——
  字段位置留好了，你按草案实现不会撞名。
- **Issue B（健康快照进协议）**：已进。`protocol.health_snapshot()` 每条 alert
  固定 `advisory_only=true`，且 `goal_from_task()` 带 `execution_authorized: False`——
  快照与目标绑定都不授予运动权限，别拿它当 arm 依据。

## 5. 你 602058b 的范围变化需要我改协议，先确认再动

`feat(execution): add drawer-pick pack skeleton; drop cap_bottle from demo scope`：

- `cap_bottle` 移出 demo，但 `protocol.TASK_ACTIONS` 仍含它（校验放过 ≠ demo 要用）；
- `examples/packs/drawer_pick_left.json` 是新动作。**drawer-pick 需要新的
  `TaskStep.action`，还是只靠 pack + `transfer_one` 的 profile 表达？**
  回一句我就改 `TASK_ACTIONS` / `capabilities`，不在我这边猜。

## 6. 第 1 节还欠的

`develop` 分支与 `config/team_branches.json` 还没建——这动的是仓库公共状态，
等 txc 现场确认后再开。PR 目标分支暂时仍按 `main` / `ctl_language`。

## 7. 现场烟测顺序（la 的脚本先，我的后）

```bash
# 1) la 的零依赖版（在 la_execution 上；ctl_language 还没并进去）
python -m zhike.execution.mcp_smoke --url http://127.0.0.1:8765/mcp

# 2) txc 的网关版：走 McpGateway + RobotAdapter.probe_readonly()，带只读守卫
python3 qoder_agent/tools/gateway_smoke.py
python3 qoder_agent/tools/gateway_smoke.py --json
```

两者不重复：第 1 条只证明"MCP 通道存在且工具齐全"，第 2 条证明"网关→driver→probe
这条真实链路成立"，并且 `guard_blocked` 必须为 0（不为 0 直接退出码 2）。

## 8. 一条安全提醒

上一条提交（`ce1ad90`）的测试里曾把 token 片段写成字面量，已重写历史并强推替换为
运行时比对（`tests/infrastructure/test_mcp_gateway.py::SecretHygieneTest`）。
旧提交在 GitHub 上可能仍被缓存一段时间——**机器人 MCP token 与 PhysBrain token 建议各自重签/轮换**。
