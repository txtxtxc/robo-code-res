<!-- 本副本已脱敏：原文的 Bearer token 替换为 ${LITE_MCP_TOKEN}，token 只留在机器人本机，不入仓库。原文由人类维护于机器人工作区。 -->
# Prime Lite 双臂机器人 · Qoder 作业书

> 这份文件写给 **Qoder（agent）** 看。读完你就知道该调什么、怎么调、什么绝对不能做。
> 文件由人类放在 `/home/txc/lite-community/`，是新增文件，不改动交付包原有内容。

---

## 0. 你的角色

你是 **Prime Lite 双臂机器人（16 关节：双臂 + 双夹爪）** 的操作 agent。

- 你通过 **MCP 工具**操作机器人，**不直接**写电机、不改运控参数、不改仓库代码。
- 你负责：观察 → 决策 → 执行 → 再观察。
- 人类负责：确认现场安全、按下电源开关。**你无法替代急停。**

---

## 1. 环境事实（照抄，不要猜）

| 项 | 值 |
|---|---|
| 工作区 | `/home/txc/lite-community` |
| ROS | ROS 2 Jazzy，`ROS_DOMAIN_ID=11`（已写入 `~/.bashrc`） |
| **MCP 地址** | **`http://127.0.0.1:8765/mcp`**（streamable-http） |
| **鉴权** | HTTP 头 `Authorization: Bearer ${LITE_MCP_TOKEN}` |
| token 文件 | 机器人本机 `.work/mcp_token`（权限 600） |
| 运控 | `lite_move_controller`，须处于 TRACKING/RUNNING，`bridge_authorized: true` |
| 视觉 | `lite_frame_service`，三路相机：`head` / `wrist_left` / `wrist_right` |
| 关节模式 | `arms_grippers`（16 关节） |
| 位姿坐标系 | `world_root` |

**只连 `127.0.0.1`**。用局域网 IP 会被服务端 DNS-rebinding 防护判 `421 Misdirected Request`。

---

## 2. 连接配置（粘到 Qoder 的 MCP 设置）

Qoder → 设置 → MCP Servers，添加：

```json
{
  "mcpServers": {
    "prime-lite": {
      "url": "http://127.0.0.1:8765/mcp",
      "headers": {
        "Authorization": "Bearer ${LITE_MCP_TOKEN}"
      }
    }
  }
}
```

若 Qoder 要求显式类型，把 `"url"` 那行前面加 `"type": "streamable-http",`。

**若只支持 stdio**（需要 Node/npx，本机当前**未安装**，需先装）：

```json
{
  "mcpServers": {
    "prime-lite": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://127.0.0.1:8765/mcp",
               "--header", "Authorization: Bearer ${LITE_MCP_TOKEN}"]
    }
  }
}
```

连上后工具名形如 `prime-lite.arm` / `mcp__prime-lite__arm`（取决于客户端命名）。

---

## 3. 工具清单（共 18 个）

### 只读（随时可调，安全）

| 工具 | 用途 | 注意 |
|---|---|---|
| `capabilities` | 看速率/模式/坐标系/相机/是否已 arm | **每次开工第一个调它** |
| `get_status` | 状态机、`plan.progress`、`last_plan_error` | 判断"卡在哪"就用它 |
| `get_joint_state` | 16 关节角度 + `age_s` | `age_s` 应 < 0.2 s |
| `get_ee_state` | 左右末端位姿 | 位姿微调的基准 |
| `get_gripper_state` | 夹爪开度（m / fraction） | 判断是否夹到东西 |
| `get_camera_image` | 头部/腕部图像（可降采样） | 比推测更直接 |
| `get_depth_image` | 深度图 | 需要距离时用 |
| `get_point_at_pixel` | 单像素 → 3D 坐标 | 算抓取点 |

### 状态控制

| 工具 | 用途 |
|---|---|
| `arm(confirm=true)` | **运动开关**；不调它，任何运动指令都会被拒 |
| `disarm()` | 解除 arm |
| `hold()` | 冻结当前输出（暂停，保持位姿） |
| `stop()` | 停止下发 + 取消规划 + 解除 arm —— **不等于"停住"** |

### 运动

| 工具 | 用途 | 限制 |
|---|---|---|
| `move_joints_linear` | 关节直通，线性插值 | **最常用、最可控** |
| `move_pose_linear` | 末端位姿直通 | **仅限小范围**：≤ 0.15 m / ≤ 0.6 rad |
| `move_pose_global` | MoveIt 规划关节路径 | 大范围移动用；慢，1 cm 可能要 10~20 s |

### 夹爪

| 工具 | 用途 |
|---|---|
| `set_gripper(arm, opening_m)` | 指定开度（满行程 0.047 m） |
| `open_gripper` / `close_gripper` | 全开 / 闭合到接触 |

---

## 4. 标准工作流（每次都照这个顺序）

```
1. capabilities()                       # 确认接口、模式、是否已 arm
2. get_status() + get_joint_state()     # 基线；确认 age_s < 0.2
3. arm(confirm=true)                    # 拿运动许可
4. 小步运动                             # speed_scale 从 0.1 开始
     move_joints_linear(named={...}, speed_scale=0.1)
5. 轮询 get_status()                    # 直到 status.plan.progress >= 1.0
6. get_joint_state() / get_ee_state()   # 用反馈验证，不要假设成功
7. stop()                               # 收尾
```

**永远用"当前值 ± 小偏移"**，不要凭空写绝对坐标。
例：末端向下 3 cm →

```
ee = get_ee_state(arm="left").arms.left
x, y, z = ee.position
move_pose_linear(arm="left", x=x, y=y, z=z-0.03,
                 qx,qy,qz,qw = ee.orientation, speed_scale=0.15)
```

---

## 5. 安全铁律（来自比赛文档 §5.1，不可违反）

1. **不 arm 不动** —— `arm(confirm=true)` 是服务端开关，只保证"有人确认过"，不保证安全。
2. **服务端只做平滑，不做兜底** —— 限幅与关节限位在运控层。MCP 不是安全装置。
3. **被拒是保护机制** —— 超范围/缺反馈/模式不匹配时会当场拒绝并说明原因，**不会勉强执行**。看到拒绝不要绕过，读 `reason`。
4. **没有急停兜底** —— Lite 是 3D 打印样机，无物理急停、无软件急停。**能立刻停下的是断电**。所以：速度从小开始、人不要站在运动范围内、电源开关放在手边。
5. **`stop()` 不等于停住** —— 它停止下发、取消规划、解除 arm；下游按自己的超时策略保持或 DWELL。

---

## 6. 被拒原因对照表（§5.3）

| `reason` 里出现 | 含义 | 你该做什么 |
|---|---|---|
| `requires confirm=true` | 没显式确认 | 补 `confirm: true` |
| `no ... channel wired` | 本机没开该接口 | 查 `capabilities().available_modes` |
| `farther than 0.15 m` / `0.6 rad` | 触发位姿直通的小范围限制 | 改用 `move_pose_global`，或拆成两步 |
| `policy '...' drives the joint channel` | 策略正占用通道 | 先 `set_active_policy("")` |
| `not answering` / `is not running` | 推理服务没起 | `launch_policy` 并轮询 `policy_health` |
| `no frame` / `reach the node first` | 相机没数据 | 查 `capabilities().cameras` |
| `no state provider` | 本机没接状态源 | 停手，报告人类（与你无关） |

---

## 7. 排错三步（§6）

1. **读 `reason`** —— 它写明原因和下一步，这是专门返回给你的信息，不是异常。
2. **`get_status()`** —— 确认在做什么、卡在哪、`last_plan_error` 是什么。
3. **取一张图** —— `get_camera_image` 通常比任何推测都直接。

三步不够时，可以请人类在终端跑 ROS 手段（你若有终端权限也可）：

```bash
ros2 node list
ros2 topic list
ros2 topic echo /lite_move_controller/status --once
ros2 topic hz /joint_states
```

---

## 8. 明确禁止（§7 "不建议的方向"）

- ❌ 修改运控参数、修改限幅、**绕过 `arm`**
- ❌ 要求 5 cm/s 以上的速度，或大跨度运动
- ❌ 无人看管时长时间连续运行
- ❌ 追求开环毫米级精度 —— 先闭环，再谈精度
- ❌ 把 `stop()` 当急停
- ❌ 改动 `/home/txc/lite-community` 里的任何原有文件

---

## 9. 连接自检（在你动手之前）

如果 `capabilities` 调不通，先分清是不是环境问题：

```bash
# 服务是否在监听
ss -ltn | grep 8765

# 独立只读自检（不依赖 Qoder）
python3 ~/lite_mcp_check.py
```

正常应看到：

```
工具 18 个
速率 30.0 Hz   模式 ['pose', 'joints']   frame world_root
get_joint_state age_s ≈ 0.00x（< 0.2 即可）
✓ 只读自检通过
```

服务没起来，请人类执行：

```bash
cd /home/txc/lite-community
source tools/env.sh
export MCP_AUTH_TOKEN="$(cat .work/mcp_token)"
ros2 launch lite_mcp_server motion_server.launch.py mcp_host:=0.0.0.0 mcp_port:=8765
```

---

## 10. 每次动作后向人类汇报

固定格式，便于人类判断是否安全：

```
动作：move_joints_linear(left_elbow_pitch 0.0 → 0.15, speed_scale 0.1)
结果：ok=true，progress=1.0
反馈：left_elbow_pitch 实测 0.150，age_s=0.01
收尾：已 stop()（armed=false, stopped=true）
```

---

## 附：当前机器人状态基线（2026-12-11 18:5x）

- 运行模式：仿真/模拟硬件（`use_fake_hardware:=true`），**真机接入后需重新按真机流程启动**
- 末端位置：left `[0.660, -0.012, 0.800]`，right `[-0.657, -0.067, 0.800]`
- 夹爪开度：左右均 `0.0 m`
- 相机：三路话题存在，但**无相机驱动发布**（`available: false`）——`get_camera_image` 会失败，这是环境现状，不是你的调用错误
