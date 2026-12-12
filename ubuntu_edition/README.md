# Ubuntu 遥操版（ubuntu_edition）

本目录是语言/理解模块在 Ubuntu 遥操电脑上的运行外壳：取图走官方 `lite_vision` 服务或压缩话题，理解复用 `visual_language_agent` 共享核心，生成的目标由本机**直接**提交给 PhysBrain MCP。无 GUI、无 Windows 依赖。

两版关系见根目录 [VERSIONS.md](../VERSIONS.md)。

## 1. 数据流

```text
遥操系统已发布的相机数据
  ├─ 服务 /lite_vision/frame/capture（首选）
  └─ 话题 .../image_raw/compressed（备选）
        ↓ 只读取，不打开 /dev/video*
ubuntu_edition.camera → 一帧 JPEG + frame_id + image_sha256
        ↓ 只有指代/视觉条件才取图
visual_language_agent 状态机（与 Windows 版同一份代码）
        ↓ waiting_vision：帧落盘，等 ml/Codex 回传同一帧结果
FileVisionProvider（校验 frame_id/image_sha256）
        ↓ ready：TaskGoal 提示词预览（execution_authorized=false）
PhysBrainClient → pb_locate（单目标定位点）
```

## 2. 安装

在 Ubuntu 22.04/24.04，已安装 ROS 2 并 source 环境：

```bash
bash ubuntu_edition/scripts/setup.sh
```

脚本创建 `.venv-ubuntu`，安装 `visual_language_agent/requirements.txt`、`ubuntu_edition/requirements-ubuntu.txt`（`transitions==0.9.3`、`mcp`）。`rclpy` 和 `lite_vision_interfaces` 不通过 pip 安装，使用机器人/遥操电脑已有的 ROS 2 环境。

配置：

```bash
cp ubuntu_edition/config.example.json ubuntu_edition/config.json
```

`ubuntu_edition/config.json` 已被 `.gitignore` 忽略，不得提交。token 建议只放环境变量 `PHYSBRAIN_MCP_TOKEN`，配置里的 `token` 留空。

## 3. 取图后端

| backend | 用途 | 说明 |
| --- | --- | --- |
| `mcp` | prime-lite 官方 MCP | 调用 `get_camera_image`，取持续视频流的最新帧；`age_s` 超过 `camera.max_age_s` 明确失败，不返回旧帧。一个实例只取一路；`mcp_url` 默认 `http://127.0.0.1:8765/mcp`，token 从 `mcp_token_env`（默认 `LITE_MCP_TOKEN`，回退 `MCP_AUTH_TOKEN`）读取。`max_width=0` 保留原图。 |
| `ros2_service` | 遥操/画面服务 | 调用 `/lite_vision/frame/capture`，类型 `lite_vision_interfaces/srv/CaptureFrame`；请求 `camera/timeout_s/save_file/save_path`，响应含 `ok/message/camera/width/height/encoding/frame_id/stamp_s/image`。服务没有新帧时明确失败，不返回旧帧。 |
| `ros2_topic` | 服务不可用时 | 订阅 `sensor_msgs/msg/CompressedImage`，SensorDataQoS，等一帧后退出。话题名在 `camera.topic` 配置，如 `/deepcybo/lite/camera/head/image_raw/compressed`。 |
| `file` | 无 ROS 2 的联调/测试 | 读取目录内 `latest.json` + JPEG；校验清单哈希、相机名；无清单时取最新 `.jpg`。 |
| `none` | 纯语言测试 | 不取图；指代指令保持 `waiting_vision` 并显式说明相机未配置。 |

MCP/服务/话题后端都不会打开 `/dev/video*`，不干扰遥操画面。`camera.camera` 只接受 `head`、`wrist_left`、`wrist_right`、`left`、`right`。MCP 帧仍经 `build_frame` 生成 `frame_id`（`mcp-<相机>@<哈希前缀>`）、`image_sha256` 与实际 JPEG 宽高，可直接交给 `visual_language_agent` 的 `provide_vision`。

## 4. 视觉回执契约（ml / Codex）

指代指令先返回 `waiting_vision`，并把本帧 JPEG 存到 `frame_save_dir`。ml/Codex 分析**这张图**后写出：

```json
{
  "frame": {
    "frame_id": "capture-...@<hash12>",
    "image_sha256": "<64 位十六进制>",
    "camera_id": "head",
    "width": 1280,
    "height": 720
  },
  "result": {
    "status": "unique",
    "target_name": "雪碧",
    "target_id": 2,
    "tip_reliable": true,
    "tip_px": [640, 360]
  }
}
```

- `frame_id` 与 `image_sha256` 必须存在且等于本次取帧，否则 `VISION_FRAME_MISSING` / `VISION_FRAME_MISMATCH`，保持等待。
- `camera_id/width/height` 若回显则必须一致。
- `status` 仅接受 `unique/ambiguous/unknown/error`；只有 `unique` 且 `tip_reliable=true` 才进入 `ready`。
- 把路径传给 `understand --vision-result` 即可完成同轮融合；不会重复取图或重复跑 ASR。

## 5. PhysBrain MCP

官方 1.5 服务端：`http://<host>:8800/mcp`（Streamable HTTP），可选 `Authorization: Bearer <token>`。当前比赛端点实际开放的工具只有：

- `pb_capabilities`：能力/版本/并发/图片上限查询，建议每个 session 先调一次。
- `pb_locate`：参数 `target` + `image_base64` 或 `image_path` 二选一，返回归一化点（0–1000）、像素点、`raw` 和一张**标注图**。

边界（必须如实告知使用方）：

- 端点当前只开放上述两个工具。模型本身是视觉-语言模型，场景描述、多目标比较、步骤规划等基础能力存在，但未在该端点开放；`pb_describe`/`pb_boxes`/`pb_plan` 需组织方评估开通，不能当作可用接口。
- `pb_locate` 的 `target` 是**一个具体物体**的描述（可带颜色、材质、相对位置），不是完整任务文本，也不做多目标或步骤规划。完整“目标—源位置—终止点”TaskGoal 保留在 Agent/调度侧。
- 本适配层只做单目标定位，永远返回 `execution_authorized=false`，不控制机器人、不声称已执行。定位成功不等于完整任务已被 PhysBrain 接受或机器人已投递。

图像与坐标：

- 单张图像原始字节上限 **12 MB**（base64 前），建议长边缩到 1280 px 以内；远程调用一律用 `image_base64`。
- `image_path` 只认服务端 `/tmp` 路径，调用端本地路径不会生效。CLI 的 `--image` 会读取本地文件并转 base64；只有相机工具与服务同机时才用 `--server-image-path` 显式传服务端路径。
- 返回的标注图是复核落点的直接证据（红点=模型认为的位置），`submit-goal` 默认保存到 `runtime/ubuntu_edition/annotated/`；不要只看坐标。
- 坐标为归一化 0–1000；`point_pixels` 相对本次提交的图像尺寸。像素点仍需深度/标定和机器人执行侧换算，不能直接当机械臂位姿。
- 失败不抛异常，返回 `ok=false` 与可执行 `reason`；解析失败先看 `raw`。

并发与现场验收：

- 每组并发 1；忙时返回 `retry_after_s`，按该值等待后重试，不要并发猛调。冷启动约 30–60 秒，现场先预热。
- 客户端 `timeout_s` 默认 75 秒（上限 120），覆盖冷启动；服务端约 0.08–0.10 秒只是模型耗时，不等于端到端保证。
- 现场验收应覆盖预热、串行调度、超时和忙等待；定位结果与标注图需人工复核。

CLI 默认 dry-run，只预览参数（图像只显示 SHA256/大小，不打印 base64）。加 `--live` 才真正连接。

## 6. 命令与验收

均在仓库根目录执行（脚本内部会切换目录）：

```bash
# 0) 配置与依赖
bash ubuntu_edition/scripts/setup.sh
cp ubuntu_edition/config.example.json ubuntu_edition/config.json

# 1) 配置检查（token 脱敏）
.venv-ubuntu/bin/python -m ubuntu_edition.cli show-config

# 2) 遥操相机取一帧（需遥操/画面服务在运行）
bash ubuntu_edition/scripts/probe_camera.sh --output runtime/ubuntu_edition/probe.jpg

# 3) 明确指令：不取图，直接 ready
.venv-ubuntu/bin/python -m ubuntu_edition.cli understand --text "拿一瓶水"

# 4) 指代指令：取图并进入 waiting_vision
.venv-ubuntu/bin/python -m ubuntu_edition.cli understand --text "这个来两瓶"

# 5) ml/Codex 回执后融合
.venv-ubuntu/bin/python -m ubuntu_edition.cli understand --text "这个来两瓶" \
  --vision-result runtime/ubuntu_edition/vision.json

# 6) PhysBrain 能力探测（先 dry-run，再 live）
.venv-ubuntu/bin/python -m ubuntu_edition.cli probe-physbrain
bash ubuntu_edition/scripts/probe_physbrain.sh

# 7) 提交单个目标（goal JSON 来自 planner 输出；--image 与目标同帧）
#    本地图会读取并转 base64（≤12MB）；标注图默认存 runtime/ubuntu_edition/annotated/
.venv-ubuntu/bin/python -m ubuntu_edition.cli submit-goal \
  --goal-file runtime/ubuntu_edition/goal.json --image runtime/ubuntu_edition/probe.jpg
```

检查点：

- `probe-camera` 返回 `ok=true`，`frame_id` 含 `@哈希前缀`，宽高与画面一致；同时遥操画面不断流。
- `understand --text "拿一瓶水"` 返回 `state=ready`，响应中无 `ubuntu` 字段（未取图）。
- 指代指令返回 `state=waiting_vision`，`saved_frame` 文件存在且与 `image_sha256` 一致。
- 错帧回执返回 `VISION_FRAME_MISMATCH`，状态仍为 `waiting_vision`。
- dry-run `submit-goal` 不产生网络请求；`--live` 后 `pb_locate` 返回点坐标，且 `execution_authorized=false`。
- `--live` 返回的 `annotated_images` 文件存在、SHA256 与响应一致；红点位置与目标相符。
- 超过 12 MB 的本地图被拒（`PHYSBRAIN_IMAGE_INVALID`）；`--image` 发送 `image_base64`，不会把调用端路径当服务端路径。
- 忙时返回 `busy=true` 与 `retry_after_s`；按该值等待后串行重试，不并发猛调。

## 7. 测试

在开发机（Windows 也可）运行：

```powershell
.\.venv-language\Scripts\python.exe -m unittest discover -s tests/ubuntu_edition -v
```

53 个单元测试使用合成 JPEG、替身传输和环境变量替身，不依赖 ROS 2、mcp SDK、真实 PhysBrain。真实相机、真实 ml、真实 MCP、标注图与遥操联动必须在 Ubuntu 现场验收，不能用单元测试代替。

## 8. 未实现 / 边界

- 不实现遥操协议本身；只消费官方取图服务/话题。
- 不实现网络传输层、ASR 与录音 GUI（Ubuntu 端先接 final transcript 或 `--text`）。
- 不执行机器人运动、抓取、投递；这些仍由遥操/机器人侧负责。
- 不自动重试忙响应，也不做多请求并发调度；调用方按 `retry_after_s` 串行重试。
- 不解析指代画面之外的视觉推理；ml/Codex 结果必须绑定同一帧。
