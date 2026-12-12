# 抓取策略对比记录卡（现场填）

用法：每抓一次填一张；先把 JSON 写进 `my_record.json`，再

```bash
python -m zhike.execution.grasp_compare add --record my_record.json
```

校验不过会直接报错（成功必须 `phase=contact` + `held=true` + 视觉 `lifted=true`）。
记录目录 `experiments/records/` 已在 `.gitignore` 中，不要提交实验数据。

## JSON 模板

```json
{
  "recorded_at_ms": 0,
  "mode": "real",
  "item_id": "cup",
  "target_id": "cup_red_01",
  "strategy": "two_step_approach",
  "grasp_profile": "<真机 profile 名>",
  "operator": "<你的名字>",
  "result": {
    "phase": "contact",
    "held": true,
    "opening_m": 0.012,
    "contact_gap_m": 0.024,
    "aborted": null
  },
  "verification": {
    "lifted": true,
    "placed": true,
    "visual_evidence_ref": "<图片文件名或链接>"
  },
  "outcome": "success",
  "notes": "夹爪材料/速度/异常说明"
}
```

字段速查：`strategy` = `one_step_close` | `two_step_approach`；`phase` = `contact` | `done` |
`aborted` | `stale_feedback` | `no_feedback`；`outcome` = `success` | `empty` | `aborted` |
`dropped` | `unknown`。

## 填表清单（每组 ≥10 次）

| # | 物品 | 策略 | phase | held | opening_m | contact_gap_m | lifted | outcome | 备注 |
|---|---|---|---|---|---|---|---|---|---|
| 1 | cup 红 | one_step_close |  |  |  |  |  |  |  |
| 2 | cup 红 | one_step_close |  |  |  |  |  |  |  |
| 3 | cup 红 | one_step_close |  |  |  |  |  |  |  |
| 4 | cup 红 | one_step_close |  |  |  |  |  |  |  |
| 5 | cup 红 | one_step_close |  |  |  |  |  |  |  |
| 6 | cup 红 | two_step_approach |  |  |  |  |  |  |  |
| 7 | cup 红 | two_step_approach |  |  |  |  |  |  |  |
| 8 | cup 红 | two_step_approach |  |  |  |  |  |  |  |
| 9 | cup 红 | two_step_approach |  |  |  |  |  |  |  |
| 10 | cup 红 | two_step_approach |  |  |  |  |  |  |  |
| 11–20 | cup 绿 | 同上两组 |  |  |  |  |  |  |  |
| 21–30 | water | 同上两组 |  |  |  |  |  |  |  |

## 现场提醒

- 失败也必须记（空夹、护栏、超时），不许剔除坏样本；
- 换夹爪材料/改速度后旧记录不再可比，重新开一组并在 `notes` 写变更；
- `opening_m` 是单指位移、`contact_gap_m` 才是净开口，别填反；
- `held` 是开度启发式，`success` 必须有独立视觉核验 `lifted=true`；
- 示例报告见 `experiments/grasp_report_example.md`（模拟数据，只展示格式）。
