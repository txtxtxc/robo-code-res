# qianduan_demo1：声音控制台（演示版）

日期：2026-12-12。本 part **只包含声音监听与理解的前端和连接口**，不包含相机取图、
800×800 前台屏、PhysBrain 或机器人运动。用户已明确本次只上传“声音 part demo”。

当前状态：本地可运行、可验收；**未连接真实麦克风、真实 ASR 服务或任何机器人硬件**。
页面上的监听开关与语音文本都是本地模拟，界面与日志会明确标注。

## 1. 运行

双击本目录 **启动声音控制面板Demo.cmd**，或在本仓库根目录运行：

```powershell
.\.venv-language\Scripts\python.exe -m qianduan_demo1.server --open
# 没有项目虚拟环境时：
python -m qianduan_demo1.server --open
```

服务默认只监听 `http://127.0.0.1:8790/`，不绑定局域网地址，也不访问外网。
按 `Ctrl+C` 停止。

理解引擎的两种模式：

| 模式 | 条件 | 页面标识 |
|---|---|---|
| `visual_language_agent` | 已安装 `.venv-language` 且含 `transitions 0.9.3` | 理解引擎：真实 Agent |
| `demo_rules` | 缺依赖，或传入 `--demo-engine` | 理解引擎：演示规则 |

演示规则与真实 Agent 都是确定性的，不使用自由语言大模型。界面会显示当前模式，
选择演示规则时日志会写明原因，不会把演示规则说成真实理解。

## 2. 页面功能与验收

1. 打开页面，确认顶栏显示 `DEMO · 声音 PART`、当前理解引擎，日志出现启动说明。
2. 点击 **开始监听**：状态变为“监听中”，发送按钮可用。
3. 点击预设 **拿一瓶水** 并发送：识别原话显示该句，理解状态为 `ready`，
   任务为“瓶装水：数量 1”，原始 JSON 中 `execution_authorized=false`。
4. 发送 **这个来两瓶**：状态为 `waiting_vision`，原话与数量保留，任务为空；
   本 part 不提供视觉，不会伪装成已定位。
5. 发送 **取消**：状态为 `cancelled`；发送 **你好**：状态为 `clarifying`。
6. 点击 **一键演示**：服务会自动打开监听并处理输入框中的句子，日志记录
   开启了监听、产生了一轮理解结果。
7. 点击 **停止监听** 后再发送：接口返回 409 并提示先打开监听。
8. 点击 **清空**：日志只保留“运行日志已清空”；点击 **复位**：
   监听关闭、最近一轮结果清空，日志写明演示已复位。
9. 每个动作都会进入运行日志（时间、来源、级别），可用“自动滚动”控制。

页面只渲染 `textContent`，模拟语句或外部理解结果中的文字不会作为 HTML 执行。

## 3. 连接口

### 3.1 HTTP

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/api/state?since=<seq>` | 聚合快照；`logs` 只返回序号大于 `since` 的日志 |
| `POST` | `/api/asr/start` | 打开监听闸门（演示状态） |
| `POST` | `/api/asr/stop` | 关闭监听闸门 |
| `POST` | `/api/asr/ingest` | 注入一段 final ASR 文本或完整外部结果 |
| `POST` | `/api/demo/run` | `{"text": "..."}`，自动开监听并跑一轮 |
| `POST` | `/api/demo/reset` | 复位静音、清空最近一轮 |
| `POST` | `/api/logs/clear` | 清空日志并保留一条清除记录 |

快照的关键字段：

```json
{
  "demo": true,
  "scope": "voice_only",
  "services": {"asr": "mock", "microphone": "not_connected"},
  "understanding_engine": {"name": "visual_language_agent", "note": null},
  "asr": {
    "listening": true,
    "status": "listening",
    "session_id": "voice-demo-...",
    "turn_id": "turn-0001",
    "latest": {
      "transcript": {
        "text": "拿一瓶水", "asr_status": "final", "provider": "demo-preset",
        "source": "demo", "mock": true, "inference_s": null,
        "session_id": "...", "turn_id": "turn-0001"
      },
      "understanding": {"state": "ready", "tasks": [], "execution_authorized": false}
    }
  },
  "logs": [],
  "log_seq": 7
}
```

### 3.2 注入本地模拟文本

```json
POST /api/asr/ingest
{"text": "拿一瓶水"}
```

### 3.3 注入现有声音 Demo 的最终结果

现有 Tkinter Demo（`zhike/language/auto_recording_app.py --asr --agent`）已经产出
`transcript` 与 `report["result"]`。跨进程桥接时只上传 final 文本和理解结果，
**不要上传录音、完整私人转写或模型文件**。建议先确认面板处于监听状态：

```python
import json
import urllib.request

def push_to_panel(transcript, understanding):
    payload = {
        "transcript": transcript,          # 含 text / provider / session_id / turn_id
        "understanding": understanding,    # UnderstandingAgent 快照
        "source": "external",
        "provider": transcript.get("provider", "external-asr"),
    }
    request = urllib.request.Request(
        "http://127.0.0.1:8790/api/asr/ingest",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    urllib.request.urlopen(request, timeout=3)
```

约束：

- 只转发 `asr_status == "final"` 的终稿；手动停止、超长或丢帧的预览不当作正式轮次。
- `session_id` / `turn_id` 原样保留；服务端只在缺失时补演示会话号。
- 演示版把监听开关当作闸门；桥接前先 `POST /api/asr/start`。真实接入时如需
  “常开接收”，应在调度层明确约定后再改，不在本 demo 里暗放行。
- `source="external"` 会标记为非模拟；没有该字段或为 `demo` 时显示为页面模拟。
- `inference_s` 只透传，不编造；页面没有真实 ASR 耗时时显示“未提供”。

### 3.4 Python 端口

`voice_port.py` 定义 `VoicePort` 协议（`start / stop / ingest / snapshot`）和
`MockVoice`。后续替换真实录音/ASR 时保持这些方法签名，页面和日志层不需要改。
`build_understanding()` 负责加载真实 `visual_language_agent`，失败才降级。

## 4. 与现有声音 Demo 的关系

- 现有 Tkinter Demo 继续可用，负责真实麦克风、VAD 和 Paraformer。
- `qianduan_demo1` 是网页前端演示：验证监听状态、识别原话、理解输出和日志的
  展示与接口；它**不替代**真实录音链路。
- 完整机器人前端控制器还需要相机取图、前台屏 800×800、PhysBrain 等模块；
  本 part 按用户要求不包含这些内容，也不修改团队现有模块。

## 5. 测试

```powershell
.\.venv-language\Scripts\python.exe -m unittest discover -s tests/qianduan_demo1 -v
```

测试只使用本地临时端口和演示规则，不打开麦克风、相机，不访问网络。
覆盖快照契约、监听闸门、明确指令、视觉指代、空间条件、取消/澄清、外部结果注入、
一键演示、复位、日志增量/清空、非法 JSON 和“只暴露声音接口”。

## 6. 文件

| 文件 | 作用 |
|---|---|
| `server.py` | 标准库 HTTP 服务、快照、日志、路由 |
| `voice_port.py` | 声音连接口、模拟监听、理解引擎加载、演示知识规则 |
| `web/index.html` | 控制台页面结构 |
| `web/app.css` | 控制台样式 |
| `web/app.js` | 轮询、监听开关、模拟语句、理解与日志渲染 |
| `启动声音控制面板Demo.cmd` | Windows 启动入口 |
| `tests/qianduan_demo1/` | 接口与规则测试 |

## 7. 未验证与边界

- 未连接真实麦克风、真实 Paraformer、真实会话调度或机器人。
- 未实现鉴权；只允许绑定回环地址，不要直接暴露到局域网/公网。
- 页面用 0.7 秒轮询，不提供 SSE；慢客户端或断线会自动重试。
- 外部桥接代码是契约示例，未在本 part 实际接通现有 Tkinter Demo。
- 相机、前台屏、PhysBrain 与运动均未包含；后续集成时再单独验收。
