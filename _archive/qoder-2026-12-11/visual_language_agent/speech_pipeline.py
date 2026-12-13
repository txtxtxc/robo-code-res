"""ASR-to-agent wiring. Runs on the existing bounded ASR worker, not Tk."""
from copy import deepcopy
import json
from pathlib import Path
import time

from .agent import UnderstandingAgent


def understand_transcription(transcript, metadata, *, allow_manual_preview=False):
    """Interpret one complete take. Every take is an independent proposal."""
    if not isinstance(transcript, dict) or transcript.get("asr_status") != "final":
        raise ValueError("ASR_NOT_FINAL")
    stop_reason = metadata.get("stop_reason")
    overflow = metadata.get("overflow_count", 0)
    manual_preview = allow_manual_preview and stop_reason == "user_stop" and not overflow
    if overflow or (stop_reason != "silence_timeout" and not manual_preview):
        reasons = {"user_stop": "录音由手动停止结束；可点击“识别并理解所选录音”做文字预览。",
                   "duration_limit": "录音达到时长上限，请分句重说。",
                   "output_interrupted": "录音被播放打断，请完整重说。",
                   "capture_error": "录音采集异常，请完整重说。"}
        reason = "录音发生丢帧，请完整重说。" if overflow else reasons.get(stop_reason, "录音结束原因不明确，请重新录音。")
        return {"status": "skipped", "reason": reason, "capture_stop_reason": stop_reason,
                "overflow_count": overflow}
    for key in ("session_id", "turn_id"):
        if not metadata.get(key) or transcript.get(key) != metadata[key]:
            raise ValueError("ASR_CONTEXT_MISMATCH: " + key)
    started = time.perf_counter()
    result = UnderstandingAgent().start_capture(deepcopy(transcript))
    return {"status": "completed", "raw_text": transcript["text"], "result": result,
            "elapsed_s": time.perf_counter() - started, "source": "asr_final",
            "audio_source": metadata.get("source", "unknown"),
            "asr_provider": transcript.get("provider"), "asr_mode": transcript.get("mode"),
            "audio_path": transcript.get("audio_path"), "vision_connected": False,
            "capture_stop_reason": stop_reason, "manual_preview": bool(manual_preview),
            "capture_notice": "录音由手动停止结束；以下仅为文字理解预览，请核对录音是否完整。" if manual_preview else None,
            "interpretation_scope": "independent_take"}


def transcribe_and_understand(provider, take, *, automatic=False, emit):
    """Emit the real transcript first; agent errors cannot erase ASR success.

    An existing transcript.json remains ASR evidence. understanding.json is a
    separate local record; recordings and these results are not published.
    """
    from zhike.language.asr import transcribe_take
    path = Path(take["audio_path"]).resolve()
    transcript = transcribe_take(provider, path, automatic=automatic)
    emit("asr_done", (take["take_id"], transcript))
    try:
        metadata = json.loads((path.parent / "metadata.json").read_text(encoding="utf-8"))
        report = understand_transcription(transcript, metadata, allow_manual_preview=not automatic)
        destination = path.parent / "understanding.json"
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(destination)
        report["report_path"] = str(destination)
        emit("understanding_done", (take["take_id"], report))
    except Exception as exc:
        emit("understanding_error", (take["take_id"], str(exc)))
    return transcript
