# 可直接粘贴的 Issue 文本（la → txc）

用法：在 https://github.com/txtxtxc/robo-code-res/issues/new 新建 Issue，标题/正文照抄；
标签建议 `protocol` / `execution`。la 不自行新增协议字段，这两条都需要版块四裁决。

---

## Issue 1

**标题**：`protocol: TaskStep.action 增加 pre_position / hand_over（默认关闭）`

**正文**：

> 现状：`TaskStep.action` 只有 `transfer_one` 与 `cap_bottle`（协议 1.1 设计）。
> 后果：主办方方向 5“语音/文本驱动的技能库”里的**预位技能**和**手递手交付**无法作为独立任务提交；
> la 不能在自己的目录新增协议字段，所以目前只能把它们写进技能目录（`SKILL_CATALOG.md`）而不可执行。
>
> 建议由版块四决定：
> 1. `TaskStep.action` 扩展为 `transfer_one | cap_bottle | pre_position | hand_over`；
> 2. `RobotCapabilities` 增加 `supports_pre_position: bool` 与 `supports_hand_over: bool`，**默认 false**；
> 3. `hand_over` 额外要求现场验证（任务书：直接交到手上须另行验证，不作为默认动作）；
> 4. 若决定不做，la 保持现状并在界面显示“不支持”，不伪造能力。
>
> la 侧准备：`skills.py` 的白名单/profile 机制已就绪，协议落地后加两个 profile 即可；
> 现有 mock 测试可覆盖新动作的拒绝/降级路径。

---

## Issue 2

**标题**：`protocol: 健康快照 health() 是否进公共协议？`

**正文**：

> 现状：`RobotAdapter.health(now_ms)` 是 la 的只读辅助方法（**不是协议消息**），返回
> `available / armed / stopped / planning / plan_progress / last_plan_error / downstream /
> grippers / in_flight / unknown_commands / progress_stalled_s / alerts[]`，
> 每条告警带 `severity`、`suggested_action`、`advisory_only=true`。
>
> 用途：调度层做“安全监督器”（主办方方向 4）。la 的实现**不会**自动 hold/stop/arm，
> 是否暂停/停止由 txc 决定。
>
> 需要裁决：若调度层要跨模块统一消费，请由版块四定义字段并写入 `protocol.py`（例如
> `RobotHealth` 消息）；若暂不纳入协议，la 继续以方法形式提供，并在 README 标注“非协议接口”。
>
> 风险提示：把 health 写进协议意味着 `alerts` 的结构也要版本化；建议先以只读方法试运行一段时间，
> 稳定后再定字段。

---

## Issue 3（可选，给 ml/txc）

**标题**：`protocol: Scene 1.1 的 objects[].pose 与 la 坐标契约对齐`

**正文**：

> la 的 `coordinates.py` 只接受 `world_root`、米、单位四元数、且 `calibration_revision` 与部署一致的
> 三维目标；`camera_optical`/`image_uv` 一律拒绝并返回原因。
> 请 txc/ml 确认 `Scene 1.1` 的 `objects[].pose` 字段名与单位与本契约一致，并在 `protocol.py` 注释中
> 指向 `zhike/execution/DEPTH_CONTRACT.md`；联调样例见 `zhike/execution/examples/integration/`。
