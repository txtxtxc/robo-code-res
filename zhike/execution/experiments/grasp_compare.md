# 抓取策略对比实验计划（办方方向 3 / la）

目的：在同一批物料上比较两种抓取策略的**最终开度与成功率**，给出可复核的数据，而不是"看起来能抓"。
本文件是采集流程与口径；工具在 `zhike/execution/grasp_compare.py`，记录默认写
`experiments/records/grasp_records.jsonl`（已在模块 `.gitignore` 中忽略，不入库）。

> 当前全部为**未执行**状态：真机、标定、导师许可都没有到位。任何"成功率"都必须来自实际记录，
> mock 记录只能用来验证工具链，不能写进真机结论。

## 1. 两种策略（唯一主变量）

| 策略 | 动作序列 | 说明 |
|---|---|---|
| `one_step_close` | 到接近位姿 → 直接 `close_gripper` | 单次闭合，最快，但接近途中易碰偏 |
| `two_step_approach` | `open_gripper`（全开）→ 移到接近位姿上方 2–3 cm → 小步下降到接近位姿 → `close_gripper` | 两步接近，慢一点，但减少碰撞与侧向推力 |

固定量（不随策略变）：物料、料架、交付位、`speed_scale`（首次上电 0.1，之后不超过 0.2）、
`close_gripper.min_opening_m`、夹爪材料、机械臂（先只用一条臂，避免双臂干扰）。

## 2. 采样计划

- 每「物品 × 策略」**≥ 10 次**，随机顺序执行，失败也算一次（不许剔除坏样本）。
- 物品至少覆盖：`cup`（红/绿各一）、`water`、`paper`；材料先默认 PLA，毛毡/柔性夹爪另起一组。
- 换材料、换夹爪、改速度后旧记录不再可比：在 `notes` 写清变更，并重新采一组。

## 3. 单次采集步骤（真机，人工在场）

1. 现场人员确认工作区无人、电源可达，`arm(confirm=true)`。
2. 按策略执行到接近位姿（每条命令只发一个目标，轮询 `plan.progress=1.0` 才算到达）。
3. `close_gripper(arm, min_opening_m=...)`，轮询 `get_gripper_state` 到终态
   （`contact` / `done` / `aborted` / `stale_feedback` / `no_feedback`）。
4. 读并记录：`phase`、`held`、`opening_m`、`contact_gap_m`、`aborted`。
5. 抬升 3 cm 后取图核验 `lifted`（视觉证据文件路径写入 `visual_evidence_ref`），再放置并记录 `placed`。
6. 立即写一条记录：

```bash
python -m zhike.execution.grasp_compare add --record my_record.json
python -m zhike.execution.grasp_compare validate
python -m zhike.execution.grasp_compare summarize --out experiments/records/report.md
python -m zhike.execution.grasp_compare digest --out experiments/records/digest.md   # 一页摘要（答辩用）
```

## 4. 记录字段（校验规则写死在代码里）

| 字段 | 取值 | 约束 |
|---|---|---|
| `mode` | `mock` / `real` | mock 与 real **分开统计** |
| `item_id` | `cup` / `water` / `paper` … | 非空 |
| `strategy` | `one_step_close` / `two_step_approach` | 枚举 |
| `grasp_profile` | 白名单 profile 名 | 非空 |
| `result.phase` | `contact` / `done` / `aborted` / `stale_feedback` / `no_feedback` | 枚举 |
| `result.held` | bool / null | `held` 是开度启发式，不是力 |
| `result.opening_m` | 米 | 0 ≤ x ≤ 0.047（单指位移行程） |
| `result.contact_gap_m` | 米 | 净开口，非负 |
| `verification.lifted` | bool / null | 视觉核验，success 必须为 true |
| `verification.placed` | bool / null | 放置核验 |
| `outcome` | `success` / `empty` / `aborted` / `dropped` / `unknown` | 见下方判定 |

## 5. 判定与失败分类

- `success`：`phase=contact` **且** `held=true` **且** `lifted=true`。缺一条都不能写 success。
- `empty`（空夹）：`phase=done` 且开度接近 1 mm，或 `aborted` 但原因是未跟随；归为失败。
- `aborted`：护栏触发（effort 超限 / 未跟随），记录 `aborted` 文本；不要循环重试闭合。
- `dropped`：曾抬起（`lifted=true`）但放置失败/掉落，单独统计，不算 success。
- `unknown`：`stale_feedback` / `no_feedback` / 超时；进待核对，不自动重记成失败或成功。

## 6. 结论写法

- 每组 < 10 条时只写"初步观察，样本不足"，不写"A 策略更好"。
- 报告必须同时给 `attempts / success / rate / empty / aborted / unknown / median opening`。
- 与仓库里的 mock 演示数据要明确区分，不能把 mock 成功率当成真机结果。

## 7. 安全与边界（来自指南）

- Lite **无物理/软件急停**，立即停止只有断电；`stop()` 不保证立刻机械停住。
- 人员不进入运动范围，电源开关伸手可及；speed_scale 0.1–0.2 起步。
- 不改运动控制参数、不绕过 `arm`、不为了"好看"把未验证能力写成已验证。
- 首次上电、夹持与抬升实验由导师/主办方人员确认运行条件后开展。

## 8. 示例记录（工具链演示用，标注 simulated，不得用于真机结论）

```json
{
  "recorded_at_ms": 1000,
  "mode": "mock",
  "item_id": "cup",
  "target_id": "cup_red_01",
  "strategy": "two_step_approach",
  "grasp_profile": "cup_iso_demo",
  "operator": "demo",
  "result": {"phase": "contact", "held": true, "opening_m": 0.012,
             "contact_gap_m": 0.024, "aborted": null},
  "verification": {"lifted": true, "placed": true, "visual_evidence_ref": null},
  "outcome": "success",
  "notes": "simulated; tooling demo only"
}
```
