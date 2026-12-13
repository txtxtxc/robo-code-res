> 控制台—语音/视觉—任务—主运动 Agent 的接线与启动说明：[TASK_CHAIN](voice_console/TASK_CHAIN.md)。完整链路先使用模拟运动端验收，真机需提供已验证技能与现场标定。

# robo-code-res

> **知客具身前台机器人** —— 2026 黑客松比赛小组代码仓库

[![Python Version](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![Protocol Version](https://img.shields.io/badge/protocol-v1.0%20%28samples%20only%29-yellow.svg)]()
[![Status](https://img.shields.io/badge/status-2026--12--10%20%E4%B8%89%E5%9D%97%E7%A6%BB%E7%BA%BF%E8%B7%91%E9%80%9A-orange.svg)]()

本仓库用于存放“知客具身前台机器人”的全部源代码。项目按**四模块解耦**设计（语言 / 视觉 / 执行 / 调度），
支持独立开发、离线测试与系统集成。按天的进展、证据与待办记录在 **[PROGRESS.md](PROGRESS.md)**。

---

## 0. 一屏现状（2026-12-11 更新）

四个版块**各自离线跑通**，公共协议与真机联调尚未完成。下表每一行的“已经做到”都有可复核的本地证据，
不写预期；做不到的部分在 [PROGRESS.md](PROGRESS.md) 的“未验证 / 卡点”里逐条列着。

| 版块 | 负责人 | 已经做到 | 本地证据 | 合并状态 |
| :--- | :--- | :--- | :--- | :--- |
| **语言**（`zhike/language/`） | ctl | 麦克风采集 + 中文 ASR（FunASR ONNX / Paraformer INT8 / WebRTC VAD）：自动分段、本地转写、逐段记录与耗时 | `ctl_language` 分支 45 个文件；85 项测试（该模块 README 仍写 59 项，待 ctl 更新） | **分支未合并**（个人仓库另有 2 秒静音分段与噪声过滤，未同步进团队仓库） |
| **视觉**（`zhike/vision/`） | ml | 桌面三张饮料卡（可口可乐 / 雪碧 / 芬达）定位 + **食指指向判定**，输出 `unique / ambiguous / unknown / error` 四态 | 24 张样张 → 23 `unique` + 1 `unknown`（`vision-test-data/results-final/report.csv`）；24 张约 9 秒 | 已并入 `main`（PR #10） |
| **执行**（`zhike/execution/`） | la | 动作适配、双臂执行、**动作包（Action Pack）= 技能打包**：白名单选包 → 编译成阶段化目标流；3 个 MVP 包骨架 | `la_execution` 分支 209 项测试全通过（约 13 s）；`ACTION_PACKS.md` | **分支未合并**（含 `examples/packs/`、装配表、应急卡、路演脚本） |
| **调度**（`zhike/orchestration/`） | txc | 800×800 前台屏**五态状态机**（idle / guest / confirm / executing / error）：确认清单与复述、漏拿/理解偏差纠错、SSE 实时推送；**表情与状态解耦**（agent 可接管）；控制服务零第三方依赖 | `zhike/orchestration/`、`tests/orchestration/`（74 项通过，约 1 s）；本机 `HDMI-1-0` 800×800 上屏逐态抓帧验证 | `ctl_language` 分支新增，**未合入 main**；`zhike/protocol.py` 仍未落地 |

> 一句话：**视觉已经能判“手指的是三个选项中的哪一个”，执行已经能把一段运动打成可执行的技能包，
> 语言已经能做真实中文语音转写；三者还没串成闭环，也都没上过真机。**

---

## 1. 团队分工与架构

项目严格划分为四个独立版块，各自拥有专属的代码目录与测试目录：

| 版块 | 负责领域 | 核心职责 | 代码目录 | 负责人 |
| :--- | :--- | :--- | :--- | :--- |
| **版块一** | 语言交互 | ASR/TTS 适配、意图解析、数量修改、资料问答 | `zhike/language/` | ctl |
| **版块二** | 视觉感知 | 相机接入、卡片定位、指向解析、放置评估 | `zhike/vision/` | ml |
| **版块三** | 机器人执行 | 动作适配、双臂执行、技能打包、状态反馈 | `zhike/execution/` | la |
| **版块四** | 调度与集成 | 状态机调度、订单账本、UI 界面、公共协议维护 | `zhike/orchestration/` | txc |

跨模块通信的目标形态是统一走版块四维护的 `zhike/protocol.py`；**该文件目前还没有落地**
（见第 5 节“缺项”），因此现阶段各模块之间只按文档约定的字典结构对接，并在本地用 Mock 数据验证。

---

## 2. 目录结构（`main` 分支真实内容）

```text
robo-code-res/
├─ README.md                    # 本文件：架构、分工、现状
├─ PROGRESS.md                  # 研发进展日志（按天：做了什么 / 证据 / 待办）
├─ .gitignore                   # 屏蔽 venv、缓存、图片、pdf、模型、本地依赖目录
├─ discuss/                     # 跨模块协作文档
│  ├─ vision-handoff-human.md   # 给语音组 / 调度组的视觉交接说明
│  └─ vision-handoff-agent.json
├─ zhike/
│  ├─ vision/                   # 版块二（ml）唯一修改范围
│  │  ├─ menu_locator.py        # 卡片定位 + 校准 + 指尖 + 判定 + 批量（单文件 CLI）
│  │  ├─ SETUP.md               # 安装 / 自检 / 跑判定，含已踩过的坑
│  │  └─ __init__.py
│  └─ execution/                # 版块三（la）唯一修改范围
│     ├─ README.md HANDOFF.md AUDIT.md SKILL_CATALOG.md
│     ├─ RUNBOOK.md TXC_HANDOFF.md ISSUES.md DEPTH_CONTRACT.md PROBE_CHECKLIST.md
│     ├─ adapter.py executor.py coordinated_motion.py skills.py resources.py
│     ├─ journal.py health.py coordinates.py artifact_parser.py probe.py selfcheck.py
│     ├─ drivers/               # base / mock / mcp / organizer
│     ├─ examples/              # 配置、模拟技能 profile、联调 fixture
│     └─ experiments/           # 抓取策略对比（记录默认不入库）
├─ tests/
│  └─ execution/                # 版块三测试（204 项，纯标准库）
├─ vision-test-data/
│  └─ results-final/report.csv  # 24 张样张的判定明细（图片被 .gitignore 屏蔽，需向视觉组索取）
├─ 视觉方案探讨记录_01_事实核对与待确认.md
└─ 语言与视觉模块联动说明.md
```

**只在分支上、`main` 里看不到的内容**：

| 分支 | 相对 `main` 新增 |
| :--- | :--- |
| `ctl_language` | `zhike/language/`（asr / speech / parser / knowledge / 录音 Demo 与 .cmd）、`tests/language/`、STEP_01 / STEP_02 等文档；2026-12-11 新增 `zhike/orchestration/` 屏显首版与 `tests/orchestration/` |
| `la_execution` | `ACTION_PACKS.md`、`examples/packs/`（3 个骨架包）、`ASSEMBLY_SHEET.md`、`EMERGENCY_CARD.md`、`DEMO_SCRIPT.md`、`tests/execution/test_packs.py` |

---

## 3. 快速开始

```bash
git clone https://github.com/txtxtxc/robo-code-res.git
cd robo-code-res
python --version          # 需要 3.10+（各模块语法按 3.10 兼容编写）
```

### 3.1 执行版块（零第三方依赖，克隆即可跑）

```bash
# 全部单元测试（204 个，约 13 s；换成 la_execution 分支为 209 个）
python -m unittest discover -s tests/execution -t tests/execution

# mock 自检演示：双臂并行 / 资源冲突 / 拧盖 / 1.0 兼容 / 停止 / 产物 / 健康
python -m zhike.execution.demo --mode mock --scenario dual

# 一键巡检（离线 mock）：能力 + 只读探测 + health + 样例任务 + 账本
python -m zhike.execution.selfcheck
```

`demo` 与 `selfcheck` 只用注入时钟与 mock 驱动，**不连接真机、不需要 ROS 2、不发送任何真实运动命令**。

### 3.2 视觉版块（依赖 numpy + Pillow；指尖判定另需 mediapipe + 模型）

```bash
python zhike/vision/menu_locator.py --check      # 环境自检
python zhike/vision/menu_locator.py --selftest   # 合成图自测（不依赖真实照片）
python zhike/vision/menu_locator.py --calib <空白对照帧> --batch <样张目录> --out <输出目录>
```

安装细节、模型下载、中文路径等已踩过的坑见 **[zhike/vision/SETUP.md](zhike/vision/SETUP.md)**。

### 3.3 语言版块（在 `ctl_language` 分支上）

```bash
git switch ctl_language
python -m unittest discover -s tests/language
python -m zhike.language.demo --offline          # 离线解析演示
```

真实录音与 ASR 需要可选依赖（`zhike/language/requirements*.txt`）与本地 Paraformer 模型，
步骤见 `zhike/language/STEP_01_RECORDING.md`、`STEP_02_ASR.md`。

### 3.4 调度屏显版块（在 `ctl_language` 分支上，零第三方依赖）

```bash
git switch ctl_language
python3 -m unittest discover -s tests/orchestration -t tests/orchestration

# 起控制服务 + 在 800×800 外接屏开界面（界面宿主需要 GTK3 + WebKit2GI）
python3 -m zhike.orchestration.face

# 没有外接屏时只起服务，用浏览器打开 http://127.0.0.1:8770/
python3 -m zhike.orchestration.face --serve-only
python3 -m zhike.orchestration.ctl demo          # 跑一遍含纠错分支的完整流程
```

五态流转、HTTP/SSE 接口与表情接管方式见 **[zhike/orchestration/README.md](zhike/orchestration/README.md)**。
当前只接 `ctl demo` 与键盘 mock，**未接真实语言 / 视觉 / 执行事件源**。

---

## 4. 分支与合并状态

| 分支 | 用途 | 状态 |
| :--- | :--- | :--- |
| `main` | 受保护的集成分支 | 已含视觉（PR #10）与执行首版（PR #4/#5/#6） |
| `Vision` | ml 的视觉分支 | 已合并进 `main`，可继续从 `main` 拉新分支 |
| `la_execution` | la 的永久分支（所有 la 提交都在这里） | 已同步 `main`（含 PR #10）后追加动作包，**待合并** |
| `ctl_language` | ctl 的语言分支（含 txc 调度屏显首版） | 已同步 `main` 后保留语言模块并新增屏显，**待合并** |

合并走 PR，用 **merge commit**（不要 squash，也不要删除 `la_execution` / `ctl_language`）。

---

## 5. 缺项与环境边界（2026-12-11 核对）

1. **没有 `zhike/protocol.py`**：公共协议 v1.0 只存在于各模块文档与样例 JSON 中，没有唯一实现，
   因此没有 `validate_message` 这类统一校验；跨模块字段一致性靠人工核对。
2. **没有 `zhike/app.py` 与 `config/`**：统一启动入口与部署配置尚未建立
   （`zhike/orchestration/` 已有屏显首版，见第 0 节）。
3. **没有厂商 SDK / MCP 网关**：`zhike/infrastructure/mcp_gateway.py` 与真机主机地址、token 均未取得，
   MCP 路径只用 fake gateway 验证过。
4. **真机一次都没跑过**：视觉用的是手机样张，执行与语言都是 mock / 本机录音；
   真机能力字段一律为 `false`，占位关节值一律 `simulated=true / validated=false`。
5. **图片与大文件不入库**：`.gitignore` 屏蔽了 `*.jpg / *.png / *.pdf / *.task / .pydeps*`，
   克隆下来只有代码与 `report.csv`，样张与判定叠加图需向视觉组索取。
6. **PR 需在网页创建**：本机 git 未存 GitHub 凭据、未装 `gh` CLI。

---

## 6. 硬件与环境限制（重要提示）

目前团队尚未取得完整的厂商控制源码，所有开发均基于以下已知边界条件进行：

1. **底盘固定**：当前不支持底盘移动，所有取放动作均在固定台面完成。
2. **基准平面**：选用一个已确认高度的基准面作为工作平面（支持两种垫高高度切换）。
3. **相机限制**：头部、左腕、右腕三路相机，接口和同步能力待实测，无外置相机。
4. **操作精度**：机械操作为厘米级精度，默认使用 PLA 夹爪（支持毛毡/柔性夹爪更换）。
5. **模型限制**：PhysBrain 仅用于空间理解，不直接输出电机指令；语音播报使用独立 TTS 服务。
6. **硬件档案配置**：所有部署信息需写入配置的 `hardware_profile` 字段中（如 `base_mobile=false`、
   `reference_height_m` 等），未知字段填 `null`。

---

## 7. 极客协作规范

为了保证 4 个 AI Agent 协同开发不乱套，请严格遵守以下规则：

*   **主分支保护**：`main` 分支受保护，禁止直接 push。任何改动必须通过 Pull Request (PR) 合并，且需至少 1 人审核。
*   **短分支原则**：每人每天从 `main` 拉取新分支，命名格式为 `模块名/任务名`（如 `vision/pointing-fix`），分支存活不超过 2 天。
    （例外：`la_execution`、`ctl_language` 为各版块长期分支，每天开工先 `git merge origin/main`。）
*   **目录隔离**：Agent 只能修改自己负责的模块目录和 `tests/` 下对应的测试目录。**严禁修改他人模块代码**。
*   **公共协议唯一**：`zhike/protocol.py` 由版块四（调度集成）全权负责。任何人需要新增字段或修改协议，
    必须向版块四提出 Issue 请求，由版块四统一更新版本号并通知所有人。协议落地前，不自行复制同名文件。
*   **接口契约**：跨模块通信必须使用约定的字典结构，并在本地使用 Mock 字典进行联调测试，禁止自建同名公共协议。
*   **文档义务**：每个模块的 `README.md` 必须说明：环境配置、运行命令、接口调用例程、已跑通的离线能力、真机未验证项。
*   **进展记录**：每天收工前在 **[PROGRESS.md](PROGRESS.md)** 追加当天一条（做了什么 / 证据 / 卡点 / 明天），
    正文只写可复核的事实，不写预期。

---

## 8. 当前开发状态

- [x] 建立公共协议 v1.0 草案与消息样例（文档层）
- [x] 视觉：三张饮料卡定位 + 食指指向判定，24 张样张实测（PR #10）
- [x] 执行：动作适配、双臂执行、健康快照、只读探测、账本与幂等，204 项测试（PR #4/#5/#6）
- [x] 执行：动作包（技能打包）规格与 3 个 MVP 骨架包，209 项测试（`la_execution` 分支）
- [x] 语言：真实麦克风采集 + 中文 ASR 转写（`ctl_language` 分支，未合并）
- [x] 调度：800×800 前台屏五态状态机 + 确认清单 + 表情/状态解耦，74 项测试（`ctl_language` 分支，未合并）
- [ ] 语言模块：意图解析对接真实模型、TTS 播报
- [ ] 公共协议 `zhike/protocol.py` 唯一实现与版本协商
- [ ] 调度层统一启动入口（`zhike/app.py`）与真实事件源接入
- [ ] 视觉模块：三路相机联调、真机 0–1000 归一化坐标换算、PhysBrain 适配
- [ ] 执行模块：厂商 SDK 接入、真机录点替换占位关节值、电流反馈测试
- [ ] 系统集成：语音 → 视觉 → 订单 → 执行的真机闭环

---
*Powered by 知客具身前台机器人开发组 | 严禁未经授权将活动音视频上传至外部服务*
