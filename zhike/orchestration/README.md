# 版块四 · 调度与集成 —— 前台屏显

> 负责人：txc
> 作用：把「机器人理解了什么」显示在那块 **800×800 外接屏**上，并接收语言 / 视觉 / 执行模块推来的事件。
> 本模块**不做**语音识别、不做图像判定、不发运动指令，只管界面状态与对外接口。


## 2026-12-12 联调协议更新

本服务的 `executing` 仅表示**屏幕已收到用户确认**。快照固定含
`scope: "display_only"`、`execution_authorized: false`，不可把这些状态转成电机授权。

- 创建服务时显式使用 `FaceState(session_id=当前会话)`；默认 `s_demo` 只供屏显演示。
  语音、视觉与显示必须使用同一会话，不会自动接管任意来访的会话 ID。
- 无 `operation` 的 `order_updated.items` 仍代表整单替换；含 `set_quantity` / `add_quantity` /
  `remove_item` 时按逐项修改当前整单，删除不转换成领取一份，其余物料保留。
  正数操作须有数量；`remove_item` 不需要数量。显式版本为非负整数，旧版本拒收；
  每次有效清单修改至少递增一次版本，`done` / `reset` 不归零，以免旧确认编号重新出现。
- 新清单先显示，`confirm_open=false`。`web/face.js` 在可见页面完成两帧渲染后发送
  `{"type":"presented","session_id":...,"order_version":...,"confirmation_id":...}`。
  这三项必须对应 `/api/state` 的当前快照，回执才开启默认 30 秒的屏显确认窗口。
  更新、拒绝、过期均使旧窗口不能再确认；过期须更新清单重新展示。
- `confirmed` 必须显式附同样的会话、版本和确认编号；缺失、空值或任何不匹配均拒绝。
  服务端不会补当前上下文。键盘从已渲染快照携带绑定，命令行 `event confirmed`
  在客户端读取快照后发送绑定；外部语音调用方必须保留确认发生时对应的原始三元组，
  不能在语音结果迟到后绑定到另一张新清单。无浏览器的离线显示测试可显式设置
  `require_presentation=False`，但仍要求确认三元组，也不授予运动权限。
- 视觉自动生成清单要求同轮次、`tip_reliable is True`、有 `frame_id` 或图像哈希；
  语音若已绑定原图，则帧编号和哈希也必须一致。支持 ml 的 `observation_from_ml`
  信封（内层 `result` + 外层帧/会话字段）。旧轮次、不可靠、无原图证据的结果不生成清单。
  菜单卡 `source_id` 仅是显示层配置映射，不能当作机器人工作空间中的定位证据；
  语音补全料位只复用同轮且 5 秒内的可靠观测。
- 可乐 / 雪碧 / 芬达分别保持 `coke` / `sprite` / `fanta`，不会合并为 `water`。
- 裸 `done`、控制器轨迹结束均不清空订单，也不宣称可取。
  只有外部交付核验方明确传入 `placement_verified: true` **且** `safe_for_pickup: true`
  才接收 `done`；本显示层不会自行核验实物。演示结束用 `reset`（只清屏）。

离线验收：`python -m unittest discover -s tests/orchestration -p "test_*.py"`。
新增 `test_order_boundaries.py` 直接用真实理解模块的语义输出验证增删改单和 ml 信封；
不调用真实模型、机器人、相机或网络服务。真实浏览器渲染回执和实物交付另需现场验收。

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

# 窗口位置自检（默认开，60s 一次）
python3 -m zhike.orchestration.face --check-interval 15
python3 -m zhike.orchestration.face --no-watchdog
```

### 2.1 命令行推状态

```bash
C="python3 -m zhike.orchestration.ctl"

$C event visitor_detected                  # -_- -> (*^ω^*)
$C order "water=2@S2" "souvenir=1@S1"      # -> 确认清单
$C event confirmed                         # -> (≧∇≦) 开始执行
$C event miss --json '{"item_id":"water"}' # -> O_o 漏拿
$C event mismatch --json '{"reason":"把纪念品认成了宣传资料"}'
$C event reset                             # -> 清屏，结束演示（不代表交付）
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

### 2.3 窗口位置自检 —— 为什么画面有时会跑到笔记本上

**实测原因**：`mutter` 在窗口映射完成之后还会再「居中摆放」一次，把我们
开窗时的定位覆盖掉。800×800 的窗口被居中到 2560×1600 内屏正好是 `880,400`，
于是客户屏上只剩壁纸、界面却在自己的电脑上动。同类成因还有：外接屏被
DRM/HPD 抖掉后重排、分辨率或排列改了、`pick` 当时没找到 800×800 屏而兜底到主屏。

**先让它没法被挪走**：`pin_to_monitor()` 用 `fullscreen_on_monitor()` 把画面
整屏钉在目标屏——合成器接管这块屏的摆放，WM 不再对它做居中，这个模式下也
**不设 `keep_above`**（否则一闪到内屏就会盖住用户自己的窗口）。整屏请求被拒时
才回落到 `move + resize` + `keep_above`，靠下面三层兜住：

| 层 | 时机 | 作用 |
|---|---|---|
| 映射后纠正 | 开窗后 0.6s / 1.6s | 抢在 WM 居中之后按回目标屏 |
| 即时纠正 | `configure-event` | WM 一挪窗就在下一个 idle 里贴回去（限流 0.5s，连续 6 次无效则停手等巡检） |
| 兜底巡检 | 每 `--check-interval` 秒（默认 60） | 重读屏列表，处理屏掉了 / 几何时变了 / 窗口被别处挪走 |

纠正时只发缺的那一半（先 `resize` 后 `move`，位置本来就对就不碰尺寸）——
`resize` 请求本身会招来一次重新摆放，是上一版「越修越闪」的原因。
整屏模式下 `move/resize` 无效，改为重发一次 `fullscreen_on_monitor`。

判定逻辑是纯函数 `decide_placement(monitors, target, win_geom, ...)`，返回
`ok / repin / retarget / remode / monitor-gone / no-monitor` 与要不要挪窗。
**硬规则：外接屏掉线时绝不把界面搬进内屏**（`monitor-gone` 原地不动，屏接回来
的下一轮自动归位）；只有 `--monitor 0` 这类显式点名才允许落在主屏。

每轮结果写进快照的 `placement` 字段（只存不推，免得每分钟重绘一次 800×800），
含 `pin_mode`（`fullscreen` / `geometry`）：

```bash
python3 -m zhike.orchestration.ctl placement            # 一行结论 + 当前屏列表
python3 -m zhike.orchestration.ctl placement --check    # 催一次立即自检并等结果
python3 -m zhike.orchestration.ctl placement --json
```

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
| `GET` | `/api/placement` | 窗口位置自检结果（`face.py` 每 60s 写一轮，见 §2.3） |
| `POST` | `/api/placement` | 催一次立即自检并等结果；窗口没起来回 **503** |
| `GET` | `/api/image` | 当前整屏图字节（快照里只有版本号，不含字节） |
| `GET` | `/api/events` | SSE 长连接，状态变化即推送快照 |

事件类型：`visitor_detected` `order_updated` `presented` `confirmed` `mismatch` `miss` `done` `reset`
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
{"type": "done", "placement_verified": true, "safe_for_pickup": true}  # 外部已核验交付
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
# Ran 218 tests ... OK（本机实测，约 2.8 s，纯标准库）
```

覆盖：五态流转与文字、清单解析与复述文案、库存标注、过期 `order_version`
被丢弃、无确认窗口时 `confirmed` 被拒、SSE 推送、静态资源、非法 JSON、
目录穿越被拒、`replace` 校验；表情与文字两轴接管（manual 模式下状态流转不改
被接管的轴、`auto_*` 交还推导权、空 / 非字符串被 409 拒绝、自定义 policy 生效、
`reset` 收回归属）；屏面通道（整屏模式 / 电源 / 亮度 / 配色 / 图片白名单与体积上限）；
自动切换联动层 —— 语音与视觉的各种壳与缺字段、四态视觉映射、
一次确认窗口、漏拿 / 错拿话术、去重、料位合并、品类冲突、
`report.csv` 真实数据读取、`menu_locator` 子进程失败支路、HTTP 新路由与文件白名单；
窗口位置自检（挑屏优先级、贴屏判定、被 WM 居中到内屏后回正、外接屏掉线不搬进内屏、
`pin_to_monitor` 的整屏/几何两条支路、`placement` 遥测不触发 SSE 重绘、
`/api/placement` 两条路由与无窗口时 503）。

界面渲染已在本机 `HDMI-1-0` 800×800 实测抓帧确认：`guest / confirm / executing / error`
四态文字与表情均正确显示，背景纯黑。自动切换亦已按真实输入路径热测试：
`127.0.0.1:8791` 语音服务的 `latest` 快照原样 POST、`vision-test-data/results-final/report.csv`
逐条喂入，物理屏抓帧确认 `confirm → executing → miss(O_o + 约定话术) → pointed →
ambiguous_point → confirm → clarify → asr_failed → idle` 每一步的实际画面。
位置自检同样在真机验证：整屏钉住模式下 `xdotool windowmove` 把窗口甩到 `880,400`，
**0.2s 内**回到 `2560,0`（带时间戳的日志记到同一秒内两条 `wm-move` 纠正），
外接屏抓帧恢复 `-_-`、内屏区域只剩壁纸；60s 定时器按点触发（`placement.source = timer`）；
整屏模式下 `1`~`7` 路演键盘仍生效（`key 1` → `guest (*^ω^*)` + 招呼句上屏）。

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
10. **位置自检只管 GTK 窗口这条路径**：`--serve-only` 或没装 WebKit 时用浏览器看页面，
    没有窗口可挪，`placement` 记 `no-window`；浏览器窗口跑到哪块屏不归本模块管。
11. **挪窗依赖 X11 的客户请求被采纳**：本机 GNOME/X11 实测有效。Wayland 下合成器
    一般不允许客户端自行定位，这套纠正会退化成「记状态、挪不动」；未在本机验证。
    另外若 WM 连续 6 次拒绝我们的定位，即时纠正会停手（避免与 WM 死磕），
    等下一轮巡检再试——此时 `placement.status` 会停在 `repin`，`ctl placement` 能看出来。
