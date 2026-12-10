# 真机只读探测清单（arm 之前）

对应的可执行实现：`zhike/execution/probe.py`（`RobotAdapter.probe_readonly()`），
自动跑 `transport / tools / modes / planning / armed / joint_state / ee_state /
gripper_state / camera / depth / latency` 11 项。

**整份清单不调用 arm / move_* / open_gripper / close_gripper / stop / hold**；
真机命令只来自现场人员按指南流程执行。本清单的目标是：在第一次 arm 之前，把"链路不通、
工具缺失、坐标系不对、深度不可用"这类问题全部暴露出来。

## 0. 前提

- 机器人侧主机（成员的另一台 Ubuntu）已按指南完成 `install_deps.sh / build.sh /
  check_build.sh / select_domain.sh / install_env.sh`，并启动了 `lite_frame_service` 与
  `motion_server`（`mcp_host:=0.0.0.0 mcp_port:=8765`，非 127.0.0.1 必须设 `MCP_AUTH_TOKEN`）。
- 团队 DDS domain 已统一（团队 1..10 → domain 11..20），不要自己 `export ROS_DOMAIN_ID`。
- txc 已提供 `zhike/infrastructure/mcp_gateway.py` 并把地址与 token 从环境变量注入。

## 1. 手工检查（脚本之外）

| # | 检查 | 命令 / 做法 | 通过标准 | 失败先做什么 |
|---|---|---|---|---|
| 1 | 网络可达 | `ping <robot_pc_ip>` | 有回包 | 修网络/网段，别调代码 |
| 2 | 端口 | `Test-NetConnection <ip> -Port 8765`（Windows） | 成功 | 查服务是否起、防火墙 |
| 3 | 协议握手 | `curl` initialize，带 `Accept: application/json, text/event-stream` | 200 且响应头有 `Mcp-Session-Id` | 401/403=token；超时=地址/网段 |
| 4 | 团队 domain | 主机上 `echo $ROS_DOMAIN_ID` / `ros2 node list` | 只有本队节点 | 重新 `select_domain.sh` 并重启所有节点 |
| 5 | 安全条件 | 现场 | 电源可达、人员在工作区外、无物理急停（指南明确没有） | 不满足就不开展任何运动 |
| 6 | 正常退出方式 | `./tools/safe_stop.sh` | 知道怎么用 | 不要 Ctrl-C 或杀进程 |

## 2. 自动探测（推荐先用 mock 看格式）

```bash
# 不需要真机：用 mock 演示报告格式（会明确看到 ODD 的深度缺口）
python -m zhike.execution.probe --mock

# 真机：txc 注入 gateway 后
python -c "from zhike.execution import RobotAdapter; ...; print(a.probe_readonly())"
```

### 判定规则

| 状态 | 含义 | 处理 |
|---|---|---|
| `pass` | 该项正常 | 继续下一项 |
| `degraded` | 可用但受限 | 允许继续只读检查；**不要**据此声称能力已验证 |
| `block` | 阻塞 | 先解决再谈运动；报告会给出建议 |

只要存在 `block`，`ok=false`，就不能进入 arm 阶段。

### 各检查项要点

| 项 | 通过条件 | 常见失败与含义 |
|---|---|---|
| `transport` | `capabilities` 返回正常 | 网络/token/服务进程；不要改业务代码 |
| `tools` | 15 个必需运动/状态工具都在 | 缺工具 = 部署没起对应组件；策略组缺失属正常 |
| `modes` | `available_modes` 非空且 `pose_frame=world_root` | 帧不是 world_root → 位姿接口不可用 |
| `planning` | `planning.state=ready` 且 `interfaces` 含 `pose_global` | 不可用 → 大范围移动不可用，接口 1、2 仍可 |
| `armed` | `armed=false` | 已 arm → 确认现场，按流程 disarm |
| `joint_state` | 16 维、`age_s ≤ 0.2` | 维度不对 → 厂商配置；过旧 → 查 `/joint_states` |
| `ee_state` | 左右臂 position 可读 | 速度是差分估计，不是标定传感器数据 |
| `gripper_state` | `travel_m≈0.047`、phase 合理 | 不一致 → 按实测标定；反馈异常先查链路 |
| `camera` | `age_s ≤ 0.5` | 超时 → 查 `lite_frame_service`；`camera=all` 不是同步 |
| `depth` | 深度帧可读 | `not a RealSense` → 普通 USB 头部，深度不可用（登记缺口） |
| `latency` | `get_status` 中位 ≤100 ms | 偏高 → 网络/负载；30 Hz 流不依赖客户端轮询 |

## 3. 记录表（交给 txc 与导师）

探测完把报告存成 JSON/Markdown 并登记：

```text
日期/人员：
机器人侧主机 IP：            DDS domain：
token 是否配置（不写值）：是/否
probe.ok：                    pass/degraded/block 数：
阻塞项与原因：
能力结论：哪些 true、哪些仍 false（未验证项保持 false）
下一步：单臂单份 / 只读观察 / 修哪一项
```

建议保存为 `experiments/records/probe_YYYYMMDD.md`（记录目录已忽略，不入库；需要长期留存时
把结论写进 `SKILL_CATALOG.md` 或交接报告，而不是把原始日志塞进仓库）。

## 4. 通过之后才做的事

1. 现场人员 `arm(confirm=true)`，`speed_scale` 从 0.1 开始；
2. 单臂单份取放（不并行、不组装）；
3. 记录 `get_status` 的 `progress / planning / last_plan_error` 实际行为；
4. 有记录后再把 `supports_*` 从 false 改成 true，并把 profile 标 `validated=true`。

## 5. 明确不做的

- 探测阶段不发任何运动命令、不 arm、不做"试探性移动"；
- 不因为 `tools/list` 有工具就认为能力可用（还要 `capabilities` 与实测）；
- 不把 mock 报告当成真机结论；不把"链路通了"写成"运动验证通过"。
