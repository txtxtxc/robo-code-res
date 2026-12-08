# robo-code-res

> **知客具身前台机器人** —— 2026 黑客松比赛小组代码仓库

[![Python Version](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![Protocol Version](https://img.shields.io/badge/protocol-v1.0-green.svg)]()
[![Status](https://img.shields.io/badge/status-active%20development-orange.svg)]()

本仓库用于存放“知客具身前台机器人”的全部源代码。项目采用**四模块解耦**架构，支持独立开发、离线测试与系统集成，并通过 AI Agent 辅助协同开发。

---

## 👥 团队分工与架构

项目严格划分为四个独立版块，各自拥有专属的代码目录与测试目录。任何跨模块通信必须通过统一的公共协议 `zhike/protocol.py` 进行。

| 版块 | 负责领域 | 核心职责 | 代码目录 | 负责人 |
| :--- | :--- | :--- | :--- | :--- |
| **版块一** |  **语言交互** | ASR/TTS 适配、意图解析、数量修改、资料问答 | `zhike/language/` | @成员A |
| **版块二** |  **视觉感知** | 相机接入、物体检测、指向解析、放置评估 | `zhike/vision/` | @成员B |
| **版块三** |  **机器人执行** | 路线规划、夹爪控制、动作白名单、状态反馈 | `zhike/execution/` | @成员C |
| **版块四** |  **调度与集成** | 状态机调度、订单账本、UI 界面、公共协议维护 | `zhike/orchestration/` | @成员D |

---

## 📂 目录结构

```text
zhike/
  __init__.py             # 版块四
  protocol.py             # 版块四维护，全局唯一公共协议
  app.py                  # 版块四，系统统一启动入口
  language/               # 版块一唯一修改范围
  vision/                 # 版块二唯一修改范围
  execution/              # 版块三唯一修改范围
  orchestration/          # 版块四唯一修改范围
config/                   # 版块四维护，统一部署配置 (app.json, layout.json 等)
tests/
  language/               # 版块一测试
  vision/                 # 版块二测试
  execution/              # 版块三测试
  orchestration/          # 版块四测试
  integration/            # 版块四集成测试
runtime/                  # 运行数据缓存 (不入库)
requirements.txt          # 版块四合并各模块依赖
```

---

## 🚀 快速开始

### 1. 环境准备
```bash
git clone https://github.com/your-username/robo-code-res.git
cd robo-code-res
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. 离线演示模式（无需真机）
```bash
# 启动完整调度闭环（使用各个模块的 Mock 数据）
python -m zhike.app --mode offline
```

### 3. 运行单元测试
各成员在提交 PR 前，**必须**跑通自己版块的测试：
```bash
# 版块一：语言
python -m unittest discover -s tests/language

# 版块二：视觉
python -m unittest discover -s tests/vision

# 版块三：执行
python -m unittest discover -s tests/execution

# 版块四：调度与集成
python -m unittest discover -s tests/integration
```

---

## 🛠️ 硬件与环境限制（重要提示）

目前团队尚未取得完整的厂商控制源码，所有开发均基于以下已知边界条件进行：
1. **底盘固定**：当前不支持底盘移动，所有取放动作均在固定台面完成。
2. **基准平面**：选用一个已确认高度的基准面作为工作平面（支持两种垫高高度切换）。
3. **相机限制**：头部、左腕、右腕三路相机，接口和同步能力待实测，无外置相机。
4. **操作精度**：机械操作为厘米级精度，默认使用 PLA 夹爪（支持毛毡/柔性夹爪更换）。
5. **模型限制**：PhysBrain 仅用于空间理解，不直接输出电机指令；语音播报使用独立 TTS 服务。
6. **硬件档案配置**：所有部署信息需写入 `config` 的 `hardware_profile` 字段中（如 `base_mobile=false`、`reference_height_m` 等），未知字段填 `null`。

---

## 🤝 极客协作规范

为了保证 4 个 AI Agent 协同开发不乱套，请严格遵守以下规则：

*   **主分支保护**：`main` 分支受保护，禁止直接 push。任何改动必须通过 Pull Request (PR) 合并，且需至少 1 人审核。
*   **短分支原则**：每人每天从 `main` 拉取新分支，命名格式为 `模块名/任务名`（如 `vision/pointing-fix`），分支存活不超过 2 天。
*   **目录隔离**：Agent 只能修改自己负责的模块目录和 `tests/` 下对应的测试目录。**严禁修改他人模块代码**。
*   **公共协议唯一**：`zhike/protocol.py` 由版块四（调度集成）全权负责。任何人需要新增字段或修改协议，必须向版块四提出 Issue 请求，由版块四统一更新版本号并通知所有人。
*   **接口契约**：跨模块通信必须使用 `protocol.py` 中定义的字典结构，并在本地使用 Mock 字典进行联调测试，禁止自建同名公共协议。
*   **文档义务**：每个模块的 `README.md` 必须说明：环境配置、运行命令、接口调用例程、已跑通的离线能力、真机未验证项。

---

## 📝 当前开发状态

- [x] 建立公共协议 v1.0 与消息样例
- [x] 确定四个模块的 Interface 接口与 Mock 测试桩
- [ ] 语言模块：接入独立 ASR/TTS 服务
- [ ] 视觉模块：三路相机联调与 PhysBrain 适配
- [ ] 执行模块：厂商 SDK 接入与电流反馈测试
- [ ] 系统集成：真机闭环联调

---
*Powered by 知客具身前台机器人开发组 | 严禁未经授权将活动音视频上传至外部服务*
