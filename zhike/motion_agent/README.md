# 主运动 HTTP 服务

控制面板/理解代理把已确认的 1.1 RobotCommand 发送给此服务。服务持有唯一 RobotAdapter，以单一队列执行一份白名单技能；已有工作线程的任务未结束时拒绝接管。HTTP 受理不等于动作完成，客户端必须按 command_id 轮询终态。重复 ID 由执行器账本保证不重放。

从仓库根目录启动：`python -m zhike.motion_agent --config zhike/execution/examples/config.mock.json --port 8877`。示例明确为 mock，不能当作真机结果。JSON 中技能目录目前按启动工作目录解析，推荐始终从仓库根目录启动。

默认监听 127.0.0.1。跨主机需先在环境中设置 `ATLAS_MOTION_TOKEN` 再指定 `--host 0.0.0.0`；有 token 时所有查询与控制请求都需要 `Authorization: Bearer <token>`。不要把 token 写入 Git 配置或 URL。HTTP 自身不加密，跨不可信网络使用现有受控隧道或 HTTPS 反向代理。此服务不开放浏览器 CORS，网页通过已鉴权的同源后端转发。

| 接口 | 请求/响应 |
| --- | --- |
| POST /commands | 原始 1.1 RobotCommand；直接返回 RobotFeedback，无 data 外壳 |
| GET /commands/{command_id} | 直接返回 RobotFeedback |
| GET /health | 只读健康快照，附 motion_service 派发隔离及在途状态 |
| POST /arm | `{ "confirm": true }`，必须为布尔值；仅现场人工决定，未知隔离或旧任务在途时拒绝 |
| POST /stop | `{ "command_id": "..." }`，直接返回停止反馈，不承诺机械停稳 |

错误返回 JSON 的 ok=false/error_code/detail；动作拒绝返回原 RobotFeedback state=rejected。客户端收到 409 CONTROL_BUSY 不应并发开启另一个运动服务，也不能自动 stop/arm/重试物理动作。unknown 冻结后续派发，close 撤销尚未提交的阶段。恢复流程见 [完成证据与人工恢复](../execution/MOTION_COMPLETION.md)，HTTP 没有自动解锁接口。

真机必须显式选择 real/mcp/organizer 模式并提供真实 MCP 地址与环境 token。服务懒加载团队 McpGateway 注入 RobotAdapter；配置、依赖、连接失败均失败退出，不回退 mock。`config.mcp.json` 中 profiles 和 validated_skill_profiles 默认为空，必须使用经现场校验、注明标定版本的技能白名单；不得把 mock 技能的 simulated 标记改掉冒充真机验证。当前真实 EE age_s=null 的完成核验限制仍存在，详见上文文档。

服务只能保证自身实例唯一队列，不能仲裁其他电脑、其他端口或直接连接官方 MCP 的客户端；现场须保持唯一写入方。此版本不提供外部模型、视觉或语言解析，也不自行生成动作。

纯 mock HTTP 验证：`python -m unittest discover -s tests/motion_agent -p 'test_*.py' -q`，使用本地临时端口、假机器人与虚拟时钟；不连接 MCP、不执行硬件。生产运行由调用方提供持久账本路径，禁止为绕过 unknown 删除账本。
