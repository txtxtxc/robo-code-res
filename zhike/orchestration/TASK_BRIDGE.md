# TaskCoordinator：从已核验理解到主运动 Agent 的任务队列

`task_bridge.py` 是独立任务协调器，不读取 `FaceState.state`、`confirm_open` 或屏幕的
`execution_authorized`。`confirm` 只锁定候选计划；`dispatch` 另要求操作员确认，调用已注入的
运动客户端，绝不调用 `arm` 或调整硬件阈值。运动服务继续负责真机授权、技能白名单和执行期校验。

```python
coordinator = TaskCoordinator(motion_client, routes={
    "water": {"source_id": "S1", "drop_id": "D_PICKUP", "arm": "left",
              "skill_profile": "现场已验证的技能名", "action": "transfer_one"},
    "sprite": {"source_id": "S2", "drop_id": "D_PICKUP", "arm": "right",
               "skill_profile": "另一已验证技能名"},
})
plan = coordinator.prepare(understanding, frame, observations)
context = plan["confirmation"]  # 原样展示并保存，不在用户确认迟到后重新读取替换
coordinator.confirm(context)
coordinator.dispatch(context, operator_confirm=True)
status = coordinator.poll()
coordinator.stop()  # 不受确认过期限制；可与慢 submit 并发
```

`TaskCoordinator(motion_client, routes, *, clock_ms=None, confirmation_ttl_ms=30000,
observation_ttl_ms=5000, max_tasks=20)`；客户端只需 `submit(command)`、
`poll(command_id)`、`stop(command_id)`。各调用返回直接 feedback 字典，或 `{feedback: ...}`。
异常抛出 `TaskBridgeError`（参数/阶段错误）；已发出的网络异常记录为 `unknown`，保留在途 ID。

`prepare(understanding, frame, observations, routes=None)` 的输入要求：

- understanding：`state="ready"`、非空 `session_id`/`turn_id`、`tasks` 列表；
  `_input_revision` 或 `input_revision` 为非负整数，否则使用 `order_version`，默认 0。
  task 为 `{item_id, quantity, operation}`；操作支持 `set_quantity`、`add_quantity`、
  `remove_item`。先合成为完整当前订单，再为每份物料独立生成一条 `execute_task` 命令。
  未带 operation 时视为该物品数量设定，保留其他物品。新会话从空订单开始。
  一个周期一旦 dispatch，进入终态后下一轮新输入也从空订单开始，避免已发放物品
  混入追加需求而重复投递；仅尚未 dispatch 的候选计划之间增删改继承整单。
- frame：`frame_id`、64 位小写十六进制 `image_sha256`；若含 `_image: bytes` 则再次核验内容。
  本层不重复采图，也不调用视觉模型。上游 provider 必须已经验证这些元数据对应真实图像。
- observations：列表；每条必须携带 `item_id`、`source_id`、非空字符串 `target_id`、
  `reliable=true`、`captured_at_ms`、`session_id`、`turn_id`、`frame_id`、`image_sha256`。
  同轮、同帧、同 hash、未过期才可用；时间戳与 clock_ms 同为 Unix 毫秒。
  每项配置的物料和 source 必须恰好有一条可靠观测；明确物品名称也不能跳过这个核对。
  菜单卡分类结果本身不能作为实物来源观测，provider 必须真正核验对应 source。
- routes：item_id 到 source/drop/arm/profile 的显式映射；source 形如 S1、drop 形如 D_PICKUP；
  arm 仅 left/right，action 首版仅 transfer_one。配置缺失、歧义、动作未支持均拒绝，
  不猜测坐标、料位、机械臂或技能。默认只串行，不宣传双臂并行。

`snapshot()` 含 `state`、`order`、`commands`、`confirmation`、`completed_tasks`、
`active_command_id`、`feedback`、`error`。快照为深拷贝，修改不会改变内部计划。
确认 context 完整绑定会话、轮次、输入 revision、计划版本、帧编号/hash、完整计划 digest、
随机确认编号和有效期；缺字段、增加字段、任意修改和过期均拒绝。

`invalidate(reason="input_changed")` 必须在开始慢视觉/重新理解**之前**调用。无在途命令时
撤销候选计划；有在途命令时保留 ID 并锁定 unknown，禁止新计划覆盖，也不自动发送下一份。
需 poll 查明旧命令终态或 stop，不能因超时重新投递。提交前先保留 command_id，HTTP 期间
释放协调锁；stop 可进入，迟到的旧请求响应由 generation 和 command_id 共同丢弃。

`poll()` 完成当前命令后，下一次 poll 才发送下一份；任何 failed/rejected/stopped 都截断后续。
每次发送下一份前重新检查原观测年龄；若超过 5 秒，队列停止并要求重新采图/规划，不能继续
复用旧画面。部分完成数量需在 UI 明示，后续新轮次应明确用户剩余需求，不能整单自动重试。
同一 session/turn/input_revision 一经 dispatch，无论成功或失败都不可重新 prepare 重放。

### 每份任务前重新观察

`refresh_observations(frame, observations)` 只在 `state=running`、`active_command_id=null`
且仍有待发命令时接受。Runtime 在首个取放耗时超过 5 秒时，应先 poll 获得该命令终态，
再取一张新图并识别；刷新成功后再 poll 派发下一份。不放宽原 TTL。

刷新必须有新的 frame_id、有效 hash、同一会话/轮次及未过期的可靠观测。
每个剩余任务的 item_id/source_id/target_id 必须与原确认完全一致，不能临时换物或换料位；
已经全部执行完的物料无需继续出现在画面中。若缺目标、身份变化、重复候选、帧绑定错误或
时间失效，队列进入 failed，旧观测清空，不得再 poll 绕过。重新规划应明确剩余需求。

刷新不改变原始 commands 或 confirmation，它仅更新下一次发送前的来源身份与时效证明；
原指令的 reference_id 仍指向用户确认时的意图原图，最新核对帧由 `scene_evidence` 单独记录。
真正运动规划若需要当前图像/位姿，仍由主运动 Agent 在执行期使用真实感知处理。
快照新增 `next_index`（零起始）、`remaining_tasks`、`scene_evidence` 供 Runtime 判断刷新边界。

`completed` 只表示所有控制命令报告完成。快照 `placement_verified`、`safe_for_pickup`
始终为 false；实物交付核验尚需独立来源。协调器本身不持久化；页面重连应继续使用同一
服务对象，服务进程重启后必须先向主运动 Agent 核对 journal 和在途状态，不能自动恢复投递。

离线验收：`python -m unittest discover -s tests/orchestration -p "test_task_bridge.py"`。
测试覆盖多物品数量、增删改单、严格确认、防重发、同帧来源证据、失败截断、观测失效和
慢提交期间 stop；不代表真实定位、真实技能和真机测试通过。
