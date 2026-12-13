# 视觉模块交接说明（给语言模块 / 调度 / 执行）

> 版本 v0.2　更新 2026-12-11　作者：视觉组
> 目的：让语言模块及其 agent 在不读源码的前提下，准确知道**视觉现在能做什么、接口怎么调、边界在哪**。
> 机器可读版：[vision-handoff-agent.json](vision-handoff-agent.json)（v0.2，内容与本文同源）。

**一句话**：视觉负责"**供帧**"和"回答这一帧里指尖指的是哪张饮料卡、证据有多可靠"，外加"放物区哪格空"。**不碰数量、订单、复述、PhysBrain 请求和机械臂运动。**

---

## 0. 与 v0.1 的差异（12-10 → 12-11）

| 变化 | 说明 |
|---|---|
| 新增联动入口 `VisionLink` | `zhike/vision/link.py`，语言模块直接函数调用，不再解析 CLI 文本 |
| 帧有身份证 | frame_id / image_sha256 / 宽高 / 不可变文件；错帧、错哈希会被你们的 Agent 自动拒收 |
| `tip_reliable` 全分支必带 | 框内命中=true；越界/没手=false；不再存在"缺字段"的返回 |
| 错误语义拆分 | 没手/指太偏 = `unknown`；模型缺失/图片坏/分辨率不符/会话无效 = `error` |
| 新增会话与放物区 | `--init`（自动识别或 `--manual-cards` 手工框卡）+ `--session` 判定 + `--check-slots` 空占检查 |
| 字段对齐语言侧 | 联动输出统一为 `target_name` / `target_id`（target_id = 菜单卡号，不是实物瓶） |

---

## 1. 现在能做什么（已实现并验证）

| # | 能力 | 用法 | 证据 |
|---|---|---|---|
| 1 | 会话初始化：空白帧 → session.json（三张卡位置/品牌映射/放物区/调参），自动识别失败可手工框定，附机位健康 warnings | `--init 空白.jpg --save-session session.json [--slot …] [--manual-cards "…"]` | SETUP.md §3b/3c；机位换景只需重跑一次 |
| 2 | 单帧/批量指向判定：逐帧重新定位卡片（抗机位漂移），框内优先 + 最近卡心 + 距离门限 | `--session session.json --image 单张.jpg` 或 `--batch 目录 --out 目录` | 24 张样张：23 unique / 1 unknown（test14 手被画面切断，属正确弃权） |
| 3 | 放物区空/占检查：与空白帧差分，返回每格状态与建议位 | `--session session.json --check-slots 当前帧.jpg [--prefer leftmost]` | 合成用例：空→全 empty；占用→建议下一个空位；全占→null |
| 4 | 联动入口 `VisionLink`：登记不可变帧、按时间窗取帧、单帧判定并输出 Agent 契约字典 | `zhike/vision/link.py`（见 §2） | 与语言 Agent 端到端测试 5 项全过 |
| 5 | 错误语义：硬故障不伪装成"没手" | 判定函数与 VisionLink 统一执行 | 分辨率不符→`error`；无手→`unknown`（测试覆盖） |
| 6 | 自测与回归：`--selftest`；24 张基准批次 | 见 §6 | 基准 report.csv 复跑与 `results-final` 字节级一致 |

**实测口径**：24 张手持样张约 9 秒（模型只加载一次）；会话模式与校准模式逐张一致（品牌+状态 24/24 相同）。
**不宣称准确率**：缺少完整人工真值，只陈述"23 unique / 1 unknown"与已知修正记录。

---

## 2. 联动怎么调（语言 Agent 视角）

```python
from zhike.vision.link import VisionLink
from visual_language_agent import observation_from_ml   # 你们已有

link = VisionLink("session.json")          # 也可直接传 make_session 生成的字典
frame = link.ingest("一帧图片路径", captured_at_ms=采集毫秒)   # 相机接入后由采集循环调用
raw = link.resolve(frame, reference=None)  # 只判这一帧；reference 暂不参与判定
obs = observation_from_ml(raw, frame, pending)
agent.provide_vision(obs, frame=frame, image_bytes=link.frame_bytes(frame))
```

- **帧**（视觉给出）：`frame_id / camera_id / captured_at_ms / image_path / image_sha256 / width / height`。
  文件不可变（唯一文件名落盘），不要用 `latest.jpg` 这类覆盖式路径。
- **坐标**：`tip_px` 属于该帧**原生像素坐标**，视觉不做缩放；帧分辨率必须等于会话 `img_size`，不等时 `resolve` 直接返回 `error`。
- **你们的保险照旧**：Agent 核对 request_id/session_id/turn_id/order_version 和 frame_id/image_sha256，旧轮次/错帧自动拒收。
- **谁采帧**：视觉。相机接入后提供 `frames_between(人声开始ms, 人声结束ms)` 取同期帧，语言侧只需给出录音时间区间。

`resolve` 返回的 raw 结果字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `status` | unique / ambiguous / unknown / error | 四态；会话链路当前不产生 ambiguous（两卡难分时归 unknown 澄清），字段保留 |
| `tip_reliable` | bool，**必有** | 只有 `true` 才表示证据可靠；`false` 时你们应澄清 |
| `target_name` | str/null | 品牌名（可口可乐/雪碧/芬达），对不上你们词典时澄清 |
| `target_id` | int/null | **菜单卡号**，不是实物瓶子 ID |
| `tip_px` | [u, v]/null | 帧原生像素坐标 |
| `reason` | str | 人类可读原因 |
| `tip_warning` | str/缺省 | 可靠性告警（如"模型可能切短了手指"） |
| `evidence` | dict/缺省 | hit（inside_bbox / nearest_axis）、card_pos_from、dist、limit 等 |

四态与你们的 Agent 行为对齐：

| 组合 | 你们应做的 |
|---|---|
| unique + tip_reliable=true | 采用该品牌 |
| unique + tip_reliable=false | 澄清（证据是猜的） |
| unknown | 澄清（重指或说名称） |
| error | 报故障，不能当成"访客没指" |

---

## 3. 单独运行（不依赖语言模块）

- 初始化：`--init 空白帧 --save-session session.json [--slot …] [--manual-cards "…"]`
- 判定：`--session session.json --image 单张.jpg` 或 `--batch 目录 --out 目录`
- 放物区：`--session session.json --check-slots 当前帧.jpg [--prefer leftmost]`
- 自测：`--selftest`；基准回归：24 张批次与 `results-final/report.csv` 比对

以上命令不需要语言模块、网络或机器人，可独立排错。

---

## 4. 还没做 / 未验证（别当成已有能力）

1. **真机相机取图循环未接**（联调中）。接入后只新增采集循环，`resolve` 与契约不变。
2. **0–1000 归一化坐标**：官方 `get_camera_image` 口径的换算未实测，换算归适配层。
3. **实体瓶定位 / 深度 / 抓取位姿 / 交付点 D1–D3**：未实现；菜单卡号 ≠ 实物 ID。
4. **放物区检查目前只在 CLI**，尚未并入 `VisionLink`；调度/执行需要就加。
5. **多手、连续指向、"左边第二个"、4+ 张卡、挥手点头**：未验证。
6. **PhysBrain 由语言侧统一调用**，视觉不碰。

---

## 5. 两个跨模块注意

- **`.pydeps` 注入**：视觉模块导入时会向 `sys.path` 注入工作区依赖（mediapipe/numpy）。若与语言模块**同进程**运行，需要对齐依赖版本；或视觉独立进程，双方交流全部为可 JSON 序列化字典。
- **中文路径**：MediaPipe 的 C++ 层读不了中文路径；代码已内置把模型复制到 ASCII 临时目录，调用方无需处理。

---

## 6. 复现命令

```powershell
# 自测（不依赖任何照片）
python zhike/vision/menu_locator.py --selftest

# 与语言模块的端到端测试（需要 transitions==0.9.3，见 visual_language_agent/requirements.txt）
python -m unittest discover -s tests -v

# 24 张基准回归
python zhike/vision/menu_locator.py --calib vision-test-data/photos-session1/test0.jpg --batch vision-test-data/photos-session1 --out <输出目录>
```

---

## 7. 产物位置

| 路径 | 内容 | 在仓库？ |
|---|---|---|
| `zhike/vision/link.py` | **联动入口 VisionLink**（帧登记/时间窗取帧/单帧判定） | ✅ 有（未提交） |
| `zhike/vision/menu_locator.py` | 视觉本体（定位/校准/指尖/判定/会话/放物区/批量） | ✅ 有 |
| `tests/test_vision_link.py` | 与语言 Agent 的端到端测试（5 项） | ✅ 有（未提交） |
| `zhike/vision/SETUP.md` | 安装/自检/排错/已踩过的坑 | ✅ 有 |
| `vision-test-data/session-demo.json` | 会话文件示例（1280×960） | ✅ 本地 |
| `vision-test-data/results-final/report.csv` | 24 张判定基准结果 | ✅ 有 |
| `vision-test-data/photos-session1/` | 样张 25 张（1 空白 + 24 指向） | ❌ 被 .gitignore 屏蔽 |
| `vision-test-data/results-final/*.png` | 判定叠加图 | ❌ 被 .gitignore 屏蔽 |
| `zhike/vision/models/hand_landmarker.task` | 手部模型 7.5MB | ❌ 按 SETUP.md 自行下载 |

---

## 8. 待语言侧确认（问完就收敛）

1. 录音的**人声起止毫秒**由你们提供（同一单调时钟，Windows 同机）？
2. 联调时**是否同进程**运行语言与视觉？（同进程需对齐 numpy/mediapipe 版本）
3. **放物区空/占**是否需要并入 `VisionLink`（供调度选落点）？
4. `target_name` / `target_id` 是否就是最终公共字段命名？
