> 当前运动控制顺序见 [运动 Agent 操作与验收指南](MOTION_CONTROL_RUNBOOK.md)。本文以下部署记录为历史版本；现场版本、消息类型和接管状态须重新核对，不直接沿用旧结论。

> 2026-12-12 全链路复查后的行为变更：以下历史验收/示例中的 `completed → done` 不再是默认规则。当前必须为全部绑定步骤显式提供 `placement_verified=true` 与 `safe_for_pickup=true`；控制完成本身只进遥测。显示确认须绑定同一会话/版本/确认ID，并等待 `presented` 回执。所有旧现场记录仅说明当时版本，不能证明当前机器人、相机或网络状态。

# qoder_agent — Agent 作业书与本机部署记录

本分支收录 txc 侧（编排/联调）为 Prime Lite 双臂机器人 + PhysBrain 视觉定位准备的
**agent 作业书**、**Ubuntu 本机部署与联调记录**，以及让 PhysBrain MCP 适配器在当前
SDK 上跑通的**最小代码补丁**。

基线：`ctl_language` @ `a1c024a`（`fix(physbrain): align adapter with official image and annotation contract`）。
本分支不触碰 `zhike/vision/`、`zhike/execution/`、`zhike/language/` 的任何文件。

## 目录

| 路径 | 内容 |
|---|---|
| [QODER-AGENT.md](QODER-AGENT.md) | 给 agent 看的机器人作业书（角色、环境事实、18 个工具、标准工作流、安全铁律、拒绝原因对照、排错、禁止事项）。**已脱敏**：Bearer token 替换为 `${LITE_MCP_TOKEN}` |
| [DEPLOY_NOTES.md](DEPLOY_NOTES.md) | 本机部署与联调记录：依赖版本、PortAudio 免 sudo 方案、ASR 模型与延迟实测、PhysBrain 实时链路验证、测试统计、真机测试清单 |
| [LA_HANDOFF_REPLY.md](LA_HANDOFF_REPLY.md) | 对 `zhike/execution/TXC_HANDOFF.md` 的回执：gateway/protocol 验收方式、MCP 三终端启动参数、token 分发、遥操与 MCP 是否共用数据源、Issue A/B 答复、请 la 定的两件事 |
| [tools/lite_mcp_check.py](tools/lite_mcp_check.py) | 只读连接自检脚本（不依赖 Qoder；不 arm、不发运动指令）。token 从 `--token` 或本机 token 文件读取，脚本内无明文凭据 |
| [tools/gateway_smoke.py](tools/gateway_smoke.py) | **真机网关只读烟测**：走 `McpGateway` + `RobotAdapter.probe_readonly()`，带只读守卫（运动工具在本地被拦）。`--fake` 用假传输自检，不联网 |
| `../zhike/infrastructure/robot_link.py` | 第 3 步（a）的桥：`RobotAdapter` 的 feedback/health → 前台屏已有的六个事件名。测试 `../tests/infrastructure/test_robot_link.py`（17 项），物理屏热测记录见 [DEPLOY_NOTES.md §9](DEPLOY_NOTES.md) |
| `../ubuntu_edition/physbrain.py` | 代码补丁：适配 mcp SDK 2.x 的 `streamable_http_client`（详见下一节） |

## PhysBrain MCP 适配器补丁

`ubuntu_edition/physbrain.py:73` 起，`McpSdkTransport` 原来只走 mcp 1.x 的
`streamablehttp_client(url, headers=...)`。本机装的是 **mcp 2.3.0**，该入口改名
`streamable_http_client` 且不再接受 `headers`，凭据要挂在 HTTP 客户端上，实际报错：

```
PHYSBRAIN_CALL_FAILED: pb_capabilities: TypeError:
streamable_http_client() got an unexpected keyword argument 'headers'
```

补丁让 `_open()` 返回 `(ClientSession, connect, style)`，`_run()` 按 style 分两条路：
1.x 继续传 `headers`，2.x 用 `httpx2.AsyncClient(headers=..., timeout=...)` 传入
`http_client`。两个版本都能跑，`ubuntu_edition` 53 项测试保持全绿。

这是跨模块改动，按仓库约定应由 ctl 评审后再进 `ctl_language`；本分支先独立成支，
避免直接在别人的模块目录上留未评审提交。

## txc 侧骨架：网关 + 公共协议（离线 mock 已跑通）

回应 `zhike/execution/TXC_HANDOFF.md` 第 2、3 节欠的两件交付：

| 文件 | 作用 |
|---|---|
| `zhike/protocol.py` | 1.0/1.1 消息体：`command` / `task_step` / `capabilities` / `goal_from_task` / `health_snapshot` / `validate_message` / `canonical_json`；资源命名与 la 的 `resources.py` 交叉校验 |
| `zhike/infrastructure/mcp_gateway.py` | la 要求的三方法网关 `list_tools() / call_tool(name, arguments, timeout_s) / close()`，返回 `{ok, data, images, raw_content, error}`；网络/鉴权/解析错误一律结构化，不抛业务异常；地址与 token 只从参数或 `LITE_MCP_URL` / `LITE_MCP_TOKEN` 来 |
| `zhike/orchestration/mock_run.py` | 离线闭环：protocol 造命令 → `RobotAdapter`(mode=mock) 提交 → 轮询到终态 → 健康快照 |
| `tests/protocol/`（14 项） | 消息校验、la fixture 等价、资源命名、mock 闭环 |
| `tests/infrastructure/`（29 项） | 网关返回形状、拒绝保留、图像保留、错误结构化、真机形状桥接（裸列表/`joints`→`positions`/ExceptionGroup 剥层/`data.images[0]` 摘要）、token 环境变量名兼容、注入 la 的 `McpDriver` 后 `probe()` 通过、烟测脚本只读守卫 + 假传输复刻真机判定（`block` 只来自 depth）、本分支文件的凭据卫生检查 |

```bash
python3 -m zhike.orchestration.mock_run            # 人读输出（离线，不连机器人）
python3 -m zhike.orchestration.mock_run --json     # 完整报告
python3 qoder_agent/tools/gateway_smoke.py --fake  # 烟测脚本自检（离线，不连机器人）
python3 -m unittest discover -s tests/protocol -t tests/protocol
python3 -m unittest discover -s tests/infrastructure -t tests/infrastructure
```

mock 跑通只证明**接口对得上**：`submit=accepted → running → completed`，同时 la 的只读探测如实报
`depth: block`（头部不是 D435i，标定前三维目标不可执行）——这条在真机上同样成立，别当已完成。

还差的：真机 `validated=true` 的技能 profile 与 `validated_skill_profiles`、`config/` 目录、
像素→`world_root` 的转换（依赖深度与标定）、以及前端本身。

## 第 3 步（b）：真机网关只读烟测

栈起来后第一件事不是写前端，是确认 `LITE_MCP_URL` 那条路真的通：

```bash
python3 qoder_agent/tools/gateway_smoke.py            # url 默认 $LITE_MCP_URL → http://127.0.0.1:8765/mcp
python3 qoder_agent/tools/gateway_smoke.py --json     # 完整报告（含 la probe 的每一项 gap）
python3 qoder_agent/tools/gateway_smoke.py --fake     # 不连机器人，自检脚本本身
```

跑 8 步只读调用（`tools/list` + `capabilities` / `get_status` / `get_joint_state` /
`get_ee_state` / `get_gripper_state` / `get_camera_image` / `get_depth_image`），再把网关
注入 `RobotAdapter(mode=mcp)` 跑 la 的 `probe_readonly()`，最后证明
`adapter.arm(confirm=False)` 在驱动层之前就返回 `NOT_ARMED`。

### 2026-12-12 真机实测（栈已起，只读）

`lite_bringup` + `lite_mcp_server` 起来后（`lite_move_controller` **没起**），
`gateway_smoke.py` 的 8 步与 la 的探测：

```
✓ tools/list        18 个工具
✓ capabilities      armed=False frame=world_root rate=30.0 modes=['pose','joints'] joint_dim=16 pose_dim=14
✓ get_status        armed=False mode=pose interfaces=['joint_linear','pose_linear','pose_global'] planner=ready
✓ get_joint_state   age_s=0.0048 joints=16 fresh
✓ get_ee_state      arms=['left','right'] pos=[[0.132,0.04,0.234],[-0.144,0.064,0.242]] age_s=[None,None]
✓ get_gripper_state travel_m=0.047 opening_m=[0.0235,0.0234] fraction=[0.50,0.50]
✓ get_camera_image  images=1 count=1 640x360 bytes=18074 age_s=0.096 src=1280x720
✗ get_depth_image   head camera is 'usb_cam', not a RealSense
la probe_readonly: pass=9 degraded=1(planning) block=1(depth)  守卫拦截 0 项  arm(False)→NOT_ARMED  退出码 0
```

- **头部相机不是 D435i**：`/dev/video0` 是 ASUS FHD webcam（1280×720 @ 9.9 Hz），
  `get_camera_image` 能出真图，`get_depth_image` 是真的没有深度通道。
  像素→`world_root` 的三维目标在这台机器上**只能等标定/换硬件**，不是软件缺口。
- **腕部两路相机没有发布者**（`capabilities.cameras.wrist_*.available=false`），只有头部可用。
- **`planning=degraded` 是 la 探测的断言问题，不是机器人没就绪**：服务端
  `capabilities.interfaces` 是给人读的散文（`"Global pose (move_pose_global): ..."`），
  而 `probe.py:120` 做的是 `"pose_global" in interfaces` 精确成员判断——真机上永远不成立。
  工具名在 `get_status.status.interfaces` 与 `capabilities.tools` 里。详见
  [LA_HANDOFF_REPLY.md](LA_HANDOFF_REPLY.md) 第 3 节。
- **`get_ee_state` 的 `age_s` 真机恒为 `null`**（末端速度是 TF 差分估算），别按 stale 处理。

- **守卫**：`ReadOnlyGuard` 只放行只读工具名，`arm/disarm/stop/hold/move_*/夹爪` 一律本地拒绝并记进
  `guard_blocked`。报告里这个数**必须是 0**；不为 0 说明上层代码写错了，脚本直接退出码 2。
- **判定**：`tools/list`、`capabilities`、`get_status`、`get_joint_state` 四步决定退出码
  （0=通，1=不通）；末端/夹爪/相机/深度失败只标 `(参考)`，不否定网关。
- **它证明了什么**：地址、token、SDK 兼容、返回形状、la 的探测在真机上成立到哪一步。
  **没证明**：任何运动能力——没 arm、没动、没标定。

### 烟测顺带修掉的四个真机形状问题

写在网关里（txc 拥有），不在 la 的模块里改：

1. `get_camera_image` 返回的是**裸 content 列表**（`mcp_server.py:331` 签名 `-> list`），
   不是 `CallToolResult`。原 `_split_content` 只读 `.content`，真机取图会被判成"空返回"。
   ✅ 真机已验证：`images=1`，JPEG 块原样进 `payload["images"]`。
   顺带一条：元数据**不在顶层**，在 `data.images[0]`（`age_s/bytes/width/height/src_*`），
   烟测的摘要第一版因此报了 `bytes=None`，已按真机形状改回来。
2. `get_joint_state` 回 `joints={name:{position,...}}`，而 la 的 `probe.py:161` 读
   `positions` 列表——不桥接的话真机一切正常也报 `block`。`_adapt_tool_payload()` 按服务端
   的键序补 `names/positions/velocities/efforts/joint_dim`，原始 `joints` 保留。
   ✅ **2026-12-12 真机已确认是 16 个**：`joint_names` = 左 7 + 右 7 + `left_gripper` +
   `right_gripper`，`joint_dim=16`，`age_s≈0.005 s`。厂商文档说的"只有 14 个臂关节在广播"
   在这台机器上不成立（`robstride_discover` 也扫到 can0 id 11–18、can1 id 21–28，夹爪在线）。
3. anyio/TaskGroup 会把真实原因包成 `ExceptionGroup`，报告只剩
   `unhandled errors in a TaskGroup (1 sub-exception)`。`_describe()` 剥到最内层，
   现在直接读到 `ConnectError: All connection attempts failed`。

## 第 3 步（a）改口径：不缺前端，缺一条桥

同步 `origin/ctl_language` 之后发现前端已经有了，而且两个：

| 提交 | 内容 | 自己写的边界 |
|---|---|---|
| `160e199`（12-11 22:50，txc） | `zhike/orchestration/` 800×800 屏显状态机（`state/face/server/ctl` + `web/`，74 项测试） | README §6.2「没有接机器人运动：本模块只发画面，不调 `zhike/execution`」 |
| `310ec69`（12-12 13:50，Tianli Chen） | `qianduan_demo1/` 语音控制面板（接 `zhike.language`，25 项测试） | 只用本地临时端口与演示规则，不碰相机与网络 |

所以第 3 步（a）**不是再写一个页面**，而是补上那条桥：

- `RobotAdapter(mode=mcp, gateway=McpGateway)` 的 feedback/health → `FaceState.apply({...})`，
  事件名按他们已有的 `miss` / `mismatch` / `done` / `order_updated`，不新增协议面；
- 操作员侧只保留三件事：`arm(confirm=true)` 手点、单步、`stop`，被拒时把 `reason` 原文上屏；
- 他们 README §6.6 写着「`zhike/protocol.py` 尚未落地」——现在落地了，字段该往 `protocol`
  收口，别再各写一套。

顺序不变：**先等栈起来跑通 `gateway_smoke.py`**，在没拿到真机 `capabilities` 之前不写按钮语义。

### 桥已落地（2026-12-12）

栈起来后按上面的口径写了 `zhike/infrastructure/robot_link.py`：`RobotLink` 吃
`{命令或任务 id: item_id}` 的绑定，把 `completed/failed/cancelled/...` 翻成
`done` / `miss`，`accepted/running` 与 `health` 只进遥测；`arm` 与 `stop` 原样透传，
桥里没有任何自动 arm 路径。**没动 `zhike/orchestration/` 一行**，只调它的
`POST /api/event` 或进程内同一个 `FaceState`。

物理屏（`HDMI-1-0` 800×800）热测通过，细节与两张待决事项见
[DEPLOY_NOTES.md §9](DEPLOY_NOTES.md)：成功链 `executing → done → idle`、失败链
`miss → error` 都在真屏上抓到图；真机 MCP 的 `status/probe/health` 跑完屏状态一字未动。
其中一条要人定：**原文 `reason` 现在只在 `/api/state` 里，前台页面 error 态显示的是
`note`（「请确认后我继续」）**——要不要把「夹爪未触达：空抓」印给客人看，是文案决定，不是桥决定。

## 快速开始

```bash
cd <repo>/robo-code-res-ctl          # ctl_language / qoder_agent 工作区
source runtime/ubuntu_edition/env.sh # token + 本地 PortAudio 路径（该目录不入仓）

python3 -m unittest discover -s tests/language            -t tests/language
python3 -m unittest discover -s tests/visual_language_agent -t tests/visual_language_agent
python3 -m unittest discover -s tests/ubuntu_edition      -t tests/ubuntu_edition

python3 -m zhike.language.asr --audio <16k-mono-wav> --repeat 3
python3 -m zhike.language.auto_recording_app --agent      # VAD 录音 → ASR → 理解 Agent
python3 -m ubuntu_edition.cli understand --text "拿一瓶水"
python3 -m ubuntu_edition.cli probe-physbrain --live
python3 qoder_agent/tools/lite_mcp_check.py               # 机器人只读自检
```

## 安全边界

- 作业书里的规则优先于任何便利性：**不 arm 不动**、被拒就读 `reason` 不绕过、
  `stop()` 不等于急停、无人看管不连续跑。
- 本分支的验证**只做了只读自检和模型调用**，没有下发过任何运动指令。
- 仓库里不提交 token、比赛现场端点地址、接入卡内容、标定数据。
  `ubuntu_edition/config.json` 与 `runtime/` 均在 `.gitignore` 内，本机生成。

## 未包含

`runtime/`（模型 238 MB、录音、标注图、benchmark）、`PHYSBRAIN_MCP_TOKEN`、
现场 PhysBrain 主机与端口、接入卡原件。需要现场信息时看纸质/私有渠道的接入卡。
