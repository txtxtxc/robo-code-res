# 动作包（Action Packs）规格

一句话：**动作包 = 现有的 skill profile**。不新增协议字段、不加新的执行通道；
“识别出某个动作就直接执行”= 语言/调度层把文本收敛成结构化任务，la 按白名单选中一个包，
把它编译成单一目标流逐阶段执行。

## 1. 它和现有代码的对应

| 动作包概念 | 现有实现 |
|---|---|
| 包定义 | `skills.profiles` 里的一条 profile（或 `examples/packs/*.json`） |
| 识别结果 | `TaskStep.task_type/action + target_id + source_id + drop_id + arm`（协议 1.1） |
| 选包 | `skills.load_skill_profile()` 白名单 + `build_execution_request()` |
| 参数填充 | `render_stage()` 的 `{arm}` / `{source_id}` / `{drop_id}` / `{target_id}` 占位符与 `pose_ref` |
| 执行 | `coordinated_motion.compile_*` → 每阶段一个联合目标 → 轮询 `plan.progress` |
| 拒绝 | `SKILL_PROFILE_UNKNOWN` / `SKILL_PROFILE_UNVALIDATED` / `CALIBRATION_MISSING` / `PRECONDITION_UNMET` |

**结论：机制已经具备，缺的是“用真机录出来的关节值/位姿”写进包。**

## 2. 包的结构（最小可用）

```jsonc
{
  "profile_id": "pick_cup_left",
  "skill": "deliver",
  "protocol_version": "1.1",
  "validated": false,          // 真机验证前必须 false
  "simulated": true,           // 占位值阶段先标模拟，防止被真机误用
  "applies_to": {"actions": ["transfer_one"], "items": ["cup"]},
  "default_arm": "left",
  "requires": {"routes": true, "calibration": true},
  "stages": [
    {"name": "pre",     "kind": "joint",       "arms": ["{arm}"], "named": {"{arm}_shoulder_pitch": 0.2},
     "speed_scale": 0.1, "timeout_s": 8, "resources": ["arm:{arm}"], "sim_duration_ms": 200},
    {"name": "open",    "kind": "gripper_open","arms": ["{arm}"], "timeout_s": 5, "resources": ["arm:{arm}"]},
    {"name": "approach","kind": "pose_linear", "arms": ["{arm}"], "pose": {"pose_ref": "cup_above"},
     "speed_scale": 0.1, "timeout_s": 8, "resources": ["arm:{arm}"]},
    {"name": "close",   "kind": "gripper_close","arms": ["{arm}"], "min_opening_m": 0.004, "timeout_s": 6},
    {"name": "lift",    "kind": "joint",       "arms": ["{arm}"], "named": {"{arm}_elbow_pitch": -0.5},
     "speed_scale": 0.1, "timeout_s": 8}
  ],
  "notes": ["关节值/位姿为占位，现场录点后替换"]
}
```

允许的阶段类型：`joint`、`pose_linear`、`pose_global`、`gripper_open`、`gripper_close`、
`gripper_set`、`hold`、`sleep`。`pose_linear` 每次位移 ≤0.15 m、姿态偏差 ≤0.60 rad，超了必须改全局规划或分段。

## 3. 选包与参数规则（硬性）

1. **只认结构化输入**：`action` 必须在包 `applies_to.actions` 内；`target_id/source_id/drop_id` 与包匹配；
   自由文本、数字、路径一律不接受。
2. **参数白名单**：只接受 `arm / target_id / source_id / drop_id / quantity(=1)`；
   缺参数就拒绝（`PRECONDITION_UNMET`），不猜。
3. **一个任务一份物料**：数量 2 必须展开成两个可追踪任务。
4. **没有路线就拒绝**：真机包 `requires.routes=true` 时，路线必须来自现场标定表。
5. **未验证不执行**：`simulated=true` 只允许 mock；真机要求 `validated=true` 且在
   `validated_skill_profiles` 里。
6. **失败不自动重试**：阶段失败 → 任务 `failed`；超时/断链 → `unknown`，人工核对。

## 4. MVP 三个包（先做这三个，别贪多）

| 包 | 动作 | 阶段 | 备注 |
|---|---|---|---|
| `pick_cup_left` | `transfer_one` | 预位→开爪→接近→闭合→抬升 | 单臂最稳，演示主戏 |
| `place_cup_left` | `transfer_one` | 预位→移动→下降→开爪→回撤 | 与 pick 成对 |
| `drawer_pick_left` | `transfer_one` | 预位→开爪→接近把手→夹持→试探回拉→分三段拉出→松手→重定位→取物→抬升→移到桌上→放→回撤 | 抽屉动作，骨架已备；把手/行程尺寸现场测后填 |
| `cap_place` | `cap_bottle` | 开爪→接近→夹持→对轴→开爪→回撤 | **本轮不做**：无扭矩验证，不承诺拧开/拧紧；留作后续 |

三个可执行包都在 `examples/packs/`，全部标了 `simulated=true / validated=false`，关节与位姿是占位；
`drawer_pick_left` 额外提示：每段拉出 ≤0.12 m、卡住就停、`held` 不能当夹牢。

## 5. 夹爪几何（官方 URDF/MJCF 标称值，用于判断包是否可行）

来源：`PrimeLite-VR-TeleopStudio` 的 `dependencies/lite_urdf/`（mjcf `lite.xml` 与手指网格）。
**标称值，现场以卡尺实测为准。**

| 项 | 值 | 用途 |
|---|---|---|
| 单指行程 | 0–0.047 m（主动指与被动指同范围） | 对应 `opening_m`；两个指头各走一半 |
| 两指初始中心距 | ≈ 52.6 mm（腕部系） | 判断最小可夹厚度 |
| 指尖到腕原点 | ≈ 0.169 m | 判断伸入抽屉/瓶口的深度 |
| 手指连杆网格 | 95 × 42 × 75.5 mm | 夹持面长度与厚度 |
| 夹爪总成截面 | ≈ 28.7 × 28.7 mm（STEP） | 进入窄空间时的截面 |

实践含义：**瓶盖（约 30 mm）、抽屉把手（20–40 mm）都在可夹范围内**；但有效夹持面只有手指中前段，
抽拉时夹把手中段，别只夹到指尖。

## 6. 现场录点流程（12/11 装机后）

1. 单关节点动确认正方向，记进 `ASSEMBLY_SHEET.md` 表 1；
2. 手动把臂摆到“预位/抓取上方/放下上方”三个姿态，读 16 维关节值；
3. 把值填进包的 `named`，位姿填进 `poses`（x/y/z + 四元数，米，world_root）；
4. 也可以只写一份 teach-in 记录（模板 `examples/packs/teach_example.json`），再生成包：

   ```bash
   python -m zhike.execution.teach_in \
       --record my_teach.json --out zhike/execution/examples/packs/pick_cup_left.json
   # 真机验证通过后才加 --real --evidence "12/11 18:40 单臂实测通过"
   ```

   生成器默认 `simulated=true / validated=false`，并校验关节名、速度、夹爪行程；
5. mock 回放一遍；
6. 真机低速（0.1）单包验证一次，通过才把 `simulated=false、validated=true` 并加入白名单；
7. 每改一次包，重新验证；改速度/夹爪材料后旧记录作废。

## 7. 语言层的边界（给 txc/ctl）

- 语音/文本 → 结构化任务由语言层完成；la **不做同义词解析、不抽数字**；
- 识别不确定时应当追问（“你是指红杯还是绿杯？”），不要用“最像的一个”；
- 新动作（`pre_position`、`hand_over`）需要协议扩展，见 `ISSUES.md`。

## 7. 演示用固定口令（示例）

| 口令 | 结构化结果 | 包 |
|---|---|---|
| “把红杯子放到左边” | exchange_transfer(cup, S1, D_LEFT, left) | `pick_cup_left` + `place_cup_left` |
| “两只杯子一起放” | execute_batch 两任务 | 同上 ×2（左/右） |
| “把瓶盖放上去” | cap_bottle(bottle_01, cap_01, left) | `cap_place` |

现场只开放这三句，超出范围就回答“这个动作我们还没验证，先不做”。
