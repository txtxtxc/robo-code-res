# 两个运行版本：共享理解核心 + 两套运行外壳

2026-12-11 起，语言/理解代码按“共享核心 + 两个运行版”组织，而不是复制两份代码或长期开分支：

```text
visual_language_agent/     共享核心（理解状态机、解析、同帧校验、离线规划）
├─ Windows 版：根目录 .cmd、语音 Demo、夹具演示（继续做本地测试）
└─ Ubuntu 版：ubuntu_edition/ 适配层（遥操系统取图 + 直连 PhysBrain）
```

## Windows 测试版（现状不变）

- 入口：`启动语音理解Demo.cmd`、`启动理解Agent验收.cmd`、`visual_language_agent.demo`。
- 语音采集/播放/键盘交互依赖 Windows（`winsound`、`msvcrt`），Windows 版保留这些 GUI 能力。
- 图像仍可由 Windows 同机 ml 前端提供，或使用 `--vision-result` 夹具；真实相机由 Ubuntu 官方服务出图。
- 用途：离线夹具、解析规则、状态机、任务规划回归测试。
- 声音控制台 Demo：`qianduan_demo1/`（`启动声音控制面板Demo.cmd`），网页展示监听开关、模拟 ASR、理解输出与运行日志；不接真实麦克风/ASR，不含相机、屏显、PhysBrain 与运动。

## Ubuntu 遥操版（本阶段新增）

- 入口：`python -m ubuntu_edition.cli`，无 GUI，输出 JSON。
- 取图：**不打开 `/dev/video*`**，只消费官方 `lite_vision` 服务/话题，与遥操系统共用同一路相机数据，避免抢占设备。
  - 服务：`/lite_vision/frame/capture`（`lite_vision_interfaces/srv/CaptureFrame`）。
  - 话题备选：`/deepcybo/lite/camera/{head,wrist_left,wrist_right}/image_raw/compressed`。
- 理解：与 Windows 共用 `visual_language_agent` 状态机；指代指令取一帧并落盘，等待 ml/Codex 回传同一帧结果。
- 视觉：`FileVisionProvider` 读取 ml/Codex 写出的 JSON；结果必须回显 `frame_id` 与 `image_sha256`，错帧拒绝。
- 指令：`PhysBrainClient` 直连官方 MCP（`http://<host>:8800/mcp`，可选 Bearer token），默认 dry-run；只调用官方 `pb_capabilities` / `pb_locate`。
- **边界**：当前比赛端点只开放 `pb_capabilities`/`pb_locate` 两个工具。模型本身是视觉-语言模型，场景描述、多目标、步骤规划等基础能力存在，但未在该端点开放（`pb_describe`/`pb_boxes`/`pb_plan` 需组织方评估开通），不能当作可用接口。适配层只调用定位工具，不接收完整任务文本；`pb_locate` 的 `target` 是一个具体物体描述，不能执行“取两瓶雪碧送到某处”这类完整任务。适配层返回 `execution_authorized=false`，不冒充已执行、不控制机器人；定位成功不等于任务已执行。真实投递执行仍属于遥操/机器人侧。图像原始字节上限 12 MB，标注图会落盘供复核。

## 代码归属

| 内容 | 位置 | 两版共享 |
| --- | --- | --- |
| 状态机、解析、同帧校验、TaskPlanner | `visual_language_agent/` | 是 |
| Ubuntu 配置/相机/视觉桥/PhysBrain/CLI | `ubuntu_edition/` | 仅 Ubuntu |
| Windows 语音 GUI、`.cmd`、ASR 录音入口 | 根目录、`zhike/language/` | 仅 Windows |
| 测试 | `tests/visual_language_agent/`、`tests/language/`、`tests/ubuntu_edition/` | 各自运行 |

## 验收状态（2026-12-11）

- 单元测试：`tests/ubuntu_edition` 53、`tests/visual_language_agent` 109、`tests/language` 94，全部通过（Windows 开发机）。
- 声音控制台 Demo 新增 25 项接口/规则测试通过（2026-12-12），无头浏览器交互检查通过；真实麦克风、Paraformer 与外部桥接未接通。
- 真实取图、真实 ml 回执、真实 PhysBrain、标注图复核、遥操联动均**未现场验收**；当前只用替身传输和人工夹具验证协议。
- 详细步骤见 [ubuntu_edition/README.md](ubuntu_edition/README.md) 与 [开发日志](开发日志.md)。
