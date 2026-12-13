# zhike/language —— 版块一：语言交互与活动知识

协议版本 1.0。本模块只对访客话语**提出解释**（Intent / KnowledgeAnswer），
订单版本、确认窗口、已交付数与库存账本由版块四调度层唯一维护。
需要视觉判断的 reference（`rank` / `pointing`）原样返回，由版块四转交版块二，
本模块绝不凭语言猜测物品当前位置。

## ASR 与理解 Agent 合并入口

完整历史、失败修复、测试批次与双仓库交付记录见 [开发日志](../../开发日志.md)。

双击项目根目录 `启动语音理解Demo.cmd`，等待模型就绪后开始监听。每段自然结束的录音会自动显示原始转写、物品、数量和理解状态。
操作、建议验收句及真实/模拟检查边界见 [语音理解验收说明](../../visual_language_agent/ASR_AGENT_DEMO.md)。

## 轻量噪声过滤与播放隔离

当前默认启用自适应背景能量门控；续录不再因孤立一次VAD误报而重置2秒计时。
Demo新增“背景噪声过滤”开关和“播放隔离测试”按钮；播放期间排空但不接收用户音频，结束后300ms恢复。
正式播放器可共享 `LanguageService.input_gate` 并调用播放起止扩展接口，TTS合成不等于实际播放。
详见 [规则、集成和现场验收](NOISE_FILTER.md)。不增加模型依赖，仍无法仅凭VAD排除旁人的真实讲话。

## 五阶段路线与第二阶段

五阶段方案与原联动说明总体一致，具体边界见 [阶段对应与注意事项](FIVE_STAGE_ALIGNMENT.md)。
ASR 按用户指定接入 FunASR 官方 CPU ONNX + 中文 Paraformer INT8，使用原转写工厂；安装、模型准备、终端识别和窗口操作见 [第二阶段说明](STEP_02_ASR.md)。
可直接双击本目录 **启动语音转文字Demo.cmd**，等模型就绪后开始监听。依赖与模型已在本机准备，并完成已有真实录音识别；新语句准确性与现场连续录音效果仍需人工验收。

## 2026-12-10 新版提示词对齐

已核对新版 ctl 提示词与中英文 MCP 指南，详见 [更新核查记录](PROMPT_UPDATE_REVIEW.md)。
用户已确认手动录音声音清晰，并选择自动检测人声、连续超过 2 秒无人声分段；继续沿用此选择。
真实 ASR 已通过下述第二阶段接入；新版 `interpret_task` / `capture_turn` 和协议 1.1 仍是待实现目标，当前不能按已存在接口调用。
公共协议文件、远程仓库和团队分支映射在本工作区尚未提供。

## 环境

- Python 3.10+ 兼容语法；开发与实测于 Windows 10/11 + Python 3.12.10。
- 基础模式（离线文本解析、活动资料问答、文本展示、回放转写）**零第三方依赖**。
- HTTP 模型 / ASR / TTS 客户端使用标准库 `urllib`；本地 ASR 使用 `requirements-asr.txt` 的可选依赖，凭据一律走环境变量。
- `zhike/__init__.py` 由版块四交付；在其合入前，本包以命名空间包形式运行，
  在项目根目录执行下列命令即可，无需任何安装。

## 运行方法

### 推荐入口：自动人声分段

双击项目根目录的 `启动声音模块.cmd`，无需先切换终端目录。
点击“开始监听”后自动检测人声；连续 **超过 2 秒** 没有人声则保存一段并继续监听。
输入设备与通道会记住，按名称和音频接口恢复；设备不匹配时要求重选，不沿用旧设备编号。

```powershell
.\.venv-language\Scripts\python.exe -m zhike.language.auto_recording_app
```

依赖包含 `webrtcvad-wheels`，详细使用和验收见 [自动录音说明](STEP_01_RECORDING.md)。
默认仅采集与分段；准备好 Paraformer 后，可勾选“自动转文字”或点击“识别所选录音”。关闭窗口或点击停止监听会释放麦克风。

### 第一步：真实麦克风录音检查

新增独立录音窗口，选择麦克风后手动开始/停止、回放。打开窗口不会自动采音。
安装 `requirements-recording.txt` 中的可选依赖后运行：

```powershell
.\.venv-language\Scripts\python.exe -m zhike.language.recording_app
```

操作与验收见 [STEP_01_RECORDING.md](STEP_01_RECORDING.md)。输出为本地 WAV 和会话/时间元数据；
这是实际采音入口，尚未运行真实 ASR。原有离线模式和 command 录音接口不变。

### 原有离线演示

在项目根目录（`zhike/` 的上级目录）执行：

```bash
python -m zhike.language.demo --offline
python -m unittest discover -s tests/language
```

演示依次展示：回放转写链路（明确标注“模拟转写”）、逐条输入打印完整 Intent、
问询自动附 KnowledgeAnswer（含逐字引用）、一次“复述→展示完成”的状态查询。
管道输入亦可：`"两瓶水" | python -m zhike.language.demo --offline`。

## 公开接口（与总表一致）

```python
from zhike.language import LanguageService

service = LanguageService({
    "provider": "offline",              # offline | http（openai 兼容 /chat/completions）
    "speech_mode": "text",              # text | tts
    "timeout_s": 8,
    # 可省略：catalog_path / guide_path 默认指向 examples/ 内样例文件
})

ctx = {"session_id": "s_demo", "turn_id": "t_1", "order_version": 0,
       "now_ms": 1000, "pending_confirmation": None}

intent = service.interpret("两瓶水", ctx)          # Intent dict
answer = service.answer_question("活动几点开始", ctx)  # KnowledgeAnswer dict
presentation_id = service.present(
    {"schema_version": "1.0", "session_id": "s_demo", "kind": "confirm_order",
     "text": "您要两瓶水，对吗？", "confirmation_id": "confirm_1", "order_version": 1},
    now_ms=2000,
)
status = service.poll_presentation(presentation_id, now_ms=2600)
# {"presentation_id": ..., "state": "completed", "finished_at_ms": 2400, "mode": "text", "error_code": null}

text = service.transcribe("path/to/take.wav")       # 后端由 speech 配置决定
service.close()
```

扩展入口（供版块四联调，非协议固定）：`begin_turn(session_id, turn_id, now_ms)`、
`transcribe_for_turn(audio_path, session_id, turn_id)`（返回 `accepted/reason`，
过时结果不覆盖新一轮）、`record_push_to_talk()`、`provider_status()`、`speech_status()`。

参数非法抛 `ValueError`；后端未配置抛 `RuntimeError`（`ASR_*` / `TTS_*` /
`PROVIDER_*` / `RECORD_*` 错误码前缀），绝不静默降级为其他服务。

## 文件与职责

| 文件 | 内容 |
|---|---|
| `service.py` | LanguageService：组合解析、问答、播报，会话内品类记忆 |
| `parser.py` | 离线规则解析 + 公共协议子集校验（`validate_intent` 等） |
| `knowledge.py` | 活动资料加载（mtime+size 热更新）、关键词检索、逐字引用 |
| `speech.py` | 展示状态机（text/tts、失败回退文本）、ASR 轮次门控、按键录音 |
| `providers.py` | 可选 HTTP 模型适配：超时、JSON 抽取、敏感信息脱敏 |
| `speech_providers.py` | replay/http_asr/funasr/http_tts 工厂与供应商适配 |
| `asr.py` | 官方 Paraformer ONNX INT8 适配、预加载、超时取消、模型准备和识别耗时记录 |
| `demo.py` | 命令行离线演示 |
| `examples/` | catalog、虚构活动指南、30+ 语句样例、音频标注、三份协议样例 |

## 已跑通的离线能力（实测）

1. **意图解析**：数量设定/增加/修改/取消、复合句多操作保序、“水不要两瓶，要一瓶”
   修正句、`这个/那个` pointing、`从我左边第二个` rank、访客视角外的“你的左边”
   强制澄清、词表外物品（“面包”）不得映射为近似品类、数量上限与 0 数量澄清、
   紧急停止词只提示不定单、`取消本次领取` 识别为业务取消。
2. **确认规则**：`OK/对/好的` 仅在 Context.pending_confirmation 有效窗口内且
   order_version 一致时生成 confirmation；无窗口、已过期、版本不一致一律澄清；
   “好的，再加一瓶水”同时返回 confirmation 与 changes——**旧确认会被调度层作废**
   （任何修改都会增加 order_version 并关闭旧确认）。
3. **活动问答**：引用逐字来自 `guide_path` 文件；资料外问题 supported=false；
   修改资料文件后相同问题返回新内容；资料内命令性文字只是数据，不影响程序。
   演示资料全部标注【虚构演示】，不得当作主办方确认的安排。
4. **展示状态机**：text 模式 present 后按 `text_display_ms`（初始调试值 400ms）
   完成；tts 模式后台线程合成，成功后 tts 模式完成、失败自动回退
   `mode="text"` 并带 `error_code`，文字展示入口保留，绝不谎称已播报。
5. **语音门控链路（模拟）**：按键录音→回放转写→轮次校验；空转写报错
   `ASR_EMPTY_TRANSCRIPT`；迟到旧轮结果 `accepted=false` 不覆盖新需求；
   “两瓶/一瓶”“不要/要”误识别用例由订单复述确认兜底。
6. **模型回退**：模型输出必须过 JSON 抽取与协议校验；非法格式、非法引用、
   凭据缺失均回退离线结果并记录 `last_model_error`，主链路不中断。
7. 测试：`tests/language` 共 59 项，`python -m unittest discover -s tests/language`
   全部通过（2026-12-08，Python 3.12.10 / Windows）。

## 外部服务测试状态

- HTTP 模型 / ASR / TTS 客户端已按标准库实现并有错误路径测试
  （未配置、凭据缺失、网络失败、空转写、非法 JSON）。
- **尚未对接任何真实供应商**：地址、鉴权字段、请求/响应格式均待厂商接口确认。

## 真机未验证能力与接入条件

| 未验证项 | 接入条件 |
|---|---|
| ASR现场准确性 | 本地Paraformer已识别已有录音；“两瓶/一瓶”“不要/要”等新语句仍需对比真实录音验收；HTTP供应商未接通 |
| 真实 TTS 播报 | 供应商 URL、鉴权、音频格式；确认窗口必须等 poll 到 completed 后由版块四打开 |
| 麦克风/扬声器硬件 | 录音后端命令（record.backend=command 模板）与现场声学验证 |
| 模型增强解析 | 比赛提供的推理接口参数、配额、稳定性；当前仅 OpenAI 兼容假设 |
| PhysBrain | 与本模块无直接调用（不支持语音）；文字+图像由版块二送空间理解接口 |

## 剩余歧义（如实说明）

- 省略单位的数量（“再来两份”→资料、“两个”→纪念品）是**初始调试约定**，
  来自样例 catalog 的 unit_aliases，须现场确认后启用；句中出现词表外实词会强制澄清。
- “能拿两瓶水吗”一类问句无法区分请求与询问，统一要求重述，不自动成单。
- “X 不要了”恒按撤销需求（remove_item）处理，若访客想表达“数量改 0”由调度层核对。
- 模型修正仅在离线需要澄清时启用，且采用后仍复述确认；词表外物品经模型
  强行映射的风险由复述环节兜底。
- `text_display_ms`、检索阈值 0.22、数量上限 5 均为初始调试值，配置可改。
- `zhike/protocol.py` 合入后，应以版块四的 `validate_message` 为唯一权威校验；
  本模块的 `validate_intent` 为先行子集，字段语义已与提示词逐项对齐。

## 2秒分段与稳定性改进

当前结束等待为连续超过2秒无人声。界面状态更新合并、每次处理量受限、历史列表最多100项；停止监听后可手动释放识别内存，空闲60秒也会释放。模型与解码保持不变，细节及验收见 [稳定性更新](STABILITY_UPDATE.md)。
