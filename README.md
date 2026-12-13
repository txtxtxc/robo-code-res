# 知客具身前台机器人 · 视觉模块

> PHYSICAL AI · OPEN HACKATHON 2026 参赛作品（Prime Lite 双臂机器人前台）
>
> **本仓库只包含视觉模块**（`zhike/vision/`）。语言交互、机械臂执行、调度集成由队友的分支维护，不在本仓库内。
>
> 一套 Python 代码同时支持 **Windows 10/11** 与 **Ubuntu 24.04**，两平台差异只有"依赖装进哪个目录"和"用哪个安装脚本"，见 §6。

---

## 0. 一句话

视觉负责两件事：**供帧**，以及回答 **"这一帧里，访客的指尖落在哪张饮料卡上"**；附带回答"放物区哪一格是空的""货架上有没有货""有没有手进到机械臂要扫过的带里"。

视觉**不碰数量、不碰订单、不碰复述、不发机械臂运动指令**。

---

## 1. 实际做了什么

7 个独立入口，每个都能单独跑、单独测、单独演示，互不依赖：

| 入口 | 回答什么问题 | 输出 schema | 运行时依赖 |
| :--- | :--- | :--- | :--- |
| `menu_locator.py` | 指尖落在第几号菜单卡 + 会话标定 | `session/1`、`unique/ambiguous/unknown/error` | numpy、Pillow（找指尖需 mediapipe） |
| `slots.py` | 那几个固定放物区，哪几格现在是空的、该往哪格放 | `slots/1` | numpy、Pillow |
| `stock.py` | 货架上有几样东西、在哪、大概什么牌子、哪格空 | `stock/1` | numpy、Pillow |
| `hand_vis.py` | 画面里有几只手、每只手的 21 个关键点在哪 | `hand/1` | mediapipe + 模型 |
| `guard.py` | 手是否进到**机器人本阶段要扫过的带**里 | `guard/1`、`zones/1` | mediapipe + 模型 |
| `hand_sketch.py` | 演示：给一张图，画一张标好 21 个关键点的 PNG | 无 JSON，输出图片 | mediapipe + 模型 |
| `hand_sketch_gui.py` | 同上，带图形界面（Windows 双击即用） | 无 | mediapipe + 模型 |

### 已经验证到什么程度

| 已验证 | 证据 |
| :--- | :--- |
| 每个模块都自带离线自测，合成图即可证明逻辑没坏 | `--selftest` / `--selfcheck`；整理仓库时实测 `menu_locator` / `slots` / `stock` 全过（后两者不需要 mediapipe） |
| 24 张历史样张与基准结果逐条一致 | `vision-test-data/results-final/report.csv` |
| 会话模式与逐张校准结果一致 | 24/24 品牌与状态相同 |
| 分辨率不匹配时**拒绝判定**而不是静默缩放 | `slots --selfcheck` 覆盖 4:3 会话 + 16:9 图 |

| 未验证（别当成已有能力） | 原因 |
| :--- | :--- |
| 真机 960×540 图像 | 手上没有真机图像，只用历史照片和合成图验证过 |
| 真实光照下的放物区阈值 | 只能用合成用例，现场需按 `warnings` 重标 |
| 货架的饱和度/明度阈值 | 同上，`--s-min/--v-min/--merge-gap` 已开放 |
| 安全门走廊边界 | 需按实际作业范围录一段流程后写进 `zones.json` |

> **不宣称准确率。** 没有人工地面真值时，本模块只陈述"24 张里 23 unique / 1 unknown（手出画，属正确弃权）"，不给百分比。

---

## 2. 五分钟跑起来

前置：**Python 3.10+**（推荐 3.12）。不需要 ROS 2、不需要 CAN、不需要相机在线、不需要机器人在线。

### 2.1 Ubuntu 24.04

```bash
bash zhike/vision/setup_linux.sh
```

这个脚本做四件事，**不需要 sudo、不写系统 python 目录**：

1. 确认用的是 `/usr/bin/python3`（conda 会毁掉 mediapipe 的 ABI，会提示你）；
2. 系统没有 pip 时，用 `get-pip.py` 装到 `~/.local`（Ubuntu 24.04 默认确实没有 pip）；
3. 把 `numpy<2` / `Pillow` / `mediapipe>=0.10.14,<1.0` 装进仓库内的 `.pydeps-linux/`；
4. 下载 7.5 MB 手部模型到 `zhike/vision/models/`，最后跑一遍体检。

想换源：`MIRROR=https://pypi.org/simple bash zhike/vision/setup_linux.sh`
只看不装：`bash zhike/vision/setup_linux.sh --check-only`

### 2.2 Windows 10/11

一行命令（**普通窗口**，不要管理员窗口——管理员创建的目录别的程序读不进去）：

```powershell
powershell -ExecutionPolicy Bypass -File zhike\vision\setup_windows.ps1
```

它和 Linux 脚本做同样四件事：找 Python → 把 `numpy<2` / `Pillow` / `mediapipe` 装进 `.pydeps\` → 下载模型并校验大小 + sha256 → 跑 `--check`。体检不绿会指明哪一行不对，并以退出码 1 结束（不会假装成功）。

附加参数：

```powershell
# 只体检，不装任何东西
powershell -ExecutionPolicy Bypass -File zhike\vision\setup_windows.ps1 -CheckOnly
# 换官方源 / 指定解释器
... -Mirror https://pypi.org/simple
... -Python "C:\Python312\python.exe"
```

> **为什么要装进仓库内**：卸载就是删一个目录；不污染系统 Python，也不和其他项目打架。
> **为什么模型不入库**：7.5 MB 二进制，每次 clone 都要付一遍。`deps.json` 里存了 URL 和 sha256（`fbc2a300…07cde1`），脚本每次都会校验。

#### 不想用脚本：手工三步

```cmd
python -m pip install --target ".pydeps" "numpy<2" "Pillow" "mediapipe>=0.10.14,<1.0" -i https://pypi.tuna.tsinghua.edu.cn/simple
```

```powershell
New-Item -ItemType Directory -Force zhike\vision\models | Out-Null
Invoke-WebRequest -Uri "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task" -OutFile "zhike\vision\models\hand_landmarker.task"
(Get-Item zhike\vision\models\hand_landmarker.task).Length
```

最后一行应输出 **7819105**。只有几 KB 说明下到的是错误页（代理没生效），重下。

验证体检（Windows 用 `python`，Ubuntu 用 `python3`）：

```cmd
python zhike\vision\menu_locator.py --check
```

期望四项都有值，且没有"缺失"字样：

```
Python      : 3.12.x (win32)
numpy       : 1.26.x
Pillow      : OK
本地依赖    : 已加载 <仓库根>\.pydeps
mediapipe   : 0.10.x   solutions.hands=没有   tasks.HandLandmarker=有
模型文件    : 找到 ...\zhike\vision\models\hand_landmarker.task  (7.5 MB)
```

`solutions.hands=没有` 是正常的（新版 mediapipe 只留 Tasks API），代码会自动走 Tasks 路径。
若出现 `mediapipe : None` + `两套 API 都没有`，是装了但加载失败，去 §7 排错。

### 2.3 clone 之后第一件事：平台无关的自测

这一步**不需要相机、不需要图片、不需要机器人**，是判断"环境装好没有、代码坏没有"的最快办法：

```bash
python zhike/vision/menu_locator.py --selftest   # 菜单卡落区 5 项判定
python zhike/vision/slots.py       --selfcheck   # 放物区空/占
python zhike/vision/stock.py       --selfcheck   # 备货区定位
python zhike/vision/hand_vis.py    --selfcheck   # 手部关键点
python zhike/vision/guard.py       --selfcheck   # 安全门三道门
```

每条都以「**自测结果：全部通过**」结束。

前三条（`menu_locator` / `slots` / `stock`）只依赖 numpy + Pillow，**mediapipe 没装也能过**——
所以哪怕手部模型还没下载，也能先确认代码和基础依赖是好的。
后两条（`hand_vis` / `guard`）需要 mediapipe 与模型在位，缺了会明确报"依赖缺失"，不会静默降级。

---

## 3. 第一次使用必须先标定

菜单卡和放物区的几何都是"**这一台相机、这一个机位**"的，代码不猜。给一张空白帧就能一次性定完：

```bash
python3 zhike/vision/menu_locator.py --init 空白帧.jpg --save-session session.json \
  --slot "0.03,0.62,0.28,0.95" --slot "0.38,0.62,0.63,0.95" --slot "0.72,0.62,0.97,0.95"
```

**空白帧的三个硬要求**：

| 要求 | 不满足会怎样 |
| :--- | :--- |
| 画面里没有手 | 手会被当成卡片，几何全错 |
| 三张菜单卡**完整**入镜 | 只找到 2 张，或某张被判"贴边" |
| 放物区空着 | 差分基准带上了物体，后面全判 occupied |

跑完先看输出里的 `warnings`：**空数组 = 这个机位可以直接用**；有内容就按提示退机位 / 挪卡 / 拉开间距（≥画面宽度 10%）。

自动识别失败时（平视透视压扁、过曝、背景杂乱），改用**手工框**跳过识别：

```bash
python3 zhike/vision/menu_locator.py --init 空白.jpg --save-session session.json \
  --manual-cards "0.21,0.38,0.43,0.48;0.45,0.38,0.66,0.48;0.67,0.37,0.90,0.47"
```

坐标全部用 **0–1 归一化**，左→右对应 `--brands` 的顺序（默认 `可口可乐,雪碧,芬达`）。

> **换机位、换分辨率、换背景、换灯光，都必须重跑一次 `--init`。** 没有捷径：所有几何都是这一台相机的。
> 宽高比变了代码会直接报错（`宽高比不符：会话按 1280x960 录制…`），不会静默判错；同宽高比只换档位（1920×1080 → 960×540）会自动缩放。

标定完就能判定：

```bash
# 单张
python3 zhike/vision/menu_locator.py --session session.json --image 指向.jpg --debug 看这张.png

# 批量（输出 report.csv + 每张的判定叠加图）
python3 zhike/vision/menu_locator.py --session session.json --batch 图片目录 --out 结果目录
```

---

## 4. 输出怎么读（给调度 / 语言模块）

所有模块输出**单个 JSON**：`ok` + `schema` 打头，坐标**像素和归一化都给**，字段只增不改。
`slots.py` / `stock.py` / `hand_vis.py` / `guard.py` 支持 `--compact` 输出单行；`menu_locator.py` 默认就是缩进 JSON。

### 4.1 菜单卡判定：四态语义

| `status` | 含义 | 调用方该做什么 |
| :--- | :--- | :--- |
| `unique` + `tip_reliable=true` | 指尖明确落在某张卡上 | 采用该品牌 |
| `unique` + `tip_reliable=false` | 判到了，但模型可能把手指出短了 | **澄清**，别直接用 |
| `ambiguous` | 两张卡证据太接近 | 追问访客 |
| `unknown` | 没检测到手 / 指尖离三张卡都太远 / 手不完整 | **不要猜**，让访客重指或说名称 |
| `error` | 图片读不了、依赖缺失、分辨率不符、会话无效 | **报警**，不能当成"访客没指" |

> **`unknown` 不是 bug。** 手被画面切断、悬在两张卡正中间、置信度不足时，代码**故意弃权**。
> 宁可多问一句，也不要猜一个然后抓错东西。

### 4.2 关键字段

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `status` | str | 上面四态之一 |
| `tip_reliable` | bool，**必有** | 只有 `true` 才代表证据可靠 |
| `target_name` | str / null | 品牌名（可口可乐 / 雪碧 / 芬达） |
| `target_id` | int / null | **菜单卡号**，不是实物瓶子 ID |
| `tip_px` | [u, v] / null | 该帧**原生像素**坐标，视觉不做缩放 |
| `reason` | str | 人类可读原因 |
| `tip_warning` | str / 缺省 | 可靠性告警（如"模型可能切短了手指"） |
| `evidence` | dict / 缺省 | 判定依据（框内命中 / 最近卡心 / 距离 / 门限） |

### 4.3 真实输出示例

依赖没装好时，它是这样"响亮地失败"的——**不是**返回 unknown 糊弄过去：

```json
{
  "status": "error",
  "tip_reliable": false,
  "reason": "solutions 不可用（ImportError）；tasks 不可用（ModuleNotFoundError: No module named 'mediapipe.tasks'）"
}
```

正常判定示例（`slots.py --compact`，下面为节选，`slots` 数组每格一条）：

```text
{"ok":true,"schema":"slots/1","img_size":[960,540],
 "slots":[{"id":1,"state":"empty","changed":0.0},
          {"id":2,"state":"occupied","changed":0.33},
          {"id":3,"state":"empty","changed":0.0}],
 "suggestion":{"id":3,"side":"rightmost"},
 "counts":{"empty":2,"occupied":1,"invalid":0},"warnings":[]}
```

完整的字段定义、类型和取值范围在 `deliver/vision-pkg-2026-12-12/contracts/*.schema.json`（5 份 JSON Schema），
以及每个模块文件头部的 docstring——**文档和代码在同一个文件里，不会走散**。

---

## 5. 目录结构

```text
zhike/vision/
  menu_locator.py       主入口：菜单卡判定 + 会话标定 + 体检
  slots.py              放物区空/占（差分，不识别物体）
  stock.py              备货区定位（色块 + 连通域，牌子靠色相猜）
  hand_vis.py           手部 21 关键点
  guard.py              安全门（运动门 × 阶段门 × 走廊门）
  hand_sketch.py        演示：原图 → 关键点 PNG（命令行）
  hand_sketch_gui.py    演示：同上，图形界面
  setup_linux.sh        Ubuntu 一键装依赖
  setup_windows.ps1     Windows 一键装依赖（= 上面的 Windows 版）
  SETUP.md              Windows 逐步安装 + 踩坑记录
  models/               手部模型（不入库，脚本下载）

vision-test-data/
  results-final/report.csv   24 张判定基准结果（样张本身不入库）
  session-*.json             会话文件示例

deliver/vision-pkg-2026-12-12/
  MANIFEST.json         交付清单（每个文件的大小 + sha256）
  deps.json             机器可读的安装规格
  contracts/            5 份输出契约 JSON Schema
  examples/             zones / status / phase 示例

discuss/
  vision-handoff-human.md    给语言 / 调度 / 执行侧的交接说明
  vision-handoff-agent.json  同上，机器可读版

视觉方案探讨记录_01_事实核对与待确认.md   决策台账（为什么这么设计）
```

### 数据文件不在仓库里

24 张样张（`vision-test-data/photos-session1/`）和对应的判定叠加图**被 `.gitignore` 屏蔽**，因为体积大且可重新采集。
需要复现基准时：自己拍一组"1 张空白对照 + N 张指向"放进该目录，再跑

```bash
python3 zhike/vision/menu_locator.py --calib 空白.jpg --batch 目录 --out 输出目录
```

---

## 6. 平台差异：一套代码，两套依赖目录

代码是同一套，**没有一个 `if platform` 分支写业务逻辑**。差异只有两处：

| | Windows 10/11 | Ubuntu 24.04 |
| :--- | :--- | :--- |
| 依赖目录 | `.pydeps/` | `.pydeps-linux/` |
| 安装方式 | `powershell -ExecutionPolicy Bypass -File zhike\vision\setup_windows.ps1`（§2.2） | `bash zhike/vision/setup_linux.sh`（§2.1） |
| 图形界面演示 | `python zhike\vision\hand_sketch_gui.py` | `python3 zhike/vision/hand_sketch_gui.py` |

代码里的 `_ensure_pydeps()` 会在 `import numpy` **之前**把本地依赖目录插到 `sys.path` 最前：
Windows 认 `.pydeps`，Linux 认 `.pydeps-linux`，**按平台只认自己那一个**。

```bash
# 想用别的目录（比如已经装好的虚拟环境）
export MENU_LOCATOR_DEPS=/path/to/deps     # Windows: set MENU_LOCATOR_DEPS=...
```

> ⚠️ **绝不跨平台拷贝依赖目录。** `.pydeps` 里是 Windows 的 `.pyd` / `.dll`，拿到 Linux 上加载会立刻炸，
> 典型报错 `module 'os' has no attribute 'add_dll_directory'`；反过来也一样。每台机器各自装一次。

---

## 7. 已知限制与排错

### 7.1 设计上的限制（不是 bug）

| 限制 | 说明 |
| :--- | :--- |
| 分辨率 | 会话与当前帧必须**同宽高比**；不符直接报 `error`，不静默缩放 |
| 放物区差分 | 当前帧必须与空白帧**同机位**，否则全判 `occupied`（实测过） |
| 牌子判定 | `stock.py` 的牌子靠**色相**猜：可乐红 ≈2.5°、芬达橙 ≈27.5°，只差 25°。两个牌子一样近时**返回 `null` 弃权**，理由写进 `label_note` |
| `label_hint` | 位置和"有没有东西"可靠；牌子只是提示。要认准牌子得接 PhysBrain 的 `boxes()`（本模块未接） |
| 手出画 | 手被画面切断时建不出骨架，返回 `unknown`——**正确弃权**，别当故障 |
| 单图调试安全门 | 默认要连续 3 帧才 `BLOCK`，单张图请加 `--confirm-frames 1` |
| 视觉不做 | 实体瓶定位、深度、抓取位姿、交付点选择——这些不在视觉职责内 |

### 7.2 常见报错

| 现象 | 原因 | 修法 |
| :--- | :--- | :--- |
| `mediapipe : None` + `两套 API 都没有` | 装了但加载失败，常见于 numpy 2.x 与 mediapipe 混用 | 重装 `"numpy<2"` 到同一个 `--target` 目录（`setup_linux.sh` 已这么锁） |
| `No matching distribution found` | 该版本没有 Python 3.12 的 wheel | 去掉版本锁直接装 `mediapipe` |
| `No module named 'pip'`（Ubuntu） | 24.04 自带 python 无 pip | `bash zhike/vision/setup_linux.sh` |
| `No module named 'mediapipe'` | 依赖没装 / 装到了别的解释器 | `--check` 看"本地依赖"那行对不对 |
| `module 'os' has no attribute 'add_dll_directory'` | Linux 上误加载了 Windows 的 `.pydeps` | 只用 `.pydeps-linux`，把 `.pydeps` 移走 |
| `宽高比不符：会话按 … 录制` | 会话与当前图分辨率/构图不一致 | 用当前相机重跑 `--init` |
| `当前帧 … 与空白帧 … 尺寸不一致` | 放物区差分要求同分辨率 | 同机位、同档位重拍空白帧 |
| `没有 hand_landmarker.task 模型` | 模型没下载（本仓库不收录） | 按 §2.2 下载，或 `deps.json.model.url` |
| `numpy.dtype size changed` | 两套 numpy 混用 | 代码已在 `import numpy` 前注入 `.pydeps`；仍有问题就只留一套 |
| 中文路径报 `Unable to open file at …` | MediaPipe 的 C++ 层读不了非 ASCII 路径 | 代码已内置把模型复制到临时英文目录，无需处理 |
| Linux 上满屏 `EGL` / `XNNPACK` 日志 | mediapipe 往 stderr 刷日志 | 正常现象；程序消费只读 stdout：`… --compact 2>/dev/null` |
| pip 提示 `Scripts is not on PATH` | 只是警告 | 忽略 |
| `option --retries: invalid integer value: '5cd'` | 两条命令粘成一行，`--retries 5` 吞掉了下一行的 `cd` | 分开回车；后面那一大段 `Usage:` 不是第二个错误 |

---

## 8. 安全红线（写在代码里，别改）

1. **视觉不碰运动。** 除 `guard.py` 显式给了 `--exec-cmd`，任何模块都不发机械臂指令。
2. **永不调用 MCP `stop()`。** 它解除 `armed`，无刹车时关节因重力下垂（官方实测 S100 上几秒内 ±1.5 rad）——只能 `hold()`。
3. **`BLOCK` 不自动恢复。** 必须显式确认，防止"人一退出去机器人自己接着动"。
4. **看不见 ≠ 安全。** 读不到图 / 检测失败一律按危险处理，默认 `hold`。
5. **没有人工地面真值时，不要对外宣称准确率百分比。**

安全门的判定模型不是"视野里有人就停"，而是：

```
危险 = 运动门(armed / 轨迹在动) AND 阶段门(会动的阶段) AND 走廊门(手落在要扫过的带里)
```

访客站在访客区指卡片，永不触发。

---

## 9. 文档索引

| 想知道什么 | 看哪个文件 |
| :--- | :--- |
| Windows 装不上、`--check` 不对 | [`zhike/vision/SETUP.md`](zhike/vision/SETUP.md)（逐步骤 + 踩过的坑） |
| 接口怎么调、字段什么意思 | [`discuss/vision-handoff-human.md`](discuss/vision-handoff-human.md) |
| 为什么这么设计、放弃了什么 | [`视觉方案探讨记录_01_事实核对与待确认.md`](视觉方案探讨记录_01_事实核对与待确认.md)（D1–D8 决策台账） |
| 输出契约（机器可读） | `deliver/vision-pkg-2026-12-12/contracts/*.schema.json` |
| 安装规格（机器可读） | `deliver/vision-pkg-2026-12-12/deps.json` |
| 交付清单与红线 | `deliver/vision-pkg-2026-12-12/MANIFEST.json` |

---

## 10. 依赖与许可

| 组件 | 版本 | 许可 |
| :--- | :--- | :--- |
| numpy | `<2` | BSD-3-Clause |
| Pillow | 最新 | HPND |
| mediapipe | `>=0.10.14,<1.0` | Apache-2.0 |
| `hand_landmarker.task` | float16/1 | Apache-2.0（Google MediaPipe 官方模型） |

模型来自 `storage.googleapis.com/mediapipe-models/hand_landmarker/`，随代码一并遵循 Apache-2.0；
本仓库不重新分发该二进制，由安装脚本按 `deps.json` 中的 URL 与 sha256 下载。

本模块自身的许可：**MIT**，全文见 [`LICENSE`](LICENSE)。
（比赛/作业场景若希望保留权利，把 LICENSE 换成 `Copyright (c) 2026 知客具身前台机器人开发组. All rights reserved.` 一行即可。）

---

## 11. 变更记录

| 日期 | 内容 |
| :--- | :--- |
| 2026-12-10 | 菜单卡指向判定（HSV 落区 + 指尖）、校准帧、批量报告、合成图自测 |
| 2026-12-11 | MediaPipe 指尖 + 框内优先 + 最近卡心兜底；会话初始化 `--init`；放物区差分；24 张实测 |
| 2026-12-12 | Ubuntu 适配（`.pydeps-linux`、免 sudo 安装）；新增 `slots.py` / `stock.py` / `hand_vis.py` / `guard.py`；会话几何 × 分辨率加固 |
| 2026-12-13 | 仓库整理：重写 README，明确 Windows / Ubuntu 两平台安装路径，补输出契约与排错表 |


