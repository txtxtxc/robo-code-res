# la 现场运行手册（真机阶段）

适用：机器人侧主机（成员的另一台 Ubuntu）已按指南起好 `lite_frame_service` + `motion_server`，
txc 已注入 gateway。**本手册不替代导师/主办方的现场指令。**

角色：现场人员（导师或同学）负责 arm、电源、人员站位；操作者（la）只按本手册发命令、记录证据。
原则：没有物理/软件急停，唯一立即停止是断电；`stop` 不保证立即停住；拿不准就停下、记 unknown、人工核对。

---

## 阶段 A｜到场只读（不 arm，不动作）

> 新增前提（2026-12-11）：机器人 PC 上跑的是官方 **VR TeleopStudio**。先确认 studio 自检与标定，
> 再谈 MCP。studio 的网页控制台只监听 `127.0.0.1:8766`，MCP 8765 是否存在**必须先验证**（见 `TELEOP_STUDIO.md`）。

| # | 检查 | 命令 / 做法 | 通过标准 | 失败先做什么 |
|---|---|---|---|---|
| A0 | studio 自检 | `./start_vr.sh --check`（只读）；网页 `127.0.0.1:8766` 能打开 | 自检绿、页面能进 | 让同事按 `./build_vr.sh` 重建，别自己改 |
| A1 | 主机状态 | 问同事：`check_build.sh`、`select_domain.sh`、`source tools/env.sh` 是否跑过 | 两条都绿、domain 是团队号 | 让他先跑脚本，别在这边改代码 |
| A2 | 网络 | `ping <robot_pc_ip>`；`Test-NetConnection <ip> -Port 8765` | 有回包、端口通 | 修网络/网段；只有 8766 说明 MCP 没起 |
| A3 | 协议握手 | `python -m zhike.execution.mcp_smoke --url http://<ip>:8765/mcp`（只读） | 会话头有、15 工具齐、capabilities 有 `pose_frame` | 401/403=token；超时=地址/网段；缺工具=启动参数 |
| A4 | 工具清单 | `tools/list` | 15 个必需工具都在 | 确认部署与启动参数 |
| A5 | 能力 | `capabilities` | `pose_frame=world_root`、`available_modes` 非空 | 帧不对 → 位姿接口不可用 |
| A6 | 标定核对 | `python -m zhike.execution.calibration_io --calibration lite_config/calibration.yaml` | 16 轴齐全、无 missing/extra、退出码 0 | 缺轴/多轴 → 回到 studio 重新标定，不手改文件 |
| A7 | 一键探测 | `RobotAdapter.probe_readonly()` | `block=0`（degraded 可接受） | 按报告建议逐项修 |
| A8 | 记录 | 存 probe JSON + 标定核对表 + 时间/人员/IP/domain | 有文件、有结论 | — |

```bash
# 不需要真机，先看报告长什么样
python -m zhike.execution.probe --mock
```

```python
# 真机（gateway 由 txc 注入后）
from zhike.execution import RobotAdapter
adapter = RobotAdapter(config_with_gateway)
report = adapter.probe_readonly()
print(report["ok"], report["summary"], report["recommendations"])
```

**A 阶段只要有一个 `block` 就不进入 B。**

---

## 阶段 B｜单臂单份（第一次真正动作）

前提：A 全通过、导师在场、人员在工作区外、电源伸手可及、`speed_scale=0.1`。
studio 侧先确认：遥操会话已停用（`vr_teleop/enable false`）、数据源锁定在关节通路，
否则 START 后遥操会抢占数据源；阶段看 `/vr_teleop/hardware_phase` 是否回到 `disabled`。

| # | 动作 | 命令 | 通过标准 | 失败处理 |
|---|---|---|---|---|
| B1 | 人工确认 | `arm(confirm=true)` | `ok:true`，`get_status.armed=true` | 不动作，查 reason |
| B2 | 预位 | `move_joints_linear(named={...}, speed_scale=0.1)` | 轮询到 `plan.progress=1.0` | `planner_unavailable`→只用关节接口 |
| B3 | 张开夹爪 | `open_gripper(arm=left)` | `phase=done` | 卡住读 `aborted` |
| B4 | 接近 | 同上小范围关节/`move_pose_linear`（≤0.15 m） | progress=1.0 | 超过 0.15 m 改全局规划 |
| B5 | 闭合抓取 | `close_gripper(arm=left, min_opening_m=0.004)` | `phase=contact` 且 `held=true` | `done`=空夹；`aborted`=护栏，均停手 |
| B6 | 抬升 | 关节小步 | progress=1.0 | 停，记录 |
| B7 | 放置 | 移到交付位上方 → `open_gripper` | `phase=done`、目标区可见 | 掉料/未到位 → unknown 待核对 |
| B8 | 回撤 | 关节回预位 | progress=1.0 | — |

要点：**每阶段只提交一个目标**；闭合是斜坡，等 `phase` 终态，不要 `sleep` 判完成；
失败/未知**不自动重发**，记录后交给视觉/人工核对。

---

## 阶段 C｜双臂并行（仅在 B 通过后）

前提：单臂已验证；两个任务资源不相交（`arm`/`source`/`drop`/`zone` 不冲突）；
profile 已 `validated=true`；`max_parallel_tasks≥2`；路线经现场确认。

| 检查点 | 期望 | 不满足时 |
|---|---|---|
| 受理 | `execute_batch` 两任务 accepted | 资源冲突 → `RESOURCE_CONFLICT`，交调度重排 |
| 运动 | 一次 `move_joints_linear` 内左右臂关节 | 出现两条独立运动流 = 停止 |
| 反馈 | 两 `task_results` 分别 reported | 缺一项 → 该任务 unknown |
| 部分失败 | 一臂失败，另一臂不重发，只报告受影响任务 | 自动重跑 = 停止 |
| 串行降级 | 共享区/交付位冲突时按串行并说明原因 | 偷偷并行 = 不允许 |

证据：联合目标日志（含 `named` 里左右关节）、两任务结果、视频。

---

## 阶段 D｜拧盖 cap_bottle（可选亮点，风险最高）

前提：同规格瓶/盖、夹具 ID `F_CAP` 到位、导师确认、低速度、演示材料无危险内容物。

阶段：定位 → 夹持（`phase=contact`/`held=true`）→ 对轴 → 受控旋合（分段）→ 重新夹持 → 再旋合 → 判定 → 退出。

| 判据 | 含义 | 写法 |
|---|---|---|
| `phase=contact` + `held=true` | 夹到盖子 | 只能说“夹持接触” |
| `aborted` / `preload_released` | 卡住/歪拧/超力 | 停手，人工复核 |
| 电流上升 | 可能卡住或歪拧 | **不等于拧紧成功** |
| 只完成居中放置 | 放盖 | 写“放盖”，不写“拧盖完成” |

**不承诺力控装配或扭矩验收**；真机 profile 未 `validated=true` 前不启用。

---

## 记录与证据（每阶段都要留）

| 阶段 | 留什么 | 放哪 |
|---|---|---|
| A | probe JSON + 主机信息 | `experiments/records/probe_YYYYMMDD.*`（不入库） |
| B | 命令序列、`get_status` 截图、视频（含一次失败） | 同上 + 交给 txc 的结论写进 HANDOFF |
| C | 联合目标日志、两任务结果、视频 | 同上 |
| D | 每阶段 `phase`/`held`/`aborted`、成功与失败各一次 | 同上 |

抓取策略对比用 `grasp_compare`：

```bash
python -m zhike.execution.grasp_compare add --record my_record.json
python -m zhike.execution.grasp_compare summarize --out experiments/records/report.md
```

---

## 常见 reason 对照

| 文案 | 含义 | 动作 |
|---|---|---|
| `requires confirm=true` | 未 arm | 找现场人员确认，不自动补 |
| `farther than 0.15 m` / `0.6 rad` | 小范围位移越限 | 改 `move_pose_global` 或分成经过验证的段 |
| `planner_unavailable` | 规划后端没起 | 只用关节/小范围接口，或启动 move_group |
| `policy '...' drives the joint channel` | 策略占用通道 | 先 `set_active_policy("")` |
| `not a RealSense` | 头部不是 D435i | 深度不可用，登记缺口 |
| `no frame` | 取图服务没起 | 查 `lite_frame_service` |
| `stale_feedback` | 夹爪反馈过期 | 查 `/joint_states`，不循环重试 |

---

## 停止与异常

- 立即停止：**断电**（现场人员执行；电源必须伸手可及）。
- 正常退出：`./tools/safe_stop.sh`（不要 Ctrl-C 或杀进程）。
- `stop()`：停止流、取消规划、解除 arm；不保证机械立即停住，界面只显示“已请求停止”。
- 链路断/超时：状态记 `unknown`，人工核对，**禁止自动重放**。
- 夹爪卡住：读 `aborted` 原因，人工处理；不循环闭合。
- 任何时候拿不准：停手，记录，找导师。

## 禁止清单（会直接判负的写法）

自动 arm / stop 后自动恢复 / 自动重发失败或未知命令 / 把 `set_gripper(0)` 当抓取 /
靠 `sleep` 判完成 / 拆小步绕过 0.15 m 限制 / 改速度上限 / 把 mock 或“链路通了”写成“真机已验证” /
在演示界面写“急停成功”。

## 答辩证据清单

1. 只读探测报告（block 清零过程）；
2. 单臂取放视频（包含一次失败与处理）；
3. 双臂联合目标日志 + 两任务 `task_results`；
4. 抓取策略对比报告（每组 ≥10 次，含失败分类）；
5. 拧盖实验记录（成功/失败各一，写明“放盖”还是“旋合”）；
6. `AUDIT.md` 的已知限制页（证明没有吹）。
