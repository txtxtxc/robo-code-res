# vision_assist（本仓库内的本地视觉辅助服务）

> 随 `lite_mcp_server` 仓库一起分发，是同一仓库里的**独立进程**，不依赖 ROS。
> 与 `physbrain_mcp` 并列：**本地几何走 vision_assist，对象定位走 physbrain_mcp**。

一个常驻的 MCP 服务（Streamable HTTP + Bearer Token），把比赛现场的几件"固定机位
视觉小事"收成 7 个工具。核心思路：**能用确定性算法判的，绝不问大模型。**

```
agent ──MCP(HTTP, Bearer)──► vision_assist
                               ├─ va_capabilities   体检：模块/模型/physbrain/guard
                               ├─ va_slots          放物区空/占（空白帧差分）
                               ├─ va_stock          货架物体定位（色相 + 连通域）
                               ├─ va_hand           手部 21 关键点（hand/1）
                               ├─ va_menu_init      菜单卡会话标定（session/1）
                               ├─ va_menu_judge     指尖选卡判定
                               └─ va_guard_status   guard 决策文件只读钩子
```

## 1. 启动

```bash
cd lite_ws/src/lite_mcp_server
export PHYSBRAIN_MCP_TOKEN='<你组的 token>'   # 官方远端需要；不要写进 yaml
python -m vision_assist -c config/vision_assist.yaml            # 默认 127.0.0.1:8810
python -m vision_assist -c config/vision_assist.yaml --print-config
# 或 console script：
vision-assist-mcp -c config/vision_assist.yaml
```

图像/会话/调试图路径必须落在 `images.allow_dirs`（默认 `/tmp`）内；
`get_camera_image(save_path=/tmp/...)` 存的帧可以直接当 `image_path` 用。

## 2. 与 physbrain_mcp 的关系

两个工具点是**显式开启**的顾问，默认关闭：

| 工具 | 开关 | 行为 |
|---|---|---|
| `va_stock` | `confirm_brands=true` | 每个品牌调一次 `pb_locate`，点落在哪个货品框就记到哪个 id；只在 `label_hint=null` 的模糊场景有用 |
| `va_menu_judge` | `consult_physbrain=true` | 本地判 `ambiguous/unknown` 时，额外问一次"指尖在哪"作旁证 |

顾问结果一律标 `advisory`，**本地判定不被覆盖**。physbrain 的缺席报告是 best-effort
（模型空货架也可能自信地给点），所以要结合调试图人工确认。

连 physbrain 的地址与 token 在 `physbrain` 段；token 未配时回退环境变量
`PHYSBRAIN_MCP_TOKEN`（与 physbrain 部署只配一份）。

指向**另一台机器**的 physbrain（如 `http://192.168.x.x:8823/mcp`）也可以直接用：
`pb_locate` 的 `image_path` 是在 physbrain 服务端解析的，客户端检测到非本机地址时
会自己读文件改发 `image_base64`，不需要调用方关心。token 用环境变量
`PHYSBRAIN_MCP_URL` / `PHYSBRAIN_MCP_TOKEN` 传入，不要写进仓库里的 yaml。

## 3. guard 预留接入（本服务不安装 guard）

guard 目前不稳定，**没有**随本服务安装。预留方式是文件接口：

1. 外部 guard 进程自己跑（输入：MCP get_status、hand/1、相机帧；输出每帧一个 JSON），
   用其 `--decision-file` 原子写入 `/tmp/guard_decision.json`（路径可在
   `guard.decision_file` 改）；
2. `va_guard_status` 只读该文件，回报 `installed/fresh/gate/action` 与陈旧告警；
3. 控制侧将来按 `gate/action`（`BLOCK`+`hold` → `hold()` 等）自行执行。

**本服务从不写决策、从不调 hold/disarm、从不启动 guard。** 文件不存在=未接入（正常态）；
文件过期必须当"没有决策"，不能当 `CLEAR`。

guard/1 契约（与附件 `vision/guard.py` 输出同构）：

```json
{"ok": true, "schema": "guard/1", "ts": 1765600000.0,
 "phase": "IDLE|PREFLIGHT|MOVING|HOLD|HANDOVER|FAULT",
 "phase_source": "mcp|override|default",
 "gate": "CLEAR|CAUTION|BLOCK", "action": "none|slow|hold|disarm",
 "speed_scale": 1.0, "reason": "...", "evidence": {}, "counters": {}, "warnings": []}
```

## 4. 依赖与安装

主线依赖（numpy/Pillow）跟随系统；**mediapipe 不进系统环境**——它对 numpy 大版本敏感，
和 ROS 栈混装会把系统 matplotlib 带崩。隔离安装：

```bash
python3 -m pip install --target lite_ws/.vision_deps --ignore-installed \
    "mediapipe>=0.10.14,<1.0" -i https://pypi.tuna.tsinghua.edu.cn/simple
```

然后把 `config/vision_assist.yaml` 的 `mediapipe.deps_dir` 指过去
（或环境变量 `VISION_ASSIST_MEDIAPIPE_DEPS`）。缺 mediapipe 不阻止服务启动，
`va_capabilities` 会如实报告哪个模块没就绪。

手部模型 `attach/models/hand_landmarker.task` 随包安装（`setup.py` package_data）；
`mediapipe.task_model` 留空自动找它。

## 5. 契约与文件

| 输出 | schema | 来源 |
|---|---|---|
| 菜单会话 | `session/1` | `va_menu_init` 写入 JSON |
| 手部关键点 | `hand/1` | `va_hand` |
| 放物区 | `slots/1` | `va_slots` |
| 货架 | `stock/1` | `va_stock` |
| guard 决策（只读） | `guard/1` | 外部 guard 进程写入 |

vendored 算法在 `attach/`（`menu_locator/hand_vis/slots/stock`，逻辑未改动）。
`attach/guard.py` **不随包**：guard 接入走上面的文件接口。

## 6. 已知限制

- 固定机位假设：放物区差分与菜单会话都绑定相机位置与宽高比；机位一动必须重标定；
- 货架牌子是色相猜测（可乐红与芬达橙只差约 25°，可能返回 `null` 而不是硬猜）；
- 单目无深度：本服务不给米制坐标（要米制走 RealSense 工具或操作员实测）；
- physbrain 顾问受模型机可用性影响：模型机不在线时两个顾问开关会报 `reachable=false`，
  本地工具不受影响。

## 7. 测试

```bash
python -m pytest --noconftest -q tests/test_vision_assist.py   # 离线契约测试
```

覆盖：配置环境变量覆盖、guard/1 钩子（缺失/新鲜/过期/schema 不符）、沙箱越界拒绝、
合成图 slots 端到端、manual-cards 会话生成、physbrain 离线不抛异常、docstring 三段式守则。
