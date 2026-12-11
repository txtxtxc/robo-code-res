"""Ubuntu 遥操版命令行入口。

示例：
    python -m ubuntu_edition.cli understand --text "拿一瓶水"
    python -m ubuntu_edition.cli probe-camera --config ubuntu_edition/config.json
    python -m ubuntu_edition.cli probe-physbrain --live
    python -m ubuntu_edition.cli submit-goal --goal-file goal.json --image frame.jpg --live
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from .camera import CameraError, make_camera_source
from .config import ConfigError, load_config, public_config
from .physbrain import PhysBrainClient, PhysBrainError
from .pipeline import UbuntuRuntime
from .vision import VisionError


def _load(path):
    if path:
        return load_config(path)
    local = Path(__file__).with_name("config.json")
    return load_config(local if local.is_file() else None)


def _emit(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _goal_from_file(path, index):
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise ValueError(f"无法读取目标文件: {exc}") from exc
    if isinstance(raw, dict) and isinstance(raw.get("goals"), list):
        if not raw["goals"]:
            raise ValueError("目标文件中的 goals 为空")
        if not 0 <= index < len(raw["goals"]):
            raise ValueError(f"goal 索引越界: {index} / {len(raw['goals'])}")
        return raw["goals"][index]
    if isinstance(raw, dict):
        return raw
    raise ValueError("目标文件必须是 TaskGoal 对象或包含 goals 数组")


def cmd_show_config(args):
    _emit({"ok": True, "config": public_config(_load(args.config))})
    return 0


def cmd_understand(args):
    if bool(args.text) == bool(args.asr_result):
        raise ValueError("--text 与 --asr-result 必须二选一")
    config = _load(args.config)
    runtime = UbuntuRuntime(config)
    save_frame = not args.no_save_frame
    if args.text:
        session_id = args.session_id or "ubuntu"
        turn_id = args.turn_id or "1"
        snapshot = runtime.understand_text(args.text, session_id=session_id, turn_id=turn_id,
                                           order_version=args.order_version,
                                           vision_result=args.vision_result,
                                           save_frame=save_frame)
    else:
        capture = json.loads(Path(args.asr_result).read_text(encoding="utf-8-sig"))
        snapshot = runtime.understand_capture(capture, order_version=args.order_version,
                                              vision_result=args.vision_result,
                                              save_frame=save_frame)
    _emit({"ok": True, "result": snapshot})
    return 0


def cmd_probe_camera(args):
    config = _load(args.config)
    source = make_camera_source(config.camera)
    if source is None:
        raise CameraError("CAMERA_DISABLED: camera.backend=none")
    captured = source.capture()
    saved = None
    if args.output:
        path = Path(args.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(captured.image_bytes)
        saved = str(path)
    _emit({"ok": True, "camera": captured.metadata(), "saved": saved})
    return 0


def cmd_probe_physbrain(args):
    config = _load(args.config)
    client = PhysBrainClient(config.physbrain, dry_run=not args.live)
    if args.live and not (config.physbrain.token or os.environ.get(config.physbrain.token_env)):
        print("提示：未配置 token；官方服务仅本机 loopback 通常允许免 token。", file=sys.stderr)
    result = client.probe()
    _emit(result)
    return 0 if result.get("ok") else 2


def cmd_submit_goal(args):
    config = _load(args.config)
    goal = _goal_from_file(args.goal_file, args.index)
    image_bytes = Path(args.image).read_bytes() if args.image else None
    client = PhysBrainClient(config.physbrain, dry_run=not args.live)
    if args.live and not (config.physbrain.token or os.environ.get(config.physbrain.token_env)):
        print("提示：未配置 token；官方服务仅本机 loopback 通常允许免 token。", file=sys.stderr)
    result = client.submit_goal(goal, image_bytes=image_bytes,
                                server_image_path=args.server_image_path,
                                annotated_dir=args.annotated_dir)
    _emit(result)
    return 0 if result.get("ok") else 2


def cmd_call_tool(args):
    config = _load(args.config)
    if args.args_json.startswith("@"):
        arguments = json.loads(Path(args.args_json[1:]).read_text(encoding="utf-8-sig"))
    else:
        arguments = json.loads(args.args_json or "{}")
    if not isinstance(arguments, dict):
        raise ValueError("--args-json 必须是 JSON 对象")
    client = PhysBrainClient(config.physbrain, dry_run=not args.live)
    result = client.call_tool(args.tool, arguments, live=args.live,
                              annotated_dir=args.annotated_dir)
    _emit(result)
    return 0 if result.get("ok") else 2


def build_parser():
    parser = argparse.ArgumentParser(description="Ubuntu 遥操版：同帧取图与 PhysBrain 直连")
    sub = parser.add_subparsers(dest="command", required=True)

    show = sub.add_parser("show-config", help="显示生效配置（token 脱敏）")
    show.add_argument("--config")
    show.set_defaults(func=cmd_show_config)

    understand = sub.add_parser("understand", help="文字/ASR 终稿 → 状态机；指代时取同帧图")
    source = understand.add_mutually_exclusive_group(required=True)
    source.add_argument("--text", help="一条文字指令")
    source.add_argument("--asr-result", help="现有 final transcript.json")
    understand.add_argument("--config")
    understand.add_argument("--vision-result", help="ml 结果 JSON；必须回传同一帧元数据")
    understand.add_argument("--session-id")
    understand.add_argument("--turn-id")
    understand.add_argument("--order-version", type=int, default=0)
    understand.add_argument("--no-save-frame", action="store_true",
                            help="不把本次 JPEG 写入 runtime/ubuntu_edition/frames")
    understand.set_defaults(func=cmd_understand)

    probe_camera = sub.add_parser("probe-camera", help="取一帧并打印 frame_id/哈希/宽高")
    probe_camera.add_argument("--config")
    probe_camera.add_argument("--output", help="另存 JPEG 路径")
    probe_camera.set_defaults(func=cmd_probe_camera)

    probe_brain = sub.add_parser("probe-physbrain", help="查询 PhysBrain 能力与工具；默认 dry-run")
    probe_brain.add_argument("--config")
    probe_brain.add_argument("--live", action="store_true", help="真实连接 MCP 服务")
    probe_brain.set_defaults(func=cmd_probe_physbrain)

    submit = sub.add_parser("submit-goal", help="把 TaskGoal 的单目标定位提交给 PhysBrain")
    submit.add_argument("--goal-file", required=True, help="TaskGoal JSON 或 planner 输出")
    submit.add_argument("--index", type=int, default=0, help="goals 数组下标")
    image = submit.add_mutually_exclusive_group()
    image.add_argument("--image", help="本地同帧 JPEG；读取后转 base64（官方上限 12MB）")
    image.add_argument("--server-image-path",
                       help="相机与服务同机时才用：服务端 /tmp 绝对路径，不做本地校验")
    submit.add_argument("--annotated-dir", default="runtime/ubuntu_edition/annotated",
                        help="保存 PhysBrain 返回标注图的目录，供落点复核")
    submit.add_argument("--config")
    submit.add_argument("--live", action="store_true", help="真实上传；缺省只预览参数")
    submit.set_defaults(func=cmd_submit_goal)

    call = sub.add_parser("call-tool", help="显式调用已发现的 MCP 工具（不猜参数结构）")
    call.add_argument("--tool", required=True)
    call.add_argument("--args-json", default="{}", help="JSON 字符串或 @文件")
    call.add_argument("--annotated-dir", help="若返回图片内容，落盘到此目录")
    call.add_argument("--config")
    call.add_argument("--live", action="store_true", help="真实上传；缺省只预览")
    call.set_defaults(func=cmd_call_tool)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, CameraError, VisionError, PhysBrainError,
            ValueError, OSError, json.JSONDecodeError) as exc:
        _emit({"ok": False, "error": str(exc)})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
