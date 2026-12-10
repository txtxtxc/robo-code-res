# 联调样例包（la ↔ txc ↔ ctl/ml）

这些 JSON 是**联调 fixture**，不是真机记录，也不是相机采集：
- `scene_red_green_1_1.json` 按任务书 1.1 **设计**填写；`Scene` 的字段最终由 txc 的
  `zhike/protocol.py` 定稿，若字段名有出入以协议为准（本文件会被同步改）。
- 命令里的 `skill_profile` 全部是 `*.mock`，只在 `mode=mock` 可用；真机需换成
  `validated=true`、`simulated=false` 的 profile 并同步 `validated_skill_profiles`。
- `pose: null` + `depth_path: null` 表示"没有真实深度/没有标定"，la 不会据此生成三维动作。

## 文件

| 文件 | 用途 |
|---|---|
| `cmd_red_green_1_1.json` | 1.1 `execute_batch`：红杯（左臂 S1→D_LEFT）+ 绿杯（右臂 S2→D_RIGHT） |
| `cmd_cap_bottle_1_1.json` | 1.1 `execute_task`：`cap_bottle`（`fixture:F_CAP`，单臂） |
| `cmd_red_green_1_0.json` | 1.0 兼容样例：`dual_transfer` 两个 target |
| `scene_red_green_1_1.json` | 1.1 Scene fixture：两个红/绿对象、三料位三交付点、两条指向候选 |

## 怎么用

```python
import json
from zhike.execution import RobotAdapter

with open("zhike/execution/examples/config.mock.json", encoding="utf-8") as fh:
    config = json.load(fh)
config["clock_kind"] = "manual"
config["journal"] = {"path": "runtime/execution/fixture_journal.jsonl",
                     "fsync": False, "recover_on_startup": False}

adapter = RobotAdapter(config)
command = json.load(open("zhike/execution/examples/integration/cmd_red_green_1_1.json",
                        encoding="utf-8"))
accepted = adapter.submit(command, 1000)
# 注入时钟推进并轮询；mock 下约 12 s 虚拟时间完成
```

命令行自检（不写代码）：

```bash
python -m unittest discover -s tests/execution -p "test_fixtures.py" -v
```

`tests/execution/test_fixtures.py` 会把这里的命令逐个提交给 mock 适配器跑到终态，
并检查 Scene fixture 的关键字段（坐标系、三维目标、指向候选），防止样例与代码脱节。

## 联调注意

- **1.0 与 1.1 不能混用**：样例包分开提供；哪个版本由 `config.protocol_version` 决定，
  混用会得到 `PROTOCOL_VERSION_MISMATCH`。
- **数量 2 ≠ 一次抓两份**：红/绿各一件所以是两个任务；若同一颜色要两件，要展开成两个可追踪任务。
- **资源冲突**：两个任务走同一料位/交付位会 `RESOURCE_CONFLICT`（默认拒绝），样例刻意选了
  S1→D_LEFT（左）与 S2→D_RIGHT（右）以避免冲突。
- **确认**：`confirmation_id` 只是样例值；真实流程要求先复述清单、播报结束、再接受确认。
- **Scene 不是真机证据**：`quality=degraded`、`notes` 已写明；不要拿它声称"识别成功"。
