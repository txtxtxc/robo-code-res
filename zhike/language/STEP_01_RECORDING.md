# 第一步：在电脑上录下真实声音

本步骤只验证麦克风采音、保存、回放。不进行 ASR（声音转文字），不调用 PhysBrain，也不控制机器人。

## 自动录音（推荐方式）

直接双击项目根目录的 **启动声音模块.cmd**。脚本自动定位项目根目录及独立 Python 环境，不依赖当前 PowerShell 所在文件夹。重复启动自动录音入口会提示使用已有窗口，避免多个自动录音程序争用麦克风；旧的手动录音工具仍需自行关闭。

1. 首次选择麦克风和输入通道，点击“开始监听”。以后按设备名称和音频接口恢复该选择，不依赖易变化的设备数字编号。
2. 显示“等待说话”时可开始说话。检测到持续的人声证据后自动开始该段，并保留最多 0.6 秒前置缓存。
3. **连续超过 2 秒未检测到人声**，自动结束并保存；2 秒内再次检测到人声会重新计时，仍属于同一段。
4. 保存后自动继续监听下一句话，录音列表显示每次结果。
5. 点击“停止监听”，等待释放麦克风后，选择列表中的录音并回放。监听期间禁用本窗口回放，避免把回放误录成新语音。

这里采用本地 WebRTC VAD 人声活动检测，不是单纯音量阈值。每帧 30ms，最近 5 帧中至少 3 帧判为人声触发开始；实际静音结束在 2.01 秒左右触发，落盘与界面更新另有耗时。无需云端服务或下载大模型。

声音清晰不等于 VAD 已验证：旁人讲话、电视人声可能触发，嘈杂场景也可能误判。非常短或很轻的词可能未达到起始条件，需要现场测试；这些参数是初始工程配置。

### 结束与保存规则

| 情况 | 行为 | metadata.stop_reason |
|---|---|---|
| 一直无人声 | 仅保留短缓存，不创建空白录音 | 无 |
| 人声之后连续 >2 秒无声 | 保存后继续监听 | silence_timeout |
| 还在记录时点击停止或关闭窗口 | 保存当前片段，停止监听 | user_stop |
| 单段达到 60 秒 | 强制分段后继续监听，明确不是自然说完 | duration_limit |
| 输入丢帧等采集异常 | 停止监听；已开始的可恢复片段按异常保存 | capture_error |

每段保留前置缓存和末尾等待音频，不剪掉内部停顿。`completed_by_silence` 只有自然静音结束时为 true；后续 ASR/调度必须区分强制结束和正常结束。保存到后台线程，不阻塞下一段采音；保存失败会显示错误并停止监听。

每段有独立 `turn_id`、编号和文件目录。元数据新增 `speech_started_at_ms`（检测到的人声起点）、`last_voice_ended_at_ms`（最后人声结束）、`segment_finalized_at_ms`（分段决定时间）及 VAD 配置。`capture_started_at_ms`/`capture_ended_at_ms` 对应包含前后缓存的音频区间。人声时间由检测与音频帧推算，仍不等于硬件同步或字级时间戳。

设置保存在 `runtime/language/recorder_settings.json`；录音仍在 `runtime/language/recordings/`。会话锁 `automatic_recorder.lock` 文件存在不代表进程仍运行，实际锁由操作系统在进程退出时释放。

### 自动模式验收

- 保持安静 10 秒：列表不应增加录音。
- 说一句话后停顿 1 秒，继续说：应保存成同一段。
- 说完安静超过 2 秒：列表应新增一段，再次说话应生成下一段。
- 回放检查开头是否完整；确认文件中保留约 2 秒尾部等待，这是预期。
- 连续开始/停止两次，并关闭重开：设备选择应恢复，录音不覆盖。
- 测试时关闭旧录音窗口和外放，结束后点击停止监听。

本地依赖新增 `webrtcvad-wheels 2.0.14.post1`。参考：[WebRTC VAD 用法及支持的音频格式](https://github.com/daanzu/py-webrtcvad-wheels)。

验证记录（2026-12-10）：75 项语言模块测试通过，依赖检查通过；从项目外层工作子目录调用根目录启动脚本可正常列出设备；自动窗口构建与事件循环检查通过。对已有一段真实录音离线运行 VAD 检测到 68 帧人声，末尾补入 6 秒静音后得到 silence_timeout 分段。该检查未开启麦克风、不修改原录音，不替代现场连续监听验收。用户已确认之前的手动录音回放清晰。

以下保留原手动录音方式，便于对照排查。

## 1. 打开程序

在项目根目录运行：

```powershell
.\.venv-language\Scripts\python.exe -m zhike.language.recording_app
```

也可以双击本目录的 `启动录音检查.cmd`。打开窗口不会自动录音，只有点击“开始录音”才会采集。

若换了一台电脑，需要先建立环境并安装依赖：

```powershell
python -m venv .venv-language
.\.venv-language\Scripts\python.exe -m pip install -r zhike/language/requirements-recording.txt
```

## 2. 选麦克风

1. Windows「设置 → 系统 → 声音 → 输入」确认麦克风可用。
2. Windows「隐私和安全性 → 麦克风」允许桌面应用访问。
3. 界面选择设备；同一麦克风可能因 MME/WASAPI 等音频接口出现多次，这是正常现象。
4. 通常输入通道设为 1，录音上限设为 10 秒。
5. 对于多通道麦克风阵列，应按设备文档选择处理后语音通道；不要默认多个通道可以平均混合。

程序按设备报告的默认采样率采集，并检查通道/采样率是否受支持。如果单声道流不受支持，会尝试双声道流，但只取明确选择的输入通道。

只列设备、不录音的命令：

```powershell
.\.venv-language\Scripts\python.exe -m zhike.language.recording_app --list-devices
```

本机检查已发现 `麦克风阵列 (Realtek(R) Audio)`，其中 MME 条目是系统默认输入，
WASAPI 条目报告默认 48000 Hz。设备编号可能在重新插拔或重启后变化，以界面为准。

## 3. 录三条测试语句

每条单独录制：点击“开始录音”，看到“正在录音”后说话，说完点击“停止并保存”，然后点击“回放这段录音”。

1. 我要两瓶水。
2. 不要两瓶，改成一瓶。
3. 这个来两份。

录音达到所设时长自动停止。启动下一次录音会先停止回放，减少扬声器声音被录进去的机会。此步骤不提供持续监听或唤醒词。

## 4. 输出文件

每次录音生成独立目录，旧录音不会被覆盖：

```text
runtime/language/recordings/take_<唯一编号>/
  original.wav    # 原始采样率、所选通道的 PCM16 音频
  audio.wav       # 真正重采样为 16000 Hz、单声道、PCM16，供下一步 ASR 使用
  metadata.json   # 本次录音对应的会话、轮次、设备、时间和诊断信息
```

音频保存在本机，程序不上传文件。`source=microphone` 表示真实设备采集，`asr_performed=false` 表示尚未进行识别。

`session_id`、`turn_id` 用于后续音画关联。此独立工具自动生成本地检查会话编号；接入项目调度后，应由调度层传入正式编号和共同的 `clock_ms`。

`capture_started_at_ms` / `capture_ended_at_ms` 是主机采集区间估计，受设备缓冲影响，不是精确的每个字的发声时间。跨电脑必须做时间轴换算；出现采集溢出/丢帧时，不用该段做精确音画关联。

## 5. 你需要人工确认的结果

- 回放确实是自己刚说的话，开头和结尾完整。
- 人声足够清楚，没有明显爆音、持续电流声或长段缺失。
- 三条语句分别保存到不同目录，`audio.wav` 能正常播放。

音量条有变化只说明存在输入信号；没有“音量低”提示也不等于语音质量合格。程序的音量阈值只是初始排查值，应以回放为准。

如果没有声音：检查设备、静音开关、权限及输入通道。如果无法打开设备：关闭占用麦克风的应用，或选择同名设备的另一音频接口。不要把“立体声混音”等系统回放输入误选成人声麦克风。

## 6. 与现有模块的连接

新增 `recording.record_microphone(...) -> dict` 是录音组件，返回音频路径和采集元数据。它不修改公共协议，不生成 Intent。后续真实 ASR 读取结果中的 `audio_path`，转写后交给现有 `LanguageService.interpret()`。

原有 `LanguageService.record_push_to_talk()` 的 command 后端继续保留；本次图形工具直接调用新组件，尚未改变该扩展接口的行为。

## 7. 验证方式与限制

```powershell
.\.venv-language\Scripts\python.exe -m unittest discover -s tests/language
```

录音测试用合成信号检查 WAV 格式、48 kHz/44.1 kHz 到 16 kHz 的真实重采样、音调与时长、削波、空数据和文件不覆盖。测试不会打开麦克风；通过测试不代表真实人声采集已经验收。

本次环境安装版本：Python 3.12.10、sounddevice 0.5.6、NumPy 2.5.5、SciPy 1.18.1。
设备枚举和隐藏窗口构建/事件循环检查已通过；尚未进行真人录音及听感验证。

本阶段结束条件是你完成三段真实录音并回放确认。下一阶段接入本地 ASR，将这些真实录音转成文字，再验证数量和否定表达。

实现参考：[sounddevice 输入流](https://python-sounddevice.readthedocs.io/en/latest/api/streams.html)、[设备检查](https://python-sounddevice.readthedocs.io/en/latest/api/checking-hardware.html)、[SciPy 重采样](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.resample_poly.html)。
