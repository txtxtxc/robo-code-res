# 带限位约束的雅克比IK分析器

## 这次实现的内容

解析URDF获得串联链、固定变换、轴向和有限关节范围，缓存模型后一次FK同时计算6×7几何雅克比。位置误差使用米，姿态误差使用 `log(R_target R_current^T)` 的世界坐标旋转向量；四元数顺序xyzw。角度行用0.15m权重与平移行统一优化尺度。

每轮求解：

```text
min_dq ||W J(q) dq - W e(q)||² + λ(σmin)² ||dq||²
s.t. max(q_lower + margin - q, -step) <= dq
     dq <= min(q_upper - margin - q, step)
```

使用BVLS有界最小二乘，自适应阻尼在小奇异值处增强；回溯线搜索要求实际FK误差下降。每一步先受限，不是先得到越界解再把最终角度截断。默认优化步长0.12rad、解相对seed半径0.35rad、内侧margin0.015rad。它们是局部数值求解参数，**不是控制周期速度/加速度承诺，也不修改机器人限位**。

数值IK与雅克比局部迭代背景：[Modern Robotics §6.2](https://hades.mech.northwestern.edu/images/7/7e/MR-2up-v2.pdf#page=124)。本实现的有界子问题和失效接口以源码/测试为准。

## 为什么不能只说“换成雅克比”

读取到的官方VR组件 differential_ik.hpp 已经有DLS与近似零空间项。现场主IK由预编译库提供，没有取得匹配的运行源码，不能认定这些头文件就是现场实际算法，也不能伪称已完成现场二进制替换。

可读头文件还存在待核对的设计风险：每个内部迭代都允许 `max_joint_vel*dt`，一次控制调用最多累积多次该步长；max_joint_acc虽声明但没有在该函数使用；返回残差来自最后一次更新之前的FK。即使每次内迭代受限，也不能直接证明整个控制周期满足速度/加速度上限。阻尼伪逆的 `I-J#J` 也不是严格零空间投影，不能保证附加避限位运动完全不影响末端。以上只针对可读文件，不据此断言已绕过实际控制器保护。

另一个确定问题是模型与模拟动作符号：导出的官方模型里左肘是[-2.356198,0]rad；部分模拟示例左肘是+0.52/+0.76rad。模拟通过不能证明这些数值可用于真机。必须使用ROS/URDF坐标的实时关节值，不能混入电机原始角度或重复应用homing offset/direction。

## 入口

依赖：numpy、scipy；无需ROS、MoveIt、Pinocchio或真实机器人。

```powershell
python -m zhike.kinematics --model zhike/kinematics/models/prime_lite.urdf --arm left --request zhike/kinematics/example.json --output ik-report.json
python scripts/benchmark_jacobian_ik.py --output ik-benchmark.json
python -m unittest discover -s tests/kinematics
```

输入显式声明frame=world_root、units=m、joint_coordinates=urdf；seed必须包含选定手臂的全部命名关节。目标使用米制position_m和单位orientation_xyzw。示例是模型合成数据，不是机器人当前姿态。seed越硬限位直接拒绝，不通过裁剪掩盖输入错误。

主运动Agent配置加：

```json
{"ik_analysis_model":"/绝对路径/实际使用的模型.urdf","ik_analysis_limits":{"left":{"left_elbow_pitch":[-2.2,-0.05]}}}
```

然后调用已鉴权的 `POST /ik/analyze`，body为example.json的结构，arm为left/right。模型只在服务启动时加载；effective limits只能进一步收窄URDF，不能扩大。须将模型与控制器实际有效限位核对，仓库附带的模型不代表现场配置。

该端点只返回分析，不调用MCP、arm、规划或发目标。未经配置返回503；请求错误返回400；求解失败candidate=null，另有best_candidate_analysis_only用于排错。返回成功仅证明局部模型FK误差和数值限位合格，execution_authorized=false、collision_checked=false始终保留。

诊断包括完整6×7雅克比、明确关节顺序、加权奇异值/秩/条件数、每个关节的限位余量及模型SHA。输出时间是solve计算时间，不包含网络、ROS、摄像头或其他请求链路。50ms是协作式计算预算，Python/操作系统调度并非硬实时保证。

## 已测结果与限制

固定随机种子20261213，双臂共60个已知局部可达目标。目标由同一模型FK生成，seed距离模型限位至少0.25rad，生成角度偏差≤0.12rad。不是随机全空间可达率测试。

| 同一有界求解器 | 收敛 | 耗时中位数 | P95 | 返回解越限 |
|---|---:|---:|---:|---:|
| 解析雅克比 | 60/60 | 3.51ms | 4.90ms | 0 |
| 中心数值差分雅克比 | 60/60 | 10.72ms | 13.02ms | 0 |

这约3.05倍改善来自本机、相同有界优化器下的雅克比计算差异。**不是与现场pick_ik/IK二进制的速度对比，不能外推为真机加速3倍。** 原始逐样本数据见docs/development/jacobian-ik-benchmark-final-2026-12-13.json。

13项运动学测试覆盖已知二维平面机构、双臂解析/数值雅克比一致性、局部收敛、限位/seed符号、远目标失败、π姿态、超时、非有限/布尔值和模型诊断；主运动HTTP9项含只读IK端点，合计22项相关测试通过。初次新增布尔回归揭示numpy隐式转换，已改为转换前检查并重测。

局部求解失败只报告STALLED_OR_OUTSIDE_LOCAL_WORKSPACE/TIME_BUDGET，不证明目标在机器人整个工作空间都不可达。没有碰撞几何与场景、没有路径规划、没有负载模型。分析通过的终点也不可当作下一拍关节命令；现场替换前仍需轨迹重定时、速度/加速度和碰撞约束，以及与实际二进制/插件接口对接。当前执行链没有默认切换到该原型。

models/是按官方固定提交裁剪的运动学测试模型，来源与Apache-2.0许可见SOURCE.json/NOTICE.md；不含碰撞/惯性/视觉几何，不应代替真实机器人描述。
