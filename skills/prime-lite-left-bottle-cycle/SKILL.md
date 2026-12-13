---
name: prime-lite-left-bottle-cycle
description: Prime Lite 左臂按 2026-12-13 真机流程抓取原位左侧 550ml 水瓶，抬起 15cm、左移 10cm、下放 13cm、开爪并后退 10cm。用户要求“左瓶抓放”“重复本次左瓶流程”“到预抓初始位后自动开始”时使用；仅在本轮调用后布防，位姿、瓶位、视觉和运控闸门全部满足才自动执行，不适用于其他瓶位或双臂协作。
---

# Prime Lite 左瓶抓放循环

## 适用范围

复现本次单臂、单瓶、固定场景流程：开爪 → 下放 → 前进 → 合爪 → 抬起 → 左移 → 下放 → 开爪 → 后退。全部运动通过 `mcp__prime-lite__*` 工具完成，速度参数均为 `speed_scale=0.2`。

这是任务专用流程，不替代通用 `prime-lite-pick-bottle` / `prime-lite-place-bottle`。不得复用到其他瓶型、位置、负载或双臂同时运动。

## 自动开始契约

1. **必须先由用户在本轮明确调用或授权本 Skill**。仅在机器人碰巧经过初始位时启动是被禁止的；不得创建后台守护、定时器或跨会话自动任务。
2. 每次调用只布防并执行一次循环，不重复运行。
3. 初始位为本次“下放前预抓位”：左 EE 参考位置 `(0.077393, -0.367219, 0.735946)`，参考四元数 `[0.701607, 0.027823, -0.012386, 0.711913]`（xyzw）。
4. 位置误差 ≤0.025 m、四元数夹角 ≤0.10 rad 即视为到达；参考 `x=0.070 m` 全局预抓规划的实际到位点也落在该包络内。
5. 未到初始位时只报告并等待外部到位。只有用户明确要求“先去初始位”时，才用 `move_pose_global(left, 0.070, -0.366, 0.7539, 0.707107, 0, 0, 0.707107, speed_scale=0.2)` 接近，随后重新做完整校验；不得追加上次失效的线性横向修正。
6. 用户本轮的调用视为本次自动序列授权；仍需先通过以下全部闸门，随后无需逐段再次询问。

## 启动闸门

- `capabilities`: `planning.ready=true`，16 关节与夹爪接口齐全，三路相机在线。
- `get_status`: 无 FAULT/SAFE_HOLD，桥授权且源为 `lite_move_controller`；arm 前 DWELL 可接受，开始运动后必须 RUNNING。
- `get_joint_state`: 16 关节齐全，`age_s < 0.2`，数值有限。
- 左爪 `opening_m ≥ 0.045`、`held=false`、无 `aborted`；右爪无持物。
- 右臂 tip `z ≤ 0.40`，或与左瓶的水平净距 ≥0.15 m。
- 头图能看到原位左瓶和台面；瓶顶深度高度应为 `0.759 ± 0.025 m`，瓶轴粗定位应在 `(0.061, -0.496) ± 0.030 m`。无有效深度、瓶已移位或左右瓶身份不清时禁止自动开始。
- 若未 arm，在闸门通过后 `arm(confirm=true)` 一次，读取最新 16 关节并用同名、同值 `move_joints_linear(speed_scale=0.1)` 建立零位移保持。不得恢复旧目标。

可用只读工具检查触发位姿：

```bash
python3 scripts/cycle_plan.py --check-start \
  --x <EE_X> --y <EE_Y> --z <EE_Z> \
  --qx <QX> --qy <QY> --qz <QZ> --qw <QW>
```

退出 0 仅表示位姿在包络内，不代表其他闸门已通过。

## 执行序列

**每段都从最新 `get_ee_state` 重新计算绝对目标**。下表的增量不能直接当作绝对坐标；保持当段 x/y/z 中未指定的分量和最新姿态。每段受理后只读轮询，不重复补发。

| 阶段 | 工具与目标 | 完成检查 |
|---|---|---|
| S1 开爪 | `open_gripper(left)` | `phase=done`、`opening_m ≥ 0.045` |
| S2 下放 10cm | `move_pose_linear`，z −0.10 | 实测位移与目标误差 ≤0.012 m |
| S3 再下放 4cm | `move_pose_linear`，z −0.04 | 同上；不得横向移动 |
| S4 向前 3cm | `move_pose_linear`，y −0.03 | 同上；保持 z 与姿态 |
| S5 合爪 | `close_gripper(left)` | `phase=contact`、`held=true`、无 `aborted` |
| S6 抬起 4cm | `move_pose_linear`，z +0.04 | 夹持间隙变化 ≤0.002 m |
| S7 再抬 4cm | `move_pose_linear`，z +0.04 | 同上 |
| S8 抬到总高 15cm | `move_pose_global`，目标 z = 合爪时实测 z +0.15 | 全局到位误差 ≤0.020 m；不要追加线性补偿 |
| S9 左移 10cm | `move_pose_global`，x +0.10 | 夹持稳定，目标误差 ≤0.020 m |
| S10 下放 13cm | `move_pose_global`，z −0.13 | 头图/腕图确认瓶底受台面支撑；不得改放 17cm |
| S11 开爪 | `open_gripper(left)` | `phase=done`、`held=false`，头图瓶子直立 |
| S12 后退 10cm | `move_pose_global`，y +0.10 | 左爪全开，瓶子仍在左侧台面 |

`scripts/cycle_plan.py` 输出参考增量和名义目标，但其中的绝对位姿只能用于自检，不能绕过实时反馈直接回放。

## 夹持与停止判据

- 本次有效接触记录为 `contact_gap=0.05148 m`，腕图明确显示瓶身在两指之间。本专用流程接受 `contact_gap ∈ [0.048, 0.055] m`，并要求 `held=true` 与腕图同时成立；不得套用通用瓶身 56–72mm 判据后强行加压。
- 合爪后不再额外压紧。`effort` 只作参考，不是夹持力；禁止用 `set_gripper(0.0)` 代替 `close_gripper`。
- 抬起和横移期间，`gap_m` 任相邻检查变化 >0.002 m、`held=false`、腕图显示下滑或失去瓶子时，立即 `hold()`；仅在瓶子得到台面支撑后开爪。
- 记录每段开始时的 `limit_clamped`。**任一段计数增长即停止后续阶段**，不得硬推关节或继续左移/下放。
- `last_plan_error`、FAULT、SAFE_HOLD、反馈失鲜、饱和关节或 `aborted` 出现时停止。持物时保持 armed，不调用 `stop()`；空载且已释放后才可 `disarm`。
- 全局规划误差 >0.020 m 或线性阶段误差 >0.012 m 时，不进入下一阶段；同一失败只允许一次重新规划。

## 完成定义

只有 S1–S12 全部完成、开爪到位、后退到位且头图确认左瓶直立于左侧台面，才可报告“抓放完成”。实际抬起和横移位移必须按实测 EE 报告，不用计划进度代替机械到位。

## Resources

- `scripts/cycle_plan.py`：标准库参考计划与初始位姿检查；`--self-test` 做离线自检，不连接 ROS、不执行运动。
