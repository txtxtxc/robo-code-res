# 给 txc 的一页交接（la）

日期：2026-12-10　来源分支：`la_execution`　PR：**#4**（`la_execution → main`，10 个提交，mergeable=clean）

## 1. 你回来后先做三件事

| # | 事项 | 说明 |
|---|---|---|
| 1 | 审/合 **PR #4** | 55 个文件全部在 `zhike/execution/` 与 `tests/execution/` 内；合并请用 **Merge commit**，**不要 Squash**；**不要删 `la_execution`**（la 永久分支） |
| 2 | 交 **gateway** 与 **protocol** | 见第 2、3 节；这两个一到位，la 才能做真机只读探测与协议对齐 |
| 3 | 建 `develop` 与 `config/team_branches.json` | 之后 la 的 PR 目标改为 `develop`；`liai-work` 需要 collaborator 权限 |

合并后我会立即 `git merge origin/main` 回同步（HANDOFF §8），PR 会继续自动更新。

## 2. 需要 txc 交付的接口（la 已按此实现，只等注入）

`zhike/infrastructure/mcp_gateway.py`：

```python
gateway.list_tools() -> list[str] | list[{"name": str}]
gateway.call_tool(name: str, arguments: dict, timeout_s: float) -> dict
gateway.close() -> None
```

`call_tool` 返回规范化字典，la 已按它实现解析：

```python
{"ok": bool, "data": dict | None, "images": list, "raw_content": list,
 "error": None | {"kind": str, "message": str}}
```

要求：
- 地址与 token 从环境变量/主程序注入，**不写进仓库**；la 不自己维护第二套凭据或重连；
- 业务工具拒绝（`{"ok": false, "reason": "..."}`）原样保留在 `data/error` 里，不要抛异常；
- 图像内容块保留在 `images`（la 的 `artifact_parser` 与 ml 会用到）。

la 侧调用点：`RobotAdapter.probe_readonly()`、`health()`、`submit()`；mock 与 mcp 共用同一套阶段编排。

## 3. 需要 txc 决定的两个协议扩展（可直接建 Issue）

**Issue A：`TaskStep.action` 增加 `pre_position` / `hand_over`**

> 现状：`TaskStep.action` 只有 `transfer_one` / `cap_bottle`，所以“预位技能”和“手递手交付”
> 无法作为独立任务提交；la 不能在自己目录新增协议字段。
> 建议：由版块四扩展 `TaskStep.action` 与 `RobotCapabilities.supports_hand_over`（默认 false）；
> la 已有 `pre_position` profile 草案，扩展后即可启用。

**Issue B：健康快照是否进协议**

> 现状：`RobotAdapter.health(now_ms)` 是 la 的只读辅助方法（非协议消息），返回 `alerts[]` 且每条
> `advisory_only=true`，不自动 hold/stop。若调度层要跨模块统一使用，请由 txc 决定字段并写进
> `protocol.py`；la 不自行新增。

## 4. 部署配置里需要你填的字段（la 只读消费）

```jsonc
{
  "capabilities": {
    "supports_dual_transfer": false,   // 真机双臂验证前保持 false
    "supports_cap_bottle": false,      // 拧盖验证前保持 false
    "supports_bimanual_grasp": false,
    "max_parallel_tasks": 1            // 未验证强制 1
  },
  "validated_skill_profiles": [],      // 真机验证通过后写 profile 名
  "routes": [],                        // 现场标定后填 {item_id, source_id, drop_id, arms}
  "hardware_profile": {
    "calibration_revision": null,      // 标定后写版本；la 的三维目标必须与它一致
    "reference_plane_id": null,
    "reference_height_m": null
  },
  "journal": {"path": "...", "recover_on_startup": true},
  "health": {"planning_stuck_s": 10, "progress_stall_s": 8}
}
```

## 5. 真机阶段的顺序（与 `RUNBOOK.md` 一致）

1. 主机：`install_deps → build → check_build → select_domain → install_env`，起 `lite_frame_service` 与
   `motion_server`（非 127.0.0.1 必须带 `MCP_AUTH_TOKEN`）；
2. la 先跑 `probe_readonly()`：`block=0` 才继续；深度不可用会如实报 `block`（登记缺口）；
3. 现场人员 `arm(confirm=true)`，`speed_scale=0.1`；单臂单份 → 双臂 → 拧盖；
4. 每步结果与失败写进记录；能力未验证前所有 `supports_*` 保持 false。

## 6. 官方 VR TeleopStudio（2026-12-11 新增，影响 gateway 方案）

仓库 `LiteCommunity-DeepCybo/PrimeLite-VR-TeleopStudio` v2.2.0（Ubuntu 24.04 / ROS 2 Jazzy）：

- 它是机器人侧**完整工作区**：`./start_vr.sh` 一键安装/编译/启动，含 `lite_motor_controller`、
  标定（16 轴一次）、电机扫描（只读 ID）、遥操（PICO/Quest）、网页控制台 `127.0.0.1:8766`（token 0600）；
- 真机运动入口是 **ROS**：`/lite_bridge/motion_command`（`robstride_msgs/MotionCommand`），
  加上 `/vr_teleop/enable`、`/start_ramp` 与桥层 `/lite_bridge/get_status|set_source|set_mode`；
- **文档与文件树里没有 MCP 8765**：README 声称依赖含 `lite_mcp_server`，但 702 个条目里没有该目录，
  也没有 8765 的描述。见 `TELEOP_STUDIO.md` 第 5 节。

**因此 gateway 需要你裁决（la 的执行语义不变）：**

| 方案 | 做法 | 代价 |
|---|---|---|
| A. 确认 studio 自带 MCP | 找到 `lite_mcp_server` 的启动方式，维持 la 现有 mcp driver | 最省事，但需证据 |
| B. gateway 包 ROS 接口 | 启停走 `/vr_teleop/*`，运动走 `/lite_bridge/motion_command`，状态读 `/lite_bridge/get_status` | 要处理 16 维顺序与数据源锁，不能混用遥操 |
| C. gateway 包网页 API | 用 `127.0.0.1:8766` + `X-VR-Console-Token` | 只本机、能力有限，不推荐做运动主通道 |

**要问你的 5 个问题**：

1. 机器人 PC 上有没有 MCP server（8765）？是 studio 拉起的还是单独装的？
2. 若只有 ROS，gateway 选 B 还是 C？谁写、什么时候能给 la？
3. `/joint_states` 的 16 维顺序是否等于标定文件块顺序（夹爪位置）？
4. 演示时数据源怎么切（遥操示教 → 关节通路），谁按 START/stop？
5. la 的 gateway 若跑在笔记本上，是否允许 SSH 隧道到 127.0.0.1:8766？

la 已交付 `calibration_io`：拿到 `lite_config/calibration.yaml` 就能核对 16 轴缺/多/方向/夹爪端点，
**不依赖 txc**。

## 7. la 不做/不会做的事

- 不改 `zhike/protocol.py`、根 `requirements.txt`、其他模块、`config/`；
- 不训策略、不改运动参数、不绕过 `arm`；
- 不自动 arm、不自动重发失败/未知命令、不把 mock 结果写成真机验证；
- 不在仓库里放 token/地址/标定原始数据。
