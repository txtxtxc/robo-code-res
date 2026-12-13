# voice_console：真实语音 + 头/腕相机控制台

日期：2026-12-12。本目录是「声音全流程 + 相机数据接口」的独立部分，复用仓库
`zhike/language` 与 `visual_language_agent`，不改动前台屏服务或其他版块代码。
页面把前台屏当作外部 HTTP 服务连接，仓库内不包含屏显服务实现。

## 1. 数据流

```text
Windows sounddevice / Linux ALSA 麦克风 (16 kHz S16_LE mono)
  → 30 ms 帧 → WebRTC VAD → 自适应噪声门 → 2 s 静音分段
  → 本地 Paraformer ONNX INT8 转写
  → visual_language_agent.UnderstandingAgent
       ├─ 明确指令：直接 ready
       └─ 指代/视觉条件：waiting_vision，等同一帧视觉回执
prime-lite MCP get_camera_image（head / wrist_left / wrist_right）
  → JPEG + frame_id + image_sha256 + 宽高 + age_s
  → 有界帧缓存（默认 120 帧 / 96 MiB），页面经 /api/camera/frame 读取
```

语音与相机都只在本机回环 `127.0.0.1:8791` 上提供；服务不监听 0.0.0.0，
不上传音频、图像或转写到外部。

## 2. 启动

在仓库根目录：

```bash
python3 -m pip install transitions==0.9.3 'mcp>=1.0,<3' webrtcvad-wheels sounddevice
python3 voice_console/voice_server.py
# 浏览器打开 http://127.0.0.1:8791/
```

Windows 使用 `sounddevice`，Linux 默认需有 `arecord`（alsa-utils）；两者均需 `zhike/language` 的 Paraformer 依赖及模型
（见 `zhike/language/requirements-asr.txt` 与 `STEP_02_ASR.md`）。模型缺失时
语音通道会显式报错，不会伪装成已识别。

环境变量：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `ATLAS_VOICE_HOST` | `127.0.0.1` | 服务监听地址，默认仅回环 |
| `ATLAS_VOICE_PORT` | `8791` | 服务端口 |
| `ATLAS_AUDIO_DEVICE` | `default` | ALSA 设备，或 sounddevice 输入名称/编号 |
| `ATLAS_AUDIO_BACKEND` | `auto` | Windows 自动用 sounddevice，其他系统用 alsa；可显式指定 |
| `ATLAS_CAMERA_ENABLED` | `1` | 设为 `0` 关闭相机接口 |
| `ATLAS_CAMERA_REFRESH_S` | `3` | 服务端头/双腕相机自动取图间隔（秒）；`0` 关闭，限制在 0–30 |
| `ATLAS_CAMERA_MCP_URL` | `http://127.0.0.1:8765/mcp` | prime-lite MCP 地址 |
| `LITE_MCP_TOKEN` | 空 | MCP Bearer token；也接受 `MCP_AUTH_TOKEN` |
| `ATLAS_LANGUAGE_ROOT` | 自动查找 | 指向含 `zhike/language` 的仓库根目录 |

## 3. 相机接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/camera/state` | 相机状态、缓存统计、每路最新帧、最近帧；`frame.url` 指向取图路由 |
| `GET` | `/api/camera/frame?frame_id=...` | 返回缓存中的原始 JPEG；附 `X-Frame-Id`、`X-Camera-Id`、`X-Image-Sha256`、`X-Captured-At-Ms` |
| `POST` | `/api/camera/capture` | `{"camera":"head"}`；也接受 `wrist_left`、`wrist_right`、`all`；`{"auto":true}` 按自动触发处理，失败去重、成功不写日志 |

相机名接受 `head`、`wrist_left`、`wrist_right`、`left`、`right`。每次取图对应
一次 MCP 调用，只接受服务端最新帧。服务启动后默认每 3 s 在服务端自动取头帧和
左右腕帧（同一条 `get_camera_image` 通路），不依赖页面是否打开。头相机失败退避
6 s；腕相机失败后每 30 s 重试，每路连续失败只记一条 warn，恢复时记一条恢复日志。
页面只轮询最新帧。

- `age_s` 超过 `max_age_s`（默认 5 s）返回 409 `CAMERA_STALE_FRAME`，不返回旧帧。
- MCP 返回 `ok=false`、空内容、多图、相机名不一致、字节数/宽高与 JPEG 不符时
  显式失败，不静默替换。
- `frame_id` 形如 `mcp-head@<sha256前12位>-<采集UUID>`。相同 JPEG 的两次取图有不同标识，已绑定帧的时间不会被后续刷新改写。`image_sha256` 仍为完整内容校验。
- `captured_at_ms` 是保守估算，`capture_time_bounds_ms` 表示网络时间不确定区间，不能当作硬件曝光时刻。新鲜度计入整个取图请求的延迟。
- 单路相机不可用时，`all` 仍返回其余相机，并把不可用原因放进 `errors`。

`waiting_vision` 轮次只使用本轮语音开始附近缓存的帧；没有缓存时才异步取头相机。
同一帧被视觉回执引用期间会 pin 在缓存中。

## 4. 视觉回执

指代指令返回 `waiting_vision` 后，由视觉侧分析**本轮保存的那张图**，再提交：

```json
POST /api/voice/vision
{
  "request_id": "<GET state 返回的 vision.request_id>",
  "frame_id": "<同一 vision.frame.frame_id>",
  "result": {
    "status": "unique",
    "target_name": "可乐",
    "tip_reliable": true,
    "tip_px": [480, 270]
  }
}
```

服务端要求显式的 `request_id` 和 `frame_id`，不为缺失字段补写当前轮次或重新取图。提供 session/turn/version 时也必须一致；不匹配返回 400/409/422 并保持等待，
不会把视觉结果套到别的帧或别的轮次。`status` 只接受
`unique/ambiguous/unknown/error`，只有 `unique + tip_reliable=true` 进入 `ready`。
即使在 `ready`，响应也固定 `execution_authorized=false`、`physbrain_called=false`，
本模块不控制机器人、不调用 PhysBrain。

## 5. 其他接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/voice/health` | 服务/模型状态 |
| `GET` | `/api/voice/state?since=<seq>` | 聚合快照：服务、最近一轮、历史、增量日志、`camera`、`vision` |
| `POST` | `/api/voice/start` / `stop` | 打开/关闭真实麦克风监听 |
| `POST` | `/api/voice/inject` | `{"text":"..."}`，走同一套理解 Agent（调试/无麦联调） |
| `POST` | `/api/voice/history/clear` | 清空最近识别历史 |

## 6. 页面

`index.html` / `app.js` / `styles.css` 是控制台页面：

- 相机舞台优先显示浏览器实时相机，其次显示 prime-lite 头相机最新帧，最后才回退
  模拟画面；头相机帧超过新鲜度时明确标为 `STALE`，不冒充实时。
- 头相机由服务端每 3 s 自动取帧并写入缓存，页面轮询显示；标签页隐藏、页面刷新后
  也能立即看到最新帧。MCP 失败时服务端退避 6 s 并保留最后一帧，页面把超过 5 s 的
  帧标为 `STALE`，不逐帧刷日志。
- 头显画面下方是左右腕两个 116 px 小窗（4:3），不抢头显主视觉；显示 `LIVE` /
  `Ns 旧帧` / `未接入` / `加载失败`。腕相机没有发布者时显示 `NO SIGNAL` 与
  `未接入`，不伪造画面；恢复后自动显示最新帧。
- 采集按钮会把当前真实帧绘入本地画廊；视觉结果回来时同一轮语音卡片会从
  `等待视觉` 刷新为 `理解完成`。
- 页面不渲染 HTML 字符串，所有动态文字走 `textContent`；前台屏控制仍只是调用
  外部屏显服务的 HTTP 客户端。

## 7. 测试与边界

```bash
python3 -m unittest discover -s tests/voice_console -v   # 相机、录音与轮次回归
python3 -m unittest discover -s tests/ubuntu_edition     # 62 项 MCP/视觉/PhysBrain 测试
```

测试使用合成 JPEG 与替身 MCP 传输，不依赖真实相机、ROS 2 或 mcp SDK。
真实麦克风、真实 Paraformer、真实 prime-lite MCP、视觉模型与现场网络必须在
Ubuntu/机器人现场验收，不能用单元测试代替。实测记录见仓库根目录 `开发日志.md`
的 DEV-025；相机端点当前下线时页面会保留最后一帧并标 `STALE`，恢复后自动切回。

补充：达到时长上限、手动停止或发生丢帧的麦克风分段仅供转写预览，返回澄清，须完整重说后静音结束。新输入或新会话使旧 ASR/视觉结果失效。真实 Windows 采集与 SDK1/SDK2 的现场兼容仍待验收；离线测试不代表实际交付。
