# 研发进展日志（PROGRESS）

> 用途：按天记录**可复核的事实**——做了什么、证据在哪、卡在哪、明天做什么。
> 写法：只写已经跑过、能看到输出的东西；计划写成“待办”，不写进“已完成”。
> 最后更新：2026-12-10（当日收工在 12/11 凌晨 00:30 前后，按工作日记在 12/10）

---

## 一、总览

| 日期 | 版块 | 关键进展 | 证据位置 | 合并状态 |
| :--- | :--- | :--- | :--- | :--- |
| 12/08 | 全组 | 仓库建立，README、四版块分工与协作规范定稿 | `README.md` 历史提交 | `main` |
| 12/10 | 视觉（ml） | 三张饮料卡定位 + 食指指向判定，24 张样张实测 | `vision-test-data/results-final/report.csv` | PR #10 → `main` |
| 12/10 | 执行（la） | 双臂联合目标、幂等账本、健康快照、只读探测，204 项测试 | `zhike/execution/`、`tests/execution/` | PR #4/#5/#6 → `main` |
| 12/10 | 执行（la） | **动作包（技能打包）规格 + 3 个 MVP 骨架包**，209 项测试 | `ACTION_PACKS.md`、`examples/packs/` | `la_execution` 分支，已同步 main，**待合并** |
| 12/10 | 语言（ctl） | **麦克风采集 + 中文 ASR 转写**（Paraformer INT8 + VAD），自动分段与逐段记录 | `zhike/language/`、`tests/language/` | `ctl_language` 分支，已同步 main，**待合并** |

---

## 二、2026-12-10 当日记录

### 2.1 视觉（ML）：能判“手指的是三个选项中的哪一个”

- **能力**：桌面三张饮料商标卡（可口可乐 / 雪碧 / 芬达）定位；取 MediaPipe HandLandmarker 的
  **8 号点（食指指尖）**，先判“指尖是否落在卡框内（含 2% / 5% 外扩）”，框内直接判，
  框外才用“最近卡心 + 距离门限”；输出 `unique / ambiguous / unknown / error` 四态。
- **证据**：24 张手持样张 → **23 张 `unique` + 1 张 `unknown`**（该帧手被画面上沿切断，属正确拒绝，
  不猜）；明细见 `vision-test-data/results-final/report.csv`；24 张判定约 9 秒（单核 CPU，离线）。
  卡片位置优先用本帧重新检测，失败才回退校准帧，避免相机漂移被算成“离卡心很远”。
- **边界**：只认“指尖指向”，不认挥手 / 点头 / 身体朝向；菜单只验证到 3 项；手必须基本完整入画；
  极端角度下指尖标记可能偏移，此时输出 `tip_reliable=false` 提示证据不可靠。
- **未验证**：真机头部相机（MCP 返回 0–1000 归一化坐标，换算层未实测）、PhysBrain、4 项以上菜单。
- **入口**：`python zhike/vision/menu_locator.py --check | --selftest | --calib … --batch …`；
  说明见 `zhike/vision/SETUP.md`。

### 2.2 执行（LA）：能把一段运动打包成 Skill

- **能力**：动作包（Action Pack）= 现有 skill profile。语言 / 调度把话语收敛成结构化任务
  （`action + target_id / source_id / drop_id + arm`），la 按白名单选中一个包，用
  `render_stage()` 填占位符（`{arm}` / `{source_id}` / `{drop_id}`）编译成阶段化目标流，
  由 `coordinated_motion` 每阶段发一个联合目标并轮询 `plan.progress` 到完成。
  **不新增协议字段、不加新的执行通道。**
- **本次产出**：`ACTION_PACKS.md`（包结构、选包与参数硬规则、现场录点流程、演示固定口令）；
  三个 MVP 骨架包 `examples/packs/pick_cup_left.json`、`place_cup_left.json`、`cap_place.json`
  （`simulated=true / validated=false`，关节值为占位）；`ASSEMBLY_SHEET.md`（16 维关节与夹爪实测记录表）、
  `EMERGENCY_CARD.md`（症状 → 断电 / 排查 / 话术）、`DEMO_SCRIPT.md`（8 分钟路演骨架）。
- **证据**：`python -m unittest discover -s tests/execution -t tests/execution` →
  **Ran 209 tests … OK，约 13.3 s**（本机实测；`main` 上为 204 项）。
- **未验证**：真机录点后的关节值替换、真机低速单包验证、夹爪力控与拧盖可行性。
  按规则，只有真机验证通过才能把包改成 `simulated=false、validated=true` 并加入白名单。
- **状态**：全部在 `la_execution` 分支，已同步 `main`（含 PR #10），**待合并进 `main`**。

### 2.3 语言（CTL）：语音识别已经比较成熟，但没上传

- **能力**：麦克风采集 → WebRTC VAD 自动检测人声 → 连续无人声即分段保存 → 本地中文 ASR
  （FunASR 官方 ONNX Runtime + 中文 Paraformer INT8）→ 逐段记录转写结果与各组件耗时；
  支持 WAV 保存与回放、按名称恢复输入设备、关闭释放麦克风。
- **证据**：团队分支 `ctl_language`（45 个文件，含 `zhike/language/`、`tests/language/`、
  录音检查与转写 Demo 的 `.cmd`）；分支内共 85 项测试（该模块 README 仍写 59 项，**文档待 ctl 更新**）。
  个人仓库 README 另记载：94 项测试通过、4.82 秒真实录音连续识别三次组件耗时
  0.172 / 0.109 / 0.141 s、首次加载与预热约 7.58 s（该数字属于该电脑与那条录音，不是准确率结论）。
- **卡点**：**没有成功上传/合并到团队仓库 `main`**。另外个人仓库的后续改进
  （2 秒静音分段、界面事件合并、模型空闲释放、轻量噪声过滤、`input_filter.py`、`AGENTS.md`、
  `STABILITY_UPDATE.md`、`NOISE_FILTER.md`）**都还没有同步到团队仓库的 `ctl_language` 分支**，
  两者已经不同步。
- **未验证**：现场新语句、噪声环境、连续多轮对话；意图解析 → PhysBrain prompt 的链路尚未接通。

### 2.4 当日未完成 / 已知风险

1. 三个模块**没有一次串起来跑过**：视觉输出与语言 Intent 没有在同一个进程里合并过。
2. 公共协议 `zhike/protocol.py` 仍未落地，字段一致性只能人工核对。
3. `ctl_language`、`la_execution` 都落后过 `main`，已在本日收工后补做 `git merge origin/main`
   （合并前若直接提 PR，GitHub 会把视觉 / 执行的既有文件显示成“删除”）。
4. 视觉模块没有 unittest（依赖 numpy / mediapipe），只有 `--selftest` 合成自测与 24 张样张报告。

### 2.5 收工后已完成（已推送到 GitHub）

- `main`：`dd7c8d0` → `38ec509`，内容为本日志 + 重写的 README + 执行模块 README 的缺项章节。
- `ctl_language`：`c43c9bc` → `6600cfb`，已 `git merge main`，与 `main` 的差集只剩语言模块新增文件。
- `la_execution`：`d584590` → `b492637`，已 `git merge main`，与 `main` 的差集只剩动作包相关文件。
- 两条分支现在提 PR **不会再显示“删除视觉/执行既有文件”**；合并时请用 merge commit，不要 squash。

---

## 三、明日计划（2026-12-11）

| # | 待办 | 负责 | 完成标志 |
| :--- | :--- | :--- | :--- |
| 1 | 语言模块同步进团队仓库并提 PR（含个人仓库的 2 秒分段 / 噪声过滤改进） | ctl | `ctl_language` 提 PR 可合 |
| 2 | `la_execution` 提动作包 PR | la | 动作包相关文件合入 `main` |
| 3 | 真机装机后按 `ASSEMBLY_SHEET.md` 录 16 维关节值，回填三个包 | la | 三个包 `simulated=false、validated=true` |
| 4 | 真机头部相机取帧 → 0–1000 归一化坐标换算适配层 | ml | 同一套命令在真机上输出四态结果 |
| 5 | 语言 → 视觉的联调（先文字 + 标注图片，不接麦克风） | ctl + ml | “这个来两份” 能产出 Intent + Resolution |
| 6 | 版块四建立 `zhike/protocol.py`、`zhike/app.py` 骨架 | txc | 有唯一协议实现与统一入口 |

---

## 四、复核命令（任何人 clone 后都能验）

```bash
# 执行（main，204 项；la_execution 分支，209 项）
python -m unittest discover -s tests/execution -t tests/execution

# 视觉（需要 numpy + Pillow；指尖判定另需 mediapipe 与 hand_landmarker.task）
python zhike/vision/menu_locator.py --check
python zhike/vision/menu_locator.py --selftest

# 语言（在 ctl_language 分支上；完整跑通需要可选依赖 numpy / sounddevice / webrtcvad）
git switch ctl_language
python -m unittest discover -s tests/language
```

---

## 五、可直接粘贴的“项目日志”条目（12/10）

```text
2026-12-10 · 知客具身前台机器人小组

一、视觉（ml）：完成。
桌面三张饮料卡（可口可乐/雪碧/芬达）定位与食指指向判定，输出“唯一/歧义/未识别/故障”四态。
24 张真实样张实测 23 张正确判出、1 张因手被画面切掉而正确判为“未识别”，判定明细已入库。

二、执行（la）：完成“把运动打包成技能”。
发布动作包（Action Pack）规格：一个包=一套阶段化运动（预位→开爪→接近→闭合→抬升），
执行层按白名单选包并编译成逐阶段目标流，逐阶段等待到位；已产出抓杯/放杯/放盖三个骨架包。
单元测试 209 项全部通过（离线 mock，约 13 秒）。

三、语言（ctl）：功能已成形，待上传。
完成麦克风采集、人声自动分段、本地中文语音识别转写（Paraformer INT8 + VAD），
可逐段显示转写文本与耗时；团队仓库目前在 ctl_language 分支，尚未合并，明日同步。

四、下一步：三个模块串联（语音→视觉→订单→执行），真机装机录点并替换占位关节值，
建立统一的公共协议文件与调度入口。
```
