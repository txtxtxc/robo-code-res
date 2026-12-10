> 本文件是**示例报告**：记录全部为 `mode=mock` 的模拟 fixture，用于展示报告格式与统计口径，**不是真机结果，不得写进答辩结论**。
> 真实采集按 `experiments/grasp_compare.md` 执行后，用 `python -m zhike.execution.grasp_compare summarize --out ...` 生成。

# 抓取策略对比示例报告（模拟数据）

- 记录总数：10
- 成功率口径：`phase=contact` + `held=true` + 视觉核验 `lifted=true` 才算 success；`held` 是开度启发式，不是力或牢固证明。
- mock 与 real 分开统计，禁止合并成一个“真机成功率”。

## 按部署模式（mock / real）

| mode | attempts | success | rate | empty | aborted | dropped | unknown | median contact_gap_m | median opening_m |
|---|---|---|---|---|---|---|---|---|---|
| mock | 10 | 5 | 0.5 | 3 | 2 | 0 | 0 | 0.021 | 0.0105 |

## 按策略对比（同 mode 内比较）

| mode|strategy | attempts | success | rate | empty | aborted | unknown | median opening_m |
|---|---|---|---|---|---|---|---|
| mock / one_step_close | 5 | 2 | 0.4 | 2 | 1 | 0 | 0.009 |
| mock / two_step_approach | 5 | 3 | 0.6 | 1 | 1 | 0 | 0.011 |

## 按物品（同一物品不同策略）

| item / strategy | attempts | success | rate | median contact_gap_m |
|---|---|---|---|---|
| cup / one_step_close | 5 | 2 | 0.4 | 0.018 |
| cup / two_step_approach | 5 | 3 | 0.6 | 0.022 |

## 结论写法提醒

- 样本量太少（每组 < 10）不要写“策略 A 更好”，写“初步观察，样本不足”。
- 失败必须分类：空夹（done + 开度≈1 mm）、护栏（aborted）、掉落（lifted 后 placed 失败）。
- 材料/夹爪/速度改动后旧记录不再可比，记 `grasp_profile` 与 `notes`。
