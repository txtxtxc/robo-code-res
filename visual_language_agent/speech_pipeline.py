"""ASR-to-agent wiring. Runs on the existing bounded ASR worker, not Tk."""
from copy import deepcopy
import json
from pathlib import Path
import time

from .agent import UnderstandingAgent


def understand_transcription(transcript, metadata):
    """Interpret one complete take. Every take is an independent proposal."""
    if not isinstance(transcript, dict) or transcript.get("asr_status") != "final":
        raise ValueError("ASR_NOT_FINAL")
    if metadata.get("stop_reason") != "silence_timeout" or metadata.get("overflow_count", 0):
        return {"status": "skipped", "reason": "该录音未自然结束或发生丢帧；仅保留转写，请完整重说。"}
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
        report = understand_transcription(transcript, metadata)
        destination = path.parent / "understanding.json"
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(destination)
        report["report_path"] = str(destination)
        emit("understanding_done", (take["take_id"], report))
    except Exception as exc:
        emit("understanding_error", (take["take_id"], str(exc)))
    return transcript
