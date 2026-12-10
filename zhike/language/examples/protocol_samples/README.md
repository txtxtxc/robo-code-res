# 给版块四的三份完整消息样例

三份均为语言模块的真实输出（Intent，协议 1.0），已通过本模块
`zhike.language.parser.validate_intent` 校验；`zhike/protocol.py` 合入后应改用它复核。

| 文件 | 场景 | 访客原话 |
|---|---|---|
| intent_set_quantity.json | 数量修改 | “两瓶水” → set_quantity water=2 |
| intent_needs_visual_resolution.json | 需要视觉解析 | “从我左边第二个来一份” → kind=rank, rank=2；版块四应携最近 scene_id 转版块二出 Resolution，语言层不猜测位置 |
| intent_window_confirmation.json | 当前窗口确认 | “对/OK” → confirmation=accept，confirmation_id=confirm_1，order_version 与 Context.pending_confirmation 一致 |

第三份的配套 Context（确认窗口有效时才允许产生该 Intent）：

```json
{"schema_version":"1.0","session_id":"s_demo","turn_id":"t_demo_3","order_version":1,
 "now_ms":3000,"pending_confirmation":{"id":"confirm_1","purpose":"order","order_version":1,"opened_at_ms":2500,"expires_at_ms":9000}}
```
