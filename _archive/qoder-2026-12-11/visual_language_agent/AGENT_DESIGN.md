# Agent 设计说明

日期：2026-12-11。本文描述当前实现：确定性理解 Agent + 离线任务规划器；真实视觉观察、PhysBrain 提交与机器人运动尚未接入。

## 1. 定位

本 Agent 是**确定性规则解析 + 有限状态机 + 同帧视觉证据校验 + 确定性任务规划**的组合，不使用自由对话大模型。
它把语音转写结果变成结构化语义任务和提示词预览，不输出执行授权。

## 2. 数据流

```text
麦克风 → 2s 无人声端点 → ASR final 文本
        ↓
口语标准化（结巴/重启/填充音清理，原文保留）
        ↓
词典 + 规则解析（品类、数量、改口、取消、外观/左右条件）
        ↓
┌─ 明确指令（“拿一瓶水”）────────→ ready（纯语言，不看图）
└─ 指代/视觉条件（“我要这个”）──→ waiting_vision
        ↓ 只接受 ml 同一帧结果
证据校验（帧哈希、唯一性、品牌冲突、外观是否验证）
        ↓
快照：tasks + physbrain_preview（execution_authorized=False）
        ↓
离线 TaskPlanner：目标观察 + 客户位置 + D1—D3
        ↓
TaskGoal + “目标—源位置—终止点”提示词（仍只是预览）
        ↓
（未实现）适配层提交 PhysBrain / 执行
```

## 3. 分层设计

### 3.1 会话与轮次层（agent.py）

- 每个实例只处理一个活动轮次；每位访客使用独立实例。
- 用 `session_id + turn_id + order_version` 标识订单版本；迟到结果不能覆盖新轮次。
- `start_turn` 接文本，`start_capture` 接已完成的 ASR 结果；`snapshot` 返回深拷贝；`tick` 检查视觉等待超时。

### 3.2 语言理解层（parser.py、speech_normalizer.py）

- 词典匹配品类，规则解析数量、“改成”、增加/移除/取消。
- 口语清理只处理有限填充音、同一词重复和未完成重启；不删除数字、否定和未知实词。
- “长得像老虎”等外观描述存 `visual_attributes`，“左边”存 `spatial_constraint`，留给视觉验证。
- 没有任务内容的抱怨进入 ignored，不盲目追问要办理什么。

### 3.3 状态机层

- 使用 `transitions` 库并关闭自动转移，状态显式：
  `idle / parsing / waiting_vision / clarifying / ready / cancelled / failed / ignored`。
- `ready` 只表示语义提案就绪，不代表订单确认或运动许可。
- 每次转移写入 `trace`，便于排查一轮理解的路径。

### 3.4 视觉融合层（frames.py）

- 指代必须绑定本轮原始帧：`frame_id + image_sha256`；视觉结果必须来自同一帧，不重新抓图。
- 只接受 `unique=true`；指尖不可靠、品牌与语言品类冲突、外观条件未验证都会转澄清。
- 视觉结果是菜单卡指向时，`physbrain_preview` 标注 `reference_selection`，不冒充瓶子抓取位姿。

### 3.5 任务规划层（离线，task_planner.py、drop_selector.py、task_prompt_builder.py、task_goal.py）

- 输入：理解结果、目标观察、客户服务位置、D1—D3 站点配置。
- 理解快照若带 `state`，必须是 `ready`；`cancelled/waiting_vision/clarifying` 等状态即使保留 tasks 也拒绝，返回 `UNDERSTANDING_NOT_READY`。
- 观察坐标契约：目标与客户观察可省略 `frame/units`，但一旦声明就必须是 `world_root` / `m`；相机坐标系或像素单位显式拒绝，不能用于米制距离。
- 证据校验：标定版本一致、观察未过期、未来时间不超过 5s 时钟偏差、来源证据完整；指代/排序引用必须同时提供并匹配 `frame_id` 与 `image_sha256`。
- 外观条件需 `attributes_verified=true`；左右等空间条件需 `spatial_ok=true`，回执若带 `spatial_constraint` 还必须与语言条件一致，缺失或未知不视为满足。
- 任务身份：`goal_id` 含 session、turn、order_version、任务条目位置、物品与件号；同一 session/turn 的新订单版本会使旧版本的预约与冻结失效，旧目标不能再确认。
- 选点：过滤未启用、不可达、占用、状态未知、阻塞、已预约的点；按水平距离取最近；近似平局按 priority；确认后冻结并预约，客户轻微移动不换点。
- 输出 `TaskGoal`：目标、源位置、终止点、选择记录、完成条件、中英文提示词；规划器返回深拷贝，外部修改返回值不影响内部确认快照。
- 缺目标、缺客户位置或无可用点时返回 `waiting_target / waiting_visitor / waiting_drop`，不伪造字段，不默认选 D1。
- 冻结后提示词表述为“确认任务时选定并已预约的交付点”，不再声称客户当前最近。

### 3.6 适配与执行层（ubuntu_edition/，默认 dry-run）

- Ubuntu 遥操版已实现传输无关适配：`ubuntu_edition/camera.py` 只消费官方 `/lite_vision/frame/capture` 服务或压缩话题，不打开 `/dev/video*`，不干扰遥操画面。
- `ubuntu_edition/physbrain.py` 直连官方 MCP，只调用 `pb_capabilities` / `pb_locate`；默认 dry-run 预览参数，`--live` 才发请求。
- PhysBrain 1.5 当前比赛端点只开放 `pb_capabilities` / `pb_locate`；模型本身的场景描述、多目标、步骤规划等基础能力未在该端点开放，不能当作可用接口。适配层只做单目标定位，不接收完整任务文本、不执行投递，不把定位点冒充执行授权。
- Windows 测试版仍不发起真实网络或 PhysBrain 请求。

### 3.7 两个运行版

- 共享核心：本目录的状态机、解析、同帧校验、离线规划。
- Windows 测试版：根目录 `.cmd`、语音 Demo、人工视觉夹具，保留 `winsound/msvcrt` GUI。
- Ubuntu 遥操版：`ubuntu_edition/` 无 GUI 外壳 + CLI；ASR 终稿来自文件或 `--text`。
- 版本边界与验收见根目录 [VERSIONS.md](../VERSIONS.md)。

## 4. 输出契约

- 理解快照：`tasks`（item_id、display_name、quantity、skill=deliver、reference_kind、semantic_only）与 `physbrain_preview`。
- 规划结果：`TaskGoal` 与 `instruction_zh`、`instruction_en`；`execution_authorized`、`physbrain_called` 恒为 False，`preview_only` 恒为 True。
- 非 ready 理解快照：顶层返回 `{"status": "not_ready", "goals": [], "reason_code": "UNDERSTANDING_NOT_READY"}`，不生成任务。
- 观察坐标或证据冲突：对应 goal 返回 `failed / needs_clarification`，带 `reason_code` 与 `missing`，不降级为可用。
- Ubuntu PhysBrain 客户端另返回 `submitted`（请求已发出）、`locates_one_instance`、`annotated_images`（标注图落盘路径与 SHA256）及忙时 `retry_after_s`；`submitted` 不等于任务已执行，`execution_authorized` 仍为 False。
- 所有输出可 JSON 序列化；缺失条件用 `missing` 与 `reason_code` 明示。

## 5. 状态集合

- 理解状态机：`idle / parsing / waiting_vision / clarifying / ready / cancelled / failed / ignored`。
- 规划目标状态：`task_ready / waiting_target / waiting_visitor / waiting_drop / needs_clarification / failed`。

## 6. 关键设计取舍

| 决策 | 原因 |
|---|---|
| 不用自由语言大模型做理解 | 现场要可复现、可调试、低延迟 |
| 同帧证据、禁止二次抓图 | 防止“说的那个”和“看的那个”不是同一物体 |
| 缺失就等待或澄清 | 错抓一件实物的代价高于多问一句 |
| 规划器独立成层 | 语言、视觉、规划、执行可分别单测与替换 |
| 米制坐标与像素严格分开 | 像素距离不能用于选择真实交付点 |
| 所有输出恒为 preview | 规划结果必须经确认与执行适配层才有动作 |

## 7. 边界与未实现

- D1—D3 尚未现场标定，样例配置全部 disabled。
- ml 尚未提供实物目标、客户服务位置和交付区占用观察。
- Ubuntu 适配层已实现取图、视觉回执校验与 `pb_locate` 提交，但真实服务、真实 ml、真实 MCP 和遥操联动均未现场验收；单元测试只用替身传输和人工夹具。
- 机器人运动、抓取与投递仍未接入；PhysBrain 不执行任务。
- 未做真实麦克风、真实模型与真机验收。

## 8. 验证入口

- 理解与规划单元测试：`python -m unittest discover -s tests/visual_language_agent -v`。
- 语言模块测试：`python -m unittest discover -s tests/language -v`。
- Ubuntu 适配层测试：`python -m unittest discover -s tests/ubuntu_edition -v`。
- 规划演示：根目录 `启动任务规划演示.cmd` 或 `python -m visual_language_agent.planner_demo`。
- Ubuntu 现场步骤：`ubuntu_edition/README.md`。
