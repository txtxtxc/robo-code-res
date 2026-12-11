# 今天到场 60 分钟清单（12/11）

目标：在 14:30 组装开始前，把“环境→标定→录点→动作包”这条链走通一次；做不到的部分，
明确记成“未验证”，不在演示里冒充。

## 0. 出门前（现在/上午）

- [ ] 笔记本能进 Ubuntu 24.04，`ros2 --help` 能跑，能连校园网；
- [ ] 手机里存好：`ASSEMBLY_SHEET.md`、`EMERGENCY_CARD.md`、`RUNBOOK.md` 阶段 A/B；
- [ ] 工具：内六角、螺丝刀、扎带、标签纸+记号笔、卷尺、充电器、数据线、网线；
- [ ] 问 txc/同事：机器人 PC 上 8765 MCP 到底有没有（没有就按“只有 studio”的方案走）。

## 1. 到场先只读（不 arm）

```bash
cd <TeleopStudio>
./start_vr.sh --check                 # 只读自检，应 0 项失败
./start_vr.sh                         # 网页控制台 127.0.0.1:8766
```

- [ ] 网页能开；「文件与配置」→ 读取 CAN 口 → 按实际接线记录左右端口；
- [ ] 扫描电机（只读，不使能）：每路显示“预期/已发现/缺失/多余”，应是 16/16；
- [ ] 记录：IP、domain、CANN 端口串号、扫描结果截图。

## 2. 标定（必须人扶）

- [ ] 选定方式：全行程（`full`）或自然下垂（`quick`）；
- [ ] 标定一次完成 16 轴并自动保存 `lite_config/calibration.yaml`；
- [ ] **立即核对**（仓库根目录）：

```bash
python -m zhike.execution.calibration_io --calibration lite_config/calibration.yaml
```

- [ ] 退出码 0、无 missing/extra；把输出存图；
- [ ] 把表 1（`ASSEMBLY_SHEET.md`）按官方结果抄一遍并拍照发群。

## 3. 录点（标定后）

- [ ] 手动/遥操把左臂摆到“预位 / 抓取上方 / 放下上方”三个姿态；
- [ ] 读 16 维关节值（studio 或 `/joint_states`），填进 `examples/packs/teach_example.json`；
- [ ] 生成包：

```bash
python -m zhike.execution.teach_in \
    --record examples/packs/teach_example.json \
    --out examples/packs/pick_cup_left.json
```

- [ ] mock 回放：`python -m unittest discover -s tests/execution`（应 224 项通过）；
- [ ] 真机单包：`speed_scale=0.1`、安全员就位、人员在工作区外；只验证一个包；
- [ ] 通过后再加 `--real --evidence "12/11 HH:MM 单臂实测通过"` 重新生成。

## 4. MCP 已确认存在：先 smoke，再谈 gateway

txc 已确认机器人 PC 上有 MCP server（8765）。到场后按顺序：

1. 只读检查（不 arm、不动）：

```bash
python -m zhike.execution.mcp_smoke --url http://<pc-ip>:8765/mcp
```

- 会话头有、15 个工具齐全、`capabilities.pose_frame` 有值 → 通道成立；
- 401/403 → 找 token；缺工具 → 记下缺哪个，发 txc；
2. 通过后，等 txc 注入 gateway，再跑 `RobotAdapter.probe_readonly()`；
3. 若 MCP 与 studio 遥操共用数据源：先 `/vr_teleop/enable false` 退出遥操，再动；
4. 做不到的环节照实写“未验证”，不用 studio 遥操冒充 la 的执行结果。

## 5. 证据（今天结束前）

- [ ] studio 自检与 16/16 扫描截图；
- [ ] `calibration.yaml` 与核对表；
- [ ] 录点 JSON + 生成的 profile；
- [ ] mock 测试通过截图（224 项）；
- [ ] 真机单包视频（成功或失败都留，失败写原因）。

## 6. 绝对不做

- 自动 arm、连续重试失败动作、循环闭合夹爪；
- 未标定就做三维目标、未验证包就上真机；
- 把 mock 或“链路通了”说成真机验证。
