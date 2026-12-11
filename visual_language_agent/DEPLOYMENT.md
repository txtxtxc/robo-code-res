# 现场部署更新：Windows 共享官方取图链路

2026-12-11。理解核心已实现；以下网络链路为后续集成方案。

## 官方资料确认

Windows 可作为 MCP 远程客户端，向 Ubuntu 的机器人 MCP 服务调用 get_camera_image，收到文本元数据与实际图像内容，在 Windows 解码/保存。
这省去一个自定义的跨机文件服务器；物理相机和 ROS 采集仍在 Ubuntu，Windows 不直接打开其 /dev/video 设备。
MCP 指南英文版第 2.3 节给远程 Python 客户端，第 3.2 节给相机接口。save_path 是服务器保存位置，Windows 本地另存应解码图像内容块。

## 推荐链路

```mermaid
flowchart LR
    C[Ubuntu相机与官方MCP] -->|返回图像| M[Windows ml统一取图与缓存]
    M --> V[ml视觉分析]
    V -->|同帧ID和哈希及结果| A[理解Agent]
    S[Windows声音与ASR] --> A
    A -->|明确指令| D[语义任务提案]
    A -->|视觉指代| P[同帧提示词预览]
    P --> T[后续传输适配]
    T --> B[官方physbrain_mcp]
    B --> R[结果交Ubuntu调度与执行侧]
```

当前理解模块不调用网络。Windows 调模型时通常先收到结果，再转给 Ubuntu；委托 Ubuntu 发起请求时，结果先回 Ubuntu。两个模式选择一个调用者，不重复请求。

## 图片给 PhysBrain 的官方途径

最新官方仓库有独立 physbrain_mcp，稳定工具为 pb_capabilities/pb_locate。
pb_locate 接收具体 target，加 image_base64 或沙箱内 image_path，二选一。跨机可直接发图像 base64，同 Ubuntu 共享文件时才用该服务可读的沙箱路径。
因此不需要假设共享磁盘、发明 .jyson 格式或把 Windows 文件路径直接交服务器。
预研工具默认关闭，比赛实际开放的服务地址与工具面须通过现场 capabilities/tools/list 核实。

## 同帧一致性与时间

ml 对实际输入图像分配 frame_id、SHA256、尺寸和变换信息；Agent 消费同一次分析的结果。后续送 PhysBrain 时复用同一份编码图像。
菜单指向帧与抓取工作区帧用途不同，菜单点不能直接用于抓瓶子。

语音和 ml 在同一 Windows，可用同一单调时钟记录收帧/提交任务与音频时刻，减少跨机对齐复杂度。
但收帧时间不等于曝光时间。Ubuntu 源时间与 Windows 单调时间也不能直接相减。
官方 MCP 是请求/响应，只取连续流的最新缓存帧，不提供任意历史帧查询；返回 age_s/latency_ms/waited_s 与尺寸。
ml 应在说话期间持续取图，在 Windows 保留有界历史缓存；不能等 2 秒静音和 ASR 结束才首次取图。camera=all 三路顺序抓取，并不同步。
如缺可靠同期证据，可明确提示“请保持指向”，由 ml 取一帧并绑定本轮，再由用户确认；这只是交互补偿，不是假装自动同步。
frame_id/hash 保证算法消费的内容一致，不能单独证明画面与说“这个”的时刻一致。

## 本 part 范围

已实现：本地理解、路由、FSM、同帧回执检查、超时/取消和预览。
后续：共享 gateway 取图、ml 模型封装、真实 pb_locate 请求、结果交给 Ubuntu、最终确认和执行。
麦克风继续本地采集，不额外创建音频网络端口。未连接任何机器人服务。
