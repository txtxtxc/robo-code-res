# 自查报告（2026-12-10）

范围：`zhike/execution/` 全部模块与 `tests/execution/`。方法：全量测试、`compileall`、
未用导入 AST 扫描、重点路径人工复查（提交/校验、阶段轮询、夹爪参数、停止、CLI），
以及用联调 fixture 反向压测命令展开（第二轮又发现 2 个）。
结论：**发现 9 个问题，全部已修复并加回归测试**；另有 5 项已知限制（未修，记录如下）。

## 已修复

| # | 问题 | 影响 | 修复 |
|---|---|---|---|
| 1 | `close_gripper` 在缺省 `min_opening_m` 时发送 `-1.0` | 真机可能拒绝或行为未定义，属协议级错误 | 默认改为 `0.0`（符合指南示例），负数直接 `InvalidCommand` |
| 2 | `poll_stage` 在注入时钟无人推进时死循环 | 工作线程静默挂起，调用方永远等不到结果 | `sleep_ms` 后检查 `clock.last_timeout`，快速返回 `unknown`/`STAGE_TIMEOUT`（不是成功） |
| 3 | `create_driver` 不认 `mode=real`（只有 `driver=mcp`） | 只写 `mode: real` 的配置报"未知驱动" | `real` 作为 `mcp` 别名；`driver` 显式值优先 |
| 4 | 配置层 `ValueError`（如非法资源名）在 `submit` 中逃逸 | 一条坏 profile 会把异常抛给调度层，而不是 `rejected` 反馈 | `submit` 同时捕获 `ValueError`，映射为 `INVALID_COMMAND` + "配置/技能数据非法" |
| 5 | 1.0 能力清单**总是**带 `notes`（1.1 字段） | 1.0 消息混入新字段，违反版本严格区分 | 只有 1.1 才输出 `notes`；1.0 只保留旧字段 |
| 6 | selfcheck 允许被指向真机配置 | CLI 抛 `ConfigError` traceback；可能被误读为"巡检已通过" | 只接受 `mode=mock`，CLI 捕获后返回码 2 并打印原因；另加"stop 只对在途命令记账"避免集合增长 |
| 7 | 1.0 `dual_transfer` 展开出的任务动作仍是 `dual_transfer` | 白名单 profile 只声明 `transfer_one`，导致 1.0 双臂命令被 `PRECONDITION_UNMET` 拒绝 | 展开成两个 `transfer_one` 任务（`dual_transfer` 只是旧命令外壳） |
| 8 | 1.0 能力清单裁剪后没有 `max_parallel_tasks`，批处理按 1 判定 | 1.0 `dual_transfer` 被误判"超过并行上限" | 新增 `_max_parallel()`：1.0 回退配置值；`dual_transfer` + `supports_dual_transfer` 至少允许 2 |
| 9 | 账本坏行里 `command_id` 是列表/对象时，`Journal._fold` 抛 `TypeError` | 一个字段类型错误让整个模块初始化崩溃，而不是结构化 `JournalError` | `_fold` 先校验事件是对象、`command_id` 是非空字符串，否则抛 `JournalError` |

顺带清理了 6 个模块里的未使用导入（`adapter/artifact_parser/coordinates/demo/executor/drivers`），
`compileall` 与 AST 扫描均无残留（`__init__` 的再导出和 `from __future__ import annotations` 属预期）。

## 回归测试

`tests/execution/test_audit_fixes.py`（9 个）：

- 夹爪默认 `0.0` / 负数拒绝；
- ManualClock 不推进时 3 秒内返回 `unknown`；
- `mode=real` 别名、`driver` 优先；
- 坏 profile 资源名 → `rejected` 且无任何运动提交；
- 1.0 能力清单无 `notes`；
- selfcheck 非 mock → `ValueError` / CLI 返回 2。

第二轮由 `tests/execution/test_fixtures.py`（11 个）反向压测：1.0 `dual_transfer` 必须展开成
两个 `transfer_one` 并成功跑到终态；1.1 命令在 1.0 适配器上必须被版本校验拒绝；Scene fixture
的坐标系/三维目标/指向候选不得与代码脱节。

第三轮：`tests/execution/test_robustness.py`（6 个 fuzz）对命令、产物、坐标、账本、profile、
健康快照随机注入垃圾；`tests/execution/test_gaps.py`（8 个）覆盖 organizer 委托、`pose_global`
（规划可用/不可用两条路）、`gripper_set`、账本状态转移与 demo CLI。fuzz 抓到第 9 个缺陷，
其余路径均按预期拒绝/降级，没有异常外泄。

## 已知限制（未修，但不影响当前阶段）

1. **时钟混用**：`submit(command, now_ms)` 若传了主程序时钟，而 `health()` 不传 `now_ms`，
   `in_flight.age_ms` 会按适配器自己的时钟计算。约定：txc 调 `health(now_ms)` 时传同一时钟。
2. **关闭超时**：`executor.close()` 对工作线程 `join(5s)`；若阶段卡在真实网络调用上，可能残留后台线程
   （daemon，不阻塞退出）。真机应与 gateway 超时配合，不用 close 当停止手段。
3. **账本损坏即失败**：JSONL 有一行坏数据时 `Journal.load` 直接抛 `JournalError`（宁可报错也不静默丢命令）。
4. **mock 不校验夹爪开度上限**：`set_gripper` 传 >0.047 m 时 mock 接受，真机会拒绝；校验在 `compile_*` 之外。
5. **mock/`selfcheck` 的 arm 便利路径**：离线巡检会在 mock 里 `arm(True)` 才能验证执行链；
   代码与文档都注明仅 mock、真机绝不自动 arm。评审时请重点看这一处是否符合团队预期。

## 未覆盖的检查（受环境限制）

- 真实 `tools/list`、`capabilities` 字段、`inputSchema`：无机器人侧主机访问。
- 真实 `.jyson`/PhysBrain 产物：无样例，`artifact_parser` 只按"未登记即 unsupported"处理。
- 真机运动、停止、双臂并行：无设备；只能用 mock/fake gateway 验证语义。
