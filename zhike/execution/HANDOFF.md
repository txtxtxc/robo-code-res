# la 交接报告（执行版块）

日期：2026-12-10　成员：la（动作适配、双臂执行、组装技能）
依据：官方《Using the Prime Lite MCP Server》指南 1.1 与 la 团队任务书（本地资料，未入库）

## 1. 仓库状态（必须先看）

| 项 | 实际值 |
|---|---|
| 仓库 | `https://github.com/txtxtxc/robo-code-res`（公开） |
| 本地克隆 | `C:\Users\30471\Downloads\robo-code-res` |
| **la 永久分支** | **`la_execution`** — 基于 `main`，已合并此前 6 个任务分支的全部 7 个提交；**以后所有 la 工作都提交到这个分支**，不再新开分支 |
| 分支同步方式 | 每天开工先 `git fetch origin && git merge origin/main`（集成分支优先 merge，不改写已推送历史） |
| commit | 见 `git log --oneline`，提交信息 `feat(execution): ...` / `fix(execution): ...` |
| PR #4 | **已合并进 `main`**（merge commit `39b5d4f`，合并时含 10 个提交，到 `c769fce` 为止） |
| 待合 PR #5 | `la_execution → main`：`965592b`（dual_transfer 修复）+ `c98a626`（fixtures/报告模板/txc 交接）+ 同步用的 merge commit。合并后 `la_execution` 与 `main` 重新对齐 |
| `config/team_branches.json` | 不存在（txc 待建） |
| `zhike/protocol.py`（txc） | 不存在 |
| `zhike/infrastructure/mcp_gateway.py`（txc） | 不存在 |
| 根 `.gitignore` | 不存在（txc 待建），本模块自带 `zhike/execution/.gitignore` 忽略 `__pycache__/` 与实验记录 |
| 仓库原有内容 | 仅根 `README.md`，无 `zhike/`、`config/`、`tests/` 目录 |

提交方式：只暂存自己的路径 `git add zhike/execution tests/execution`，不要 `git add .`。
推送由 la 本人在自己的终端执行（Credential Manager 会提示登录），或请仓库所有者把
`liai-work` 加为 collaborator。
此前网络多次中断时留下的离线包（`la-motion.bundle`、`depth-and-probe.bundle`、`patch*/`）
已不再需要，不提交、可删除。

## 2. 变更文件

```text
zhike/execution/__init__.py
zhike/execution/adapter.py
zhike/execution/executor.py
zhike/execution/coordinated_motion.py
zhike/execution/skills.py
zhike/execution/resources.py
zhike/execution/journal.py
zhike/execution/artifact_parser.py
zhike/execution/health.py
zhike/execution/SKILL_CATALOG.md
zhike/execution/grasp_compare.py
zhike/execution/experiments/grasp_compare.md
zhike/execution/coordinates.py
zhike/execution/DEPTH_CONTRACT.md
zhike/execution/probe.py
zhike/execution/PROBE_CHECKLIST.md
zhike/execution/RUNBOOK.md
zhike/execution/ASSEMBLY_SHEET.md
zhike/execution/EMERGENCY_CARD.md
zhike/execution/DEMO_SCRIPT.md
zhike/execution/TXC_HANDOFF.md
zhike/execution/ISSUES.md
zhike/execution/ACTION_PACKS.md
zhike/execution/TELEOP_STUDIO.md
zhike/execution/FIELD_TODAY.md
zhike/execution/calibration_io.py
zhike/execution/teach_in.py
zhike/execution/mcp_smoke.py
zhike/execution/examples/packs/pick_cup_left.json
zhike/execution/examples/packs/place_cup_left.json
zhike/execution/examples/packs/cap_place.json
zhike/execution/examples/integration/README.md
zhike/execution/examples/integration/cmd_red_green_1_1.json
zhike/execution/examples/integration/cmd_cap_bottle_1_1.json
zhike/execution/examples/integration/cmd_red_green_1_0.json
zhike/execution/examples/integration/scene_red_green_1_1.json
zhike/execution/experiments/grasp_record_cards.md
zhike/execution/experiments/grasp_report_example.md
zhike/execution/selfcheck.py
zhike/execution/clock.py
zhike/execution/errors.py
zhike/execution/demo.py
zhike/execution/README.md
zhike/execution/HANDOFF.md
zhike/execution/requirements.txt
zhike/execution/drivers/__init__.py
zhike/execution/drivers/base.py
zhike/execution/drivers/mock.py
zhike/execution/drivers/mcp.py
zhike/execution/drivers/organizer.py
zhike/execution/examples/config.mock.json
zhike/execution/examples/config.mcp.json
zhike/execution/examples/skills/transfer_one.mock.json
zhike/execution/examples/skills/transfer_one.isolated.mock.json
zhike/execution/examples/skills/cap_bottle.mock.json
tests/execution/helpers.py
tests/execution/test_capabilities.py
tests/execution/test_idempotency.py
tests/execution/test_batch_dual.py
tests/execution/test_partial_failure.py
tests/execution/test_unknown_recovery.py
tests/execution/test_stop.py
tests/execution/test_artifact.py
tests/execution/test_cap_bottle.py
tests/execution/test_versions.py
tests/execution/test_skills.py
tests/execution/test_config.py
tests/execution/test_mcp_driver.py
tests/execution/test_health.py
tests/execution/test_grasp_compare.py
tests/execution/test_coordinates.py
tests/execution/test_probe.py
tests/execution/test_selfcheck.py
tests/execution/test_audit_fixes.py
tests/execution/test_fixtures.py
tests/execution/test_robustness.py
tests/execution/test_gaps.py
```

未修改：`zhike/__init__.py`、`zhike/protocol.py`、`config/`、根依赖、其他模块目录（均属 txc 或他人）。
`zhike/` 目前按命名空间包工作（Python 3 隐式命名空间包），因此 `python -m zhike.execution.demo`
可直接运行，无需先创建 txc 的 `zhike/__init__.py`。

## 3. 协议版本

- 支持 `schema_version` = `"1.0"` 与 `"1.1"`，由 `config.protocol_version` 严格对齐，混用即
  `PROTOCOL_VERSION_MISMATCH`。
- 1.1 新方法/字段：`execute_task`/`execute_batch`、`TaskStep`、`task_results`、
  `supports_execute_batch`/`supports_cap_bottle`/`max_parallel_tasks`/`validated_skill_profiles`/
  `driver_version`、`inspect_artifact` 返回 `{status, reason, profile_id}`。
- 1.0 旧命令 `transfer_one`/`dual_transfer` 保留；`point`/`return_ready` 明确不支持（无验证 profile）。
- 未在 1.0 消息里塞入 1.1 语义；未复制公共协议实现。

## 4. 运行与测试命令

```bash
python -m unittest discover -s tests/execution -t tests/execution -v
python -m zhike.execution.demo --mode mock --scenario dual
python -m zhike.execution.demo --mode mock --scenario shared
python -m zhike.execution.demo --mode mock --scenario cap
python -m zhike.execution.demo --mode mock --scenario legacy
python -m zhike.execution.demo --mode mock --scenario stop
python -m zhike.execution.demo --mode mock --scenario artifact
```

实测结果（本机 Python 3.12.16，2026-12-10）：

- 单元测试：`Ran 228 tests ... OK`，约 13 s；覆盖幂等、批处理、部分失败、未知/重启、停止、组装、
  产物、版本、技能、配置、MCP 路径、健康快照、抓取策略对比、坐标契约、只读探测、一键巡检、
  自查修复、联调 fixture、fuzz 鲁棒性与盲区路径。
- demo `dual`：2 任务受理 → 5 次联合关节目标（同一 named 含左右臂）→ 两任务 completed，
  `12.2 s` 虚拟时间（每阶段 0.4–1.5 s 模拟时长）。
- demo `shared`：`RESOURCE_CONFLICT`（`drop:D_CENTER`/`source:S3`/`zone:shared`），未发任何运动。
- demo `cap`：11 阶段（含分段旋合与重新夹持）completed，反馈明确“不代表组装已核验”。
- demo `legacy`：1.0 `transfer_one` 在 1.0 配置下完成；1.0 命令放 1.1 配置被拒。
- demo `stop`：停止请求 → `cancelled`，detail 写明“不保证立即机械停住”。
- demo `artifact`：world_root 位姿 → `mapped`；`image_uv` 二维 trace → `unsupported`。

## 5. 给 txc 的接口与错误码

能力（`capabilities()` 1.1 形状）：

```text
schema_version, mode, supported_actions[], supports_stop, supports_bimanual_hold,
supports_dual_transfer, supports_bimanual_grasp, routes[], supports_execute_batch,
supports_cap_bottle, max_parallel_tasks, validated_skill_profiles[], driver_version,
motion_submission_mode="single_global_target", dual_arm_mode="coordinated_joint_target",
planner_available, tools[], notes[]
```

主要错误码：`INVALID_COMMAND`、`UNSUPPORTED_ACTION`、`PROTOCOL_VERSION_MISMATCH`、
`COMMAND_CONFLICT`、`CAPABILITY_UNSUPPORTED`、`RESOURCE_CONFLICT`、`SKILL_PROFILE_UNKNOWN`、
`SKILL_PROFILE_UNVALIDATED`、`CALIBRATION_MISSING`、`PRECONDITION_UNMET`、`NOT_ARMED`、
`NOT_CONNECTED`、`STOP_UNSUPPORTED`、`STAGE_TIMEOUT`、`STAGE_FAILED`、`PLAN_FAILED`、`GRASP_EMPTY`、
`GRASP_ABORTED`、`GRIPPER_STALE`、`RELEASE_INCOMPLETE`、`RECOVERED_UNKNOWN`、`COMMAND_UNKNOWN`。

交接字段约定：`resources` 采用固定命名（`arm:*`/`source:S1`/`drop:D_*`/`zone:shared`/`fixture:F_*`/`object:*`）；`safe_for_pickup` 恒 `null`；`recovered_commands()` 必须在界面显示为
“待核对”，不得自动重放；`arm()` 只能由现场人员调用。

新增只读接口（非协议消息，不新增字段）：`health(now_ms)` 返回健康快照 + `alerts[]`，每条 `advisory_only=true`，
用于调度层做安全监督器；是否 hold/stop 由 txc 决定，la 不自动执行。技能清单与编排契约见
`zhike/execution/SKILL_CATALOG.md`（含 `pre_position`/`hand_over` 需要协议扩展的 Issue 草案）。
`probe_readonly(now_ms)` 提供 arm 之前的 11 项只读检查（见 `PROBE_CHECKLIST.md`）；
`coordinates.py` 提供三维目标/坐标契约（见 `DEPTH_CONTRACT.md`），只接受 world_root + 标定版本一致的目标。

## 6. 给 ml 的字段需求

la 需要：`target_id`、`source_id`、`drop_id`、可选三维目标（米，注明 `frame_id`/`coordinate_frame`
与 `calibration_revision`）、`expected_scene_id`、`skill`（`deliver`/`cap_bottle`）。
la 只能证明“控制阶段完成”，放置数、领取数、组装是否拧紧由 ml 视觉证据 + txc 判定；
`held` 是开度启发式，不是力或牢固抓持证明。

## 7. 下一步依赖（阻塞真机）

1. `zhike/infrastructure/mcp_gateway.py` + 机器人侧主机（成员的另一台 Ubuntu）地址/token + `tools/list` 实测结果。
2. 官方 `mcp_usage.md`、现场 `capabilities`、关节限位/零位/速度配置、标定文件与台面可达数据。
3. 真机 profile（`validated=true`、`simulated=false`、真实关节值与 `poses`）与 `validated_skill_profiles` 记录。
4. 导师确认的停止流程、工作区隔离与首次上电流程（指南：speed_scale 0.1–0.2，人员在工作区外）。
5. PhysBrain 真实产物样例与 `.jyson` 实际格式。
6. 仓库写权限与 PR：`liai-work` 需要 collaborator 权限或在本人终端登录推送；txc 补 `develop`
   集成分支与 `config/team_branches.json` 后，PR 目标改为 `develop`。

## 8. 分支与「合并后同步」流程（la 唯一永久分支）

**约定**：`la_execution` 是 la 的**唯一永久分支**。所有后续工作都提交到这里，不再按任务新开分支；
PR 按“当前待合的那一条”走：PR #4 已合并，后续提交由 **PR #5**（`la_execution → main`）承接；
合并后继续在同一分支推，逐条开补充 PR。

### 每天开工

```bash
cd C:\Users\30471\Downloads\robo-code-res
git switch la_execution
git fetch origin
git merge origin/main        # txc 建了 develop 之后改成 git merge origin/develop
git status                   # 确认干净后再改代码
```

### 提交与推送

```bash
python -m unittest discover -s tests/execution     # 必须绿
git add zhike/execution tests/execution            # 只暂存自己的路径，不要 git add .
git commit -m "feat(execution): ..."
git push
```

推送前检查：① 测试通过；② `git status` 里没有别人的文件；③ 提交信息用 `feat|fix|docs(execution):` 前缀。

### 合并 PR 之后（关键一步）

```bash
git switch la_execution
git fetch origin
git merge origin/main        # 把合并后的 main 拉回永久分支
git push                      # la_execution 与 main 重新对齐
```

要点：

- 合并 PR 时选 **Merge pull request（merge commit）**，不要 Squash —— 保留 8 个提交的语义分界；
- **不要点 “Delete branch”**：`la_execution` 是长期分支，删了就要重建；
- 若 GitHub 按钮为灰色或提示需要 review，说明分支保护生效，必须等 txc（或仓库所有者）合；
- 合并后如果 `git log --oneline` 顶部出现 merge commit 属正常；`git merge` 只前进、不改写已推送历史；
- 冲突处理：自己实现内的冲突自行解决；`zhike/protocol.py`、根配置、跨模块冲突交 txc，不擅自 ours/theirs；
- 网络不稳时重试 `git push`（本机实测多次 443 超时后重试可成功）；不要为了推送去改历史。

### 分支现状（保持更新）

| 分支 | 用途 |
|---|---|
| `main` | 集成分支（txc 验证后发布） |
| `la_execution` | **la 永久分支**，所有提交来源 |
| `ctl_language` / `Vision` | 其他成员的开发分支 |
| `develop`（待 txc 创建） | 未来 PR 目标 |

