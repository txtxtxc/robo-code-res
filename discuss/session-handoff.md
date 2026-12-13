# 会话交接文档（给接手的 DSH agent）

> 这份文档**自包含**：不读聊天记录也能接着干。
> 会话 id：`<由用户粘贴在此>`（仅作线索，DSH 未必能读到该会话的原文，所以别依赖它）
> 最后更新：2026-12-11 14:55　作者：上一轮 agent（视觉组协作）+ 接手 agent（放物区接线、手工卡片框）
> 仓库根目录：`C:\Users\35653\Desktop\12月参赛\Mycode_Vision\robo-code-res`

---

## 0. 给接手 agent 的六条指令（先读这个）

1. **不要重写 `zhike/vision/menu_locator.py`。** 1450 行，已经跑通并实测过；改动请用增量编辑。
2. **先跑 `--check` 确认环境**（mediapipe 是否可用、模型是否就位），再改动任何逻辑。
3. **`vision-test-data/results-final/` 是唯一有效的基准结果**，别删；改逻辑后要能复现同样的 24 条判定。
4. **涉及"准确率"的说法必须留证据。** 用户只人工核对过少数几张，不要给百分比。
5. **不确定就问用户**，他在现场（比赛 12/11–13），时间极紧；每次只问一个问题。
6. 用户明确要求：**每轮对话只问一个问题**；问题复杂时用"问卷式多选"代替。

---

## 1. 项目与角色

- 赛事：PHYSICAL AI · OPEN HACKATHON 2026（中国科大），12/11 组装、12/12 开发、12/13 11:30 交材料、14:15 路演（8 分钟展示 + 4 分钟问答）。
- 机器人：**Prime Lite，双臂（左 7 + 右 7 关节 + 2 夹爪），三路相机（头部 + 左右腕）**，底盘不可移动，单臂 0.6m。
- 控制通道：官方 MCP `motion_server`（24 个工具，Streamable HTTP，`arm(confirm=true)` 才能动，**没有物理急停**）。
- 项目定位：「知客具身前台机器人」——访客用手指饮料商标卡（菜单）→ 语音给数量 → 机器人从下层架子取饮料 → 放到桌面放物区。
- 用户分工：他负责**视觉**；语音/ASR 是另一位同学；调度与协议是第四位同学。

---

## 2. 硬约束（来自官方 PDF，勿凭想象推翻）

| 约束 | 数值/事实 | 出处 |
|---|---|---|
| 相机取图 | `get_camera_image`，默认 720p 不缩放，`max_width=640` 省上下文，`age_s > 0.5s` 要谨慎，`camera="all"` 三张差几百 ms | MCP 指南 §3.2 |
| 坐标约定 | 推断为 **0–1000 归一化**（非像素），换算 `u_px = u/1000*W` | 由 5 张 demo 截图反推，未获官方确认 |
| 运动 | 30 Hz 插值；60ms 无新帧 DWELL；`speed_scale` 0.05–1.0 只能降；`move_pose_linear` 超 0.15m / 0.60rad 直接拒 | MCP 指南 §3.3 |
| 急停 | **没有**。唯一立刻停下的是断电，断电后双臂因重力下垂 | MCP 指南 §5.1 |
| 夹爪 | `0.047m` 全开；`close_gripper` 接触即停留 0.6mm 预载；`held` = 接触开度 >4mm 的启发式 | MCP 指南 §3.3 |
| 赛程 | 12/13 11:30 材料截止；路演 8+4 分钟 | 参赛手册 |

---

## 3. 当前架构（以及它是怎么演化来的）

```
空白对照帧 ──► 会话初始化(--init) ──► session.json（卡片几何 + 放物区 + 阈值）
                                        │
照片/真机帧 ──► MediaPipe 手部 21 关键点 ──► 8 号点=食指指尖
                                        │
                        框内命中？ ──是──► 该卡对应品牌
                            │否
                        最近卡心 + 距离门限 ──► unique / unknown
```

**演化顺序（每一步都是被实测推翻后的修正，别走回头路）：**

1. **遮挡法**（手指盖住哪张卡）→ ❌ 指两侧时手指根本不覆盖卡片，已废弃。
2. **差分找手**（和空白帧比，新出现的大块是手）→ ❌ 整幅画面手持漂移 + 大衣与手指同色，分不出"人"和"手指"。
3. **MediaPipe 指尖**（21 关键点）→ ✅ 颜色/形状无关，稳定。
4. **最近卡心判定** → ❌ test15 实测判错：指尖落在芬达框内，却离雪碧卡心更近。
5. **框内优先 + 最近卡心兜底** → ✅ 当前规则。
6. **固定校准框** → ❌ 手持漂移让"距卡心"虚高；改为**每帧重新定位卡片**（框内命中用当帧位置，最近邻用校准帧位置）。
7. **按面积挑 3 块彩色区域** → ⚠️ 用户指出**平视视角下卡片被透视压扁，面积不可靠**；已定为"兜底手段"，主路径改为手工框定（`--manual-cards`，已实现，见 §9）。

---

## 4. 代码地图（真实状态）

| 文件 | 行数 | 状态 |
|---|---|---|
| `zhike/vision/menu_locator.py` | 1558 | ✅ 可运行、语法通过、24 张实测过；放物区/手工卡片框已接线 |
| `zhike/vision/SETUP.md` | — | ✅ 安装/自检/现场换机位/踩坑，已同步最新规则 |
| `zhike/vision/models/hand_landmarker.task` | 7,819,105 B | ✅ 手部模型（Tasks API 用） |
| `discuss/vision-handoff-human.md` | — | ✅ 给语音组的中文交接 |
| `discuss/vision-handoff-agent.json` | — | ✅ 同上，机器可读 |
| `视觉方案探讨记录_01_事实核对与待确认.md` | — | ✅ 赛前资料核对 + 决策台账 |

`menu_locator.py` 已实现的 CLI 参数（**以此为准**）：
`--image --point --debug --config --calib --batch --out --init --brands --save-session --session --slot --manual-cards --check-slots --prefer --selftest --check --mode --mp-conf`

关键函数：`rgb_to_hsv` / `color_mask` / `_components` / `_group_components` / `calibrate` / `judge` / `find_fingertip`（solutions→tasks 双路 + 模型缓存 + 中文路径自动转存）/ `judge_by_fingertip` / `detect_cards` / `make_session` / `judge_with_session` / `parse_boxes` / `slot_states` / `pick_slot`。

> ✅ **放物区（`parse_boxes` / `slot_states` / `pick_slot`）已接入 CLI 并测试**：`--init --slot` 写 `session["slots"]`（左→右编号）+ `blank_image` 绝对路径；`--check-slots` 用当前帧输出空/占与建议。详见 SETUP.md §3c。另修复一个既有 bug：`main()` 内曾有一句冗余 `import os` 把 `os` 变成局部名，导致新代码先于它引用 `os` 时报 `UnboundLocalError`（已删）。

---

## 5. 命令速查

```bash
# 环境自检（必须最先跑）
python zhike/vision/menu_locator.py --check

# 合成图自测（不依赖真实照片，验证逻辑本身没坏）
python zhike/vision/menu_locator.py --selftest

# 现场初始化：一张空白帧 → 会话配置（换机位只需重跑这一条）
python zhike/vision/menu_locator.py --init 空白.jpg --save-session session.json

# 初始化时顺带圈放物区（归一化 0–1，可重复；左→右自动编号，blank_image 写入会话）
python zhike/vision/menu_locator.py --init 空白.jpg --save-session session.json --slot "0.03,0.62,0.28,0.95" --slot "0.38,0.62,0.63,0.95" --slot "0.72,0.62,0.97,0.95"

# 放物区空/占检查：当前帧 vs 空白帧差分，给"优先放哪"的建议（--prefer leftmost 可反向）
python zhike/vision/menu_locator.py --session session.json --check-slots 当前帧.jpg

# 手工框定卡片（平视视角兜底：自动识别失败也能生成会话；分号分隔，归一化 0–1）
python zhike/vision/menu_locator.py --init 空白.jpg --save-session session.json --manual-cards "0.21,0.38,0.43,0.48;0.45,0.38,0.66,0.48;0.67,0.37,0.90,0.47"

# 批量判定（用会话配置）
python zhike/vision/menu_locator.py --session session.json --batch 照片目录 --out 结果目录

# 单张 + 调试图
python zhike/vision/menu_locator.py --session session.json --image 单张.jpg --debug 看这张.png

# 旧路径（按品牌色相校准，仍可用；与 session 路径结果一致）
python zhike/vision/menu_locator.py --calib photos/test0.jpg --batch photos --out 结果 --mode fingertip
```

判定口径（**四态，调度侧务必区分**）：

| status | 含义 | 调度反应 |
|---|---|---|
| `unique` | 明确指到某卡 | 采用该品牌 |
| `ambiguous` | 两张证据接近 | 追问 |
| `unknown` | 没手 / 指在卡区外 / 手不完整 | **不要猜**，让用户重指 |
| `error` | 读图失败、会话无效 | 报警，禁止当成"没识别到物品" |

另有 `tip_reliable`（false 表示模型可能把手指出短了，答案仅供参考）与 `tip_warning`。

---

## 6. 数据与结果（唯一有效基准）

```
vision-test-data/
  photos-session1/            25 张：test0 空白对照 + test1..24 指向（手机手持，机位各不相同）
  results-final/              25 个：report.csv + 24 张判定叠加图（绿框=判定目标）
  reference-standard-logos.jpg 三张商标原图（可口可乐/雪碧/芬达）
  session-demo.json           一次 --init 的产物，可当样例
```

**当前结果：23 unique / 1 unknown（test14）。**

用户人工核对过的事实（这些是唯一的地面真值，别丢）：

| 样本 | 机器判定 | 用户核对 | 处理 |
|---|---|---|---|
| test15 | 曾判雪碧 ❌ | **真值芬达** | 改为"框内优先"规则后修正为芬达 |
| test16 | 芬达 ✅ | 结论对，但**指尖位置错了约 120px**（模型把手指中段当指尖） | 加 `tip_reliable=false` 标记，结论保留 |
| test11 | 曾 unknown ❌ | — | `--mp-conf` 默认降到 0.10 后可检出，判雪碧 |
| test14 | unknown ✅ | — | 手在画面上沿被切断，模型无法建骨架；** abstain 正确** |

`--init` 在 test0 上实测识别出三张卡：可口可乐 cx=382（hue 356.8）、雪碧 cx=738（hue 101.7）、芬达 cx=998（hue 27.3），**warnings 为空**。session 路径与 calib 路径 24 张判定逐条一致。

---

## 7. 决策台账

| # | 决策 | 理由 |
|---|---|---|
| D1 | 双臂都要用，按左右分工 | 文档明确是双臂；但"同一时刻一个目标"意味着可能只能串行（待现场实测） |
| D2 | 贴纸/卡片方案而非自由手势 | 把"猜意图"降级为"2D 落区命中" |
| D3 | 指尖用 MediaPipe，不用差分/肤色/形状 | 大衣与手指同色，几何启发式无法区分"人"与"手指" |
| D4 | 菜单卡 = 饮料商标，备货在下层架子 | 桌面整洁、演示效果好 |
| D5 | 视觉只输出"哪一张"，不碰数量/订单/追问 | 分工红线 |
| D6 | 先垂直切片跑通（假执行器），再换真机 | 永远保持"可运行"状态 |
| D7 | 加抓取记录 + 最小安全监督器（`hold()`，非 `stop()`） | 无急停；`stop()` 会解除 arm，恢复麻烦 |
| D8 | 菜单卡改为**位置化识别**（最大 3 块高饱和 + 同一水平线 + 完整入画，左→右编号） | 换灯光/背景不必重调色相 |
| D9 | 每帧重新定位卡片 | 抗漂移；框内命中用当帧，最近邻用校准帧 |
| D10 | **平视视角下面积不可靠** → 面积只作兜底，主路径改为手工框定 | 用户现场指出；平视时卡片被压成细条 |
| D11 | 放物区用**与空白帧的差分**判断空/占，不用物体识别 | 固定位置，变化即证据；不需要知道是瓶子还是手 |
| D12 | 只面对 3 个环境（装机现场/初审/路演）→ **每个环境存一份 session.json**，换环境重跑 `--init`，不写通用自适应 | 3 个环境不值得做自适应；确定性更重要 |

---

## 8. 已踩过的坑（每一条都真实发生过，别再踩）

1. **中文路径**：MediaPipe 的 C++ 层读不了非 ASCII 路径，报 `FileNotFoundError`。已内置：路径含中文时自动复制到 `%TEMP%\dsh_models\`。
2. **模型不能每帧重建**：24 张从 10 分钟降到 **9 秒**，靠的是全局缓存 `_LANDMARKER_CACHE`。
3. **`mediapipe 0.10.3x` 没有 `solutions.hands`**，只有 Tasks API，需要 7.5MB 的 `hand_landmarker.task`（下错会只有几 KB）。
4. **计算面积的统计口径必须一致**：校准取"最大块"、判定却"区域内求和"，会把比值变成 2.0。
5. **商标白字会把卡片切成多块**，且各块外接框重叠、质心却相距 181px → 必须"按框相邻合并"，不能按质心距离。
6. **用面积比判遮挡对尺寸不同的卡不公平** → 改用绝对面积降幅。
7. **分组间距过大会把相邻两张卡并成一张**（`card_merge_gap_frac` 从 0.015 降到 0.004）。
8. **按面积挑 3 块会选中背景里的杂志**（面积 8976 与卡片同量级）→ 加"完整入画 + 同一水平线"两条约束后修正。
9. **管理员 cmd 安装的 `.pydeps` 其他进程读不进去**（ACL 受限）；换普通 cmd 重装或把会话切到完全权限。
10. **`--retries 5` 与下一行 `cd` 粘成一条** → `invalid integer value: '5cd'`；命令一行一条。

---

## 9. 未完成 / 下一步（按优先级）

1. ~~**把放物区接进 CLI 并测试**~~ ✅ **已完成（2026-12-11 14:53）**：
   - `--init --slot "x0,y0,x1,y1"`（可重复，均 ≤1 按归一化）→ `session["slots"]`（左→右编号）+ `blank_image` 绝对路径；
   - `--check-slots 图片 --session s.json`：逐区输出 `{state, changed}`，`pick_slot` 给建议（`--prefer rightmost|leftmost`，默认最右）；
   - 合成用例验证通过：空白帧全 `empty`（建议 3 号）→ 贴矩形到 2 号区 `occupied`（建议 3 号）→ 2+3 占（建议 1 号）→ 全占 `suggestion=null`；像素坐标与归一化坐标结果逐位一致；尺寸不一致/缺 session/会话无 slots/格式错误均返回 `error` 退出码 2；
   - 回归：calib 批量与 `results-final/report.csv` **逐字节一致**（23 unique / 1 unknown），`--selftest` 全通过，test15 仍判芬达。
2. ~~**平视视角的手工卡片框兜底**~~ ✅ **已完成（2026-12-11 14:55）**：
   - `--init --manual-cards "x0,y0,x1,y1;…"`（归一化优先，分号分隔）→ 跳过自动识别直接建会话，框按中心**左→右重排**后对应 `--brands`；会话标 `cards_from: "manual"` 并带 warning；可与 `--slot` 并用；
   - 验证：降饱和空白图自动识别失败（exit 4）→ 手工框定成功；故意倒序给框仍按左→右正确编号；手工/自动同框时 bbox 逐卡一致（<1px）、品牌一致；用手工会话判 test15 仍为**芬达**（`card_pos_from=live`）；格式错误 exit 2；只框 2 张时生成会话并提示。
3. **真机取图接线**：`get_camera_image` → 存盘 → 走同一套 `--session` 流程；注意 0–1000 归一化坐标换算。
4. **与语音组联调**：按 `discuss/vision-handoff-human.md` §4 的契约（`utterance` / `reference.kind` / `audio_start_ms` / `audio_end_ms`）。
5. **安全监督器 + 抓取记录**（D7，尚未写代码）。

---

## 10. 需要用户拍板的问题（一次问一个）

1. `tip_reliable=false` 时，选 (A) 照给答案加标记，还是 (B) 直接 `unknown` 让用户重指？
2. 三个环境的放物区是否需要**同一套归一化坐标**（可复用），还是每个环境各写一套？
3. 平视机位下，三张卡是否仍能同时入画？若不能，需要改成"只认当前可见的两张"或"分两次看"。

---

## 11. 与语音组的契约（详见 `discuss/` 下两份文件）

- 语音给视觉：`utterance`（完整原话）、`reference.kind`（pointing/item）、`turn_id`、`audio_start_ms/end_ms`（**没有它就容易拍到手已收回的画面**）。
- 视觉回语音/调度：`{status, brand, card_id, evidence{tip_px, dist}, reason, tip_reliable}`。
- 红线：视觉不碰数量、不发起追问、不确认订单。

---

## 12. 这轮对话的关键结论（要点，非原文）

- 官方文档里 **没有**"无解手势"这句话；但"能否用手势判断指哪件"确实**没有证据**，所以走了"指尖关键点"这条可验证的路。
- PhysBrain 可能给 2D 点，但**坐标编码未确认**（推断 0–1000），所以不能当稳定输入。
- 用户否掉了"每次现场重调参"：**只接受"一张空白帧 + 一条命令"**。这就是 D8/D12 的来源。
- 用户反复强调"手指方向比手指覆盖更重要"，这条直接导致了 D9（去掉遮挡主判据）。
- 用户的三个环境：装机现场 → 答辩初审 → 路演现场；每处只做一次 `--init`。

---

## 13. 术语

| 词 | 含义 |
|---|---|
| 菜单卡 / 贴纸 | 桌面上的三张饮料商标卡，访客用手指它 |
| 放物区 / slot | 桌面上用来放取到的饮料的三个固定位置 |
| 空白对照帧 | 没有手、三张卡完整入镜的一张图，用于 `--init` 与放物区差分 |
| session.json | 一个环境的全部几何与阈值配置 |
| `tip_reliable` | 指尖证据是否可信（false = 模型可能把手指出短了） |

