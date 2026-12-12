# 版块四 · 调度与集成 —— 前台屏显

> 负责人：txc
> 作用：把「机器人理解了什么」显示在那块 **800×800 外接屏**上，并接收语言 / 视觉 / 执行模块推来的事件。
> 本模块**不做**语音识别、不做图像判定、不发运动指令，只管界面状态与对外接口。

---

## 1. 环境

| 项 | 值 |
|---|---|
| Python | 3.10+（本机 3.12 实测） |
| 第三方依赖 | **无**。控制服务只用标准库；界面宿主用系统自带的 GTK3 + WebKit2GI |
| sudo | 不需要 |
| 屏幕 | `HDMI-1-0` 800×800，位于虚拟桌面 `+2560+0` |
| 字体 | `Noto Sans CJK SC`（覆盖 `≧ ∇ ω － ●` 等字形，已实测） |

若目标机没有 WebKit2GI，`face.py` 会自动降级为「只起控制服务」，
此时用任意浏览器打开 `http://127.0.0.1:8770/` 即可，页面本身按 800×800 设计。

---

## 2. 运行

```bash
cd robo-code-res

# 起控制服务 + 在 800×800 屏上开界面窗口
python3 -m zhike.orchestration.face

# 先看有几块屏、序号是多少
python3 -m zhike.orchestration.face --list

# 只起服务（自己用浏览器 / kiosk 打开）
python3 -m zhike.orchestration.face --serve-only

# 指定屏：按序号或按分辨率
python3 -m zhike.orchestration.face --monitor 1
python3 -m zhike.orchestration.face --size 800x800
```

### 2.1 命令行推状态

```bash
C="python3 -m zhike.orchestration.ctl"

$C event visitor_detected                  # -_- -> (*^ω^*)
$C order "water=2@S2" "souvenir=1@S1"      # -> 确认清单
$C event confirmed                         # -> (≧∇≦) 开始执行
$C event miss --json '{"item_id":"water"}' # -> O_o 漏拿
$C event mismatch --json '{"reason":"把纪念品认成了宣传资料"}'
$C event done                              # -> 回平静态
$C expression "(＾ω＾)"                     # agent 接管表情
$C expression                              # 交还给 policy 推导
$C state                                   # 打印当前快照 JSON（裸 JSON，可管道）
$C watch                                   # 终端跟随界面变化
$C demo --speed 0.6                        # 跑一遍含纠错分支的完整流程
```

### 2.2 路演键盘

界面窗口获得焦点时：

| 键 | 事件 |
|---|---|
| `1` | 识别到客人 |
| `2` | 出清单（内置 mock：瓶装水×2 / 纪念品×1） |
| `3` | 用户确认 → 开始执行 |
| `4` | 理解偏差 |
| `5` | 漏拿 |
| `6` | 用户补全需求 → 重新出清单 |
| `7` | 交付完成 |
| `0` / `Esc` | 复位到平静态 |

URL 加 `?keys=1` 会在屏幕底部显示这行键位提示（默认不显示，保持纯黑画面）。

---

## 3. 状态与表情（两轴，已解耦）

```
        visitor_detected            order_updated
 idle ───────────────> guest ───────────────────> confirm
  ^                    ^                            │
  │ done               │ order_updated(补全)         │ confirmed
  │                    │                            v
 error <───────────────┴────────────────────── executing
      miss / mismatch
```

**状态轴**决定屏上显示哪一屏、写什么字：

| 状态 | 屏上内容 |
|---|---|
| `idle` | 无文字（常住平静） |
| `guest` | 一句招呼 |
| `confirm` | 复述句 + 清单（品类 / 数量 / 料位 / 库存字形） |
| `executing` | 「好的，马上为您取」+ 清单 |
| `error` | 偏差原因 + 清单 + 「请确认后我继续」 |

**表情轴独立于状态**，归属由 `expression_mode` 决定：

| mode | 谁决定表情 |
|---|---|
| `policy`（默认） | 表情 = `policy(state)`。未注入自定义 policy 时用 `EXPRESSIONS` 表，即 `idle -_- / guest (*^ω^*) / confirm (*^ω^*) / executing (≧∇≦) / error O_o` |
| `manual` | 只认 agent 显式写入的表情。**状态怎么流转都不再改动它** |

```python
st = FaceState()                                  # policy 模式，保持旧行为
st.apply({"type": "set_expression", "expression": "(＾ω＾)"})   # agent 接管
st.apply({"type": "confirmed"})                   # 状态变了，表情不动
st.apply({"type": "auto_expression"})             # 交还推导权

FaceState(policy=lambda s: my_table[s])           # 或者干脆换一张推导表
```

快照里同时给出 `expression`（当前显示）与 `expression_auto`（若交还给 policy 会显示什么），
方便 agent 判断要不要接管。表情只接受字符串，超过 16 字符按屏宽截断。
`reset` 会把归属收回 policy；`done` 不会（一轮交付结束不代表 agent 放弃控制权）。

画面**只有表情与文字**，背景纯黑，不用色块、边框、图标。
库存用字形表达：`●` 有货、`◐` 偏少、`○` 已空、`·` 未确认。

---

## 4. 给其他模块的接口

### 4.0 表情控制（agent 侧，主要接入点）

```bash
python3 -m zhike.orchestration.ctl expression "(＾ω＾)"   # 接管
python3 -m zhike.orchestration.ctl expression             # 交还给 policy 推导
```

```python
# HTTP
POST /api/expression   {"expression": "(＾ω＾)"}   -> manual 模式，立即上屏
POST /api/expression   {"auto": true}             -> 回到 policy 模式
# 与事件等价，走通用入口也行
POST /api/event        {"type": "set_expression", "expression": "(＾ω＾)"}
POST /api/event        {"type": "auto_expression"}
```

空 / 非字符串的表情返回 **409** 且不改画面，不会把 `None`、`0` 之类误显示出去。

### 4.1 HTTP（跨进程 / 跨机器）

| 方法 | 路径 | 用途 |
|---|---|---|
| `POST` | `/api/event` | 推一个事件字典，见下表 |
| `POST` | `/api/voice` | 喂语音理解结果 -> 自动切换（见 §4.6） |
| `POST` | `/api/vision` | 喂一条视觉返还 -> 自动切换（见 §4.6） |
| `POST` | `/api/vision/file` | 读视觉落下的 `report.csv` / 单张 JSON，限 `vision-test-data/` 目录内 |
| `POST` | `/api/expression` | agent 接管 / 交还表情 |
| `POST` | `/api/text` | agent 接管 / 交还屏上文字（与表情同构） |
| `POST` | `/api/display` | 屏面通道：`display_mode` / `power` / `brightness` / `accent` |
| `POST` | `/api/image` | 整屏图；请求体就是图片二进制，`Content-Type` 标类型 |
| `POST` | `/api/image/clear` | 撤下整屏图，回表情页 |
| `POST` | `/api/state` | 直接覆盖显示（绕过状态机，调试用） |
| `GET` | `/api/state` | 当前快照 |
| `GET` | `/api/link` | 联动层现场：`pending` / 最近判定 / 最近翻译结果 |
| `GET` | `/api/image` | 当前整屏图字节（快照里只有版本号，不含字节） |
| `GET` | `/api/events` | SSE 长连接，状态变化即推送快照 |

事件类型：`visitor_detected` `order_updated` `confirmed` `mismatch` `miss` `done` `reset`
`scene` `set_expression` `auto_expression` `set_text` `auto_text` `set_display`。
非法转移返回 **409** 且**不改变画面**，`result.reason` 给出原因。

### 4.1.1 情境表（比五态更细的自动匹配）

`scenes.py` 把「现场正在发生什么」翻成「屏上摆什么表情 + 说什么话」，
调度层只报情境名，不再逐处硬写文案：

```python
{"type": "scene", "scene": "waiting_vision"}          # 状态 + 表情 + 文字一次给全
{"type": "scene", "scene": "pointed", "headline": "您指的是「雪碧」"}   # 文案可覆盖
```

情境共 20 个（`python3 -m zhike.orchestration.ctl scene <名字>`），
含 `idle / sleep / guest / listening / waiting_vision / pointed / confirm / executing`、
`unclear / miss / wrong / clarify / ambiguous_point / no_point / camera_fault /
stock_empty / cancelled / ignored / asr_failed / done`。
接管轴优先：表情或文字被 agent 接管时，情境只改未被接管的那一轴。

### 4.2 语言模块（ctl）—— 把 Intent 收敛成清单

```python
import json, urllib.request

urllib.request.urlopen(
    "http://127.0.0.1:8770/api/event",
    json.dumps({
        "type": "order_updated",
        "session_id": "s_demo",
        "turn_id": "t_01",
        "order_version": 1,
        "items": [
            {"item_id": "water", "quantity": 2, "source_id": "S2", "stock": "ok"},
        ],
    }, ensure_ascii=False).encode(),
)
```

`items` 由调度层合并「语言的数量 + 视觉的品类/料位」后给出，
视觉模块不自行改数量（联动说明 §5.3）。

### 4.3 视觉模块（ml）—— 指向是否真的执行过

```python
{"type": "order_updated", "items": [...], "pointing_executed": False}
```

联动说明 §9 要求「屏幕演示必须标注尚未执行机器人指向」。该字段已进入快照，
**界面默认不显示它**，需要时由 `headline` / `note` 自行写入，或由调度层在
`note` 里带上。

### 4.4 执行模块（la）—— 漏拿与完成

```python
{"type": "miss", "item_id": "water"}     # 顾客漏领提醒
{"type": "done"}                          # 交付完成，回平静态
```

### 4.5 同进程直接调用

```python
from zhike.orchestration.state import FaceState

st = FaceState()
st.apply({"type": "visitor_detected"})
snap = st.snapshot()          # 直接拿字典，不需要 HTTP
```

### 4.6 自动切换（`links.py`）—— 语音 + 图像返还直接喂给屏

不用自己拼事件：把语音模块的 understanding（或它 `/api/voice/state` 的整个快照）
和视觉模块的判定字典原样 POST 过来，屏自己决定摆什么。

```bash
python3 -m zhike.orchestration.ctl voice '{"state":"waiting_vision","normalized_text":"拿两瓶饮料","changes":[{"quantity":2,"reference":{"name":"饮料"}}],"turn_id":"t1"}'
python3 -m zhike.orchestration.ctl vision '{"status":"unique","target_id":2,"target_name":"雪碧","turn_id":"t1"}'
python3 -m zhike.orchestration.ctl vision --file results-final/report.csv --limit 1   # 摄像头/批量文件
python3 -m zhike.orchestration.ctl auto          # 全流程：语音 + 图像返还 + 一次确认 + 纠错
python3 -m zhike.orchestration.ctl link          # 看联动层现场
```

```python
from zhike.orchestration import FaceState, AutoLink

lk = AutoLink(FaceState())
lk.feed_voice(live_voice_snapshot)          # 支持 latest / understanding / 一句转写
lk.feed_vision({"status": "unique", "target_name": "雪碧", "target_id": 2})
lk.feed_vision_file("vision-test-data/results-final/report.csv", limit=1)
lk.feed_camera("frame.jpg", calib="blank.jpg")   # 子进程调 menu_locator，不 import numpy
```

翻译规则（写死在代码里的三条）：

1. **视觉只回答「指的是哪一张」**：`unknown` 不猜、`error` 不当成「这里没东西」，
   分别走 `no_point` / `camera_fault` 情境；`ambiguous` 把候选项写进 `note`。
   数量与订单归语音侧，只有语音卡在 `waiting_vision` 等不到回音时，
   调度层才用「语音说的数量 + 视觉指的品名」先把清单铺出来。
2. **确认阶段只有一次**：复述上屏才开窗口，答过一次（肯定 / 否定 / 漏拿）即关；
   窗口没开时「好的」不算授权。交货后（`executing` / `error`）只收「漏拿 / 错拿」。
3. **漏拿 / 错拿**：切 `O_o` 困惑表情 + 「可能我没有听清楚，能再说一遍吗」，
   清单留在屏上等用户补全，补全后重新复述再确认。

同一份快照轮询多次只上屏一次（去重键含 `request_id/turn_id + state + order_version + 文本`）；
语音给品类、视觉给料位，`source_id` 由本层合并（两边只有这里同时拿得到），
品类对不上不补，指认与屏上清单冲突时退回追问而不是改需求。

---

## 5. 已跑通的离线能力

```bash
python3 -m unittest discover -s tests/orchestration -t tests/orchestration
# Ran 181 tests ... OK（本机实测，约 2.3 s，纯标准库）
```

覆盖：五态流转与文字、清单解析与复述文案、库存标注、过期 `order_version`
被丢弃、无确认窗口时 `confirmed` 被拒、SSE 推送、静态资源、非法 JSON、
目录穿越被拒、`replace` 校验；表情与文字两轴接管（manual 模式下状态流转不改
被接管的轴、`auto_*` 交还推导权、空 / 非字符串被 409 拒绝、自定义 policy 生效、
`reset` 收回归属）；屏面通道（整屏模式 / 电源 / 亮度 / 配色 / 图片白名单与体积上限）；
以及自动切换联动层 —— 语音与视觉的各种壳与缺字段、四态视觉映射、
一次确认窗口、漏拿 / 错拿话术、去重、料位合并、品类冲突、
`report.csv` 真实数据读取、`menu_locator` 子进程失败支路、HTTP 新路由与文件白名单。

界面渲染已在本机 `HDMI-1-0` 800×800 实测抓帧确认：`guest / confirm / executing / error`
四态文字与表情均正确显示，背景纯黑。自动切换亦已按真实输入路径热测试：
`127.0.0.1:8791` 语音服务的 `latest` 快照原样 POST、`vision-test-data/results-final/report.csv`
逐条喂入，物理屏抓帧确认 `confirm → executing → miss(O_o + 约定话术) → pointed →
ambiguous_point → confirm → clarify → asr_failed → idle` 每一步的实际画面。

---

## 6. 尚未验证 / 边界

1. **语音 / 视觉是「按真实数据形状接好并热测试过」，不是常驻自动跑**：
   翻译层吃的是语音服务 `latest` 快照与视觉 `report.csv` / 判定字典的真实形状，
   但还没人轮询它们把结果推过来 —— 现场要么由调度进程定时 `POST /api/voice`，
   要么由语音 / 视觉模块主动推。真实麦克风链路、ml 在线回执仍未联测。
2. **`feed_camera` 依赖对侧环境**：`menu_locator` 需要 numpy / Pillow / mediapipe，
   本模块只起子进程，缺依赖时明确回 `camera_fault` 情境，不会伪装成「没东西」。
3. **没有接机器人运动**：本模块只发画面，不调 `zhike/execution`。
4. **`pointing_executed` 只入快照不上屏**：怎么标注等调度定稿。
5. **屏幕物理尺寸按 800×800 写死**：换屏需重看字号（`face.css` 顶部变量）。
6. **未做多客户端并发压测**：SSE 订阅队列上限 64，慢客户端会被丢弃更新而非阻塞服务。
7. **`zhike/protocol.py` 尚未落地**：本模块字段沿用联动说明 §4.2 的命名，
   等版块四协议文件定稿后统一收口，不在这里自建同名协议。
8. **表情策略本身还没人写**：本模块只提供归属开关与通道。
   `policy` 表与情境表是初始约定值，真正的表情决策留给 agent 侧实现；
   键盘 `1`~`7` 演示走的是 policy 模式，不代表最终表情逻辑。
9. **口头反馈靠关键词表**（`scenes.py` 的肯定 / 否定 / 漏拿 / 错拿）：
   现场噪音、方言或换说法会判成「没答上来」，此时按理解状态重新复述，不会误授权。
