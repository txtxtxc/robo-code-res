# visual_language_agent：传输无关的理解 Agent

2026-12-11：首个可运行版本。Windows 同机运行语言和 ml 视觉前端，图像来自 Ubuntu 官方服务。
已实现：任务解析、分流、有限状态机、同帧结果融合。未实现：网络传输、真实相机/PhysBrain 调用、运动。

**两个运行版本**：本目录是两版共享的理解核心；Windows 测试版继续使用根目录 `.cmd` 和语音 Demo，Ubuntu 遥操版见 [ubuntu_edition/](../ubuntu_edition/README.md)。版本边界见 [VERSIONS.md](../VERSIONS.md)。

## 运行与验收

历史开发与测试数据见 [开发日志](../开发日志.md)；后续每个阶段持续追加。

**语音与 Agent 已合并到一个窗口：双击根目录 `启动语音理解Demo.cmd`，说完超过 2 秒后同时显示识别原话和物品/数量。详见 [合并验收步骤](ASR_AGENT_DEMO.md)。**

沿用现有声音环境，在项目根目录安装轻量状态机依赖：

```powershell
.\.venv-language\Scripts\python.exe -m pip install -r visual_language_agent/requirements.txt
```

双击根目录 **启动理解Agent验收.cmd**。依次验证：明确指令直接 ready；视觉指代 waiting_vision；喂入 ml 夹具后得到同帧结果；不可靠结果澄清；取消进入 cancelled。
示例视觉输入为人工夹具，程序会明确标注，不把它说成真实识别。

```powershell
.\.venv-language\Scripts\python.exe -m visual_language_agent.demo --interactive
.\.venv-language\Scripts\python.exe -m visual_language_agent.demo --text "拿一瓶水"
.\.venv-language\Scripts\python.exe -m visual_language_agent.demo --asr-result "runtime/language/recordings/take_实际编号/transcript.json"
.\.venv-language\Scripts\python.exe -m unittest discover -s tests/visual_language_agent
.\.venv-language\Scripts\python.exe -m unittest discover -s tests/language
```

--asr-result 复用 final ASR 文字及 session_id/turn_id，不重复运行 ASR。交互模式支持 `:vision 回执文件.json` 和 `:quit`。

## 状态机与成熟框架

```mermaid
stateDiagram-v2
    [*] --> idle
    idle --> parsing: start_turn
    parsing --> ready: 明确品类与数量
    parsing --> waiting_vision: 这个或这瓶水
    parsing --> clarifying: 不明确或不支持
    waiting_vision --> ready: 同帧可靠结果
    waiting_vision --> clarifying: 歧义或超时
    waiting_vision --> failed: 错帧或故障
    parsing --> cancelled: 取消
    parsing --> ignored: 非任务评论
    waiting_vision --> cancelled: cancel
    ready --> parsing: 新轮次
    clarifying --> parsing: 新轮次
    failed --> parsing: 新轮次
    cancelled --> parsing: 新轮次
    ignored --> parsing: 新轮次
```

实际使用 [pytransitions/transitions](https://github.com/pytransitions/transitions) 的 Machine，固定 0.9.3、关闭隐式自动跳转。
参考 [LangGraph 官方工作流路由](https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/workflows-agents.mdx) 的条件分流与工具结果交接；本版没有引入 LangGraph 或额外 LLM SDK。
复用 `zhike.language.parser.UtteranceParser`、ItemCatalog 和中文数量规则，并以独立词典增加三种饮料。内部解析子类不使用旧协议的三品类校验，而由本模块做语义约束；不修改旧接口、不把扩展提案冒充旧协议 Intent。

## 与 ml 共享同一次取图和识别

```python
from visual_language_agent import UnderstandingAgent, observation_from_ml
agent = UnderstandingAgent()
pending = agent.start_turn("这个来两瓶", session_id="s1", turn_id="t1", frame=frame)
# raw_ml_result 是 ml 已经对该 frame 完成的识别结果，不再次调用相机或模型。
observation = observation_from_ml(raw_ml_result, frame, pending)
result = agent.provide_vision(observation, frame=frame, image_bytes=original_image_bytes)
```

frame 包含 frame_id/image_sha256/camera_id/width/height，必须属于 ml 实际输入的图像版本。
Agent 核对回执中的 request_id/session_id/turn_id/order_version/frame_id/image_sha256；提供字节时还核对内容哈希。
仅传元数据则标记 metadata_only，不能称为独立验证了原图；图像宽高由上游解码确认，此核心不另解码。
包装器不能证明上游算法真的使用了这张图，ml 的取图和推理封装须在源头确保绑定。缩放、转码或旋转后的版本要有自己的元数据，不能混用哈希与坐标。
启动时没有图像也可先 waiting_vision，再由 provide_vision 同时交原帧和结果。没有第二个相机入口。

ml 原始 result 使用 target_name/target_id，后者是菜单卡号。unique 且 tip_reliable 明确为 true 才采用；unknown/ambiguous/可靠性缺失均澄清，error 则失败。
本 part 不假装现有 menu_locator 所有分支已带 tip_reliable；需要 ml 补齐。

## 公开入口与边界

任务输出的下一阶段方案见 [目标—位置—终止点规划升级](TASK_PLANNER_UPGRADE.md)。离线规划器已实现，现场三个交付点仍尚未标定。
口语前处理已支持有限功能词结巴/重启清理；“长得像老虎”和明确颜色作为 visual_attributes 保留，等待视觉验证。无任务的抱怨可进入 ignored；不泛化删除未知实词、否定、数量或改口。

- start_turn(text, session_id=..., turn_id=..., order_version=0, frame=None, vision=None)
- start_capture(capture, order_version=0)：消费已有 final ASR 结果。
- provide_vision(observation, frame=None, image_bytes=None)、tick()、cancel()、snapshot()。

一个实例只处理一个活动轮次；每位访客使用独立实例。新轮次替换旧轮次，迟到结果不覆盖当前任务。
调用方定期 tick 检查视觉超时；本版没有后台计时线程，提供视觉结果时也会检查超时。
ready 仅表示语义提案就绪。输出始终 execution_authorized=false、physbrain_called=false，不确认订单或运动。
明确指令只省去视觉指代理解；后续真实抓取仍可能需要空间定位。

支持水/资料/纪念品及可乐/雪碧/芬达，明确数量、同句修改、增加、移除和取消。数量范围 1..20 是语义限制，不是库存声明。移除数量为 null。
“两瓶”不推断品类；“这瓶水”仍走视觉，并检查水与视觉品牌是否冲突。
“拿左边的一瓶雪碧”等明确左右短语会保留品类、数量和 spatial_constraint，并走视觉分支；视角未指定时保持 unspecified，不把同品牌命中当成已验证相对位置。
显式颜色与“长得像/看起来像”等外观条件会存为 visual_attributes 并进入视觉分支；单纯品类命中不能验证这些描述。
指定放置位置、未知动作、未知品牌、模糊数量仍会澄清；多个不同视觉引用、访客左右排序暂不自动解析。
有限结巴、重启和口语成分在副本上清理，保留原始 ASR；同一描述中的重复“那个”不会自动当成多个物体。见 [口语容错说明](COLLOQUIAL_UPDATE.md)。
本版为确定性理解，没有自由语言大模型。跨轮补数、订单账本与确认由调度层处理；澄清答复作为新轮提交。

视觉分支生成 pb_locate 的 target/instruction 预览及同帧绑定；Ubuntu 适配层把本地图转 image_base64 提交（官方上限 12MB），并保留返回标注图供复核。
当前 ml 识别菜单卡，因此预览用途为 reference_selection，菜单点不是瓶子抓取位置。领取任务另行保留。

## 交付文件

agent.py：状态机与融合；frames.py：同帧绑定与回执包装；parser.py/catalog.json：现有规则的内部适配；demo.py：入口。
详见 [Agent 设计](AGENT_DESIGN.md)、[部署更新](DEPLOYMENT.md)、[视觉分工](VISION_HANDOFF.md)、[官方资料核查](OFFICIAL_REVIEW.md)。
真实相机、ml 手部模型、PhysBrain、跨机传输与运动未由本 part 验收。语音合并入口已用合成中文和真实 Paraformer 验证，真实麦克风仍需现场验收。

## 任务规划器（离线）

规划器输入理解结果、模拟的视觉观察与 D1—D3 站点配置，输出结构化 TaskGoal 和“目标—源位置—终止点”提示词；当前不接真实视觉、不联网、不调用 PhysBrain。

- task_goal.py：TaskGoal 结构；drop_selector.py：最近交付点选择；task_planner.py：plan_delivery / TaskPlanner / load_stations_config；task_prompt_builder.py：中英文提示词；delivery_stations.example.json：D1—D3 样例配置。
- 输入契约：理解快照若带 `state` 必须为 `ready`；观察坐标若声明 `frame/units` 必须为 `world_root`/`m`；左右等空间条件需 `spatial_ok=true`；未来观察超过 5s 时钟偏差、过期观察、缺失或错配的 `frame_id/image_sha256` 均拒绝。
- 任务身份与生命周期：`goal_id` 含订单版本与任务条目位置；同一 session/turn 的新订单版本会使旧版本预约和冻结失效；冻结后提示词表述为“确认任务时选定并已预约”，不再声称当前最近。
- 样例中的 D1/D2/D3 全部 disabled、坐标与标定版本为 null，禁止直接用于真实规划；现场标定后按 world_root 米制坐标、放置区域和 calibration_revision 填入。
- Demo：运行根目录 `启动任务规划演示.cmd`，或 `python -m visual_language_agent.planner_demo`；其中 D1—D3 为模拟坐标。
- 运行测试：`python -m unittest discover -s tests/visual_language_agent -v`。
- 规划结果只作预览：execution_authorized 与 physbrain_called 恒为 False，提示词不代表机器人执行授权。
- 下一步：接入 ml 的目标、客户服务位置与交付区状态观察，再由独立适配层提交 PhysBrain。
