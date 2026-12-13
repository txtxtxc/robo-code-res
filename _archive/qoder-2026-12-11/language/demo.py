"""zhike.language.demo —— 命令行离线演示。

运行（项目根目录）::

    python -m zhike.language.demo --offline

演示内容：

1. 用 examples/audio_cases.jsonl 演示按键录音后的 ASR 链路（离线回放，
   结果明确标注“模拟转写”，不是真实识别能力）。
2. 交互输入访客文本，打印完整 Intent JSON；问询自动追加 KnowledgeAnswer。
3. 展示一次“复述→展示完成”的状态查询过程（文本模式，界面必须说明是文本展示）。

Ctrl+C 或输入 exit 退出。管道输入时逐行处理完自动退出。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .service import LanguageService

_PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
_EXAMPLES = os.path.join(_PACKAGE_DIR, "examples")
_AUDIO_DIR = os.path.join(_EXAMPLES, "audio")


def _dump(label: str, payload) -> None:
    print(f"--- {label} ---")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _replay_audio_cases(service: LanguageService, now_ms: int) -> None:
    print("== 语音链路演示（离线回放，模拟转写，非真实 ASR）==")
    cases_path = os.path.join(_EXAMPLES, "audio_cases.jsonl")
    with open(cases_path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            case = json.loads(line)
            audio = os.path.join(_AUDIO_DIR, case["audio_file"])
            turn_id = f"t_{case['id']}"
            service.begin_turn("s_demo", turn_id, now_ms)
            try:
                result = service.transcribe_for_turn(audio, "s_demo", turn_id)
            except RuntimeError as exc:
                print(f"[{case['id']}] 转写失败: {exc}")
                continue
            print(f"[{case['id']}] 模拟转写: {result['text']!r} accepted={result['accepted']}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m zhike.language.demo")
    parser.add_argument("--offline", action="store_true", help="纯离线模式（默认即离线）")
    parser.add_argument("--skip-audio", action="store_true", help="跳过语音链路演示")
    args = parser.parse_args(argv)

    config = {
        "provider": "offline",
        "speech_mode": "text",
        "catalog_path": os.path.join(_EXAMPLES, "catalog.json"),
        "guide_path": os.path.join(_EXAMPLES, "activity_guide.json"),
        "speech": {"audio_cases_path": os.path.join(_EXAMPLES, "audio_cases.jsonl"), "audio_dir": _AUDIO_DIR},
    }
    service = LanguageService(config)
    try:
        print("知客前台机器人 —— 版块一语言模块离线演示")
        print(f"意图后端: {service.provider_status()['intent_backend']}；"
              f"播报: 文本展示模式（界面须向操作员说明）")
        print("输入访客文本回车查看 Intent；输入 exit 退出。示例：两瓶水 / 改成一瓶 / 从我左边第二个 / 活动几点开始")
        print()
        now_ms = 1000
        if not args.skip_audio:
            _replay_audio_cases(service, now_ms)
            print()

        interactive = sys.stdin.isatty()
        turn_index = 0
        while True:
            if interactive:
                try:
                    text = input("访客> ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    break
            else:
                line = sys.stdin.readline()
                if not line:
                    break
                text = line.strip()
            if not text:
                continue
            if text in ("exit", "quit"):
                break
            turn_index += 1
            now_ms += 1000
            turn_id = f"t_{turn_index}"
            service.begin_turn("s_demo", turn_id, now_ms)
            context = {
                "session_id": "s_demo",
                "turn_id": turn_id,
                "order_version": 0,
                "now_ms": now_ms,
                "pending_confirmation": None,
            }
            try:
                intent = service.interpret(text, context)
            except ValueError as exc:
                print(f"输入非法: {exc}")
                continue
            _dump("Intent", intent)
            if intent["question"]:
                answer = service.answer_question(intent["question"], context)
                _dump("KnowledgeAnswer", answer)
            if intent["changes"] and not intent["needs_clarification"]:
                reply = {
                    "schema_version": "1.0",
                    "session_id": "s_demo",
                    "kind": "confirm_order",
                    "text": "（演示复述占位；正式清单复述由调度层生成）",
                    "confirmation_id": None,
                    "order_version": 0,
                }
                presentation_id = service.present(reply, now_ms)
                status = service.poll_presentation(presentation_id, now_ms)
                status = service.poll_presentation(presentation_id, now_ms + 1000)
                _dump("展示状态（文本模式）", status)
            print()
        return 0
    finally:
        service.close()


if __name__ == "__main__":
    raise SystemExit(main())
