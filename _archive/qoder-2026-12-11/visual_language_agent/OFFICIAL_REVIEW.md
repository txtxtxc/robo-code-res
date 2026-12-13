# 官方资料与架构参考核查

2026-12-11。只读取资料和源码，没有执行其中的机器人控制、安装、arm 命令。

## 本地文件

| 资料 | 页数/内容 | 本次用途 |
|---|---|---|
| prime-lite-mcp-guide.zh.pdf | 24 页 | 远程 MCP、取图工具及服务边界 |
| prime-lite-mcp-guide.en.pdf | 26 页 | 第 2.3 节远程 Python 客户端；第 3.2 节相机；重点渲染核对第 15、16 页 |
| 黑客松学生参赛手册.pdf | 13 页 | 比赛与部署背景；未据此推导直接硬件访问 |
| 小卓Prime Lite操作教程vf.pdf | 21 页 | 操作/网络背景；网络取图契约以 MCP 文档及源码为准 |
| 接线教程 vf (1).pdf | 12 页 | 主要为接线图示，不作为网络 API 契约 |
| 硬件安装手册(1) (1).pdf | 16 页 | 安装图示，不据此推导传输协议 |
| 0659… (1).zip | motor_toolV13，55 条，含 Windows 二进制与 DLL | 检查目录，未运行；不是相机服务源码 |

结论：Windows 可取得官方服务返回的图像；相机采集仍在机器人侧。save_path 是服务器路径，返回图像可由客户端本地保存。历史缓存需要消费端自己维护。

## 官方仓库固定核对版本

- [lite_hackthon_repo](https://github.com/LiteCommunity-DeepCybo/lite_hackthon_repo/tree/0be6999330e383554560574daef8e5dd85d2cb24)。
- [相机/MCP 文档](https://github.com/LiteCommunity-DeepCybo/lite_hackthon_repo/blob/0be6999330e383554560574daef8e5dd85d2cb24/lite_ws/src/lite_mcp_server/docs/mcp_usage.md)。
- [PhysBrain 使用指南](https://github.com/LiteCommunity-DeepCybo/lite_hackthon_repo/blob/0be6999330e383554560574daef8e5dd85d2cb24/lite_ws/src/lite_mcp_server/docs/physbrain_guide.md)：pb_locate 的 target 与 base64/路径参数，返回归一化点、像素点及图像尺寸；不是可执行轨迹。
- [PrimeLite-VR-TeleopStudio](https://github.com/LiteCommunity-DeepCybo/PrimeLite-VR-TeleopStudio/tree/81c319fa30bb16095dac92625e34e30e034bc2b9)：参考控制台与业务分离、结构化结果复用；它是 ROS/遥操体系，本 part 不导入其电机或遥操依赖。

新版仓库提供 physbrain_mcp，比先前 PDF 更具体，替代旧设计中“没有可参考 PhysBrain 接口”的描述。比赛现场是否部署该工具面仍须发现与确认。

## 成熟架构选择

- 实际使用 [pytransitions/transitions](https://github.com/pytransitions/transitions)，MIT 许可，轻量状态机，固定 0.9.3。
- 参考 [LangGraph 官方工作流路由](https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/workflows-agents.mdx) 的条件分流和工具输出交接；本版不引入额外 LLM 依赖。
- 复用团队语言解析器与 ml 菜单识别结果，保留适配边界。

以上核查不是用户现场的相机、模型或硬件验收记录。
