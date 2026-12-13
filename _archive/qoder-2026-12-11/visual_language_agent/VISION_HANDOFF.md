# 给视觉队友：与 visual_language_agent 的分工及交接草案

日期：2026-12-11。理解核心已实现；相机、ml 真模型与网络联调仍待交付。
本文件可直接转交视觉队友；尚未由程序发送给任何人。

## 最新接口优先

新增规划分工草案见 [目标—位置—终止点升级方案](TASK_PLANNER_UPGRADE.md)：未来需补客户会话关联及位置、真实物品源位置和交付区状态。这些当前未在 Vision 分支实现，不将菜单卡检测结果当成已有客户/实物定位接口。

口语解析新增 reference.visual_attributes：appearance=["长得像老虎"]、color=["红色"] 等；不能只用品类命中宣称满足描述。当前核心在只有品类结果时会继续澄清，完整属性核验需要你方后续接入。原始文字、清理副本与描述条件均保留。

复用你已经获取并分析的同一张图，不让语言 Agent 重新取图。明确指令（拿一瓶水）直接走 language_only；这个/那个/这瓶水进入 waiting_vision。
当前可导入 `UnderstandingAgent` 和 `observation_from_ml`。Agent 返回本轮上下文后，用 `observation_from_ml(raw_ml_result, frame, pending)` 包装已有结果，再 `provide_vision(observation, frame=frame, image_bytes=原图字节)`。
frame 需含 frame_id/image_sha256/camera_id/width/height；缩放后的坐标与对应图像版本不能混用。旧轮次回执被忽略，错帧/错哈希会失败。
原始 target_id 保留为菜单卡号；tip_reliable 必须明确为 true，否则澄清。现有框内命中分支缺该字段，需要你补齐；不要让包装器替算法宣称可靠。
官方 get_camera_image 可直接向 Windows 返回图像内容，你负责统一消费与缓存；不必另造跨机文件服务器。它只给最新帧，Windows 侧历史缓存仍需要维护。
后续 pb_locate 已有 image_base64 途径，但此 part 不实现传输。完整运行方式与限制以 [README](README.md) 为准，下面保留后续协作事项。

**部署更新：你的视觉模块和语言模块都运行在同一台 Windows；机器人相机接 Ubuntu，图像通过后端供图接口送到 Windows。详情以 [DEPLOYMENT.md](DEPLOYMENT.md) 为准。Ubuntu 供图服务由后端负责人交付，你负责 Windows 消费端并共同联调；本文件不要求将你的全部识别算法搬到 Ubuntu。**

## 1. 分工变更

语言负责人现在负责 Agent，覆盖声音/文字到 PhysBrain 请求及返回校验的全过程。
`visual_language_agent/` 是新 Agent 目录，复用你已经写好的 `zhike/vision/menu_locator.py`，不会重写菜单定位和 MediaPipe 指尖算法。
PhysBrain 请求由语言 Agent 唯一协调，你这边不需要另写 PhysBrain 客户端。推荐实际网络调用交给 Ubuntu 后端；若选择 Windows 直连，则结果须由前端再交给 Ubuntu，不能假定模型主动回传另一台电脑。

| 语言负责人 / Agent | 视觉队友 | 保留团队集成边界 |
|---|---|---|
| 录音、ASR、原始文字和音频时序 | 相机取图、原图与元数据 | 公共协议、订单版本和有效确认由调度层统一管理 |
| 解析动作、对象、数量、否定、改口 | 菜单卡定位、指尖识别、证据质量 | 运动交执行模块，不由视觉或 Agent 直接驱动电机 |
| 选择需要哪段视觉证据、融合结果、生成澄清文案 | 缓存历史帧并按指定时间区间提供 | 共享 MCP gateway 由主程序注入，不分别维护设备连接 |
| 提示词模板、PhysBrain 请求和响应检查 | 提供新鲜操作区图像；后续深度与标定资料 | 本文件中的新字段为对齐草案，不冒充已合入公共协议 |

这次分工替代旧联动说明中“视觉封装 PhysBrain 客户端”的安排。数量仍由语言侧处理，视觉不能把“两瓶”改成“一瓶”。

## 2. 对你现有成果的核对

核对 `Vision@3db9927` 与 `main@dd7c8d0`，相关视觉目录相同。

- 可复用：`calibrate(img_rgb, specs=None, tuning=None)`、`judge_by_fingertip(img_now, calib)`、`BRAND_SPECS`。
- 当前范围：可口可乐、雪碧、芬达三张菜单卡；不是任意饮料瓶检测。
- 代码实际返回 `target_name/target_id`，不是交接文档示例中的 `brand/card_id`。Agent 会适配，建议你同时更新文档或提供统一包装。
- `target_id` 是卡片数字编号，Agent 会称为 `menu_card_id`，不作为实体瓶子的 ID。
- 照片、叠加图和 `hand_landmarker.task` 未入库。请提供可复现的获取方式及少量可分享的标注样张，避免只交 CSV 却无法复测。
- 24 张输出为 23 条 unique、1 条 unknown；缺完整人工真值，双方都不将其表述为 95.8% 准确率。

## 3. 请优先完成这些工作

### P0：让 Agent 能稳定拿到图像与指向结果

1. **给现有函数增加可复用服务封装。** 支持接收 RGB 图像或不可变图像文件路径；初始化校准和手部模型一次，后续重复调用；提供明确关闭方法。CLI 继续保留用于排错，Agent 不解析 CLI 打印文字。
2. **对齐错误语义。** 无手/没指到可以为 unknown；MediaPipe 不可用、模型缺失、图片损坏、校准失效必须为 error。目前 `find_fingertip()` 的失败被 `judge_by_fingertip()` 统一转成 unknown，需要拆开处理。
3. **统一证据字段。** 各返回分支都应说明是否可靠及原因。现有框内命中分支没有 `tip_reliable`，需要明确它的语义，不让调用方猜默认值。
4. **接相机供图与历史帧缓存。** 先接一路能看到菜单和访客手的相机；按配置选择 `head/left_wrist/right_wrist`，不假定三个画面同步。机器人相机通过团队共享 gateway 读取。
5. **提供两个取图能力。** 一是按时间区间查说话同期帧，二是获取新鲜操作区图像。名字可按你最终实现定，Agent 用适配层接入。无匹配帧应返回明确失败，不偷偷回“最新帧”。

建议缓存从 5fps、120 秒、96MiB 上限开始实测；缓存满优先守住内存限制，明确报告淘汰。不要长期缓存无压缩 NumPy 帧导致数百 MB 至 GB 占用。

### P1：真实操作区与执行侧资料

- 菜单品牌与实际料位/实物的关联通过配置和观察建立，不能把卡片框直接交给机械臂。
- 需要实际定位时，提供操作区图像；若要求执行，再与 la 对接深度、坐标系、标定版本及 `DEPTH_CONTRACT.md`。
- “从我左边第二个”、多手、多物品连续指向目前未验证。先明确返回不支持/需要澄清，后续逐项增加测试。

## 4. 拟议交接内容

以下是双方要对齐的字段清单，不是已经存在的 VisionService/API。可由服务包装层提供，最终跨模块消息由公共协议维护者收口。

| 数据 | 至少携带 |
|---|---|
| Agent 发给视觉的指向请求 | `session_id`、`turn_id`、`reference_id`、完整 `utterance`、局部 reference、采集起止、人声起止、`clock_id` |
| 图像帧 | `frame_id`、`camera_id`、`captured_at_ms`、`clock_id`、不可变 `image_path` 或图像内容、宽/高、颜色格式 |
| 预处理信息 | 原图宽高、处理图宽高、缩放/裁剪/旋转/镜像映射、`calibration_revision` |
| 指向结果 | `status`、菜单品牌和卡号、`frame_id`、原始算法结果、指尖/卡框证据、可靠性及原因 |

`frame_id` 对应的图片不能被“最新帧.jpg”不断覆盖。建议文件名唯一，或者传不可变字节及内容哈希。
RGB 与 BGR 必须声明；`menu_locator` 当前接收 RGB。
指尖像素属于它实际处理的图像尺寸；缩小到 1280 宽后得到的坐标不能直接解释为原图坐标。
相机图像本身没有“0–1000 的像素单位”，MCP/PhysBrain 中某个点字段的坐标编码要按该工具真实契约确认。

## 5. 我们给你的信息与对开放问题的回答

- 基线语音链路已可用：本地 Paraformer，最后人声后超过 2 秒结束录音。此前已有本机测试中预热后推理约 0.1–0.2 秒，只作为历史量级参考；实际还包括保存、排队和联调开销，需要同机复测。
- 因为有静音等待和 ASR 延迟，**从一开始就边说边采帧**，不能等文字出来才拍手。
- Agent 保留完整原话及原录音；可以提供完整 capture 区间和更窄的人声区间。
- 首轮词典从你现有三品牌出发，用配置集中维护中文名、英文描述和经确认的别名；“绿色的”是视觉描述，不能只凭词典直接当作雪碧。
- “这个/那个”都先生成 pointing 引用；不凭字面断言远近。
- 数量独立于指向。指一次卡、说“三瓶”，通常只解析一次品牌，数量仍为 3；不要求为每瓶重新指一次。
- 支持数量修改、取消和重说。每个引用独立绑定结果，新轮次和旧轮次不混用；缺可靠词级时间时，不猜多个指代的先后对应。
- 初始复述模板：“您要两瓶雪碧，对吗？”；unknown：“您要哪一款？请再指一下，或直接说饮料名称。”；ambiguous：“您指的是可乐还是雪碧？”（候选随真实结果变化）；error：“视觉模块暂时不可用，请稍后重试。”

## 6. 双方验收清单

| 场景 | 视觉侧预期 | Agent 侧预期 |
|---|---|---|
| “这个来两瓶”且同期指向明确 | 返回同期帧、品牌与可靠证据 | 合并数量 2，展示目标并复述 |
| 说完已收手，2 秒后才得到文字 | 仍能取到说话期间的历史帧 | 不用 ASR 完成时最新帧替代 |
| 过期、已淘汰或不同 clock_id 的帧 | 返回明确不可用/未对齐 | 澄清或失败，不伪造匹配 |
| 画面无手 | unknown | 请用户说名称或重新指 |
| 缺手部模型、相机失败、图片损坏 | error | 显示故障；不当成用户没指 |
| unique 但 tip_reliable=false/未声明 | 保留质量及原因 | 不自动采用为已确认目标 |
| 原图缩放或镜像 | 返回映射和处理尺寸 | 验证点属于正确图像坐标 |
| 菜单卡识别为雪碧 | 仅证明选了雪碧品类 | 用新鲜操作区图像另做实体定位 |

先以“文字 + 你提供的样张”联调，再接声音、相机和局域网 PhysBrain。fixture 模式与真实模式分别标注，不将替代数据说成真实相机结果。

## 7. 核对来源

- [已核对的菜单识别源码](https://github.com/txtxtxc/robo-code-res/blob/3db9927cb2cc650ba0f6913356e0a3d8f7d0ec9b/zhike/vision/menu_locator.py)
- [视觉现有交接说明](https://github.com/txtxtxc/robo-code-res/blob/3db9927cb2cc650ba0f6913356e0a3d8f7d0ec9b/discuss/vision-handoff-human.md)
- [执行侧深度与坐标契约](https://github.com/txtxtxc/robo-code-res/blob/dd7c8d04aabe2b76b0d62f5612b31abeb64ea110/zhike/execution/DEPTH_CONTRACT.md)

本文是设计交接草案。相机缓存、服务封装及 Agent 均尚未因本文件而实现或验收。
