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
⚠️ 2026-12-12 真机复跑这三条命令是通的（`wait_stack_ready.sh` 报
`zero_torque=active，/joint_states 100 Hz`），但服务端日志写着
`MCP 已启动：http://127.0.0.1:8765/mcp auth=无（仅 loopback）`——
**loopback 下 token 根本不校验**。跨机部署才需要它，别拿"带了 token"当安全边界。

**MCP 与 studio 遥操是否共用数据源**：✅ **2026-12-12 真机查过图**（栈起着，studio 没跑）——
是同一个桥，但**不是"双写不可控"，是按 `source` 字段仲裁**：

- `/lite_bridge/source_status` 实读：`active_source: ''`、`state_name: IDLE`、
  `control_mode_name: MIT`、`names: [lite_move_controller]`、`priorities: [10]`、
  `ms_since_last: [-1.0]`、`rejected_commands: 0`——我按 `source_names:=lite_move_controller`
  起的栈，所以**只有这一个源注册在案**，且当前没有源在 commanding。
- `bridge_node.cpp:499` 是 `"丢弃未知数据源 '%s' 的命令"`：`~/motion_command` 每条消息自带
  `source`，不在 `source_names` 里的**直接丢弃**。所以 studio 若用别的源名，
  在这套 launch 下根本进不来，而不是和 MCP 抢同一批电机。
- 图上现存的桥接口：`/lite_bridge/{motion_command,csp_command,source_status}` +
  服务 `/lite_bridge/{set_source,set_active_source,set_mode,standby,clear_fault,get_status}`。
- ⚠️ 仍然**没验证**的部分：studio 网页控制台（`127.0.0.1:8766` 当前没监听）与
  `/vr_teleop/enable`——`ros2 service list | grep -c vr_teleop` 现在是 **0**，
  因为遥操栈没跑。这组服务名依然是从 studio 文档抄的，**要你起了 studio 再确认**。
- 结论落到操作上：MCP 期间不必"退遥操"，因为未注册的源进不来；但**一旦把遥操源名也加进
  `source_names`，两条流就真的会按优先级仲裁**（列表越靠后越优先，`source_priorities` 空时按下标
  10/20/30 递增）——那时"同一时刻只有一条运动流"才是硬约束。

## 3. 网关侧修掉的三个真机形状问题 + 两条你探测里的断言要改

2026-12-12 真机栈起来跑过 `qoder_agent/tools/gateway_smoke.py`：
`tools/list 18` / `joint_dim=16` / `age_s≈0.005 s` / `get_camera_image images=1` /
`pass=9 degraded=1 block=1` / `arm(False)→NOT_ARMED` / 守卫拦截 0 项。第 2 条的悬念有答案了。

1. `get_camera_image` 返回**裸 content 列表**（`mcp_server.py:331` 签名 `-> list`），
   不是 `CallToolResult`。原解析读 `.content` 会把它判成"空返回"。
   真机另有一条：元数据不在顶层，在 `data.images[0]`（`age_s/bytes/width/height/src_*`），
   `data.count` 才是帧数——上层若按 `data["age_s"]` 判新鲜度会一直读到 `None`。
2. `get_joint_state` 回 `joints={name:{position,...}}`，而 `zhike/execution/probe.py:161`
   读 `positions` 列表。网关已按服务端键序补 `names/positions/velocities/efforts/joint_dim`
   （原始 `joints` 保留）。✅ **真机实测是 16，这条断言不用改**：`joint_names` = 左 7 + 右 7 +
   `left_gripper` + `right_gripper`，`joint_dim=16`，`age_s≈0.005 s`；`robstride_discover`
   在 can0 扫到 id 11–18、can1 扫到 id 21–28，夹爪 18/28 在线。
   厂商文档那句"只有 14 个臂关节在广播"在这台机器上不成立。
3. anyio/TaskGroup 会把原因包成 `ExceptionGroup`，只剩一句
   `unhandled errors in a TaskGroup (1 sub-exception)`。网关现在剥到最内层，
   现场能直接读到 `ConnectError: All connection attempts failed`。
4. **`probe.py:120` 的 planning 判定在真机上永远不成立**：`"pose_global" in interfaces`
   拿的是 `capabilities.interfaces`，而服务端那里放的是**给人读的散文**——
   `"Global pose (move_pose_global): MoveIt plans a joint path (IK + planner), ..."`。
   真机 `capabilities.planning = {backend: moveit, state: ready, ready: true, detail: ""}`，
   却还是被判 `degraded`。规范名在这两处：`get_status.status.interfaces =
   ["joint_linear","pose_linear","pose_global"]`、`capabilities.tools` 里的 `move_pose_global`。
   建议改成读 `status.interfaces` 或 `"move_pose_global" in caps["tools"]`——
   **这是你的模块，我没动，等你定。**
5. `get_ee_state` 的 `arms[*].age_s` 真机恒为 `null`（末端速度是 TF 差分估算，
   `velocity_estimated: true`），探测里别把 `None` 当陈旧。
6. 顺带：`get_depth_image` 的拒绝是真的——头部是 **usb_cam（ASUS FHD webcam）**，不是 D435i；
   腕部两路 `publishers: 0`。所以 `depth: block` 在换硬件/标定前不会消失，
   三维目标这条在这台机器上只能等标定。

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
