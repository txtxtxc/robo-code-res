# 官方 VR TeleopStudio 对接分析（la 视角）

仓库：`https://github.com/LiteCommunity-DeepCybo/PrimeLite-VR-TeleopStudio`（v2.2.0，Ubuntu 24.04 / ROS 2 Jazzy）
本文基于 `main` 分支的 README、INTERFACE.md、示例 `calibration.yaml` 与 702 个文件树条目；
**未实机运行**，所有结论标注了来源，拿不准的地方写进“待确认”。

## 1. 它是什么（对我们最重要的三件事）

1. **机器人侧的完整工作区**：`./start_vr.sh` 一键安装/编译/启动，包含
   `lite_motor_controller`（7 个包）、`lite_abstract_policy_source`、`lite_move_controller`、
   `lite_moveit2`、`lite_vision_ros2`、`bar_msgs`、`lite_urdf`、设备安装器；
   README 还声称包含 `lite_mcp_server`（见第 5 节，**树里没找到，需确认**）。
2. **标定是官方现成的**：两种方式（上下极限全行程扫描 / 自然下垂快速标定）**一次完成 16 轴**，
   自动保存 `lite_config/calibration.yaml`；电机扫描只查 CAN ID 1–32、不使能电机。
3. **运动入口是 ROS，不是 HTTP**：真机时核心只向 `/lite_bridge/motion_command`
   （`robstride_msgs/msg/MotionCommand`）发布关节目标；START/阻尼/数据源切换都走桥层服务。

## 2. 关键路径与端口

| 项 | 值 | 来源 |
|---|---|---|
| 网页控制台 | `http://127.0.0.1:8766/`，只监听本机 | README |
| 控制台 token | `lite_config/web_token`（0600），请求头 `X-VR-Console-Token` | README |
| 启动 | `./start_vr.sh`（web）、`./start_vr.sh gui`、`./start_vr.sh --check` | README |
| 设备 | PICO 4 Ultra / PICO 5 Space Pro / Quest 3 / 3S；simulation 或 hardware | README |
| 标定输出 | `lite_config/calibration.yaml`；CAN 端口绑定在 `lite_config/can_ports.yaml` | README |
| 本机日志 | `log-vr/launcher/`（含 Git 版本、ROS 参数、退出原因） | README |
| HTTP API | `/api/status`（含 `scan`、`calibration` 段）、`/api/motors/scan`、`/api/calibration/start`、`/api/constants`、`/api/session/*`、`/api/options`、`/api/can/ports`、`/api/devices/scan` | VALIDATION.md、INTERFACE-WEB.md |

## 2.1 官方已验证范围（VALIDATION.md，2026-12-09）

| 项 | 结论 |
|---|---|
| 只读电机扫描（真机） | 实际跑过：`confirmed_total/expected_total=16/16`，can0 `11–18`、can1 `21–28`，两路「通过」；扫描不使能电机 |
| 真机标定 | **未做**：需要操作员现场托稳双臂完成 full/quick 采样，未连接 CAN/电机/头显、未写标定文件 |
| ROS 遥操会话 / 标定采样 | **仍需实机验收**（该文档明说） |
| 软件测试规模 | 核心 745 passed / 脚本层 579 passed（官方口径） |
| 网页控制台 | 无头 Chrome mock 渲染核对；真机页面只读可用 |

这直接决定 12/11 的安排：**扫描可以放心用，标定必须人扶着做，遥操会话第一次跑要按“第一次”对待。**

## 3. ROS 接口（INTERFACE.md 摘要）

- 订阅：`vr/input`（`bar_msgs/msg/VRState`，BEST_EFFORT）；`vr/head_pose` 单独头显。
- 发布（仅 hardware）：`/lite_bridge/motion_command`，RELIABLE、depth 1。
- 服务：`/vr_teleop/enable`（SetBool）、`/vr_teleop/start_ramp`（Trigger，5 秒缓升增益）、
  仅仿真 `/vr_teleop/reset_simulation`；桥层 `/lite_bridge/get_status`、`/set_source`、`/set_mode`。
- 阶段：`/vr_teleop/hardware_phase` 依次 `disabled → prepared → ramping → active`。
- **数据源仲裁**：START 后锁 teleop；同一时间只有一个数据源，策略与遥操不能混用。
- 外部集成页明确：自定义 `VRState` 源要 `start_device:=false`；IK 服务 `/ik_solver/compute_ik`、
  `compute_fk`（MoveIt 类型，`error_code.val==1` 才可用）。

## 4. 标定文件长什么样（已实测解析）

```yaml
left_shoulder_pitch:
  id: 11
  direction: -1
  homing_offset: 0.07002596314479953
...
left_gripper:
  id: 18
  direction: -1
  interface_type: gripper_opening
  closed_position: -0.357811938328112
  open_position: 5.401774593253175
```

- 示例里左臂 `11–17`、左夹爪 `18`，右臂 `21–27`、右夹爪 `28`（每台机器的 offset 不同）；
- **文件顺序是“左 7 + 左夹 + 右 7 + 右夹”**，而协议 16 维是“左 7 + 右 7 + 左夹 + 右夹”；
  **必须按名字映射，不能按行序当关节矢量**；
- 已提供工具：`python -m zhike.execution.calibration_io --calibration lite_config/calibration.yaml`
  → 输出 16 维核对表，检查缺轴/多轴/方向/夹爪端点，退出码 0/1/2。

## 5. MCP 端点：已由 txc 确认真机存在（2026-12-11）

- **txc 已确认：机器人 PC 上确实有 MCP server（8765）**，la 的 mcp driver 方案成立；
- 本仓库 `main` 分支的文件树里没有该目录（702 条目），说明它由 `install_vr.sh` 从外部源安装或单独部署；
  官方文档仍未描述 8765 —— 所以“存在”是事实，但“怎么启动、和 studio 共用哪些资源”仍需现场确认；
- la 已提供只读检查脚本，到 PC 上一条命令即可确认握手/工具/能力：

  ```bash
  python -m zhike.execution.mcp_smoke --url http://127.0.0.1:8765/mcp     # 机器人 PC 本机
  python -m zhike.execution.mcp_smoke --url http://<pc-ip>:8765/mcp       # 笔记本（需网络可达）
  ```

  只调用 initialize / tools/list / capabilities / get_status，不碰 arm/move/stop。

仍待确认：MCP 的启动方式、token 分发、与 studio 数据源是否互斥。

## 6. 对 la 的计划意味着什么

| 阶段 | 原计划 | 调整后 |
|---|---|---|
| 12/11 装机 | 手抄电机编号、手动打零位 | **用官方标定**：记录 CAN 端口 → 扫电机（只读 ID）→ 选标定方式（16 轴一次）→ 保存；我们的 `ASSEMBLY_SHEET` 改为“抄官方结果+签名” |
| 12/11 验收 | 单关节点动 | 先用 studio 的 `--check` + 网页“准备/START 缓升”走一遍，确认数据源是 teleop 后停用 |
| 12/12 联调 | 直连 MCP 8765 | 先查 8765 是否存在；不存在就由 txc 决定 gateway 包 ROS 接口（`motion_command`/服务）还是网页 API；**la 的执行语义不变** |
| 动作包 | 手摆读值 | 用遥操把臂摆到目标位姿，从 `/joint_states`（ros2_control 顺序，需核对）抄 16 维；比手摆准 |
| 抓取对比 | 手写记录 | 同一套；studio 的 VR 遥操可做重复定位 |

## 7. 待确认（问 txc/导师/同事）

1. 机器人 PC 上有没有 MCP server（8765）？是 studio 启动的还是单独拉起的？
2. 若只有 ROS：gateway 是否包 `/lite_bridge/motion_command` + `/vr_teleop/*` 服务？谁写？
3. `/joint_states` 的 16 维顺序是否与标定文件块顺序一致（夹爪位置）？
4. 演示时数据源怎么切：先 teleop 标定/示教，再切回策略/关节通路，谁负责按 START？
5. 网页控制台 8766 只监听本机：la 的 gateway 若在笔记本上跑，是否允许 SSH 隧道？

## 8. 现场命令速查（12/11）

```bash
cd <TeleopStudio>
./start_vr.sh --check          # 只读自检
./start_vr.sh                  # 网页控制台 127.0.0.1:8766
# 文件与配置 → 读取 CAN 口 → 记录左右端口
# 扫描电机（只读 ID）→ 标定（16 轴一次）→ 保存
./start_vr.sh hardware --hardware-config lite_config/can_ports.yaml \
    --calibration-file lite_config/calibration.yaml

# la 侧核对（在仓库根目录）
python -m zhike.execution.calibration_io --calibration lite_config/calibration.yaml
```

> 注意：studio 的会话保存 Git 版本与运行日志；演示前把 `log-vr/launcher/` 里当次会话留存，
> 这是“工程实践与过程记录”维度的证据。
