# 装配与标定记录表（现场打印/手机填）

用途：12/11 14:30–18:30 组装与调试时边做边填。**优先直接抄官方 VR TeleopStudio 的标定结果**
（`lite_config/calibration.yaml`），再用 `python -m zhike.execution.calibration_io` 核对；
手填只用于记录核对差异。装完拍照，记录存 `experiments/records/assembly_YYYYMMDD.*`（不入库）。

## 表 1｜16 维关节状态对应关系（必填）

**顺序**：左臂 7 → 右臂 7 → 左夹爪 → 右夹爪（与代码 `JOINT_STATE_NAMES` 一致）。
注意官方 `calibration.yaml` 的文件顺序是“左 7 + 左夹 + 右 7 + 右夹”，**夹爪位置不同，必须按名字映射**。
电机 ID 参考官方示例：左 11–17、左夹 18、右 21–27、右夹 28（以本机实测为准）。

| 索引 | 关节名（与 JOINT_STATE_NAMES 对齐） | 电机 ID | direction | homing_offset | 备注 |
|---|---|---|---|---|---|
| 0 | left_shoulder_pitch |  |  |  |  |
| 1 | left_shoulder_roll |  |  |  |  |
| 2 | left_shoulder_yaw |  |  |  |  |
| 3 | left_elbow_pitch |  |  |  |  |
| 4 | left_wrist_yaw |  |  |  |  |
| 5 | left_wrist_roll |  |  |  |  |
| 6 | left_wrist_pitch |  |  |  |  |
| 7 | right_shoulder_pitch |  |  |  |  |
| 8 | right_shoulder_roll |  |  |  |  |
| 9 | right_shoulder_yaw |  |  |  |  |
| 10 | right_elbow_pitch |  |  |  |  |
| 11 | right_wrist_yaw |  |  |  |  |
| 12 | right_wrist_roll |  |  |  |  |
| 13 | right_wrist_pitch |  |  |  |  |
| 14 | left_gripper |  |  |  | 夹爪记 `closed_position/open_position` |
| 15 | right_gripper |  |  |  | 同上 |

> 若实物关节数或顺序与上表不同：**以现场实测为准，把差异写清楚**，并立刻同步给 txc 改协议映射；
> 不要为了“对上表”而硬改代码。

## 表 2｜夹爪实测

| 项 | 左 | 右 |
|---|---|---|
| 最大开度（mm，卡尺量） |  |  |
| 单指行程 = 开度/2（mm） |  |  |
| 闭合到接触时的开度（mm） |  |  |
| 夹持测试物（杯子/瓶盖）是否掉 |  |  |
| `held` 在什么开度下为 true（观察） |  |  |

## 表 3｜头部与相机

| 项 | 实测值 |
|---|---|
| 头部组件安装高度（桌面→相机光心，mm） |  |
| 相机型号（是否 D435i） |  |
| 相机序列号 |  |
| 俯仰角（目视/量角器） |  |
| 到正前方桌面距离（mm） |  |
| 标定文件/版本（谁提供） |  |

## 表 4｜上电前接线检查

| 检查 | 结果 |
|---|---|
| 48V 适配器（**不是 220V 直插**） |  |
| 断电方式确认（拔电源=急停） |  |
| 电源伸手可及、安全员到位 |  |
| 网线/交换机、机器人侧 IP |  |
| 两臂线束无拉扯、无夹在关节里 |  |
| 夹爪附近无人手 |  |

## 表 5｜基础调试通过项（21:00 阶段检查用）

| 项 | 通过 | 证据 |
|---|---|---|
| 两服务起得来（frame + motion） |  | 截图 |
| `tools/list` 15 个工具 |  | 截图 |
| 单关节点动（每轴 ±5°，逐轴） |  | 视频 10 s |
| 零位写入/回零成功 |  | 截图 |
| 夹爪开合一次 |  | 视频 |
| `capabilities` 读到 `pose_frame=world_root` |  | 截图 |

## 填写提醒

- 用铅笔或手机表格，别等“装完再回忆”；
- 正方向用“人站机器人正前方看，关节往哪转”描述，不要只写 +/−；
- 任何与指南不一致的地方，先记录再上报，不要现场改协议；
- 表 1 填完立刻拍照发到队伍群，让 txc 同步映射。
