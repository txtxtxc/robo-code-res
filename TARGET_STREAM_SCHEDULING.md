# motion_server 目标流调度补丁

本次交付是**官方源码基线的待现场验证补丁**。用户报告的独立调度实验失败仍然有效：16.92 Hz、332.7 ms 最大间隔、16 次 DWELL、1 次 FAULT。未取得现场 `motion_server_scheduled.py`，没有把它认定为本补丁的前一版，也没有认定具体阻塞函数已找到。摘要保存在 `docs/development/target-stream-user-report-2026-12-13.json`，不是原始采样文件。

## 改动

- 官方旧节点的目标 tick、TF 读取和状态定时器共享 ROS executor。目标 tick 现在由单独的截止期线程推进；TF 缓存刷新、低频状态构造分别运行，ROS executor 保留订阅、服务和规划回调。
- TF 的慢读取不占缓存锁，控制环只读取短临界区缓存。刷新失败或缓存超过 0.2 秒未刷新返回不可用；这个年龄是**缓存刷新年龄**，不冒充 TF 时间戳的新鲜度，也没有替换设备安全阈值。
- 以当前单调时钟采样已有轨迹。慢 tick 后跳到下一个未来截止期，不追赶执行过期周期，不额外制造保活目标或更新旧目标时间戳。原有官方静态保持语义保留。
- `runtime.start()` 在节点已拥有调度线程时拒绝启动另一条循环。MCP 绑定和节点构造完成后才启动工作线程。异常锁存停止该工作线程；不自动重启、清障或重新 arm。销毁前必须确认线程已经退出。
- 状态新增 `target_stream`：线程存活、回调次数、跳过周期数、最大耗时/迟到，以及实际 `publish()` 返回次数、发布间隔、超过 60 ms 的次数、最近 P99。TF 刷新、runtime tick、消息构造与发布、夹爪发布、状态构造分别计时。**publish 返回不等于 DDS 接收或电机收到。**
- `runtime.running` 对节点部署读取真实工作线程状态；配置频率不是实测频率，armed 也不是发布健康判据。

线程仍共享 Python GIL 和系统调度。长时间原生调用、`runtime.tick()` 内的处理、DDS publish、夹爪发送或 OS 停顿仍可能造成超时。这里没有硬实时保证；若再失败，应按分阶段耗时与接收证据定位，不能再次用“已独立线程”宣告修好。

## 文件与适用版本

`lite_ws/src/lite_mcp_server/` 是**部分源码覆盖层**，不是可独立 colcon 构建的完整包。保留官方包的其余文件、配置和 launch：

| 文件 | 用途 |
| --- | --- |
| `service_as_policy/node.py` | 节点接线、线程所有权、发布统计 |
| `service_as_policy/runtime.py` | 拒绝第二个循环、真实运行状态与诊断字段 |
| `service_as_policy/target_stream.py` | 无 ROS 的调度、缓存与有界统计 |
| `PATCH_BASELINE.json` | 官方来源提交、基线哈希、测试 session 来源 |
| `LICENSE` | 官方 Apache-2.0 许可 |

node/runtime 基于官方 `0be6999330e383554560574daef8e5dd85d2cb24`；离线联测 session/planner 用团队 `qoder_ik_speed_fix` 的 `fc27bb4ad50d2e3142468940445f1bf7bfe0bcb6` 更新。没有替换这个 session，也不覆盖其锁与规划修复。

先确认**实际进程**加载的 Python 模块路径、进程命令、source 的 overlay，检查目标包：

```bash
python3 scripts/check_target_stream_overlay.py \
  --package /home/txc/lite-community/lite_ws/src/lite_mcp_server
```

该命令只读，无进程操作。基线不符会以 2 退出；即使通过，也不证明进程加载的是该路径。若现场用了 scheduled 入口或独立实验脚本，先取得源码并审查差异，不能盲目覆盖。哈希统一 LF 换行，仍拒绝其他源码差异。

现场应用时先按官方流程收掉旧实例，由现场人员照看设备，再把这三个 Python 文件合入已核对的完整官方包；按原官方方式构建/source/启动，并再次核对实际加载文件。没有修改控制器、CAN、限位、速度参数、60 ms 目标超时或底层 FAULT 逻辑。此 PR 不会自动部署、清障、使能或执行抓取。

## 只读采样

在 ROS 环境中运行：

```bash
python3 scripts/monitor_target_stream.py --duration 310 --warmup 10
```

只有源与监测进程共用同一系统时钟时才加 `--same-host` 估计 source timestamp 到接收的延迟。它不等于网络专属延迟；时钟校正也会影响它。否则默认不计算跨时钟传输时延。脚本无发布者，无 arm/enable/clear/stop 调用。

修正了旧监测漏存 `src` 的问题；兼容字典与对象元数据；空流、单帧、空统计不会崩溃；按 publisher GID 分开算间隔，多发布者或 GID 不可用会标记测量条件不满足。记录源时间回退、序号不递增和头尾无流时间。P99 是有界最近窗口，max/超阈计数为本次累计。退出码 0 仅代表形成有效接收样本，**不是验收通过**。

仍须同时保存 Move 状态迁移和 joint_states，关联相同时间窗口；不能只看平均 Hz、线程存活、日志没报错或零位移。真机 310 秒窗口须满足原定零 DWELL、零 FAULT，并核查目标最大间隔及全部保护状态；未通过前不能把抓瓶流程记为完成。

## 本次离线验证

72 项通过：新增调度/监测/节点方法回归 30 项，官方 runtime/session/planner 相关测试 42 项。新测试不依赖 ROS：

```bash
python -m pytest tests/target_stream -q
```

覆盖慢 TF 不持锁、慢遥测不阻挡目标工作线程、失效缓存、截止期跳过、发布异常锁存、阻塞线程退出、所有权、节点实际 tick 方法、版本拒绝、源/接收间隔与监测空数据。测试的慢回调使用释放 GIL 的阻塞替身，不代表隔离了 CPU/GIL 争抢。ROS 节点接线只做方法/源码检查，未在本机导入 ROS 或启动真实节点。未执行 Linux ROS/CAN、真实模型、310 秒真机热测或抓瓶。结果见 `docs/development/target-stream-offline-2026-12-13.json`。

完整的分阶段操作、接管/停止区别、单臂闭环与面板移交，见 [运动 Agent 操作指南](qoder_agent/MOTION_CONTROL_RUNBOOK.md)。特别注意：当前 node 的 task_target 使用 MoveTargetArray，不能直接匹配 TFMessage 订阅端；先核对现场 task_target_format，见指南 B 阶段。
