# 控制面板—听觉—视觉—主运动 Agent

本轮实现了可运行的HTTP链路；默认不连接真机。真实前端仍在Windows，机器人相机由Ubuntu官方MCP供图。主运动服务运行于机器人电脑，调用现有RobotAdapter及官方MCP，不要求将语音前端迁移到Ubuntu。

## 实际流程

1. 麦克风16kHz输入，经VAD完整分段和ASR进入UnderstandingAgent；文字调试入口走同一理解路径。不完整录音只供预览。
2. 配置任务链后，语音理解会异步生成计划；也可点击“分析图片并生成任务”。明确指令也需要图像核对物料来源；指代指令使用等待轮次已绑定的图片。
3. 取图只走CameraBridge；视觉收到的JPEG字节、frame_id、SHA256与任务引用一致。视觉服务不得另取一张照片假装是本轮分析结果。
4. 同帧识别回执消解指代，随后按已配置item/source/drop/arm/profile映射逐份展开。2件物料生成2个可跟踪命令。
5. 面板“确认此清单”锁定完整确认上下文。现场人员勾选条件，单独授权主运动服务，再点击“执行已确认任务”。本版本清单确认由面板按钮完成，语音肯定词不自动授权运动。
6. 通过POST /commands发给主运动服务，GET /commands/{id}查询。每份之间重新观察剩余目标；物料/来源/目标身份变化、图像失效、未知结果均阻断后续任务。
7. completed只说明控制阶段完成；placement_verified和safe_for_pickup仍false，不自动宣称访客拿到物品。

## 启动与配置

先安装项目ASR/视觉依赖，另需transitions、sounddevice、webrtcvad-wheels、mcp。menu_locator的Pillow/numpy/手势依赖按zhike/vision/SETUP.md安装；可在vision.python指定ml同学已有Python环境。

模拟主运动服务（仓库根目录）：

```powershell
python -m zhike.motion_agent --config voice_console/examples/motion.mock.json --port 8877
$env:ATLAS_TASK_CONFIG = "voice_console/examples/task_chain.mock.json"
python voice_console/voice_server.py
```

打开http://127.0.0.1:8791。模拟的是运动端；相机仍需真实MCP或测试替身。此例的可乐/雪碧色卡映射只说明菜单与固定物料区的配置方法，不证明瓶子被识别或有库存，也不能作为真机抓取标定。现有菜单不包含红绿杯，未配置的物品会被明确阻断。

实际部署：机器人端使用已核验的mcp配置，提供真实validated技能/路线/标定，设置LITE_MCP_URL与LITE_MCP_TOKEN（兼容MCP_AUTH_TOKEN）。参考zhike/motion_agent/README.md。禁止把mock profile改标签冒充validated。EE age_s=null的完成证据限制见zhike/execution/MOTION_COMPLETION.md。

跨机时主运动服务设置ATLAS_MOTION_TOKEN，再--host 0.0.0.0；Windows使用相同环境token，task配置motion_url指向机器人地址:8877。相机使用ATLAS_CAMERA_MCP_URL；凭据都留在环境变量，不进入网页或GitHub。

## 视觉HTTP协议（已有ml进程可实现该入口）

将vision配置改为{"backend":"http","url":"http://视觉电脑:端口/analyze","token_env":"ATLAS_VISION_TOKEN"}。后端POST请求包含：

```json
{"context":{"session_id":"s","turn_id":"t","input_revision":1},"frame":{"frame_id":"f","image_sha256":"64位SHA","width":960,"height":540,"captured_at_ms":0},"image_base64":"同一JPEG的base64"}
```

回复必须原样回传context、frame_id、image_sha256，另含observations数组，每条含item_id/source_id/target_id/reliable=true/captured_at_ms。指代时另提供result，即既有菜单模块的unique/ambiguous/unknown/error、tip_reliable、tip_px、target_name结果。服务失败不伪造物料或使用旧图。

本仓库同时提供vision_worker.py直接调用ml的menu_locator，无需ml先改HTTP服务。一次调用用同一图片做实时色卡检测和指尖判定；只有实时检测到的标签参与任务，校准框本身不当作物品存在证据。物理瓶子/物料识别可通过上述HTTP协议替换，照片中的色卡不等于瓶子持物证据。

## 面板后端接口

GET /api/tasks/state；POST /api/tasks/prepare、confirm、arm、dispatch、stop。confirm/dispatch带context=返回的confirmation完整对象；arm/dispatch另需operator_confirm=true。新语音替换旧计划；所有提交都绑定会话、轮次、版本、帧和计划摘要。停止不会被慢视觉请求阻塞，但不是硬件急停。

## 验证边界

测试覆盖真实HTTP控制台→协调器→主运动HTTP服务→RobotAdapter mock执行器，含两种物料、逐份反馈、无交付假声明；另测同帧字节、旧结果/改口隔离、未知冻结、确认失效、鉴权和停止竞态。没有在本机启动麦克风、模型推理、ROS/CAN或真实运动。真实网络、物料识别、标定、技能与夹爪动作需要机器人现场验收。
