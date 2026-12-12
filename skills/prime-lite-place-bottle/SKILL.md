---
name: prime-lite-place-bottle
description: Prime Lite 把已侧夹在爪中的 550ml 矿泉水瓶直立放置到平面另一位置的动作流程。用于抓取技能已把瓶举起、夹爪仍夹持时的放下/摆放/转移；含保持夹持校验、抬高运输、竖直下落、低位释放、退离与直立确认。通过 prime-lite MCP 工具执行，不负责重新抓瓶。
when_to_use: 放下瓶子、把水瓶放到台面另一处、放置/摆放矿泉水瓶、把夹着的瓶子挪个位置、prime-lite place bottle
---

# Prime Lite 直立放置 550ml 农夫山泉

## 0. 前提与成功判据

前提：`prime-lite-pick-bottle` 已把瓶举离台面、夹爪仍夹持、臂仍 armed。本 skill 从"已持有"状态开始，**不重新抓瓶**。

成功判据（全部满足）：

1. 瓶底落在目标平面上，瓶身直立（头图/腕图确认，无倾倒）；
2. 瓶轴心与目标 xy 偏差 ≤ 0.03 m；
3. 夹爪完全张开（`opening_m ≥ 0.045`）并已退离，指垫不再接触瓶；
4. 全程 `gap_m` 相对持瓶基准波动 ≤ 0.002 m，无打滑。

> 无接触力传感器：瓶底"接触"由几何（底部余量 3 mm）+ 释放后自然落定实现，直立与否靠图像确认，报告不得声称测到了接触力。

## 1. 输入与触发契约

必需：目标 `x, y`（瓶轴心，world_root，m）与目标平面 `plane_z`（m）；建议附上抓取时的 `hold_gap_m`。
可选：`bottle_height`（默认 0.227）、`bite`（默认 0.055）。

由 ml/ctl 指令触发时，建议指令体：

```json
{"action": "place_bottle",
 "target": {"x": -0.10, "y": -0.50, "plane_z": 0.33},
 "hold_gap_m": 0.059,
 "session_id": "s_001"}
```

- skill 不是服务端点：需要持有 prime-lite MCP 的 Qoder agent 接收指令后调起（显式 `/prime-lite-place-bottle` 最稳）。
- 若 ml/ctl 是非 LLM 模块，需加一层 agent 桥或脚本适配；直接把 JSON 投给本 skill 不会自行执行。
- 操作员的现场安全确认仍按第 3 节闸门执行，`confirm` 字段不能替代。

## 2. 几何计算

```bash
python3 ~/.qoder-cn/skills/prime-lite-place-bottle/scripts/place_pose.py \
  --x -0.10 --y -0.50 --plane-z 0.33
```

关键量：`底部在抓取点下方 = bottle_height − bite = 0.172 m`；
`place tip z = plane_z + 0.172 + 0.003`；`pre-place tip z = place z + 0.08`。
`checks` 必须全 true（`place_z ≥ 0.24`、`pre z ≤ 0.66`）；否则停，不"凑合放"。

## 3. 硬性闸门（任一不过：停）

| 闸门 | 检查 | 通过条件 |
|---|---|---|
| G1 运动链 | `get_status()` | `armed=true`；`downstream.state_name == RUNNING`；bridge `authorized=true`；`bridge_mode_name` 含 `TRACKING`；`plan == null` |
| G2 反馈 | `get_joint_state()` / `get_gripper_state()` | 关节 `age_s < 0.2`；所选臂 `measured_m` 非空、`phase=done` |
| G3 持瓶 | `get_gripper_state()` | `gap_m` 与 `hold_gap_m` 差 ≤ 0.002（无基准时以当前值为基准并记录） |
| G4 视觉 | 腕图（必需）+ 头图（最好有） | 瓶仍在两指间、瓶身竖直、无下滑 |
| G5 几何 | `place_pose.py` | `checks` 全 true |
| G6 现场 | 操作员确认 | 目标面平整、目标点清空、运输走廊无障碍、无人进入范围 |

`armed` 已由抓取 skill 保持；若发现 `armed=false`，按抓取 skill 的 S3 重新取得操作员确认后才可 arm。

## 4. 执行序列

### P0 持瓶体检
只读调用 `get_status` → `get_joint_state` → `get_gripper_state` → `get_ee_state`（记录当前 tip 与四元数）→ 腕图/头图。逐项对照 G1–G4。四元数**沿用当前值**，全程不改变姿态。

### P1 计算与确认
跑 `place_pose.py`；把目标点、`plane_z`、底部余量 3 mm 明确告诉操作员，确认目标面与走廊清空。

### P2 抬到运输高度（原地上抬）
在当前 xy 竖直上移到 `pre_place.z`，分段 ≤ 0.04 m，`speed_scale=0.2`（最后一段 0.1）。每段后检查：`get_ee_state` z 偏差 ≤ 0.005、`gap_m` 波动 ≤ 0.0015、腕图瓶不下滑。异常即按第 5 节处理。

### P3 水平转移
`move_pose_global` 到 `(target.x, target.y, pre_place.z)`，同四元数，`speed_scale=0.2`。轮询至 `planning=null`、`plan.progress≥1`、`last_plan_error=null`。`get_ee_state` 与目标偏差 > 0.015：允许一次 ≤ 0.01 m 的 `move_pose_linear` 修正（高度不变），仍不齐则停。转移后腕图确认瓶仍竖直、未旋转。

### P4 竖直下落
从 pre-place 竖直下落至 `place.z`，分段 ≤ 0.04 m；最后 0.02 m 用 `speed_scale=0.1`。每段后检查：z 偏差 ≤ 0.005、`gap_m` 波动 ≤ 0.0015、腕图瓶在两指间、头图看瓶底接近平面。**下落段禁止任何横向修正**；发现瓶身倾斜立即停。

### P5 低位释放
1. 在 `place.z` 停顿 0.5 s，连续 3 次 `get_gripper_state()` 确认 `gap_m` 稳定（≤ 0.001）。
2. `open_gripper(arm)`，轮询至 `phase=done` 且 `opening_m ≥ 0.045`（每 0.2 s 一次，超时 10 s）。
3. 开爪期间不得移动；瓶会自然下沉 ≤ 3 mm 落定。若开爪 `aborted`：停，不重复开爪，回报。

### P6 退离
1. 竖直上移 +0.06 m，头图/腕图确认瓶留在原地、直立。
2. 沿 approach 反向水平退 0.08 m（当前高度），再竖直 +0.04 m。
3. 若退离时瓶被带倒/带起：立即 `hold()`，回报；不得自动重抓。

### P7 交付确认
头图确认瓶直立在目标点（±0.03 m）；保持 armed，报告并等待操作员下一步（park/收工按现场作业书）。

## 5. 失败与回退

| 情况 | 处理 |
|---|---|
| 未持瓶 / gap 偏离基准 > 2 mm | 拒绝移动，报告"持瓶状态异常" |
| 运输中打滑（gap 波动 > 2 mm / 瓶下滑） | 立即 `hold()`，停止运输，回报；不继续、不自动重抓 |
| 规划失败 / 可达性不足 | 停；不拖拽、不换坐标系硬凑 |
| 下落中发现倾斜或指垫蹭台 | 停在上一步高度，竖直回退 0.04，回报 |
| 开爪被阻 | 停；不得强行继续开爪或抖动 |
| 释放后倾倒 | 竖直退离后停，回报；禁止自动抓取 |
| 反馈失鲜 / 状态非 RUNNING | `hold()`，回报；恢复后从 P0 重走 |

## 6. 安全红线

- 夹持期间保持 armed；`hold()` 只暂停，断电才是急停。
- **只在低位释放**：瓶底离平面 ≤ 5 mm 才允许 `open_gripper`；pre-place 高度开爪等于摔瓶。
- 持瓶运输禁止改变姿态（不转腕），禁止低位横移；先抬高再平移。
- 不做自动重抓、不做"差不多"放置；任何不确定都停。
- 不修改运动参数/限位，不绕过 `arm(confirm=true)`。

## 7. 已知限制（如实转述）

- 无夹持力/接触传感器；落地接触靠几何 + 图像判断。
- 目标面平整度未建模；倾斜/软面可能导致直立判据失真。
- MoveIt 场景不含障碍物；运输走廊安全由操作员确认。
- 全局规划 1 cm 容差、单臂规划；`move_pose_linear` 单步限 0.15 m / 0.6 rad。
- 头相机为 usb_cam 无深度，不能测"瓶底-台面"精确间隙。

## 8. 报告模板

```
动作：直立放置 550ml 农夫山泉
结果：成功 / 失败（阶段 P_）
目标：(x, y) plane_z=__ m   实测落点偏差=__ m
释放：place tip z=__   底部余量=0.003 m   opening=__ m
持瓶：基准 gap=__   全程最大波动=__ m
直立确认：头图 是/否   腕图 是/否
未验证：真机热测试是否完成、目标面实际平整度
异常与建议：__
```

## Resources

- `scripts/place_pose.py`：放置/运输位姿与几何计算（标准库，stdout JSON）。自检：`--x -0.10 --y -0.50 --plane-z 0.33` 应得 `place z=0.505`、`pre z=0.585`、`descend_steps=2`。
