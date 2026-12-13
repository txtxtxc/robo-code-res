# 升级方案：目标—源位置—终止点任务生成

日期：2026-12-11。此文件为实现前方案；离线规划器已实现，验收修订见第 9 节。三个交付点尚未现场标定，客户位置接口也尚未接入真实 ml。

## 1. 升级目标与已核对现状

在现有理解结果之上增加 TaskPlanner：语言提出需求，视觉确定实物与客户，确定性规划选择交付点，然后输出结构化任务及任务式提示词。

核对团队 `Vision@3db9927cb2cc650ba0f6913356e0a3d8f7d0ec9b`，现有 `menu_locator.py` 主要实现三张饮料卡的定位与指尖判定；可复用 `calibrate`、`judge_by_fingertip`。
它尚不提供客户位置/身份跟踪、实物瓶子追踪、三维抓取位姿、交付区占用和三点距离计算。卡片编号也不能替代实物 target_id。

用户截图展示 Spatial Q&A、Point/affordance、Manipulation trace 的网页演示；这说明任务表达形式，但不保证比赛接口支持三种能力。
已核对的官方 `physbrain_mcp` 当前只开放 pb_capabilities/pb_locate 单目标定位工具；模型其他基础能力未在该端点开放，轨迹或规划能力须以现场工具发现为准。

## 2. 新输出应同时包含任务和提示词

TaskGoal 拟议字段：

| 部分 | 内容 |
|---|---|
| 任务上下文 | goal_id、session_id、turn_id、order_version、active_visitor_id |
| 动作 | deliver，以及数量；与实际可执行 transfer_one 等白名单技能映射分开 |
| 目标 | item_id、target_id、名称、外观/左右约束、证据与唯一性 |
| 源位置 | 料位/区域 source_id、实际目标 pose 引用、关联图像、坐标系与标定版本 |
| 终止点 | drop_id=D1/D2/D3、站点 pose 引用、放置区域 polygon/尺寸、可达与占用状态 |
| 选择记录 | 当前客户位置证据、各可用点距离、选择理由、冻结版本 |
| 完成条件 | 物品释放并稳定处于交付区域，由执行反馈/检查判定 |
| 预览 | instruction_zh、instruction_en、原图/标注派生图的来源、能力要求 |

这些先作为内部提案；跨模块字段由 txc 统一收口，不在 Agent 中复制另一份公共协议。
不知道的源位置或客户位置保持未解析，状态不是 task_ready；不能从品类名推测坐标。

## 3. 三个预设点怎么标注

现场为 D1/D2/D3 分别记录：稳定可见标记/区域、world_root 坐标（米）、放置高度和姿态、允许区域、可达机械臂/已验证技能、标定版本。
交付应定义为一个允许放置区域，而不是图像中的单个点；中心点用于距离选择，区域用于完成判定。
用现场配置与 la 校准结果固定这三个点，不让模型每轮重新猜终点。

坐标来自实际标定，样例默认填 null/disabled，不以编造的坐标启动真实规划。
场地、桌面或相机变动后，按依赖关系使受影响的坐标/投影失效；每份视觉观察与站点配置携带 calibration_revision。

## 4. 按客户距离选择终止点

先由会话绑定当前 active_visitor_id，再获取该客户的 service_position_xy_m。
它表示在已标定地面/服务平面的客户服务位置，与三个点统一到 world_root；不直接拿人脸像素和桌面像素计算距离。

候选集只保留 enabled、执行侧确认可达、未占用/未被其他任务预约、视觉无阻塞且观察有效的站点。
对每个候选点计算平面距离：

`d_i = sqrt((customer_x - drop_x)^2 + (customer_y - drop_y)^2)`

取最小值。客户与终点高度不同，距离选择默认用水平 XY；真实机器人位姿仍保留 XYZ。
近似平局时采用确定性规则（优先已有预选点，再按配置优先级），阈值由现场尺度确定，不写死为模型判断。
无可用点/客户关联不明确/观察过期时等待或澄清，不任意指定 D1。

预览阶段允许随新观察重算；用户确认后预约并冻结终止点与计划版本。执行中不因客户轻微移动而切换终点；明显移动、阻塞或目标变化时交调度重新确认，而不是自动改途。

如果头部相机能获得可靠深度和标定，可用客户锚点变换到统一服务平面；若没有深度，则须以适用的地面/服务平面投影或现场站位区标定实现近似方案。
不能把台面单应性直接用于处在不同平面的人体。若只能识别客户所在左/中/右区域，应明确这是分区交付策略，不宣称测得了精确最近距离。
多人场景先由 UI/会话规则选定服务客户；ASR 当前没有说话人定位，不能默认最近一张人脸就是讲话者。

## 5. 同一视觉链路怎样扩展

ml 统一从官方 get_camera_image 获取图像，维护有界缓存，给本轮提供：

1. `TargetObservation`：菜单选择对应的真实物品、target_id、外观约束匹配、源区域/位姿和证据。
2. `VisitorObservation`：visitor_id、当前会话绑定、服务位置、坐标系、时间和有效性。
3. `DropZoneObservation`：D1/D2/D3 的标记或投影、空闲/占用/阻塞、状态时间。

与物品/点位几何有关的观测必须对应同一场景版本；人或手的历史指向与新鲜操作区帧用途分别标注，不能混为同一帧。
固定配置坐标不要求每帧重新识别，但应验证标定仍有效。客户观察可来自另一相机，须显式记录坐标变换和时间差，不能假定三路相机同步。

推荐在操作区图像叠加稳定标记：目标 T1、源区域 S2、交付区 D1/D2/D3，并在图像上突出已选 D2。
由 ml 统一输出实际送模型的最终图；若标注图由检测后生成，记录 parent_frame_id、派生图 ID、两个哈希和变换关系，不能把不同文件声称为相同内容。
每个模型请求都绑定确定的图像版本，不再次抓取无关的最新帧。

## 6. 目标—位置—终止点提示词

以下仅为模板示例，D2 代表经过距离计算选出的点，并非已标定的现场结果。

中文：

> 目标：领取一瓶雪碧，图中标为 T1。源位置：左侧供料区域 S2。终止点：将雪碧竖直放入交付区 D2；D2 是当前客户最近的可用交付点。完成条件：物品已释放并稳定放置在 D2 区域内。

英文：

> Pick up one Sprite bottle marked T1 in the left supply area S2. Place it upright inside delivery region D2, selected as the nearest available delivery point to the current customer. The task ends after the bottle is released and rests stably inside D2.

拼装来源：目标/数量来自语言与视觉共同确定；源位置来自实物观察；终止点来自站点选择器。模型不负责猜客户身份、改数量或选择未经标定的落点。
提示词引用可见标记和图像区域；真实 world_root 坐标在结构化任务中传给执行侧，不把米坐标直接当成图像像素。

如果现场接口支持任务问答/轨迹，可按相应任务类型提交完整任务文本并校验返回。
如果只提供 pb_locate，完整任务仍保留，但适配器只向 target 参数传具体目标描述，用同图 image_base64 定位物品；D2 从已标定配置取得。不要把整段取放指令塞进一个“找物体”参数，假装接口支持轨迹执行。
返回的二维轨迹只作空间证据/可视化，不直接交机器人作为关节轨迹。

## 7. 状态机与代码升级

保留 UnderstandingAgent 的语义 ready 兼容行为。新 TaskPlanner 单独负责：

`semantic_ready → waiting_target → waiting_visitor → selecting_drop → ready_for_confirmation → task_ready`

任一阶段可进入 needs_clarification/failed/cancelled；状态表示真实缺口。尚无图像时输出带缺失字段的草案预览，不伪造已选目标或终点。

拟议文件：task_goal.py、task_planner.py、drop_selector.py、task_prompt_builder.py、现场站点配置示例及对应 tests。网络请求继续放在独立适配层。
同句多个物品分别保留数量和引用；多份交付由调度拆为实际物品步骤，逐次验证库存/目标/落点容量，不能将一个目标点当成多件物品。

## 8. 分工与实施顺序

| 负责人 | 新增工作 |
|---|---|
| 语言/Agent | 口语标准化、保留语义条件、生成 TaskGoal、确定性选点、拼装任务提示词、缺失条件与状态显示 |
| ml | 现有菜单指向封装；真实物品、客户服务位置与身份关联证据、站点状态、同场景图像和投影元数据 |
| txc | 公共协议、会话/确认与站点预约、版本控制、前后端交接 |
| la | 三点可达性和放置姿态标定、技能能力、结果/位姿校验与执行反馈 |

先做纯离线任务规划器：输入固定的视觉/客户观察与三个配置点，验证任务和提示词；再接 ml 的真实观察，最后验证模型与机器人。
验收至少包括：客户在三个区域分别选点、最近点被占用、平局、多客户、标定失效、客户移动、缺源位置、外观不唯一、多份任务以及请求图像版本错配。

来源：[视觉现有交接](https://github.com/txtxtxc/robo-code-res/blob/3db9927cb2cc650ba0f6913356e0a3d8f7d0ec9b/discuss/vision-handoff-human.md)、[官方 PhysBrain 接口](https://github.com/LiteCommunity-DeepCybo/lite_hackthon_repo/blob/0be6999330e383554560574daef8e5dd85d2cb24/lite_ws/src/lite_mcp_server/docs/physbrain_guide.md)。

## 9. 验收修订（2026-12-11）

离线规划器首轮验收不通过，已按复现问题修订并补 8 项回归测试：

1. 空间条件只有 `spatial_ok=true` 才通过；`None/false` 均需澄清，回执若带 `spatial_constraint` 还须与语言条件一致。
2. 观察若声明 `frame/units`，必须是 `world_root`/`m`；相机坐标或像素单位直接失败，不用于米制距离。
3. `goal_id` 加入 order_version 与任务条目位置；同一 session/turn 的新版本使旧版本预约/冻结失效，旧目标不可再确认。
4. `TaskPlanner.plan` 返回深拷贝，确认使用内部快照；外部篡改返回值不影响选定交付点。
5. 未来观察超过 5s 允许时钟偏差即拒绝（`OBSERVATION_FROM_FUTURE`），不再只检查过旧。
6. 指代/排序引用必须同时提供并匹配 `frame_id` 与 `image_sha256`，缺哈希不再跳过比较。
7. 理解快照若带 `state`，必须是 `ready`；非 ready 状态返回 `UNDERSTANDING_NOT_READY`。

提示词同步修正：冻结目的地后表述为“确认任务时选定并已预约”，不再声称客户当前最近。
以上仍为离线单元测试结论；真实 ml 观察、D1—D3 标定与机器人执行未验收。
