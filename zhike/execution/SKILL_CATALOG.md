# 技能目录与编排契约（la → txc）

目的：给版块四一份"能调哪些动作、每个动作要什么、失败怎么算"的清单，用于生成 `TaskStep`、依赖和确认流程。
本文件描述**当前代码真实状态**，不是计划书；未实现的能力一律写"未实现/需要协议扩展"。

相关代码：`zhike/execution/skills.py`（白名单与前置条件）、`examples/skills/*.json`（profile）、
`zhike/execution/health.py`（监控快照）。

## 1. 技能表（现状）

| 技能 profile | 协议 action | 状态 | 需要的前置 | 阶段数 | 单阶段超时 | 主要失败码 | 占用资源 |
|---|---|---|---|---|---|---|---|
| `transfer_one.isolated.mock` | `transfer_one` | 仅模拟可用；路线互不相交，可用于并行演示 | 路线命中、`source_id`/`drop_id` 非空、qty=1 | 8 | 15–25 s | `GRASP_EMPTY` `GRASP_ABORTED` `STAGE_TIMEOUT` `CALIBRATION_MISSING` | `arm:*` `source:S*` `drop:D_*` |
| `transfer_one.mock` | `transfer_one` | 仅模拟可用；经过 `zone:shared`，与另一任务并行会被拒或降级串行 | 同上 | 8 | 15–25 s | 同上 | 额外 `zone:shared` |
| `cap_bottle.mock` | `cap_bottle` | 仅模拟可用；`validated=false`，**不承诺拧紧** | `supports_cap_bottle=true`、`target_id` 非空、夹具 `F_CAP` 可用 | 11 | 5–25 s | `GRASP_EMPTY` `GRASP_ABORTED` `STAGE_TIMEOUT` | `arm:*` `fixture:F_CAP` `object:<target_id>` |
| `point` | `point` | **未实现**（无验证 profile），返回 `UNSUPPORTED_ACTION` | — | — | — | `UNSUPPORTED_ACTION` | — |
| `return_ready` | `return_ready` | **未实现**，返回 `UNSUPPORTED_ACTION` | — | — | — | `UNSUPPORTED_ACTION` | — |
| `pre_position` | 无对应 action | **需要协议扩展**：`TaskStep.action` 目前只有 `transfer_one` 与 `cap_bottle` | — | — | — | 提 Issue 给 txc | `arm:*` |
| `hand_over`（直接交到手上） | 无对应 action | **需要验证 + 协议扩展**：任务书要求"直接交到手上须另行验证，不作为默认动作" | 现场验证、夹具与安全范围确认 | — | — | 提 Issue 给 txc | `arm:*` `zone:shared` |
| `grasp_compare`（抓取策略对比） | 复用 `transfer_one` | 脚手架待做（记录 schema + 分析脚本），不是协议动作 | 真机实验 | — | — | — | 同 transfer |

> 真机启用条件：新增 `simulated=false`、`validated=true` 的 profile，并把关节值/`poses` 按标定填写；
> 否则 `mode=real` 下返回 `SKILL_PROFILE_UNVALIDATED` / `CALIBRATION_MISSING`。

## 2. txc 生成 `TaskStep` 的规则

1. 一个 `TaskStep` 对应**一份物料 + 一个技能**；数量 2 必须展开成两个可追踪任务，不能一次抓两份。
2. `depends_on`：同一件物品的后续步骤依赖前一步核验成功（例如 `cap_bottle` 后再 `deliver`）；
   批内只允许放**依赖已完成的就绪任务**，执行器会拒绝非空 `depends_on`。
3. `arm`：`left`/`right`/`both`；同一批两个任务不能占同一条臂（资源冲突直接拒绝）。
4. `resources` 由 la 按 profile 重新计算并复核，传空数组不会让资源消失；不要试图用空数组绕过冲突。
5. `skill_profile` 必须来自白名单；`grasp_profile` 只作为 1.0 兼容字段，1.1 不使用。
6. 交付点：`drop_id` 用固定编号 `D_LEFT/D_CENTER/D_RIGHT`；访客左右顺序由调度层维护，执行层不猜。

## 3. 不能由模型/语言层生成的字段

`command_id`、`order_version`、`plan_id`、`task_id`、`target_id` 的最终占用、`source_id`/`drop_id` 的绑定、
`skill_profile`、`resources`、确认状态（`confirmation_id`）。语言层只给引用与属性（颜色等）。

## 4. 失败码与重试策略（给调度层）

| 类别 | 错误码 | 建议处理 |
|---|---|---|
| 参数/能力类 | `INVALID_COMMAND` `UNSUPPORTED_ACTION` `CAPABILITY_UNSUPPORTED` `PROTOCOL_VERSION_MISMATCH` `RESOURCE_CONFLICT` | 拒绝，不执行；改计划后重新提交，换新 `command_id` 前先确认没有真实动作发生 |
| 技能/标定类 | `SKILL_PROFILE_UNKNOWN` `SKILL_PROFILE_UNVALIDATED` `CALIBRATION_MISSING` `PRECONDITION_UNMET` | 拒绝；补配置/profile/标定，不"近似执行" |
| 执行类（有物理动作） | `GRASP_EMPTY` `GRASP_ABORTED` `STAGE_FAILED` `RELEASE_INCOMPLETE` | 失败，进待核对；**禁止自动重发** |
| 未知类 | `STAGE_TIMEOUT` `GRIPPER_STALE` `RECOVERED_UNKNOWN` `NOT_CONNECTED` | 状态未知，进待核对；先查链路/人工核对，禁止重放 |
| 人工类 | `NOT_ARMED` `STOP_UNSUPPORTED` `STOPPED` | 需要现场人员按流程处理，界面如实显示 |

## 5. 安全监督器接口（本版新增）

`RobotAdapter.health(now_ms) -> dict`：只读快照 + `alerts[]`（每条都 `advisory_only=true`），
**不会**自动 `hold/stop/arm`，也不改在途命令。规划、进度停滞、夹爪反馈异常、护栏触发、
未 arm 但有在途任务、账本里未知命令都会变成告警，由调度层决定是否 hold/stop。

规则表见 README「健康快照」一节；阈值在 `config.health`。

## 6. 需要 txc 决定的协议扩展（Issue 草案）

1. **`TaskStep.action` 增加 `pre_position` 与 `hand_over`？** 目前只有 `transfer_one`/`cap_bottle`，
   所以"预位技能"和"手递手"无法作为独立任务提交；la 不在自己目录新建协议字段。
2. **`RobotCapabilities` 增加 `supports_hand_over`（默认 false）？** 用于界面显示降级。
3. **健康快照是否进协议？** 本版作为 la 的只读辅助方法实现（非协议消息）；若要跨模块使用，
   由 txc 决定是否写进 `protocol.py` 并给字段定义，la 不自行新增。
