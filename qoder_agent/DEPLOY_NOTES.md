# Ubuntu 本机部署与联调记录（2026-12-11）

记录一次性、可复现的事实：装了什么、怎么验证、数字是多少、还差什么。
所有命令都在 `robo-code-res-ctl`（`ctl_language` 工作区）根目录执行。

## 1. 环境

| 项 | 值 |
|---|---|
| OS | Ubuntu 24.04.4 LTS |
| Python | 3.12.3（系统解释器，未用 venv；ROS 2 兼容要求） |
| ROS | ROS 2 Jazzy，`ROS_DOMAIN_ID=11` |
| pip 模式 | PEP 668，需 `--break-system-packages` |

已装依赖（系统级）：

| 包 | 版本 |
|---|---|
| mcp | 2.3.0 |
| httpx2 | 2.18.1 |
| transitions | 0.9.3 |
| funasr-onnx | 0.4.12 |
| onnxruntime | 1.32.0 |
| librosa | 0.11.0 |
| numba | 0.61.2 |
| scipy | 1.17.1 |
| sounddevice | 0.5.6 |
| webrtcvad-wheels | 2.0.14.post1 |
| numpy | 1.26.4 |

```bash
python3 -m pip install --break-system-packages \
  transitions==0.9.3 funasr-onnx==0.4.12 librosa==0.11.0 numba==0.61.2 \
  onnxruntime==1.32.0 scipy==1.17.1 sounddevice webrtcvad-wheels \
  -i https://pypi.tuna.tsinghua.edu.cn/simple
```

## 2. PortAudio：无 sudo 方案

`sounddevice` 报 `OSError: PortAudio library not found`，直接导致 language 套件 2 项
error（真实 VAD / 播放过滤测试）和真机录音不可用。

系统装 `libportaudio2` 需要 sudo 密码；本次改用**用户目录解包**，不动系统：

```bash
mkdir -p /tmp/pa && cd /tmp/pa
apt-get download libportaudio2                 # 无需 root，写入当前目录
cd <repo>/robo-code-res-ctl
mkdir -p runtime/ubuntu_edition/.local-lib
dpkg-deb -x /tmp/pa/libportaudio2_*.deb runtime/ubuntu_edition/.local-lib
# sounddevice 用 ctypes.util.find_library，还需一个 libportaudio.so 链接
ln -sf libportaudio.so.2 \
  runtime/ubuntu_edition/.local-lib/usr/lib/x86_64-linux-gnu/libportaudio.so
```

`runtime/ubuntu_edition/env.sh` 里：

```sh
_PA_LIB="<repo>/runtime/ubuntu_edition/.local-lib/usr/lib/x86_64-linux-gnu"
export LIBRARY_PATH="$_PA_LIB${LIBRARY_PATH:+:$LIBRARY_PATH}"   # gcc 回退查找
export LD_LIBRARY_PATH="$_PA_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"  # dlopen
```

验证：

```bash
source runtime/ubuntu_edition/env.sh
python3 -c "import sounddevice; print(sounddevice.get_portaudio_version())"
# (1246720, 'PortAudio V19.6.0-devel, revision 396fe4b...')
```

板载声卡（ALC256 Analog）1.5 s 采集成功。之后若允许 sudo，
`sudo apt-get install -y libportaudio2` 更干净，env.sh 里这两行可删。
注意 `LIBRARY_PATH` 会让 gcc 多一个库搜索路径，仅在本项目 shell 内生效。

## 3. ASR（FunASR Paraformer 中文 INT8）

- 模型：`runtime/language/models/paraformer-zh-onnx-int8/`
  `model_quant.onnx` = 238,380,216 B，sha256 前缀 `c3a06538f867c8e3`
- 配置：`runtime/language/asr_model.json`
- 预热/加载：1.48 s
- 真实语音（FunASR 官方 5.55 s 样本，16 kHz mono）：
  转写 **“欢迎大家来体验达摩院推出的语音识别模型”**
- 推理：中位 0.0889 s，最大 0.0903 s（约 62× 实时），报告 `runtime/language/asr_benchmark.json`

**注意**：`zhike/language/examples/audio/*.wav` 全部是 0.1 s 占位文件，
识别为空是预期行为，不代表模型故障。真实测试请用 `auto_recording_app --agent`
录制，或指定一段真实 16 kHz wav。

## 4. 理解 Agent（visual_language_agent）

```bash
python3 -m ubuntu_edition.cli understand --text "拿一瓶水"
#   route=language_only, state=ready, water×1, execution_authorized=false
python3 -m ubuntu_edition.cli understand --text "这个来两瓶"
#   route=visual, state=waiting_vision（camera.backend=none 时的预期）
```

状态机不会把定位结果说成已执行任务，也不自动确认；`execution_authorized` 恒为 false。

## 5. PhysBrain 实时链路

配置（本机 `ubuntu_edition/config.json`，未入仓）：`camera.backend=none`，
PhysBrain 走现场 MCP 端点，token 从 `PHYSBRAIN_MCP_TOKEN` 读取，`dry_run=true` 默认。

- SDK 兼容：mcp 2.3.0 下原代码报 `streamable_http_client() got an unexpected keyword
  argument 'headers'`；补丁见 `ubuntu_edition/physbrain.py:73`（style=headers / http_client 双路径）。
- `probe-physbrain --live`：`ok=true`，模型 `physbrain1.5:8b`。
- 端到端 `submit-goal`（单目标 `pb_locate`，真实图像）：
  - 结果：`ok=true, submitted=true`
  - 像素点 `(395.0, 435.2)`，图像 `790×468`
  - 服务端耗时 0.1 s
  - 返回标注图，已落盘 `runtime/ubuntu_edition/annotated/annotated-c9614d8cf7fe-0.jpg`
- 限制：`pb_locate` 只定位第一个目标，不代表整段任务被接受或机器人已投递；
  `image_path` 只认服务端 `/tmp`，远程必须 `image_base64`；单图 ≤ 12 MB；
  服务端 `max_concurrent=1`，冷启动可能 30–60 s（超时由 `physbrain.timeout_s=75` 覆盖）。

## 6. 测试统计

| 套件 | 数量 | 结果 |
|---|---|---|
| tests/execution | 204 | OK（10.6 s） |
| tests/language | 94 | OK |
| tests/ubuntu_edition | 53 | OK |
| tests/visual_language_agent | 109 | OK |
| tests/protocol | 14 | OK |
| tests/infrastructure | 27 | OK |
| tests/orchestration | 74 | OK（1.0 s，`160e199` 带进来的屏显状态机） |
| tests/qianduan_demo1 | 25 | OK（`310ec69`，Chen 的语音面板） |

合计 600 项，全部通过；本分支 `qoder_agent` 已并入 `origin/ctl_language`（`b4e6751`），
唯一冲突是 `zhike/orchestration/__init__.py` 的 add/add，按他们的包导出为准，
`mock_run` 只留作 `python3 -m zhike.orchestration.mock_run` 入口。
language 的 2 项 PortAudio error 已随第 2 节方案消失；跑测试前先
`source runtime/ubuntu_edition/env.sh`，否则会重新报那 2 个 error。

## 7. 真机测试清单（未执行，留给现场）

1. 机器人视觉服务在线后，把 `ubuntu_edition/config.json` 的
   `camera.backend` 从 `none` 改为 `ros2_service`（或 `ros2_topic`），跑
   `probe-camera` 应返回 frame_id/哈希/宽高。
2. `python3 -m zhike.language.auto_recording_app --agent`：说话 → VAD 自动截断 →
   ASR → 理解 Agent；视觉指代会停在 `waiting_vision`，等同帧图与 ml 观测。
3. PhysBrain 现场端点：`probe-physbrain --live` → `/tmp` 中放一帧或本地图走
   `submit-goal` → 核对标注图与点位。
4. 涉及机器人运动时，严格按 `qoder_agent/QODER-AGENT.md`：先 `capabilities`，
   小步、低速、有人看管、电源在手边；`stop()` 不是急停。

## 8. 网关只读烟测（本机已验证，真机待栈起来）

`qoder_agent/tools/gateway_smoke.py` 的两条本机结果，都是 2026-12-12 实测：

- `--fake`（假传输走同一套解析/桥接）：8 步只读全绿，`la probe_readonly: ok=True
  pass=9 degraded=2 block=0`，`arm(False) → NOT_ARMED`，守卫拦截 0 项，退出码 0。
  两条 degraded 是 `planning`（假数据没给 ready）与 `depth`（无 D435i），符合预期。
- 直连 `http://127.0.0.1:8765/mcp`（栈未启动）：8 步全部结构化
  `connection: ConnectError: All connection attempts failed`，退出码 1，
  **没有抛栈、没有重试风暴**；token 从 `file:mcp_token` 读到（38 B，不入仓）。

真机栈起来后要看的三件事，按顺序：

1. `tools/list` 是否 18 个工具齐全（缺 `get_depth_image` 属正常，缺 `arm` 说明
   launch 参数不对）。
2. `get_joint_state` 的 `joints=` 数量：**14 就是硬件侧只广播了臂关节**，
   la 的探测会坚持 16 维并报 block——这条要如实回给 la，不要靠改断言蒙过去。
3. `get_camera_image` 的 `age_s` 与 `images=1`：证明裸列表那条桥接在真机上成立。
