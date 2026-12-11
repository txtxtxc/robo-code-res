# 知客执行版块（版块三 / la）

动作适配、双臂执行、组装技能与反馈语义。本目录是 la 的唯一修改范围；
真机尚未接入，**当前所有能力数字来自 mock 与 fake gateway，不代表真机已验证**。

依据：官方《Using the Prime Lite MCP Server》指南 1.1（26 页）与 la 团队任务书
（均为本地资料，未放入公开仓库，避免把主办方文档与内部任务书公开）。
团队自定义“协议 1.1”与指南“1.1”是两个版本体系。

仓库：`https://github.com/txtxtxc/robo-code-res`，la 永久分支 `la_execution`
（所有 la 提交都在此分支；每天先 `git merge origin/main` 再开工）。

## 1. 责任边界（不做的事）

- 不重写逆运动学、ROS 驱动或高频电机控制；30 Hz 插值流由官方 `motion_server` 产生，100 Hz 运控在下层。
- 不用 Agent/HTTP 循环模拟 30 Hz 控制流；本层只发“目标”，由服务端插值。
- 不训练 VLA、不调运动控制参数、不绕过 `arm`。
- 不拥有订单、确认、库存账本（txc）以及视觉核验（ml）；本层只提供提案执行与执行反馈。
- 不擅自替 txc 提交公共协议、不在本目录复制 `zhike/protocol.py`。

## 2. 环境与运行

| 项 | 值 |
|---|---|
| 语言 | Python ≥ 3.10（语法按 3.10 兼容编写） |
| 本机实测 | Python 3.12.16 |
| 运行时依赖 | 仅标准库（mock 与全部单元测试） |
| 真机依赖 | txc 的 `zhike/infrastructure/mcp_gateway.py`（`list_tools/call_tool/close`）与 `mcp` SDK，由版块四统一管理 |
| 运行数据 | `runtime/execution/`（账本、demo 产物），不进版本库 |

```bash
# 全部单元测试（228 个，约 13 s）
python -m unittest discover -s tests/execution -t tests/execution -v

# mock 自检演示：双臂并行 / 资源冲突 / 拧盖 / 1.0 兼容 / 停止 / 产物检查
python -m zhike.execution.demo --mode mock --scenario dual
python -m zhike.execution.demo --mode mock --scenario shared
python -m zhike.execution.demo --mode mock --scenario cap
python -m zhike.execution.demo --mode mock --scenario legacy
python -m zhike.execution.demo --mode mock --scenario stop
python -m zhike.execution.demo --mode mock --scenario artifact
python -m zhike.execution.demo --mode mock --scenario health

# 一键巡检（离线 mock）：能力 + 只读探测 + health + 样例任务 + 账本
python -m zhike.execution.selfcheck
python -m zhike.execution.selfcheck --json report.json --out report.md
```

`demo` 只用注入时钟与 mock 驱动，不连接真机、不需要 ROS 2、不发送任何真实运动命令。

## 3. 目录

```text
zhike/execution/
  __init__.py          # 导出 RobotAdapter / build_adapter / inspect_artifact / Journal
  adapter.py           # RobotAdapter：唯一对外类，版本严格区分
  executor.py          # 单写入队列、静态校验、资源复核、逐任务反馈
  drivers/
    base.py            # 驱动抽象 + ToolTransport（mock 与 MCP 共用同一套阶段编排）
    mock.py            # 注入时钟模拟：联合目标、单目标取消、失败/未知/停止注入
    mcp.py             # 官方 MCP 工具封装 + 只读 probe
    organizer.py       # 官方开发包适配入口，委托同一 MCP 通道
  coordinated_motion.py# 联合关节目标编译/提交/轮询、阶段编排与逐任务归并
  skills.py            # 白名单 profile、前置条件、执行请求编译、路线匹配
  resources.py         # arm/source/drop/zone/fixture/object 资源命名与冲突
  journal.py           # 提交意图先落盘、幂等比对、重启恢复
  health.py            # 健康快照与看门狗规则（只读、只建议，不自动 hold/stop）
  SKILL_CATALOG.md     # 技能目录与给 txc 的编排契约、需要协议扩展的项
  artifact_parser.py   # .jyson/PhysBrain 调查表、坐标/单位/版本校验
  clock.py             # SystemClock / ManualClock
  errors.py            # 错误码与异常类型
  demo.py              # python -m zhike.execution.demo
  grasp_compare.py     # 抓取策略对比：记录校验 + 统计 + Markdown 报告（不产生运动）
  coordinates.py       # 三维目标与坐标契约：world_root/米/四元数/标定版本、像素→世界变换
  calibration_io.py    # 读官方 lite_config/calibration.yaml，核对 16 轴映射（缺/多/方向/夹爪端点）
  teach_in.py          # 现场关节记录 → 动作包 profile（校验、默认 mock-only、--real 需证据）
  mcp_smoke.py         # MCP 8765 只读检查：initialize/tools/list/capabilities/get_status，不碰运动
  probe.py             # arm 之前的只读探测清单（不调用 arm/move/gripper/stop）
  selfcheck.py         # 一键巡检：能力 + 探测 + health + 一条样例任务 + 账本
  AUDIT.md             # 自查报告：修复项、回归测试与已知限制
  TXC_HANDOFF.md       # 给 txc 的一页交接：合并 PR、gateway 接口、协议扩展、部署配置
  ISSUES.md            # 可直接粘贴的协议 Issue 文本（+ 一条 Scene 对齐）
  ACTION_PACKS.md      # 动作包规格：包结构、选包规则、MVP 三包、现场录点流程
  TELEOP_STUDIO.md     # 官方 VR TeleopStudio 对接分析：能力、ROS 接口、MCP 缺口、待确认清单
  DEPTH_CONTRACT.md    # 给 ml 的深度与坐标字段契约
  PROBE_CHECKLIST.md   # 真机只读探测清单（手工检查 + 判定规则 + 记录表）
  RUNBOOK.md           # 现场运行手册：arm 前检查 → 单臂 → 双臂 → 拧盖 → 证据清单
  ASSEMBLY_SHEET.md    # 装配记录表：16 维关节、夹爪实测、头部相机、上电检查、阶段验收
  EMERGENCY_CARD.md    # 口袋应急卡：症状→断电/排查/话术，A5 打印
  SAFETY.md            # 安全要求符合性检查：7 条手册要求逐条对照，缺口与现场动作
  DEMO_SCRIPT.md       # 8 分钟路演脚本骨架（时间轴、演示细节、降级话术、答辩五问）
  FIELD_TODAY.md       # 到场 60 分钟清单：studio 自检→标定核对→录点→生成包→MCP 缺失时怎么办
  experiments/         # 抓取对比实验计划/记录卡/示例报告（records/ 已忽略，不入库）
  examples/integration/ # 联调 fixture：红绿杯命令（1.0/1.1）、拧盖命令、Scene 1.1
  examples/packs/      # 动作包骨架：pick_cup_left / place_cup_left / cap_place（占位值、mock-only）
  examples/            # 示例配置与模拟技能 profile
tests/execution/       # 幂等、批处理、部分失败、未知、重启、停止、组装、产物、MCP、健康快照、抓取对比
```

## 4. 对外接口（`zhike.execution.RobotAdapter`）

构造：`RobotAdapter(config: dict)`，配置见 `examples/config.mock.json`。

| 方法 | 返回 | 说明 |
|---|---|---|
| `capabilities()` | RobotCapabilities（1.1 含 1.0 字段） | 能力默认 false；未验证双臂时 `max_parallel_tasks=1` 并显示降级 |
| `submit(command, now_ms)` | RobotFeedback | 静态校验并落账后立即返回 `accepted`/`rejected`；动作在工作线程执行 |
| `poll(command_id, now_ms)` | RobotFeedback | 从内存记录或账本读取；未知命令返回 `unknown`，不伪造成功 |
| `request_stop(command_id, now_ms)` | RobotFeedback | 直达驱动停止通道，不排队；不支持时 `STOP_UNSUPPORTED` |
| `inspect_artifact(artifact, context)` | `{status, reason, profile_id, investigation}` | 只判断可映射性，不驱动硬件 |
| `health(now_ms)` | 健康快照 dict | 只读、只给建议；不自动 hold/stop/arm（供调度层做安全监督） |
| `probe_readonly(now_ms)` | 只读探测报告 dict | arm 之前的 11 项检查；不调用 arm/move/gripper/stop |
| `recovered_commands()` | list | 启动时被标 unknown 的在途命令，交 txc 显示待核对 |
| `arm(confirm)` / `disarm()` / `status()` | dict | 现场人工操作；程序内不存在自动 arm 路径 |
| `close()` | None | 停工作线程、关驱动、关账本 |

参数非法抛 `ValueError`；配置缺项抛 `ConfigError`（`RuntimeError` 子类）；驱动未配置抛
`DriverNotConfigured`。命令受理后的设备异常一律通过 RobotFeedback 回传。

### 4.1 健康快照 `health()` 与安全监督器

`health(now_ms)` 返回一份可 JSON 化的快照：`available / armed / stopped / planning /
plan_progress / last_plan_error / downstream / grippers / in_flight / unknown_commands /
progress_stalled_s / alerts / advisory_only`。

- **只读 + 只建议**：`alerts` 每条都带 `suggested_action` 与 `advisory_only: true`，
  本层**不会**自动 `hold/stop/arm`，也不会重发在途命令；是否暂停/停止由 txc 决定。
- 规则（阈值在 `config.health`，默认 10 s / 8 s / 120 s）：

| code | 触发条件 | severity | 建议 |
|---|---|---|---|
| `DRIVER_UNREACHABLE` | `get_status` 取不到 | critical | 人工核对，勿盲发 |
| `PLAN_ERROR` | `last_plan_error` 非空 | critical | 查规划后端，勿重试循环 |
| `NOT_ARMED_WITH_RUN` | 有在途任务但未 arm | critical | 人工核对（stop 后不会自动 arm） |
| `GRIPPER_ABORTED` | 夹爪 `aborted` 非空 | critical | 人工复核，勿循环重用 |
| `PLANNING_STUCK` | `planning.elapsed_s` 超阈值 | warn | 建议 hold/stop，由人决定 |
| `PROGRESS_STALLED` | `plan.progress` 长时间不变 | warn | 建议 hold/stop，由人决定 |
| `GRIPPER_STALE` | 夹爪反馈 `stale_feedback`/`no_feedback` | warn | 查反馈链路，禁止重试闭合 |
| `UNKNOWN_IN_FLIGHT` | 账本里有 unknown 命令 | warn | 待核对，禁止自动重放 |
| `LONG_RUNNING` | 在途超过 120 s | info | 人工查看 |
| `STOPPED` | 服务端已停止 | info | 需现场人员重新 arm |

技能清单与"给 txc 的编排契约"见 [SKILL_CATALOG.md](SKILL_CATALOG.md)（含需要协议扩展的项：不自行新增字段，
先提 Issue 给版块四）。

### 4.2 三维目标与坐标契约

`coordinates.py` 规定 la 只接受 **world_root、米、单位四元数、标定版本一致** 的三维目标；
`camera_optical`/`image_uv` 一律拒绝（需要标定变换或本身就是二维），
`pixel_to_target()` 必须收到显式标定对象（`translation_m` + `orientation_xyzw` +
`calibration_revision`），缺失返回 `TRANSFORM_UNAVAILABLE`，不猜偏移。
字段清单与责任划分见 [DEPTH_CONTRACT.md](DEPTH_CONTRACT.md)。

### 4.3 只读探测（arm 之前）

`probe_readonly(now_ms)` 跑 11 项检查：服务可达、工具清单、模式与坐标帧、规划后端、arm 状态、
关节、末端、夹爪、头部图像、深度、状态查询延迟；结论分 `pass/degraded/block`，
有 `block` 就不能进入 arm 阶段。**全程不调用 arm/move/gripper/stop**。
手工检查（ping、端口、curl 握手、DDS domain、安全条件）与记录表见
[PROBE_CHECKLIST.md](PROBE_CHECKLIST.md)；mock 演示：`python -m zhike.execution.probe --mock`。

## 5. 版本严格区分

- `config.protocol_version` ∈ {`"1.0"`, `"1.1"`}，命令 `schema_version` 必须完全一致，否则
  `PROTOCOL_VERSION_MISMATCH`。
- 1.0 命令里出现 1.1 语义（`plan_id`/`tasks`，或 targets 里的 `skill`/`skill_profile`/
  `partner_target_id`/`attributes`/`reference_id`）→ 拒绝。
- 1.1 的 `execute_task` 恰好一个 task、`execute_batch` 至少两个；新动作的旧 `targets` 必须为空；
  旧动作在 1.1 下 `tasks=[]` 且 `plan_id=null`。
- `point`、`return_ready` 目前没有通过验证的技能 profile → `UNSUPPORTED_ACTION`，不用近似动作冒充。
- 1.1 反馈追加 `task_results`；1.0 反馈只保留旧字段。

## 6. 双臂：一个时刻只有一个目标

- 阶段程序由 `coordinated_motion.prepare_stage_list` 合并：同一序号、不同臂、资源不相交的 joint 阶段
  合成**一次** `move_joints_linear(named=左+右)`；夹爪阶段仍是独立命令并逐阶段等待完成。
- 阶段数不一致或存在资源冲突时退化为串行，并在反馈 detail 说明原因。
- 合并阶段中某任务失败后，后续联合目标只保留仍存活任务那条臂的关节，绝不带着已死任务的臂继续动。
- `move_pose_global` 只允许单臂；两个全局规划请求并发冒充双臂被显式拒绝。
- `max_parallel_tasks=2` 仅表示一个协调技能可承载两项任务，不表示可同时发两条运动目标。
- 能力未验证时 `supports_dual_transfer=false`、`max_parallel_tasks=1`，界面显示串行降级。

## 7. 资源与冲突

固定命名：`arm:left`、`arm:right`、`source:S1`、`drop:D_LEFT`、`zone:shared`、`fixture:F_CAP`、
`object:<target_id>`。profile 提供所经区域，不只锁目标位置。

批内冲突策略 `batch.conflict_policy`：

| 值 | 行为 |
|---|---|
| `reject`（默认） | 资源冲突 → `RESOURCE_CONFLICT`，交调度层重新排队 |
| `serialize` | 冲突批次按串行执行，detail 写明降级原因 |

不同交付位也必须有不相对交的已验证路线才算可并行；示例里 `transfer_one.mock` 走 `zone:shared`，
`transfer_one.isolated.mock` 才用于演示并行。

## 8. 技能 profile 与组装 cap_bottle

`examples/skills/*.mock.json` 全部 `simulated=true`，只能在 `mode=mock` 使用；真机模式会
`SKILL_PROFILE_UNVALIDATED`。真机需要新增 `validated=true`、`simulated=false` 的 profile，
并把关节数值与 `poses` 按现场标定填写（未标定时 `CALIBRATION_MISSING`）。

`cap_bottle` 是分阶段状态机：定位 → 接触/夹持 → 对轴 → 受控旋合（分段）→ 重新夹持 → 再旋合 →
判定 → 退出。夹具固定瓶身 + 单臂转盖的方案不算双臂协同。
**不承诺**力控装配或扭矩验收：电流上升可能是卡住或歪拧；只完成放盖时必须报告“放盖”。
示例 profile `validated=false`，`supports_cap_bottle` 默认 false。

## 9. PhysBrain 产物与 `.jyson`

指南没有定义 PhysBrain 空间 API 或 `.jyson` 格式，因此：

- 只做 `json.loads`，绝不 `eval/exec`；能 json.load 不等于可执行。
- `inspect_artifact` 返回 `mapped` 只表示“可映射到白名单 profile”，仍需标定、能力、已确认订单与现场条件。
- 二维 trace、像素单位、`image_uv`/`camera_optical` 坐标系 → `unsupported`（登记为实际缺口，不伪装三维轨迹）。
- `format_version` 未登记 → `unsupported`；`content_sha256` 不一致、四元数非单位长度 → `invalid`；
  大小超限、非 UTF-8、非 JSON → `invalid/unsupported`。
- 返回的 `investigation` 按任务书调查表记录原扩展名、顶层键、关节编号声明、轨迹时间语义、场景关联。

## 10. 持久化、停止与重启

- 提交前先把 command 的规范化内容与意图写进账本（JSONL，可选 fsync）；同 ID 同内容 → 返回已有记录，
  不产生第二次执行；同 ID 不同内容 → `COMMAND_CONFLICT`。
- 进程重启：在途命令一律标 `unknown`（`RECOVERED_UNKNOWN`），`recovered_commands()` 交给 txc 显示待核对，
  **禁止自动重放**。
- `request_stop` 直接调驱动停止通道；只有服务端确认收到停止后，本地才停止提交后续阶段。
  不支持时返回 `STOP_UNSUPPORTED` 并提示使用现场已确认的停止流程，界面不得写“急停成功”。
- 能力清单 `safe_for_pickup` 恒为 `null`：本层无法证明已停稳并退出交付区。
- `arm` 只由现场人员显式调用；stop 或重连之后不会自动重新 arm。

## 11. 已跑通 / 未验证

已跑通（离线，可复核）：

1. 双臂联合目标：一次 `move_joints_linear` 内左右臂关节，5 个阶段合并，两任务各自 completed。
2. 共享交付位/共享区冲突：默认拒绝；`serialize` 下串行完成。
3. 单臂失败、空夹、夹爪护栏、夹爪反馈 stale、阶段超时（unknown）逐任务报告。
4. 停机：支持时 cancelled、不支持时 `STOP_UNSUPPORTED` 且不伪造已停；stop 后拒绝继续动作。
5. 幂等、重启恢复、禁止重放。
6. 1.0/1.1 严格版本区分与旧命令兼容。
7. `.jyson`/PhysBrain 产物的 mapped/unsupported/invalid 判定。
8. MCP 驱动路径（fake gateway）：只读 probe、工具发现、真机模式 stage 流程、网关异常结构化。
9. 健康快照 `health()`：在途任务、进度停滞、夹爪异常、未知命令、stop 后状态都会进 `alerts`，
   且全部标 `advisory_only`；20 个专项测试覆盖规则与快照形状。
10. 技能目录与编排契约（SKILL_CATALOG.md）：现状、失败码重试策略、需要协议扩展的两项（已写成 Issue 草案）。
11. 坐标契约（coordinates.py）：world_root/米/单位四元数/±10 m/标定版本一致才接受；
    `camera_optical`/`image_uv` 拒绝；像素→世界必须显式标定对象（23 个测试）。
12. 只读探测（probe.py）：11 项检查、pass/degraded/block、`probe --mock` 可演示；
    全程不调用 arm/move/gripper/stop（8 个测试含"绝不动作"断言）。
13. 一键巡检（selfcheck.py）：能力 + 探测 + 样例任务 + health + 账本串成一份 JSON/Markdown 报告，
    开赛前或改配置后跑一次即可确认离线链没坏（7 个测试）。
    注意：默认示例配置会如实报告"深度不可用"缺口，因此退出码为 1；想看全绿用
    `--config` 指向一份 `head_camera=realsense` 的模拟配置。
14. 自查修复（9 个回归测试钉住）：`close_gripper` 默认 `min_opening_m=0.0`（不再发负数）；
    ManualClock 无人推进时阶段快速返回 unknown 而不是死循环；`driver=real` 别名；
    配置层 ValueError 变成 `rejected` 而不是抛给调用方；1.0 能力清单不再带 `notes`；
    selfcheck 只接受 mock（CLI 明确报错而非 traceback）；stop 只对在途命令记账。
15. 联调 fixture（`examples/integration/`，4 个文件）由 11 个测试压测：红杯+绿杯 1.1 批处理、
    拧盖命令、1.0 `dual_transfer` 都能在 mock 下跑到终态；1.1 命令在 1.0 适配器上必须被拒。
    这轮 fixture 反向压测又发现两个真 bug（见 `AUDIT.md` 第 7、8 条）。
16. 鲁棒性：6 个 fuzz 测试对命令/产物/坐标/账本/profile/健康快照随机注入垃圾，只允许结构化
    拒绝；8 个盲区测试覆盖 organizer 委托、`pose_global` 两条路径、`gripper_set`、账本状态
    与 demo CLI。fuzz 抓到第 9 个缺陷（账本坏行 `TypeError` → `JournalError`）。

未验证（真机相关，不能声称已实现）：

1. 官方 `tools/list` 实际工具与 `inputSchema`；`mcp_usage.md` 未取得。
2. 现场 `capabilities`、关节限位、零位、速度限位、标定文件与台面可达区域。
3. 双臂能否真正同时受理一个联合目标（指南只文档化了 `move_joints_linear(named=左+右)` 入口）。
4. 夹爪与手臂运动是否可重叠、两夹爪是否可同时动作；首版按阶段等待。
5. `close_gripper` 的 `held` 只是开度启发式，不是力/牢固抓持证明；电流标定未确认。
6. 拧盖的真实可行性：夹持、对轴、分段转腕、重抓、扭矩判据全部待现场实验。
7. ESL/物理急停不存在；现场必须保持电源可达与人员在工作区外。
8. 真实 PhysBrain 接口与 `.jyson` 样例。

## 12. 抓取策略对比（实验脚手架）

主办方方向 3。工具只做记录与统计，不产生运动；实验计划见
[experiments/grasp_compare.md](experiments/grasp_compare.md)，现场填表用
[experiments/grasp_record_cards.md](experiments/grasp_record_cards.md)，报告格式见
[experiments/grasp_report_example.md](experiments/grasp_report_example.md)
（示例为 `mode=mock` 模拟数据，不是真机结果）。

```bash
python -m zhike.execution.grasp_compare add --record my_record.json
python -m zhike.execution.grasp_compare validate
python -m zhike.execution.grasp_compare summarize --out experiments/records/report.md
python -m zhike.execution.grasp_compare digest --out experiments/records/digest.md
```

- 两种策略：`one_step_close` 与 `two_step_approach`；每组「物品 × 策略」≥10 次。
- 成功口径写死在 `validate_record`：`phase=contact` + `held=true` + 视觉核验 `lifted=true`，
  缺一项不能写 success；mock 记录不得引用真实视觉证据。
- 统计按 `mode`（mock/real）分开，**不合并成一个“真机成功率”**；失败分
  `empty/aborted/dropped/unknown` 四类。
- 记录默认写 `experiments/records/grasp_records.jsonl`，已加入模块 `.gitignore`，不入库。

## 13. 交接

- 给 txc：`capabilities()` 全字段、错误码清单、`recovered_commands()`、`inspect_artifact` 结果形状、
  资源命名约定、`config` 示例。真机能力未验证前保持 false。
- 给 ml：la 需要 `target_id`、`source_id`、`drop_id`、三维目标（米，注明 `frame_id`/标定版本）、
  `expected_scene_id`；能证明的只有“控制阶段完成”，放置/领取证据由 ml 与 txc 判定。
- 给 ctl：语言层不生成关节动作；`skill`/`partner_reference` 由计划层转成 `skill_profile`。

## 14. 缺项（2026-12-10 核对）

1. 团队仓库已克隆并可读，当前有 4 个分支：`main`（集成分支，受保护）、`Vision`（已并入 main）、
   `la_execution`（本模块永久分支）、`ctl_language`（语言模块，未合并）。
   **仍没有 `develop` 集成分支、没有 `config/team_branches.json`**；根 `.gitignore` 已存在，
   屏蔽 venv / 缓存 / `*.jpg` `*.png` `*.pdf` / `.pydeps*` / `*.task`。
2. 无 txc 的 `zhike/protocol.py`，因此 `validate_message/canonical_json` 未接入；本模块内部只做执行侧
   字段校验与账本内容比对（不是公共协议实现）。
3. 无 `zhike/infrastructure/mcp_gateway.py`、无机器人侧主机（成员另一台 Ubuntu）地址/token、
   无现场开发包，MCP 路径仅用 fake gateway 验证。
4. 推送与 PR 需要仓库写权限：本机 git 未存 GitHub 凭据，`gh` CLI 也未安装，因此 PR 需成员或 txc
   在网页创建（目标分支暂为 `main`）。
5. 本目录文档与代码在 `main` 上为 204 项测试的版本；动作包（`ACTION_PACKS.md`、`examples/packs/`）
   与 209 项测试只在 `la_execution` 分支，**合并前请以该分支的 README 为准**。

