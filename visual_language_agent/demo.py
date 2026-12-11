"""Console acceptance demo. Fixture visual observations are explicitly labelled."""
import argparse
import hashlib
import json
from pathlib import Path

from . import UnderstandingAgent, observation_from_ml


def display(result):
    print(json.dumps(result, ensure_ascii=False, indent=2))


def run_examples():
    print("理解 Agent 验收：真实解析器与状态机；视觉结果为人工夹具，未调用相机、PhysBrain 或机器人。")
    agent = UnderstandingAgent()
    print("\n1. 明确指令：拿一瓶水（不使用图像）")
    direct = agent.start_turn("拿一瓶水", session_id="demo", turn_id="direct")
    display(direct)
    assert direct["state"] == "ready" and direct["route"] == "language_only"
    print("\n2. 指代：这个来两瓶 → 等待 ml 同一图像的结果")
    image_bytes = b'P6\n2 2\n255\n' + bytes([0, 220, 0] * 4)
    frame = {"frame_id": "fixture_01", "camera_id": "head", "width": 2, "height": 2,
             "image_sha256": hashlib.sha256(image_bytes).hexdigest()}
    pending = agent.start_turn("这个来两瓶", session_id="demo", turn_id="visual", frame=frame)
    display(pending)
    assert pending["state"] == "waiting_vision"
    ml_fixture = {"status": "unique", "target_name": "雪碧", "target_id": 2,
                  "tip_reliable": True, "tip_px": [1, 1], "fixture": True}
    result = agent.provide_vision(observation_from_ml(ml_fixture, frame, pending), frame=frame, image_bytes=image_bytes)
    display(result)
    assert result["state"] == "ready" and result["tasks"][0]["quantity"] == 2
    print("\n3. 不可靠指向 → 澄清")
    pending = agent.start_turn("我要这个", session_id="demo", turn_id="uncertain", frame=frame)
    result = agent.provide_vision(observation_from_ml({**ml_fixture, "tip_reliable": False}, frame, pending))
    display(result)
    assert result["state"] == "clarifying"
    print("\n4. 取消 → cancelled")
    result = agent.start_turn("取消", session_id="demo", turn_id="cancel")
    display(result)
    assert result["state"] == "cancelled"
    print("\n验收示例通过。只有理解和提示词预览；未运行真实视觉、模型或运动。")


def main():
    parser = argparse.ArgumentParser(description="传输无关的理解 Agent")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--interactive", action="store_true", help="输入句子；:vision 文件.json 注入本轮 ml 结果")
    group.add_argument("--text", help="只解析一条文字")
    group.add_argument("--asr-result", type=Path, help="读取现有 transcript.json 的 final 文字")
    args = parser.parse_args()
    if args.text:
        display(UnderstandingAgent().start_turn(args.text, session_id="cli", turn_id="1"))
    elif args.asr_result:
        capture = json.loads(args.asr_result.read_text(encoding="utf-8-sig"))
        display(UnderstandingAgent().start_capture(capture))
    elif args.interactive:
        agent = UnderstandingAgent()
        print("输入中文指令；:vision 文件.json 注入 ml 回执（含 frame/result/context）；:quit 退出。")
        number = 0
        while True:
            try:
                text = input("> ").strip()
                if text == ":quit":
                    break
                if text.startswith(":vision "):
                    payload = json.loads(Path(text[8:].strip().strip('"')).read_text(encoding="utf-8-sig"))
                    display(agent.provide_vision(payload, frame=payload.get("frame")))
                elif text:
                    number += 1
                    display(agent.start_turn(text, session_id="interactive", turn_id=str(number)))
            except EOFError:
                break
            except (ValueError, OSError) as exc:
                print("输入错误：" + str(exc))
    else:
        run_examples()


if __name__ == '__main__':
    main()
