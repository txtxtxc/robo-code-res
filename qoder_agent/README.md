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
| [tools/lite_mcp_check.py](tools/lite_mcp_check.py) | 只读连接自检脚本（不依赖 Qoder；不 arm、不发运动指令）。token 从 `--token` 或本机 token 文件读取，脚本内无明文凭据 |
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
| `tests/infrastructure/`（14 项） | 网关返回形状、拒绝保留、图像保留、错误结构化、注入 la 的 `McpDriver` 后 `probe()` 通过 |

```bash
python3 -m zhike.orchestration.mock_run            # 人读输出
python3 -m zhike.orchestration.mock_run --json     # 完整报告
python3 -m unittest discover -s tests/protocol -t tests/protocol
python3 -m unittest discover -s tests/infrastructure -t tests/infrastructure
```

mock 跑通只证明**接口对得上**：`submit=accepted → running → completed`，同时 la 的只读探测如实报
`depth: block`（头部不是 D435i，标定前三维目标不可执行）——这条在真机上同样成立，别当已完成。

还差的：真机 `validated=true` 的技能 profile 与 `validated_skill_profiles`、`config/` 目录、
像素→`world_root` 的转换（依赖深度与标定）、以及前端本身。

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
