# 执行完成证据与人工恢复

运动完成由当前运行/授权状态和新鲜实测误差共同确认，不使用 plan.progress=1 作为到位证据；plan=null 的关节直通路径可按实测误差完成。

配置 limits 中新增的软件验收判据如下。它们不代表官方机器人精度，不修改运动控制器限位、增益、速度或力矩；现场标定后再评估是否适合动作包。

| 配置 | 默认 |
| --- | --- |
| motion_feedback_max_age_s | 0.2 秒 |
| joint_completion_tolerance_rad | 0.02 弧度 |
| pose_completion_position_tolerance_m | 0.01 米 |
| pose_completion_rotation_tolerance_rad | 0.05 弧度 |

关节反馈兼容 names/positions 与官方 joints{name:{position}}。需要 armed=true、downstream.available=true、state=RUNNING、authorized=true；如提供 active_source，它不可为空。字段缺失会报告 unknown 并隔离后续新目标。

2026-12-12 gateway_smoke 的真实形状样例中，EE 每臂 age_s=null、velocity_estimated=true；该信息无法证明 TF 位姿新鲜。本版本会拒绝这种 pose_linear 预检，pose_global 完成核验会 unknown。不能把离线测试通过称为真机 pose 已打通；需要官方提供可验证的新鲜 EE 时间或关联到当前目标的关节计划及实测到位证据。不得伪造 age、套用旧 progress 或猜测完成。

unknown 冻结当前唯一目标流及已排队任务。RPC 超时同样 unknown，因为丢失回复无法排除服务端已受理。stop 失败撤销软件后续派发，机械状态仍未知。close 撤销未派发阶段，不宣称已机械停稳。

人工恢复步骤：

1. 用现场确认的官方停止流程处理旧目标，并由操作人员核对工作空间、物品与机构状态，记录外部复核编号；不要把未知动作改成 completed。
2. 关闭旧实例，重新创建 RobotAdapter，使用原账本。新实例仍会隔离尚未复核的 unknown。
3. 只有明确现场确认后，调用 `adapter.confirm_dispatch_recovery(confirm=True, command_ids=[全部未复核的未知ID], review_note="现场复核编号与结论")`。该方法只读检查 stopped=true、armed=false 和新鲜关节反馈。未满足、记录失败或已有动作执行的实例均拒绝恢复。
4. 成功只追加 dispatch_review 证据并解除新命令的本地派发隔离。旧结果与幂等记录保留 unknown；不会 arm、重放、移动或替操作人员确认安全。后续 arm 必须另行人工明确授权。

测试只使用假网关与 mock；不连接机器人。执行 `python -m unittest discover -s tests/execution -p 'test_*.py' -q`。
