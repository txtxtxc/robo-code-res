---
name: prime-lite-pick-bottle
description: Prime Lite 双臂机器人侧向抓取并举起直立的 550ml 农夫山泉矿泉水瓶的动作流程。用户要求抓/夹/拿起矿泉水瓶、侧夹水瓶并压到轻微形变后举起、或点名本 skill 时使用。含硬性安全闸门、视觉对准、合爪到接触、分步压紧防守护触发、竖直举起、打滑判定与失败回退；全部通过 prime-lite MCP 工具执行。
when_to_use: 抓水瓶、夹矿泉水瓶、550ml 农夫山泉、侧抓瓶子、把瓶子夹起来、prime-lite 抓瓶、pick bottle
---

# Prime Lite 侧抓并举起 550ml 农夫山泉

## 0. 动作定义与成功判据

目标物：标准 550ml 农夫山泉；瓶身中部外径 64 mm，总高约 227 mm，瓶盖外径约 32 mm。
场景：瓶直立在平台上，平台低于机器人肘部。动作：开爪 → 侧向接近瓶身中上部 → 水平合爪到接触 → 分步压到瓶壁轻微形变 → 竖直举起 ≥ 0.10 m。

全部满足才算成功：

1. 合爪后 `contact_gap` ∈ [0.056, 0.072] m（空夹会小于 0.010，卡偏会超出范围）；
2. 压紧终态 `phase=done`，`|measured − target| ≤ 0.0005`，总压缩 `contact_gap − gap_m` ∈ [0.003, 0.006] m（每侧 1.5–3 mm）；
3. 举起全程 `gap_m` 波动 ≤ 0.0015 m，腕图里瓶身仍在两指之间且指垫高度不变，头图里瓶底离台；
4. 全程无 `aborted`、无饱和关节、无反馈失鲜。

> 工具名不带前缀书写；实际调用按客户端加前缀（本环境为 `mcp__prime-lite__<tool>`）。
> 本 skill 需要 16 关节反馈（含夹爪）与已启用的 `lite_move_controller`，否则夹爪斜坡冻结、无法抓取。

## 1. 硬性闸门（任一不过：停，禁止绕过）

| 闸门 | 检查 | 通过条件 |
|---|---|---|
| G1 现场 | 操作员在岗，手离开运动范围，断电手段可及 | 对话中明确确认 |
| G2 能力 | `capabilities()` | `planning` 就绪；夹爪接口存在 |
| G3 运动链 | `get_status()` | `downstream.state_name == RUNNING`；`bridge_authorized == true`；`bridge_mode_name` 含 `TRACKING`（MIT 模式 2） |
| G4 反馈鲜度 | `get_joint_state()` | 16 关节齐全，`age_s < 0.2` |
| G5 夹爪反馈 | `get_gripper_state()` | 所选臂 `opening_m` 非 null、`gap_m` 有值；`command[arm].phase` 不为 `stale_feedback`/`no_feedback` |
| G6 空爪 | `get_gripper_state()` | 所选臂 `gap_m ≥ 0.085`；否则先 `open_gripper` 并轮询到 `done` |
| G7 几何 | 位姿计算（S2） | `grasp_z ≥ 0.24`，`pre_z ≤ 0.64`，开口轴水平（指垫高度差 = 0） |
| G8 视觉 | `get_camera_image(camera="head")` | 头图里能看到瓶子和台面；否则停 |

`arm(confirm=true)` 只在 G1–G8 全部通过后调用；**每次会话都要重新取得操作员的现场安全确认，除非用户本轮已明确说"现场安全、可以动"**。

## 2. 坐标与位姿

必需输入：瓶轴心 `(x, y)`（world_root，m）与瓶顶高度 `top_z`。来源只能是：操作员实测/上游模块给定/上次成功记录，或真实深度相机（`get_point_at_pixel`）。**头部是 usb_cam，无深度：禁止用单目像素反推米制坐标。**

默认姿态：开口轴沿 world +x，从 +y 侧水平接近（朝 −y 走），tilt=90°（纯水平）。瓶在机器人左侧就转开口轴（例如 `--oa-deg 90 --sign 1`），使接近方向从机器人指向瓶子、且开口轴水平。

用脚本算位姿（stdout 为 JSON，四元数 `[x,y,z,w]`）：

```bash
python3 ~/.qoder-cn/skills/prime-lite-pick-bottle/scripts/grasp_pose.py \
  --x 0.10 --y -0.45 --top-z 0.62
```

- `grasp_z = top_z − 0.055`（瓶身上部，避开瓶盖与瓶肩）；
- pre = grasp 沿接近方向回退 0.13 m、且至少高 0.05 m；
- 输出还给出接触预期 `0.032 m/指`、压紧档位 `0.0315/0.031/0.0305/0.030`、硬下限 `0.0285`。
- 若 IK 失败，可把 `--tilt-deg` 降到 75（略俯视），不低于 60；不得为迁就 IK 改变开口轴水平度。

## 3. 执行序列

### S0 只读体检
按顺序：`capabilities()` → `get_status()` → `get_joint_state()` → `get_gripper_state()` → `get_ee_state()`（两臂）→ `get_camera_image(camera="head", max_width=1280)`。逐项对照 G2–G8，记录所选臂当前 tip 位置与空闲臂净空。

### S1 选臂与净空
- 瓶心 `x ≥ +0.03` 用左臂，`x ≤ −0.03` 用右臂；中间任选，若 pre 规划失败可换另一臂（每次换臂都要重新走 S3 之后流程）。
- 空闲臂净空：`|x_idle − x_bottle| ≥ 0.15` 或空闲 tip `z ≤ 0.40`；不满足则停，请操作员先 park 空闲臂。
- 空闲臂 park 关节值（如需要）：
  left `[0.000,-1.554,0.381,-0.201,-0.560,0.346,0.157]`，
  right `[0.012,1.514,-0.164,0.211,-1.569,-0.138,-0.380]`（`move_joints_linear`）。

### S2 计算位姿
运行脚本；检查 `checks` 全 true、`warnings` 为空。失败则停，不做"近似执行"。

### S3 告知 + arm
向操作员明示：将动哪条臂、目标点、动作顺序；取得确认后 `arm(confirm=true)`，再读 `get_status()` 确认 `armed=true`。

### S4 开爪 + 预位
1. `open_gripper(arm)`，轮询 `get_gripper_state()` 至 `command[arm].phase=done` 且 `opening_m ≥ 0.045`（每 2 s 轮询一次，超时 8 s）。
2. `move_pose_global(arm, pre.x, pre.y, pre.z, qx,qy,qz,qw, speed_scale=0.2)`。
3. 轮询 `get_status()` 至 `planning == null` 且 `plan.progress ≥ 1`，且 `last_plan_error == null`。
4. `get_ee_state(arm)`：位置与 pre 偏差 > 0.02 m 则停（全局规划 1 cm 容差，2 cm 是失败线）。

### S5 腕图对准（pre 处，距瓶 ~0.13 m）
1. 取图：`get_camera_image(camera="wrist_left"|"wrist_right", max_width=640)`；图像方向不对时加 `rotate_deg=90`（只转图，不转机器人）。
2. 判读：瓶身在两指垫之间；指垫不覆盖瓶盖（顶部 40 mm）也不压台面；瓶在开口方向大致居中。
3. 修正：仅在 pre 处用 `move_pose_linear` 做 ≤ 0.010 m 的开口轴或 z 向微调；最多 3 轮，每轮后重拍腕图。
4. 需要的修正 > 0.03 m 或不收敛：停，回报"对准失败"，不进入接近。

### S6 下降 + 水平接近
1. 竖直下降：`move_pose_linear` 到 `(pre.x, pre.y, grasp.z)`，同姿态。轮询 `get_ee_state`，z 偏差 > 0.01 m 则停。
2. 拍腕图确认指垫高度落在瓶身上部、两指在瓶两侧。
3. 水平接近分 3 段，每段 0.045 m：`move_pose_linear` 目标 = 当前目标沿 approach 向量前进（用脚本输出的 `vectors.approach`，整段合计 0.13 m）。
4. 每段后检查：`get_ee_state` 位置偏差 ≤ 0.012 m；腕图里瓶仍在两指间；`get_status()` 无饱和关节、`ik_status` 正常。任一异常：停止接近，按第 4 节回退。
5. 到底后最终横向偏差 > 0.012 m：在 grasp z 上做 ≤ 0.010 m 的横向修正，最多 2 次；仍不齐则回退，不闭爪。

### S7 合爪到接触
1. `close_gripper(arm)`（不要用 `set_gripper(0.0)` 代替）。
2. 每 0.2 s 轮询 `get_gripper_state()`，超时 18 s。通过：`command[arm].phase=contact` 且 `held=true` 且 `contact_gap ∈ [0.056, 0.072]`。
3. 失败分类：
   - `contact_gap < 0.056`：没夹到瓶身（空夹/只擦到边）。开爪 → 回退 → 允许重新对准后重试一次。
   - `contact_gap > 0.072`：接触过早（指端/边缘接触），不稳定。开爪 → 回退 → 重对准一次；再次出现则停。
   - `aborted` 或 18 s 未接触：停，按第 4 节回退，不重试第二次。
4. 记录 `contact_gap` 与 `contact_m`，后续压紧以它们为基准。

### S8 分步压紧到轻微形变（受守护器约束）
基准 `c = contact_m`；步长 0.0005 m/指，最多 4 步；目标 `t_k = max(c − 0.0005·k, 0.0285)`。

1. 依次 `set_gripper(arm, t_k)`；每步轮询至 `phase != moving`（超时 4 s）。
2. 每步检查：`phase=done` 且 `|measured − t_k| ≤ 0.0005` → 记录 `deform = contact_gap − gap_m`，继续。
3. 提前满足 `deform ≥ 0.004` 即停（目标已达）。
4. `phase=aborted`（守护触发，压不动）：**不再下压**。停在上一个已达成档位：`set_gripper` 回上一个达成目标并确认 `done`；若一步都没达成，保持接触状态即可。
5. 任一步 `measured` 缺失或 `no_feedback`：停，回报"夹爪反馈丢失"，不继续。
6. 收尾验证：终态 `deform ∈ [0.003, 0.006]`；腕图中瓶壁轻微内凹、瓶身仍竖直不歪。`deform < 0.003` 视为"未见形变"：不进入举起，回报并请操作员决定。

### S9 竖直举起
1. 保压检查：连续 3 次 `get_gripper_state()`（间隔 ~0.3 s）`gap_m` 波动 ≤ 0.001，`phase=done`。
2. `move_pose_linear`：同 x/y、同姿态，z +0.04。轮询完成。检查 `gap_m` 变化 ≤ 0.0015、`get_ee_state` z 偏差 ≤ 0.005。
3. 腕图：瓶仍在两指间、指垫位置相对瓶身未下滑；否则视为打滑（见第 4 节）。
4. 再 `+0.04`，重复检查；第 3 次 `+0.04`（合计 +0.12），最后一次补一张头图确认瓶底离台。
5. 成功后保持 `armed` 且保持夹持：**不要** `stop()`、不要断电、不要松爪；向操作员报告并等待下一步指令（放下/交接）。

## 4. 失败与回退

| 情况 | 处理 |
|---|---|
| 接近中发现偏位/撞指风险 | 停止前进 → 沿 approach 反向退 0.06 m → 竖直 +0.05 m → 停，回报 |
| 接触范围外 / 未接触 | `open_gripper` 轮询到 `done` → 竖直 +0.05 m → 反向水平退 0.10 m → 停 |
| 压紧守护触发 | 见 S8.4；不得降低目标重试、不得绕过守护 |
| 举起打滑（gap 波动/瓶下滑） | 立即 `hold()` → 回报；若瓶还在台上方，反向竖直降回 → 开爪 → 回退 → 停 |
| 反馈失鲜 / IK 饱和 / 状态非 RUNNING | 立即 `hold()` → 回报；恢复后从 S0 重走，禁止从中间续跑 |
| 任何不确定 | 停，如实回报。禁止"差不多"继续 |

回退顺序固定：先开爪（除打滑时先 hold），再竖直向上，最后水平离开；回退中不得横穿瓶子。

## 5. 安全红线

- 不 `arm` 不动；`stop()` 不是急停（断电才是），`hold()` 只暂停。
- 夹持期间必须保持 armed；放下之前不得松爪。
- 不修改运动参数/限位，不绕过 `arm(confirm=true)`，不用 `set_gripper(0.0)` 代替 `close_gripper`。
- 压紧只走 S8 的档位与守护；`0.0285 m/指` 是硬下限。
- 下降段禁止横向运动；接近段禁止同时改变姿态。
- 单目头图不得用于米制定位；无深度就要求操作员给坐标。

## 6. 已知限制（如实转述给用户）

- 头部是 usb_cam，无深度：`get_depth_image`/`get_point_at_pixel` 不可用。
- 无夹持力传感器；`effort` 是电机转矩，仅作兜底参考，不是夹持力。
- MoveIt 场景不填充障碍物，规划不保证避障；空闲臂净空靠 S1 人工保证。
- 全局规划 1 cm 容差、单臂规划；`move_pose_linear` 单步限 0.15 m / 0.6 rad。
- 7 mm 级压紧依赖夹爪位置反馈；14 关节模式（`measured_m=null`）下本动作不可执行。

## 7. 报告模板

```
动作：侧抓 550ml 农夫山泉并举起
结果：成功 / 失败（阶段 S_）
臂：left/right    姿态：quat=[..] tilt=90°
接触：contact_gap=__ m   终态 gap=__ m   压缩=__ m（每侧 __ mm）
举起：+__ m    gap 波动=__ m    腕图/头图确认：是/否
未验证：真机热测试是否完成、现场光照/瓶位偏差
异常与建议：__
```

## 8. 由指令触发（给 ml/ctl）

ml/ctl 把图像/声音转成指令后，由持有 prime-lite MCP 的 Qoder agent 调起本 skill；skill 本身不是服务端点，不监听队列。非 LLM 模块要用确定性执行，需要加 agent 桥或脚本适配。

建议指令体：

```json
{"action": "pick_bottle",
 "target": {"x": 0.105, "y": -0.401, "top_z": 0.557},
 "session_id": "s_001",
 "operator_confirmed": true}
```

- `operator_confirmed` 只是转述操作员经 ctl 做出的现场确认；agent 必须在 S3 复核现场条件，无法核实来源时仍要口头确认。
- 缺 `x/y/top_z`、或坐标只能由单目像素推断时，只做 S0 体检并停下。
- 抓取成功、瓶仍在爪中时，接 `prime-lite-place-bottle` 继续放置；两个 skill 之间不松爪、不 disarm。

## Resources

- `scripts/grasp_pose.py`：位姿/四元数/压紧档位计算（Python 标准库，stdout JSON）。改动算法后可跑 `--x 0.1 --y -0.45 --top-z 0.62` 自检：quat 应为 `[0.707107, 0, 0, 0.707107]`，pre 应在 `(0.1, -0.32, 0.615)`。
