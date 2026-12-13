# 知客具身前台机器人 · 视觉模块交付包

> **本目录在代码仓库内只保留交付元数据**：`MANIFEST.json` / `deps.json` / `contracts/` / `examples/`。
> 包里的源码副本（`zhike/vision/`）与 7.5 MB 模型已移除，**源码以仓库的 `zhike/vision/` 为准**；
> `scripts/selfcheck_all.sh` 需在完整交付包（对外发放的 zip）内运行，单独在仓库里跑会因缺少包内路径而失败。
> 下面的正文描述的是**完整交付包**，保留原文以便对照。

> 面向：**在真机上跑视觉的 agent**（或人工）。
> 这个包只吃**图片文件**，不需要 ROS 2、不需要 CAN、不需要机械臂在线。
> 相机取图（MCP `get_camera_image` 或相机节点存盘）由你那边负责，把图片路径传进来即可。

- 交付版本：`2026-12-12`
- 目标环境：Ubuntu 24.04 x86-64 / 系统 python 3.12 / 头部单路相机 **960×540**
- 已验证：合成自测全过、24 张历史照片回归与基准逐条一致；**尚未在真机图像上验证**（这正是把包交给你的原因）

---

## 0. 一页速览（TLDR）

```bash
# ① 装依赖（不需要 sudo；缺 pip 会自己装到 ~/.local）
bash zhike/vision/setup_linux.sh

# ② 自检（应四项都 OK）
python3 zhike/vision/menu_locator.py --check

# ③ 五个模块各自的自测（应 ALL PASS）
bash scripts/selfcheck_all.sh
```

装完之后，5 个命令覆盖 5 个能力（详见 §4）：

```bash
python3 zhike/vision/menu_locator.py --init 空白.jpg --save-session s.json   # 会话初始化
python3 zhike/vision/menu_locator.py --session s.json --image 指向.jpg       # 菜单卡指向
python3 zhike/vision/slots.py  --session s.json --image 当前.jpg --compact   # 放物区空/占
python3 zhike/vision/stock.py  --image 货架.jpg --roi 0,0.55,1,1 --compact   # 备货区定位
python3 zhike/vision/guard.py  --session s.json --image 当前.jpg --status st.json --compact  # 安全门
python3 zhike/vision/hand_vis.py --image 有手.jpg --debug 骨架.png           # 手部关键点
```

---

## 1. 包结构

```
vision-pkg-2026-12-12/
├── README.md                 ← 本文，先读这个
├── MANIFEST.json             ← 文件清单（每个文件的大小 + sha256）+ 入口 + 红线
├── deps.json                 ← 依赖安装规格（机器可读，见 §2）
├── contracts/                ← 5 份 JSON Schema（输出契约，见 §4）
│   ├── hand-1.schema.json
│   ├── slots-1.schema.json
│   ├── stock-1.schema.json
│   ├── guard-1.schema.json
│   └── zones-1.schema.json
├── examples/
│   ├── zones.example.json          ← 安全门的区域配置示例（由会话推导）
│   ├── status.moving.example.json  ← MCP get_status 快照示例（运动中）
│   ├── status.idle.example.json    ← 同上（静止）
│   └── phase.handover.example.json ← 调度覆盖阶段示例
├── scripts/
│   └── selfcheck_all.sh      ← 一键跑完所有自测
└── zhike/vision/
    ├── menu_locator.py       ← 主模块：菜单卡判定 + 会话 + 放物区（旧入口仍可用）
    ├── slots.py              ← 放物区空/占（独立入口）
    ├── stock.py              ← 备货区定位（独立入口）
    ├── hand_vis.py           ← 手部 21 关键点 + 骨架图（独立入口）
    ├── guard.py              ← 安全门（独立入口，默认不发任何指令）
    ├── setup_linux.sh        ← 免 sudo 装依赖
    └── models/hand_landmarker.task   ← MediaPipe 手部模型（7.5 MB，已附带，无需下载）
```

---

## 2. 安装依赖

### 2.1 一条命令

```bash
bash zhike/vision/setup_linux.sh
```

它做四件事，全部**不需要 root、不写系统 python 目录**：

1. 确认用的是 `/usr/bin/python3`（在 conda 里会提醒）；
2. 系统没有 pip 时，用 `get-pip.py` 装到 `~/.local`（Ubuntu 24.04 默认确实没有 pip）；
3. 把 `numpy<2` / `Pillow` / `mediapipe>=0.10.14,<1.0` 装进 **`.pydeps-linux/`**（仓库内，卸载就是删这个目录）；
4. 检查模型文件在不在（本包已带，正常不会联网下载），最后跑一遍 `--check`。

想换源：`MIRROR=https://pypi.org/simple bash zhike/vision/setup_linux.sh`
只看不装：`bash zhike/vision/setup_linux.sh --check-only`

### 2.2 机器可读的规格：`deps.json`

如果你要自动处理安装，读 `deps.json` 就够，里面写了：

| 字段 | 内容 |
|---|---|
| `target` | Ubuntu 24.04 / python 3.12 / x86_64 / **无需 root** |
| `one_shot.command` | 一键脚本及其逐步说明 |
| `steps[]` | 每条检查的 `check` 命令、期望值、失败时怎么办 |
| `pip` | 索引源、目标目录、精确包版本、手动命令、为什么锁 `numpy<2` |
| `model` | 模型路径 / 字节数 / **sha256** / 下载 URL（备用） |
| `ros_and_robot` | 本包**不需要** ROS / CAN / 机械臂 |
| `verify` | 验收命令与期望输出 |
| `troubleshooting[]` | 三个最常见报错的症状→原因→修法 |

### 2.3 依赖加载机制（重要）

代码里的 `_ensure_pydeps()` 会在 `import numpy` **之前**把本地依赖目录插到 `sys.path` 最前：

- Linux → `<仓库根>/.pydeps-linux`
- Windows → `<仓库根>/.pydeps`
- 想用别的目录 → 环境变量 `MENU_LOCATOR_DEPS=/path/to/deps`

**按平台只认自己那一个**。别把 Windows 的 `.pydeps` 拷到 Linux：里面是 `.pyd`/`.dll`，加载会直接炸（典型报错 `module 'os' has no attribute 'add_dll_directory'`）。

---

## 3. 五分钟验证

```bash
# ① 体检：Python / numpy / Pillow / 本地依赖 / mediapipe / 模型
python3 zhike/vision/menu_locator.py --check

# ② 合成图自测：不需要任何数据文件
python3 zhike/vision/menu_locator.py --selftest        # 菜单卡：5 项判定
bash scripts/selfcheck_all.sh                          # 五个模块串一遍
```

期望输出要点：

- `--check`：`numpy` / `Pillow` / `mediapipe` / `模型文件` 四项都有值，没有"缺失"；
- `--selftest`：`自测结果： 全部通过`；
- `selfcheck_all.sh`：最后一行 `ALL PASS`。

> Linux 上 mediapipe 会往 **stderr** 刷 EGL / XNNPACK 日志，属于正常现象。程序消费时只读 stdout：
> `... --compact 2>/dev/null`

---

## 4. 五个模块与输出契约

所有模块的共同约定：

- 输出**单个 JSON**（加 `--compact` 是单行，不加是缩进），字段**只增不改**；
- 坐标**像素和归一化都给**（`bbox` / `bbox_norm`），归一化换分辨率不用重算；
- 退出码统一：`0` 正常判定、`2` 参数/输入错误、`3` 依赖缺失、`4` 无法判定（个别模块）；
- 每个模块都有 `--selfcheck`，可离线证明"逻辑没坏"，不依赖相机和图像。

### 4.1 `menu_locator.py` —— 菜单卡指向判定（schema 见 `--help`）

```bash
python3 zhike/vision/menu_locator.py --init 空白.jpg --save-session s.json
python3 zhike/vision/menu_locator.py --session s.json --image 指向.jpg --debug 看这张.png
python3 zhike/vision/menu_locator.py --session s.json --batch 图片目录 --out 结果目录
```

输出 `status` 四态：`unique`（明确指到某张卡，可采用）/ `ambiguous`（两张证据接近，应追问）/ `unknown`（没手、指在卡区外、手不完整，**不要猜**）/ `error`（读图失败、会话无效，应报警）。
另有 `tip_reliable`：`false` 表示模型可能把手指出短了，结论仅供参考。

### 4.2 `slots.py` —— 放物区空/占（`slots/1`）

```bash
python3 zhike/vision/slots.py --session s.json --image 当前.jpg --compact
python3 zhike/vision/slots.py --blank 空白.jpg --image 当前.jpg --slot "0.03,0.62,0.28,0.95" --compact
```

关键字段：`slots[].state` ∈ `empty|occupied|invalid`，`suggestion`（建议放哪，`null` 表示全占）。

> 原则：与**空白对照帧**做差分，不识别物体。所以**当前帧必须与空白帧同一机位、同一分辨率**，否则全判 occupied。

### 4.3 `stock.py` —— 备货区定位（`stock/1`）

```bash
python3 zhike/vision/stock.py --image 货架.jpg --roi 0,0.55,1,1 --columns 3 --compact
python3 zhike/vision/stock.py --image 货架.jpg --blank 空货架.jpg --debug 备货.png
```

关键字段：`items[]`（`cx/cy/bbox/hue/label_hint`）、`columns[]`（哪几格有货）、`counts`。

> **局限**：`label_hint`（牌子）是靠**色相**猜的。可乐红 ≈2.5°、芬达橙 ≈27.5°，两者只差 25°，所以代码在"离两个牌子一样近"时**返回 null 不下结论**，并把理由写进 `label_note`。
> **位置和"有没有东西"是可靠的；牌子只作提示。** 要认准牌子，得接 PhysBrain 的 `boxes()`（本包未接）。

### 4.4 `hand_vis.py` —— 手部 21 关键点（`hand/1`）

```bash
python3 zhike/vision/hand_vis.py --image 有手.jpg --debug 骨架.png --compact
python3 zhike/vision/hand_vis.py --image 有手.jpg --hands 4 --no-lines --debug 点.png
```

关键字段：`hands[].landmarks_px`（21 个点）、`tip_px`（8 号 = 食指尖）、`bbox`、`handedness`、`score`。
点编号：0 腕 / 4 拇指尖 / 8 食指尖 / 12 中指尖 / 16 无名指尖 / 20 小指尖。

### 4.5 `guard.py` —— 安全门（`guard/1`）

```bash
# 单帧调试（单图永远到不了 BLOCK，要 --confirm-frames 1）
python3 zhike/vision/guard.py --session s.json --image 当前.jpg --status st.json --confirm-frames 1 --compact

# 正常用法：状态快照/命令 + 决策文件
python3 zhike/vision/guard.py --session s.json --frames 帧目录 \
  --status-cmd 'cat /tmp/mcp_status.json' \
  --phase-file /tmp/guard_phase.json \
  --decision-file /tmp/guard_decision.json
```

**判定模型（这不是"有人就停"）**：

```
危险 = 运动门(机器人 armed / 轨迹在动)  AND  阶段门(会动的阶段)  AND  走廊门(手落在机器人要扫过的带里)
```

| 门 | 实现 |
|---|---|
| 运动门 | 从 MCP `get_status` 快照推（`armed` / `planning` / `plan.progress`） |
| 阶段门 | `IDLE / PREFLIGHT / MOVING / HOLD / HANDOVER / FAULT`，由上面状态自动推；调度可用 `--phase-file` 覆盖 |
| 走廊门 | 手框与"本阶段走廊"的交集面积占比（默认 `≥1%` CAUTION、`≥3%` BLOCK） |

**响应梯度**：

| 情况 | `gate` | `action` | 调度该做什么 |
|---|---|---|---|
| 走廊干净 | `CLEAR` | `none` | 正常发指令 |
| 手接近走廊 | `CAUTION` | `slow`，`speed_scale=0.3` | **下一次**指令降速；当前动作继续 |
| 手进入走廊 | `BLOCK` | `hold` | **不发任何运动指令**，执行冻结（保持位姿） |
| 驻留 >3 s / 手贴末端 | `BLOCK` | `disarm` | 升级交人，**不自动恢复** |
| 读图/检测失败 | `BLOCK` + `phase=FAULT` | `hold` | **看不见 ≠ 安全** |

三个硬规则：

1. **`BLOCK` 不自动恢复**，必须显式确认（防"人一退出去机器人自己接着动"）；
2. **永不调用 MCP `stop()`**：它解除 armed，无刹车时关节会因重力下垂（官方实测 S100 上几秒内 ±1.5 rad）；
3. **默认不发任何指令**。要真执行得显式加 `--exec-cmd '...'`，该命令会收到 `GUARD_GATE` / `GUARD_ACTION` / `GUARD_PHASE` 三个环境变量。

区域配置（`zones/1`，全归一化坐标）：

- 不给 `--zones` 时，从 `--session` 自动推导（卡片带 → 取货/运送/放置三条带，卡片带以下 → 取件允许区）；
- 标定后给 `--zones zones.example.json` 覆盖；`cfg` 里可调 `confirm_frames` / `release_frames` / `cooldown_s` / `dwell_escalate_s` / `caution_frac` / `block_frac`。

---

## 5. 现场标定流程（换机位/换分辨率必做）

**这件事没有捷径：所有几何都是"这一台相机、这一个机位"的。**

1. **拍空白对照帧**：桌面无手、三张菜单卡完整入画、放物区空着 → `空白.jpg`（960×540）；
2. **初始化会话**：

```bash
python3 zhike/vision/menu_locator.py --init 空白.jpg --save-session s.json \
  --slot "0.03,0.62,0.28,0.95" --slot "0.38,0.62,0.63,0.95" --slot "0.72,0.62,0.97,0.95"
```

   - `--slot` 是三个放物区的框，**推荐用 0–1 归一化**（换分辨率仍可用）；
   - 自动识别卡片失败时（平视、过曝、背景杂乱），改用 `--manual-cards "x0,y0,x1,y1;…"` 手工框；
3. **改分辨率或换机位必须重跑**。代码会拦：宽高比不符直接报

   ```
   宽高比不符：会话按 1280x960（1.333）录制，当前图 960x540（1.778）……
   ```

   同宽高比只换档位（如 1920×1080 → 960×540）会自动缩放，不用重录；
4. **安全门走廊标定**（可选，但强烈建议）：录一段完整流程（含访客取件），按阶段把"机器人实际扫过的区域"框出来，写进 `zones.json`。

---

## 6. 与调度 / 语音的接口

| 方向 | 内容 |
|---|---|
| 视觉 → 调度 | 每个模块一个 JSON（见 `contracts/`）。视觉**不改数量、不发起追问、不确认订单** |
| 视觉 → 调度（安全） | `guard/1` 的 `gate` / `action` / `speed_scale`，或用 `--decision-file` 原子写文件让他轮询 |
| 调度 → 视觉（安全） | ① `--status` 文件或 `--status-cmd` 命令，内容是 MCP `get_status` 的 JSON；② 可选 `--phase-file` 覆盖阶段（`{"phase":"HANDOVER","ts":<unix秒>,"ttl_s":5}`） |
| 语音 → 视觉 | `utterance`、`reference.kind`、`turn_id`、`audio_start_ms/end_ms`（有时间戳才不会拍到"手已收回"的画面） |

**阶段覆盖是可选的**：不给也能跑（用 MCP 状态推），只是分不清"放饮料"和"交付取件"这两段。

---

## 7. 安全红线（别改）

1. 视觉不碰运动：除 `guard.py` 显式 `--exec-cmd`，任何模块都不发机器人指令；
2. 永不 `stop()`，只能 `hold()`（理由见 §4.5）；
3. `BLOCK` 不自动恢复；
4. 看不见 ≠ 安全：读不到图/检测失败一律按危险处理；
5. 没有人工地面真值时，**不要对外宣称准确率百分比**。

---

## 8. 已知限制与坑

| 坑 | 说明 |
|---|---|
| 分辨率 | 本包按 **960×540（16:9）** 准备；历史数据是 1280×960（4:3），**不可混用**，必须重做 `--init` |
| 放物区差分 | 必须与空白帧**同机位**。不同机位的两张图跑差分 = 全判 occupied（我们实测过） |
| 牌子判定 | 靠色相，可乐/芬达容易混；`label_hint=null` 是**故意的弃权**，不是 bug |
| 单图调试 guard | 默认要连续 3 帧才 BLOCK；单张图请加 `--confirm-frames 1` |
| 手出画 | 手被画面切断时 MediaPipe 建不出骨架，会返回 `unknown`——这是**正确弃权**，别当故障 |
| 中文路径 | MediaPipe 的 C++ 层读不了非 ASCII 路径；代码会自动把模型复制到临时英文目录（已内置） |
| stderr 噪声 | mediapipe 在 Linux 上会刷 EGL/XNNPACK 日志，正常；只读 stdout |
| 会话里的绝对路径 | 会话记录的是**录制那台机器**的路径；换机器后代码会按文件名在仓库里重定位，找不到就报错并提示 |

---

## 9. 常见报错对照

| 报错 | 原因 | 修法 |
|---|---|---|
| `module 'os' has no attribute 'add_dll_directory'` | Linux 上误加载了 Windows 的 `.pydeps` | 只用 `.pydeps-linux`，移走 `.pydeps` |
| `No module named 'pip'` | Ubuntu 24.04 自带 python 无 pip | `bash zhike/vision/setup_linux.sh` |
| `No module named 'mediapipe'` | 依赖没装 / 装到了别的解释器 | 确认 `which python3` 是 `/usr/bin/python3` 后重跑脚本 |
| `宽高比不符：会话按 … 录制` | 会话与当前图分辨率/构图不一致 | 用当前相机重跑 `--init` |
| `当前帧 … 与空白帧 … 尺寸不一致` | 放物区差分要求同分辨率 | 同机位、同档位重拍空白帧 |
| `没有 hand_landmarker.task 模型` | 模型被 .gitignore 排除后丢失 | 按 `deps.json.model.url` 下载，或用本包自带的 |

---

## 10. 变更记录

| 日期 | 内容 |
|---|---|
| 2026-12-11 | 菜单卡指向判定（MediaPipe 指尖 + 框内优先 + 最近卡心兜底）、会话初始化、放物区差分；24 张实测 |
| 2026-12-12 | Ubuntu 适配（`.pydeps-linux`、免 sudo 安装、`--check` 在裸机可用）；新增 `slots.py` / `stock.py` / `hand_vis.py` / `guard.py`；会话几何 × 分辨率加固（宽高比不符直接报错，不再静默判错） |

**待你真机验证的部分**（我们手上没有真机图像）：

1. 960×540 下三张卡是否同框、`--init` 自动识别是否成功；
2. 放物区差分阈值 `slot_occupancy_frac=0.12` 在真实光照下是否合适；
3. 货架的 `s_min/v_min/merge_gap` 是否需要按现场调（`--s-min/--v-min/--merge-gap` 都开了）；
4. `guard.py` 的走廊是否需要按实际作业范围重标（这正是 `zones.json` 的用途）。
