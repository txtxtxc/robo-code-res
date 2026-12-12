# 深度与坐标契约（la ↔ ml）

主办方方向 6「深度辅助定位」。本文档规定 **la 接受什么、拒绝什么**，以及 ml 需要提供哪些字段。
代码实现：`zhike/execution/coordinates.py`（校验与变换）、`artifact_parser.py`（PhysBrain 文件侧）。
本文档不新增协议字段；`Scene.objects[].pose` 的字段定义仍由 txc 的 `protocol.py` 决定。

## 1. 一句话规则

la 只接受 **world_root、米、单位四元数、标定版本一致** 的三维目标；
`get_point_at_pixel` 的相机光学坐标必须**显式标定变换**后才能变成目标；
二维像素、单像素无深度、标定缺失/过期一律拒绝，不"大概 2 cm"。

## 2. ml 需要提供什么

### 2.1 单点深度（`get_point_at_pixel` 的结果）

| 字段 | 含义 | la 的用法 |
|---|---|---|
| `x`, `y`, `z` | 相机光学坐标（米，x 右 / y 下 / z 前） | 必须存在，否则拒绝 |
| `depth_m` | 该点深度 | 与 z 交叉核对，缺失仍可用 x/y/z |
| `spread_m` | 窗口内深度散布 | 超过 `coordinates.max_spread_m`（默认 0.01 m）拒绝 |
| `valid_pixels` | 参与测量的像素数 | 必须为正整数 |
| `used_u` / `used_v` | 实际采样像素 | 记录用；`search_radius_px` 会移动它 |
| `u`, `v` | 原彩色图像像素（0 基，左上原点） | 记录用；不是运动坐标 |

`camera="all"` 是三路顺序抓取（间隔可达几百毫秒），**不能**当成同步画面；
`age_s > 0.5 s` 的帧不要用于放置判定。头部不是 RealSense 时工具返回 `not a RealSense`，
这时深度不可用（不是"还没调参"）。

### 2.2 三维目标（Scene 的 `objects[].pose` 或 TaskStep 目标）

```json
{
  "coordinate_frame": "world_root",
  "position_m": [0.31, 0.02, 0.18],
  "orientation_xyzw": [0.0, 0.0, 0.0, 1.0],
  "calibration_revision": "cal_v1"
}
```

`orientation_xyzw` 可为 null（只有位置），但**不能**是四个角度。

### 2.3 标定对象（像素 → world_root 的唯一入口）

```json
{
  "translation_m": [0.30, 0.00, 0.20],
  "orientation_xyzw": [0.0, 0.0, 0.0, 1.0],
  "calibration_revision": "cal_v1"
}
```

三项必须齐全；缺失任何一项，la 返回 `TRANSFORM_UNAVAILABLE`，不会用经验值补齐。
标定本身由现场标定流程或官方开发包提供，la 只消费、不生成、不修改。

## 3. la 的校验规则（写死在代码里）

| 输入 | 结果 |
|---|---|
| `coordinate_frame = world_root`，position 3 维有限数、±10 m 内 | 接受 |
| `coordinate_frame = camera_optical` / `image_uv` / `pixel` | 拒绝 `COORDINATE_FRAME_UNSUPPORTED`（需标定或二维，不可执行） |
| 缺 `coordinate_frame` | 拒绝 `COORDINATE_INVALID` |
| 四元数模长偏离 1 超过 1e-3 | 拒绝 `COORDINATE_INVALID` |
| 目标带 `calibration_revision` 与部署不一致 | 拒绝 `CALIBRATION_REVISION_MISMATCH` |
| 目标缺 `calibration_revision` / 部署未标定 | 拒绝 `CALIBRATION_MISSING` |
| 只有 u/v 没有深度，或 `spread_m` 超限 | 拒绝（二维/混面，不执行） |
| 纯关节空间命令（`move_joints_linear`） | 不需要标定版本（不涉及三维目标） |

调用示例：

```python
from zhike.execution import coordinates as co
target = co.pixel_to_target(point_at_pixel_result, calibration, config)   # -> world_root
co.validate_target(target, config)                                        # 再校验一次
```

## 4. 责任划分

| 事项 | ml | la | txc |
|---|---|---|---|
| 取图/深度、给三维点与 `spread_m` | ✅ | — | — |
| 提供标定对象与 `calibration_revision` | ✅（与现场/官方核对） | 消费并校验 | 部署配置写入 |
| 相机→world_root 变换的数学 | — | ✅（`apply_transform`） | — |
| 判断目标可执行性 | — | ✅ | — |
| 编排与确认 | — | — | ✅ |
| 关节角 / 逆解 | — | ❌（官方运动层） | — |

## 5. 现场标定要记录的内容

标定不是一次性的代码常量，换桌面、改垫高、动相机后旧标定全部失效。至少记录：

- `reference_plane_id`、`reference_height_m`（基准水平面）
- 相机安装位置/朝向与三路 `camera_id`（`head`/`left_wrist`/`right_wrist`）
- `calibration_revision`（每次重标递增，并同步到 `hardware_profile`）
- 变换对象（`translation_m` + `orientation_xyzw`）与测量方法/误差
- 验证方式：在已知坐标处放置标记物，用 `get_point_at_pixel` 反算，记录偏差

## 6. 明确不做的事

- 不用单像素 + 无标定去"猜"三维位置；
- 不把 `camera_optical` 坐标当 world 坐标直接下发（常见错误，见找 bug 题 E）；
- 不生成关节角、不做逆解、不自行修改运动参数；
- 不把二维 trace / 图像轨迹当三维轨迹（`artifact_parser` 返回 `unsupported`）；
- 不承诺腕部相机具备深度（只有头部 RealSense 有）。
