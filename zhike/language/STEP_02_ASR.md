# 第二阶段：FunASR 与中文 Paraformer

目标：已保存的 WAV → 真实中文文字 → 在终端和窗口显示，并保留对应录音。此阶段不发送 Agent 请求，不提交任务或机器人动作。

## 技术选择

使用 FunASR 官方 GitHub 的 `runtime/python/onnxruntime` 组件，`funasr-onnx==0.4.12`，加载官方已导出的中文 Paraformer INT8 模型，CPU 推理。没有自行编写声学模型、解码器或特征提取器；项目代码负责采集、进程管理和结果显示。已有人声分段使用 WebRTC VAD：连续超过2秒无人声保存一段，再送给 ASR。

先完成一段，随后显示最终文字。Demo在说话前预加载并预热模型，后续轮次复用进程。只给识别器去掉末尾长静音、保留300ms余量，原始录音完整保存。首次准备需下载模型，日常识别在本地进行。

## 安装与模型准备

从项目根目录运行：

```powershell
.\.venv-language\Scripts\python.exe -m pip install -r zhike/language/requirements-asr.txt
.\.venv-language\Scripts\python.exe -m zhike.language.asr --prepare
```

也可以双击本目录 `安装ASR并准备模型.cmd`，自动切换到项目根目录，安装依赖并下载模型。

模型保存到 `runtime/language/models/paraformer-zh-onnx-int8`，包含官方 `model_quant.onnx`、`config.yaml`、`am.mvn`、`tokens.json`，路径登记在 `runtime/language/asr_model.json`。每个下载文件记录来源、大小和SHA256；重新准备时校验本地文件，避免重复下载。缺模型时明确报错，不在采音过程中隐式下载。

## 先识别已有录音

```powershell
.\.venv-language\Scripts\python.exe -m zhike.language.asr --latest
```

或明确指定文件：

```powershell
.\.venv-language\Scripts\python.exe -m zhike.language.asr --audio "runtime/language/recordings/take_实际编号/audio.wav"
```

终端显示“识别文字”，同时在音频旁保存 `transcript.json`。原始 `metadata.json` 与录音不被改写。输入要求为16000Hz、单声道、PCM16 WAV；现有录音工具已产生该格式。

## 接自动录音窗口

双击本目录 **`启动语音转文字Demo.cmd`**，入口不依赖当前终端位置。该入口默认启用ASR并预加载模型；原 `启动声音模块.cmd` 保留原录音入口。

1. 等待“模型已就绪 · 本地 Paraformer INT8”，Demo已默认勾选自动转文字。
2. 开始监听，说完后安静超过2秒。
3. 录音继续进行，已结束片段进入后台识别队列。
4. 点击录音列表项，在详情里查看识别文字。列表保留多段，某一段结果不会冒充另一段。
5. 自然静音结束的片段才自动识别；手动停止、时长上限或采集异常片段可由人选择核对，不自动当作完整指令。

也可选中某段后点击“识别所选录音”。识别队列最多积压4项，满时保留录音并提示稍后手动识别，不无限增长内存。

## 现有服务接入

```python
from zhike.language import LanguageService

service = LanguageService({
    "provider": "offline",
    "speech_mode": "text",
    "speech": {"asr": "funasr", "asr_options": {
        "timeout_s": 60, "load_timeout_s": 180, "ncpu": 4
    }},
})
try:
    text = service.transcribe("path/to/audio.wav")
    print(text)
finally:
    service.close()
```

放入 Windows 脚本时，应在 `if __name__ == "__main__":` 中创建/调用服务，以便模型子进程正常启动。工厂沿用 `speech_providers.create_transcriber`，旧 replay/http_asr 后端仍可选择。

## 输出与边界

- `text` 是模型原始最终转写，不擅自修正数量、物品和否定。
- `word_spans=[]`，`timing_quality=approximate`：当前未提供经过验证的词级对齐，不伪造精确时间。
- `asr_status=final` 只说明此段识别完成，不代表用户确认了任务或文本一定正确。
- `agent_submitted=false`：没有发送 Agent、PhysBrain 或机器人请求。
- `inference_s` 是官方模型推理调用的耗时；`elapsed_s` 是识别适配器总耗时（冷启动时含模型加载）；`end_to_text_s` 是自动模式最后检测人声至结果产生的时间，包含2秒静音等待、队列和识别。
- 每段保存 session_id、turn_id 和采集区间；下一阶段按团队公共协议交接，不新增私有网络协议。
- 模型运行在独立子进程中：加载、推理都有超时。超时关闭本次模型进程，明确报错，不返回假转写；后续可重试加载。
- 主界面与录音不等待识别。关闭窗口会取消排队项及正在等待的模型请求，再释放模型进程。

## 验收

分别录三段：“我要两瓶水”“不要两瓶，改成一瓶”“这个来两份”。逐段回放并对比原始识别文字，记录是否丢失数字和否定词。再测试连续说两句话、空音频、缺模型、识别超时和旧轮次结果。

先保证文字能真实识别，再做 Agent 通信及多目标理解。识别错误由后续复述确认兜底，但不能据此跳过识别准确率测量。

## 延迟验收口径

之前用户要求连续超过2秒无人声才结束，所以最终文字最早也要在说完约2秒后出现。这个等待不等于ASR推理用了2秒。Demo同时显示“模型识别耗时”和“最后人声到文字”，避免混淆。用户未要求改动时保持2秒；如需更快的最终响应，需单独调整结束等待或采用带临时文字的流式方案。

验收时先等待模型就绪，连续录三条语句，分别记录模型耗时和正确文字。不同语句长度、CPU负载会影响结果，不承诺未经测试的固定延迟。

依据：[FunASR 官方CPU ONNX推理文档](https://github.com/modelscope/FunASR/tree/main/runtime/python/onnxruntime)、[WebRTC VAD](https://github.com/daanzu/py-webrtcvad-wheels)。

## 当前验证记录

2026-12-10：85项语言模块测试通过，依赖一致性检查通过；包括ASR格式、缺模型、超时/取消、空转写、官方runtime返回解析、仅裁剪推理视图保留原始录音、异常片段不自动提交等测试。

已完成真实模型测试：本机已有4.82秒真实录音，CPU INT8连续识别三次，模型耗时0.172/0.109/0.141秒，中位数0.141秒；三次转写一致。模型加载及预热7.58秒，发生在开始听用户说话之前。没有人工提供的逐字参考文本，因此不据此宣称准确率。

延迟报告保存于 `runtime/language/asr_benchmark.json`，各次真实转写保存在报告和录音旁 `transcript.json`。重新测量：

```powershell
.\.venv-language\Scripts\python.exe -m zhike.language.asr --latest --repeat 3
```

默认入口不在启动时录音。仍需用户验收新语句、静音分段和连续多轮行为。本次识别实测采用已有录音，没有擅自开启麦克风采集。

Demo验证：自动窗口已使用真实模型完成后台预加载、就绪状态与关闭释放检查；从其他工作目录调用Demo CMD的设备枚举模式成功。此检查未开启麦克风。
