> 2026-12-12 全链路复查后的行为变更：以下历史验收/示例中的 `completed → done` 不再是默认规则。当前必须为全部绑定步骤显式提供 `placement_verified=true` 与 `safe_for_pickup=true`；控制完成本身只进遥测。显示确认须绑定同一会话/版本/确认ID，并等待 `presented` 回执。所有旧现场记录仅说明当时版本，不能证明当前机器人、相机或网络状态。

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
| tests/infrastructure | 46 | OK（第 9 节的桥 17 项在内） |
| tests/orchestration | 74 | OK（1.0 s，`160e199` 带进来的屏显状态机） |
| tests/qianduan_demo1 | 25 | OK（`310ec69`，Chen 的语音面板） |

合计 619 项（2026-12-12 复跑，含第 9 节新增的 17 项），全部通过；本分支 `qoder_agent` 已并入 `origin/ctl_language`（`b4e6751`），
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

## 8. 网关只读烟测（2026-12-12 真机已跑通）

### 8.1 起栈前先把 CAN 单独验一遍

`candump` 5 s 抓不到帧不等于线没接好——**Robstride 驱动不主动播，被轮询才回**，
栈没起时总线静默是预期行为。用仓库自带的只读枚举工具问一遍才作数：

```bash
cd /home/txc/lite-community
export LD_LIBRARY_PATH="/opt/ros/jazzy/lib:$(ls -d lite_ws/install/*/lib | tr '\n' ':')$LD_LIBRARY_PATH"
lite_ws/install/lite_driver/lib/lite_driver/robstride_discover --iface can0 --scan-from 1 --scan-to 32
lite_ws/install/lite_driver/lib/lite_driver/robstride_discover --iface can1 --scan-from 1 --scan-to 32
```

实测：can0 找到 **id 11–18**，can1 找到 **id 21–28**，各 8 个执行器，
`bus stats: rx=8 tx=32 rx_dropped=0 tx_failed=0`。
→ **夹爪 18/28 在总线上**，16 个关节齐全；这个工具自己写明
"Read-only; will not enable, disable, or command motion"，比先起栈再发现问题安全。

### 8.2 起栈（本次实际用的三条命令）

```bash
cd /home/txc/lite-community && source tools/env.sh      # ROS_DOMAIN_ID=11
# ① 底层（电机使能、zero_torque active，臂会变软）
ros2 launch lite_bringup lite_bringup.launch.py use_fake_hardware:=false \
    mode:=arms_grippers can_interface_left:=can0 can_interface_right:=can1 \
    controller:=modes control_mode:=mit source_names:=lite_move_controller
./tools/wait_stack_ready.sh                              # 就绪才继续
# ② MCP 服务（本次没起 lite_move_controller，见 8.4）
ros2 launch lite_mcp_server motion_server.launch.py mcp_host:=127.0.0.1 \
    mcp_port:=8765 pose_frame:=world_root planner:=moveit \
    enable_moveit_planner:=true planner_autostart:=false
# ③ 头部相机（清掉 camera block）
ros2 run usb_cam usb_cam_node_exe --ros-args \
    -r __ns:=/deepcybo/lite/camera/head -r __node:=head_camera \
    --params-file lite_ws/src/lite_vision_ros2/src/usb_cam-main/config/params_agent.yaml
ros2 launch lite_frame_service frame_server.launch.py
```

- `wait_stack_ready.sh` 的输出：`✓ 就绪（MIT 组）：zero_torque=active，hold=inactive，
  tracking=inactive，/joint_states 100.009 Hz`。
- `hold_controller` 起栈日志里就写着**纯阻尼模式：机械臂会在自重下按 Kd 限速缓慢下沉**
  （Kp=0，重力前馈关，Kd 0.5–5.0）——不是故障，但人得在旁边。
- 本交付里**没有** `camera_selector.launch.py`（`params_agent.yaml` 的注释引用了它），
  所以采集侧手搓了第 ③ 条的 `-r __ns:=`；话题对上 `frame_service.yaml` 里的
  `/deepcybo/lite/camera/head/image_raw/compressed` 即可，腕部两路没有发布者。
- 服务端日志：`MCP 已启动：http://127.0.0.1:8765/mcp auth=无（仅 loopback）`——
  本机 loopback 下 token 根本没被校验，烟测仍然带 `file:mcp_token` 只是为了和跨机部署一致。
- 日志落在 `.work/qoder_bringup.log` / `qoder_mcp.log` / `qoder_cam.log` /
  `qoder_frame_service.log`，JSON 报告 `.work/qoder_gateway_smoke.json`（都不入仓）。

### 8.3 `gateway_smoke.py` 真机结果

见 [README.md](README.md) 的「2026-12-12 真机实测」：8 步里 7 步 ✓，只有
`get_depth_image` 如实失败；`la probe_readonly pass=9 degraded=1 block=1`、
`arm(False) → NOT_ARMED`、**守卫拦截 0 项**、退出码 0。
三条待看事项当场有答案：工具 **18** 个、关节 **16** 个（`age_s≈0.005 s`）、
`get_camera_image` **`images=1`**（裸列表桥接成立，640×360 / 18 KB / age 0.1 s / 源 1280×720 @ 9.9 Hz）。

修完形状后 `--fake` 也改成逐字段照抄真机载荷，因此假传输的判定与真机完全一致
（`block` 只来自 depth）——`tests/infrastructure` 里把它钉成了断言，以后真机形状一变，
测试先红。

### 8.4 仍未验证的

- **`lite_move_controller` 没起**：本次只读探测不需要它；但厂商的安全说明写着
  「本服务不做限幅，硬限位与急停在 `lite_move_controller`（limit_guard 与四道闸门）里」。
  也就是**现在这条链路没有任何软件限幅**，任何运动都必须先把 Move 起起来再说。
- 任何运动：没 arm、没动、没标定。收工用 `tools/safe_stop.sh`，不要 Ctrl-C。

## 9. 执行反馈 → 前台屏的桥（2026-12-12 热测）

代码 `zhike/infrastructure/robot_link.py`（`RobotLink` / `ScreenSink` / `reason_from`），
测试 `tests/infrastructure/test_robot_link.py` 17 项；`tests/infrastructure` 合计 46 项 OK。

映射只吃他们已有的六个事件名，不新增协议面：

| la 的反馈 | 屏上事件 | 说明 |
|---|---|---|
| `accepted` / `running` | — | 只进 `link.telemetry`，不打扰客人 |
| `completed`（该物品绑定的步骤全落定） | `done` | 同物品多条任务要数齐 |
| `failed` / `cancelled` / `unknown` / `rejected` | `miss` + `item_id` + 原文 `reason` | `cancelled` 走 miss 不走 reset：东西确实没送到，清单得留着补单 |
| 未登记 `item_id` 的步骤（复位、预定位…） | — | 屏上语义是「您还有 X 没拿」，没有 X 就不能发 |

### 9.1 物理屏热测（不是浏览器截图）

`HDMI-1-0` 800×800 @ `+2560+0`，`python3 -m zhike.orchestration.face` 的窗口 pid 96681；
抓图 `ffmpeg -f x11grab -video_size 800x800 -i :1+2560,0`，产物在 `runtime/hot_test/`（gitignore）。
脚本 `runtime/hot_test/hot_run.py` 是一次性的，不入库。

- **A 成功链**：`reset` → `order_updated`(纸杯×2) → `confirmed` → 屏进 `executing`
  （截图 `panel_a2_executing.png`：`(≧∇≦)` + 「好的，马上为您取」+ 纸杯 ×2 S1 ●）→
  mock 适配器 `submit` 后手动时钟轮询 **1280 次** → 桥自己推 `done` → 屏回 `idle`。
- **B 失败链**：`miss` 后屏进 `error`（`panel_b2_miss.png`：`O_o` +
  「您还有瓶装水没拿」+ 清单保留 water×1 S2 ●），`/api/state` 的
  `reason = "夹爪未触达：空抓"` 原文没被改写。
- **C 真机只读**：`McpGateway` 外面套 `gateway_smoke.ReadOnlyGuard`，
  `status` / `probe` / `health` 跑完屏状态 `error → error` 一字未动，
  桥推给屏的事件仍然只有 A/B 那两条；`probe` 与 8.3 完全一致
  （`pass=9 degraded=1 block=1`，block 只来自 depth）。

### 9.2 顺带钉死的两个事实

1. **`arm(False)` 的闸门在 la 的驱动里，不在守卫里**：`zhike/execution/drivers/mcp.py:204`
   对 `confirm is not True` 直接本地返回 `NOT_ARMED`，**连 `arm` 工具都不发**——
   本次守卫拦截 0 项就是这么来的。桥的 `arm(confirm=False)` 只是把这条透传出来，
   不做任何默认放行。
2. ⚠️ **原文原因目前上不了屏面**：`state.py` 把 `reason` 存进快照，但
   `zhike/orchestration/web/face.js:21` 是 `s.note || (state==="error" ? s.reason : "")`，
   而 error 态的 `note` 恒为「请确认后我继续」，于是 `reason` 只在 `/api/state` 可见。
   这属于**面向客人的文案决定**（前台屏不该印「夹爪未触达：空抓」这种工程术语），
   所以我没动 `zhike/orchestration`——要上屏建议加操作员态而不是改客人态。

### 9.3 还没做的

- 真机的运动反馈→屏：没 arm、没动，A/B 的 `done`/`miss` 由 mock 适配器喂；
  桥本身对 `mcp` 与 `mock` 两种 adapter 是同一条代码路径（见 `MockAdapterLoopTest`）。
- 操作员界面（下单→提交→单步）还没接：`RobotLink.register` 的 `命令/任务 → item_id`
  绑定目前由调用方给，桥不去猜订单内容。

### 9.4 第三方客户端的旁证（Qoder `prime-lite` 连接器）

栈起来后连接器多出了 18 个工具，用它独立读一次 `get_status`（与我的网关是两个客户端）：

- **`armed: false`、`counters.commands: 0`、`rejects: 0`、`plan_attempts: 0`**——
  服务端自己承认今天一条命令都没收到，这是"全程只读"最硬的旁证。
- `status.interfaces = ["joint_linear","pose_linear","pose_global"]`：规范接口名就在这儿，
  印证 §3 第 4 条——la 的 `probe.py:120` 该读 `status.interfaces`，不是
  `capabilities.interfaces` 那段给人读的散文。
- `limits`：线速度 0.05 m/s、角速度 0.5 rad/s、关节 0.5 rad/s、夹爪 0.02 m/s、单段 ≤ 30 s。
- `runtime.running: false`、`runtime.loop.ticks: 38176` 且 `dropped.no_action: 38176`、
  `arbiter.requested: hold / misses: 38176`、`downstream.available: false`——
  与 8.4 一致：**没起 `lite_move_controller`，MCP 侧也没有控制环在跑**，
  臂现在由 `zero_torque`（纯阻尼）托着，会按 Kd 缓慢下沉。
- `grippers.*.measured_m: null`、`gripper_travel_m: 0.047`：夹爪**位置回读**是空的，
  只有行程常数。抓没抓到东西不能靠夹爪反馈判断。
