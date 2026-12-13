# 视觉模块：环境安装与自检（zhike/vision）

> 一页版。现场照着敲即可，不用回忆聊天记录。
> 适用：`zhike/vision/menu_locator.py`（菜单卡定位 + 指向判定）。
> 最后更新：2026-12-10

---

## 0b. 已经踩过的坑（2026-12-10 实测，代码里都处理了）

| 坑 | 现象 | 处置 |
|---|---|---|
| **中文路径** | `FileNotFoundError: Unable to open file at ...12月参赛...` | MediaPipe 的 C++ 层读不了非 ASCII 路径；代码会自动复制模型到 `%TEMP%\dsh_models\` 再加载 |
| **每次重载模型** | 24 张跑 10 分钟 | 模型只创建一次并缓存；现在 24 张约 **9 秒** |
| **相机漂移** | 用校准帧的卡心算距离，漂移被算成"离卡心很远" | 逐帧重新检测卡片位置，失败才回退校准位置 |
| **认不出手** | 手被画面上沿切断（只剩几根手指）时返回 `unknown` | 这是**正确行为**（不猜）；`--mp-conf` 默认 0.10，实测 0.35 会漏掉手出画的帧 |
| **指尖标记偏移** | 手在极端角度时，模型把手指中段当指尖（样张 test16 偏约 120px） | 输出里 `tip_reliable=false` + `tip_warning`，表示"答案可能是猜的" |
| **判卡规则** | 只比"离谁卡心近"会判错 | 先判断指尖是否落在卡框内（含 2%/5% 外扩），框内直接判；框外才用最近卡心 + 距离门限 |

模型正确大小：**7,819,105 字节（约 7.5 MB）**。只有几 KB 说明下到的是错误页。

---

## 0. 先搞清楚两件事

1. **`.pydeps` 不能跨平台复制。** Windows 装的是 `win_amd64` 的 `.pyd` 二进制，拷到 Linux 上加不了载。**每台机器各自装一次**。
2. **本模块自己只依赖 numpy + Pillow。** mediapipe 只用于"找食指指尖"，是可选增强：装了就自动启用 `--mode fingertip`，没装会明确报错，不会静默降级。

---

## 1. Windows 本机：逐步安装（照着做）

> 全程**只用普通命令行窗口**（`Win+R` → `cmd`）。标题栏一旦出现"管理员"，就是错的：
> 管理员进程创建的文件所有者是 Administrators 组，其他程序（包括 AI 会话）读不进去，
> 会得到一堆"访问被拒绝"。

### 第 0 步　开窗口

`Win+R` → 输入 `cmd` → 回车。确认标题栏没有"管理员"。

### 第 1 步　把旧 `.pydeps` 改名（不是删除）

```cmd
cd /d "C:\Users\35653\Desktop\12月参赛\Mycode_Vision\robo-code-res"
ren .pydeps .pydeps_old
```

- 成功时**没有任何输出**，回到提示符。没有输出 = 成功。
- 确认：`dir /a /d` 里能看到 `.pydeps_old`。
- **不要用 `rmdir`**：`.pydeps` 上有一条"禁止删除子项"的权限规则，删子项会被拒；改名不需要删子项。
- 若提示"拒绝访问/正在使用"：先关掉所有 python/pip 窗口再试；仍不行，**仅这一步**用管理员窗口执行 `ren`，然后回普通窗口继续。

### 第 2 步　在普通窗口里重装

```cmd
"C:\Users\35653\AppData\Roaming\tokenworks-desktop-harness\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" -m pip install --target ".pydeps" "mediapipe>=0.10.14,<1.0" -i https://pypi.tuna.tsinghua.edu.cn/simple --timeout 60 --retries 5
```

- 成功标志：最后一行 `Successfully installed mediapipe-0.10.35 ...`
- `WARNING: ... Scripts ... is not on PATH` 无害，忽略。
- 有缓存时 20–60 秒；重新下载约 150MB（mediapipe 27MB + opencv-contrib ≈70MB + matplotlib ≈40MB），1–3 分钟。
- 用清华镜像是因为官方源 `files.pythonhosted.org` 实测约 37 kB/s 且会超时；挂梯子也行，但**不要同时**挂梯子又指定镜像。

### 第 3 步　下载模型 `hand_landmarker.task`（约 7.8MB）

新版 mediapipe（0.10.3x）**不再自带 `solutions.hands`**，只提供 Tasks API，而 Tasks 需要单独的模型文件。

1. 资源管理器地址栏粘：
   `C:\Users\35653\Desktop\12月参赛\Mycode_Vision\robo-code-res\zhike\vision`
2. 新建文件夹 `models`（**全小写英文**）。
3. **用浏览器**打开（浏览器走系统代理，命令行工具常常不走）：
   `https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task`
4. 下载后把文件**剪切**到 `zhike\vision\models\`，命名 `hand_landmarker.task`。

| 坑 | 现象 | 解决 |
|---|---|---|
| 扩展名被隐藏 | 实际是 `hand_landmarker.task.txt` | 查看 → 勾选"文件扩展名"，再改名 |
| 重复下载 | `hand_landmarker (1).task` | 改回标准名，删多余的 |
| 下到错误页 | 文件只有几 KB | 梯子没生效，重下；正常应 7–8MB |
| 浏览器显示乱码/xml | 直接打开了内容 | `Ctrl+S` 另存为 |

命令行下载（把代理端口换成自己的）：
```powershell
Invoke-WebRequest -Uri "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task" -OutFile "C:\Users\35653\Desktop\12月参赛\Mycode_Vision\robo-code-res\zhike\vision\models\hand_landmarker.task" -Proxy "http://127.0.0.1:7890"
```

> 脚本查找顺序：`--task-model` 参数 → 环境变量 `HAND_LANDMARKER_TASK` → `zhike/vision/models/hand_landmarker.task` → 仓库根目录 `hand_landmarker.task`。

### 第 4 步　验证

```cmd
"C:\Users\35653\AppData\Roaming\tokenworks-desktop-harness\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" "C:\Users\35653\Desktop\12月参赛\Mycode_Vision\robo-code-res\zhike\vision\menu_locator.py" --check
```

期望：

```
Python      : 3.12.x (win32)
numpy       : 2.5.5
Pillow      : OK
.pydeps     : 存在 C:\...\robo-code-res\.pydeps
mediapipe   : 0.10.35   solutions.hands=没有   tasks.HandLandmarker=有
```

只要**没有**"缺 hand_landmarker.task"字样，模型就被找到了。
`solutions.hands=没有` 是正常的，代码会自动走 Tasks 路径。

### 附：两条命令必须分开回车

粘成一行会得到 `option --retries: invalid integer value: '5cd'`（`--retries 5` 吞掉了下一行的 `cd`），后面那一大段 `Usage:` 只是 pip 打印帮助，不是第二个错误。

### 附：不需要 `cd` 的写法

上面第 4 步已经用的是绝对路径，在任何目录下都能跑（脚本按自身位置推算仓库根目录）。
安装同理，把 `--target ".pydeps"` 换成绝对路径即可。

---

## 2. Ubuntu 现场（比赛那台 PC）

```bash
cd ~/robo-code-res
python3 -m pip install "mediapipe>=0.10.14,<1.0" -i https://pypi.tuna.tsinghua.edu.cn/simple
```

报 `externally-managed-environment` 时加 `--break-system-packages`：

```bash
python3 -m pip install "mediapipe>=0.10.14,<1.0" -i https://pypi.tuna.tsinghua.edu.cn/simple --break-system-packages
```

> **不要建 venv。** MCP 使用指南明确要求开发包统一用系统 Python；另建 venv 会让 ROS 2 与 MCP 的依赖对不上。

---

## 3. 自检（装完立刻跑，只有这一步）

```cmd
"<Python 路径>" zhike\vision\menu_locator.py --check
```

期望输出：

```
Python      : 3.12.x (...)
numpy       : x.x.x
Pillow      : OK
.pydeps     : 存在 <仓库根目录>\.pydeps
mediapipe   : 0.10.x   solutions.hands=有
```

Ubuntu 上同一条，把 Python 换成 `python3`，路径分隔符换成 `/`。

---

## 3b. 现场换机位 / 换背景：一条命令重新初始化（不需要调参）

**每次换机位、换背景、换灯光，只要重跑一次初始化，不改任何阈值。**

### 步骤

1. 先拍一张**空白对照帧**：画面里没有手，三张卡完整入镜。

2. 初始化（自动识别卡片 + 生成会话配置）：
```cmd
python zhike\vision\menu_locator.py --init 空白.jpg --save-session session.json
```

3. **看输出里的 `warnings` 数组**：空数组 `[]` 表示这个机位可以直接用；有内容就按提示调整（见下表）。

4. 之后所有判定都带上 session：
```cmd
python zhike\vision\menu_locator.py --session session.json --batch 照片目录 --out 结果目录
python zhike\vision\menu_locator.py --session session.json --image 单张.jpg --debug 看图.png
```

### 原理（为什么换背景不会失效）

卡片按**"画面里最大的三块高饱和区域 + 位于同一条线上 + 完整在画面内"**识别，再按**左→右**（或上→下）编号。
品牌名只来自 `--brands`（默认 `可口可乐,雪碧,芬达`），**与具体色相无关**——颜色只用来"把卡片分块"。
所以你不需要为每个环境重新标色相，也不需要改代码。

卡片竖着摆（相机转了 90°）也能用：`axis` 会自动变成 `y`。

### 需要满足的三个前提

| 前提 | 不满足会怎样 | 怎么改 |
|---|---|---|
| 三张卡**完整**在画面内 | 只找到 2 张，或某张被判"贴边" | 机位退一点，或卡片往里挪 |
| 卡片**足够饱和**（不是灰/白/深色） | 找不到卡，或与背景混在一起 | 换鲜艳的卡面，或提高环境亮度 |
| 卡片之间**有明显间隔** | 两张被合并成一张，或指向时判歧义 | 拉开间距（≥ 画面宽度的 10%） |

### warnings 里的话怎么读

| 提示 | 含义 | 处理 |
|---|---|---|
| `只找到 K 张卡（期望 3 张）` | 有卡没入镜 / 被遮挡 / 颜色太淡 | 调整机位或卡面 |
| `… 贴到画面边缘` | 指尖靠近时会被切出画面 | 机位退后 |
| `卡片间距仅 X% 画面，偏小` | 指尖落在两卡之间容易判歧义 | 拉开间距 |
| `三张卡面积差 X 倍` | 透视过强，或有一张被部分遮挡 | 摆正机位 / 移开遮挡物 |

### 自动识别失败时：手工框定卡片（平视视角推荐）

平视机位下卡片会被透视压扁，面积不可靠。可以**跳过自动识别**，直接给三张卡的框（归一化 0–1，分号分隔多组，按左→右）：

```cmd
python zhike\vision\menu_locator.py --init 空白.jpg --save-session session.json --manual-cards "0.21,0.38,0.43,0.48;0.45,0.38,0.66,0.48;0.67,0.37,0.90,0.47"
```

- 给定的框会按中心坐标**左→右重新排序**，再按 `--brands` 顺序（默认 可口可乐,雪碧,芬达）对应品牌；
- 会话里会标 `cards_from: "manual"` 并在 `warnings` 里提示；
- 可与 `--slot` 同时使用；框数少于 3 也能生成会话，但会提示 `只找到 K 张卡`。

### 实测

用 `photos-session1` 的 24 张（**机位各不相同**）验证：`--init` 一次 → `--session` 批量判定，与逐张校准的旧流程**逐条一致**（24/24 相同）。

---

## 3c. 放物区（slot）：初始化 + 空/占检查

放物区是桌面上放饮料的固定位置。用**与空白帧的差分**判断空/占：位置固定，变了就是被占了，不需要识别物体。

1. 初始化时用 `--slot` 圈出放物区（**归一化 0–1 优先**：四个值全 ≤1 即按归一化解释；否则按像素；可重复）：

```cmd
python zhike\vision\menu_locator.py --init 空白.jpg --save-session session.json --slot "0.03,0.62,0.28,0.95" --slot "0.38,0.62,0.63,0.95" --slot "0.72,0.62,0.97,0.95"
```

放物区按**左→右**自动编号 1..N，连同 `blank_image`（空白帧绝对路径）一起写进 session。

2. 放饮料前，拿当前帧检查空/占并给出"优先放哪"的建议：

```cmd
python zhike\vision\menu_locator.py --session session.json --check-slots 当前帧.jpg
```

输出：`slots[].state`（`empty` / `occupied`）、`slots[].changed`（区内变化像素占比）、`suggestion`（默认**最右边**的空位，`--prefer leftmost` 可反向）。全部占满时 `suggestion` 为 `null`。

两个硬要求：

| 要求 | 不满足会怎样 | 怎么改 |
|---|---|---|
| 当前帧与空白帧**同相机、同分辨率** | 直接报 `error`（不会瞎猜） | 用同一路相机取图 |
| 放物区不与菜单卡重叠 | 手指经过卡片时也会触发 `occupied` | 框在桌面空白处 |

> 已用一个合成用例验证：空白帧 → 三区全 `empty`；贴一个矩形到 2 号区 → `changed≈0.33`、`occupied`，建议给出 3 号；2+3 号都占 → 建议 1 号；全占 → `null`。

---

## 4. 跑判定

```cmd
"<Python 路径>" zhike\vision\menu_locator.py --calib "vision-test-data\photos-session1\test0.jpg" --batch "vision-test-data\photos-session1" --out "vision-test-data\results-new" --mode fingertip
```

| 参数 | 说明 |
|---|---|
| `--calib` | **空白对照帧**（无手），用来量三张卡的完整面积与位置 |
| `--batch` | 该目录下所有图片；`--calib` 那张会自动跳过 |
| `--out` | 输出 `report.csv` + 每张的判定叠加图 |
| `--mode` | `fingertip`（MediaPipe 指尖，默认）／`direction`（差分找手，**已知不可靠**）／`occlusion`（只看谁被遮住，仅辅助） |

单张调试：

```cmd
"<Python 路径>" zhike\vision\menu_locator.py --calib "vision-test-data\photos-session1\test0.jpg" --image "vision-test-data\photos-session1\test1.jpg" --mode fingertip --debug 看这张.png
```

合成图自测（不依赖任何真实照片，验证逻辑本身没坏）：

```cmd
"<Python 路径>" zhike\vision\menu_locator.py --selftest
```

---

## 5. 常见报错对照

| 现象 | 含义 | 处理 |
|---|---|---|
| `No matching distribution found` | 该版本没有 Python 3.12 的轮子 | 去掉版本锁，直接装 `mediapipe`（取最新 0.10.x） |
| `solutions.hands=没有` | 装成了 1.x | 卸载后重装 0.10.x |
| `pip ... Permission denied`（临时目录） | 沙箱/权限拦在 pip 解包临时目录 | 设 `TMP`/`TEMP` 到可写目录，或提权执行 |
| 只提示 `Scripts` 不在 PATH | 警告，不影响导入 | 忽略 |
| `mediapipe 不可用（ModuleNotFoundError）` | 没装，或 `.pydeps` 路径不对 | 跑 `--check` 看 `.pydeps` 那行 |
| `numpy.dtype size changed` | 两套 numpy 混用 | 已处理：`.pydeps` 会在 `import numpy` 之前注入 |

---

## 6. 判定口径（写死在这里，避免明天记岔）

| 输出 `status` | 含义 | 调度侧该怎么反应 |
|---|---|---|
| `unique` | 指尖落在某张卡附近 | 采用该卡对应的品类 |
| `ambiguous` | 两张卡降幅/距离太接近 | 追问用户 |
| `unknown` | 没检测到手，或指尖离所有卡都太远 | 不要猜，让用户重指或复述 |
| `error` | 图片读不了、校准数据无效等硬故障 | 报警，**不能**当成"没识别到物品" |

**重要**：遮挡（`occlusion`）只作辅助票，不作否决。手指指两侧卡时通常**不覆盖**贴纸，用遮挡当主判据会系统性判错。

---

## 7. 现场采集注意（比代码更容易翻车）

- 真实部署时**头部相机固定**，画面里只有人动 → 这才是验收条件；手持拍摄的照片只能做算法调试，不能当真机验收。
- 采集时"相机不动、只动手"，一组 = 1 张空白对照 + N 张指向。
- 手指请**贴向卡片或明确指向卡片**；悬在两张卡正中间的那种帧，本身就应判 `ambiguous`，不要勉强给答案。
