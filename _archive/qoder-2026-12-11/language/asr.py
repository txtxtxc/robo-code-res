"""Local Paraformer backend for the existing transcriber factory.

A persistent child owns the model. Timeouts terminate only that child, leaving
capture/UI threads responsive. Model installation is an explicit prepare step.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import multiprocessing as mp
import statistics
from pathlib import Path
import threading
import time
import wave
import urllib.request

from .speech_providers import AsrError

RUNTIME = Path(__file__).resolve().parents[2] / "runtime" / "language"
MODEL_CONFIG = RUNTIME / "asr_model.json"
MODEL_ID = "iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-onnx"


def validate_audio(path):
    path = Path(path).resolve()
    try:
        with wave.open(str(path), "rb") as audio:
            if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth(), audio.getcomptype()) != (16000, 1, 2, "NONE"):
                raise AsrError("ASR_BAD_FORMAT: 需要16000 Hz / 单声道 / PCM16 WAV")
            duration = audio.getnframes() / 16000
            if not 0 < duration <= 65:
                raise AsrError("ASR_BAD_DURATION: 录音必须非空且不超过65秒")
            frames = audio.readframes(audio.getnframes())
            if len(frames) != audio.getnframes() * 2:
                raise AsrError("ASR_TRUNCATED_AUDIO: WAV数据不完整")
    except (OSError, EOFError, wave.Error) as exc:
        raise AsrError(f"ASR_READ_FAILED: {exc}") from exc
    return str(path), duration


def _model_worker(connection, model_path, ncpu):
    try:
        import numpy as np
        from funasr_onnx import Paraformer
        load_started = time.monotonic()
        model = Paraformer(model_path, batch_size=1, device_id=-1, quantize=True,
                           intra_op_num_threads=ncpu)
        # Warm up the actual native runtime before accepting microphone turns.
        model(np.zeros(16000, dtype=np.float32))
        connection.send({"ready": True, "load_s": time.monotonic() - load_started})
        while True:
            request = connection.recv()
            if request is None:
                break
            try:
                with wave.open(request["path"], "rb") as audio:
                    samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(np.float32) / 32768
                metadata = request.get("metadata") or {}
                end_offset = metadata.get("last_voice_ended_at_ms", 0) - metadata.get("capture_started_at_ms", 0)
                # Keep the original recording; trim only the long endpoint
                # wait from the inference view, with a 300 ms trailing margin.
                if 0 < end_offset < len(samples) / 16:
                    samples = samples[:min(len(samples), int((end_offset + 300) * 16))]
                # Already segmented by the capture VAD. No second endpoint
                # detector and no punctuation/speaker model are loaded here.
                inference_started = time.monotonic()
                raw = model(samples)
                inference_s = time.monotonic() - inference_started
                if not isinstance(raw, list) or not raw or not isinstance(raw[0], dict):
                    raise ValueError("模型返回缺少文本字段")
                prediction = raw[0].get("preds")
                text = prediction[0] if isinstance(prediction, tuple) else prediction
                if not isinstance(text, str):
                    raise ValueError("模型返回缺少preds文字")
                connection.send({"text": text.strip(), "inference_s": inference_s,
                                 "inference_audio_s": len(samples) / 16000})
            except Exception as exc:
                connection.send({"error": f"ASR_INFERENCE_FAILED: {type(exc).__name__}: {exc}"})
    except (EOFError, BrokenPipeError):
        pass
    except Exception as exc:
        try:
            connection.send({"error": f"ASR_MODEL_LOAD_FAILED: {type(exc).__name__}: {exc}"})
        except (OSError, EOFError):
            pass
    finally:
        connection.close()


class FunAsrTranscriber:
    name = "funasr"
    mode = "real"

    def __init__(self, config=None):
        config = dict(config or {})
        self.model_path = config.get("model_path")
        self.timeout_s = float(config.get("timeout_s", 60))
        self.load_timeout_s = float(config.get("load_timeout_s", 180))
        self.ncpu = int(config.get("ncpu", 4))
        if any(not math.isfinite(value) or value <= 0 for value in (self.timeout_s, self.load_timeout_s)) or self.ncpu < 1:
            raise ValueError("ASR 超时和CPU线程数必须为正数")
        self._process = None
        self._connection = None
        self._lock = threading.Lock()
        self._closed = False
        self._cancel = threading.Event()

    def _resolve_model(self):
        path = self.model_path
        if not path:
            try:
                path = json.loads(MODEL_CONFIG.read_text(encoding="utf-8"))["model_path"]
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise AsrError("ASR_MODEL_NOT_PREPARED: 先运行 python -m zhike.language.asr --prepare") from exc
        directory = Path(path).resolve()
        if not directory.is_dir() or any(not (directory / name).is_file() for name in ("model_quant.onnx", "config.yaml", "am.mvn", "tokens.json")):
            raise AsrError("ASR_MODEL_NOT_PREPARED: 本地模型目录缺少ONNX模型或配套文件")
        return str(directory)

    def _dispose(self):
        if self._connection is not None:
            self._connection.close()
            self._connection = None
        if self._process is not None:
            if self._process.is_alive():
                self._process.terminate()
            self._process.join(timeout=3)
            self._process = None

    def _receive(self, timeout, code):
        try:
            deadline = time.monotonic() + timeout
            while True:
                if self._cancel.is_set():
                    raise AsrError("ASR_CANCELLED: 已取消识别")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AsrError(f"{code}: 超过{timeout:g}秒，已终止本次模型进程")
                if self._connection.poll(min(remaining, .1)):
                    break
            reply = self._connection.recv()
            if not isinstance(reply, dict):
                raise AsrError("ASR_BAD_RESPONSE: 后端返回格式无效")
            if "error" in reply:
                raise AsrError(reply["error"])
            return reply
        except (EOFError, OSError) as exc:
            raise AsrError("ASR_WORKER_EXITED: 语音模型进程异常退出") from exc

    def _ensure_ready(self):
        if self._cancel.is_set():
            raise AsrError("ASR_CANCELLED: 已取消识别")
        if self._process is not None and self._process.is_alive():
            return
        self._dispose()
        model_path = self._resolve_model()
        context = mp.get_context("spawn")
        parent, child = context.Pipe()
        self._connection = parent
        self._process = context.Process(target=_model_worker, args=(child, model_path, self.ncpu), daemon=True)
        try:
            self._process.start()
        finally:
            child.close()
        reply = self._receive(self.load_timeout_s, "ASR_LOAD_TIMEOUT")
        if reply.get("ready") is not True:
            raise AsrError("ASR_MODEL_LOAD_FAILED: 模型未就绪")

    def warmup(self):
        with self._lock:
            if self._closed:
                raise AsrError("ASR_CLOSED")
            try:
                self._ensure_ready()
            except Exception:
                self._dispose()
                raise

    def transcribe(self, audio_path, metadata=None):
        path, duration = validate_audio(audio_path)
        if not self._lock.acquire(timeout=self.timeout_s):
            raise AsrError("ASR_BUSY: 上一次识别尚未结束")
        try:
            if self._closed:
                raise AsrError("ASR_CLOSED: 识别器已关闭")
            started = time.monotonic()
            self._ensure_ready()
            self._connection.send({"path": path, "metadata": metadata or {}})
            reply = self._receive(self.timeout_s, "ASR_TIMEOUT")
            text = reply.get("text")
            if not isinstance(text, str) or not text.strip():
                raise AsrError("ASR_EMPTY_TRANSCRIPT: 未识别到文字，请重说")
            return {"text": text, "mode": "real", "provider": self.name,
                    "note": "本地中文Paraformer，原始最终转写；未调用Agent或机器人",
                    "duration_s": duration, "elapsed_s": time.monotonic() - started,
                    "inference_s": reply.get("inference_s"),
                    "inference_audio_s": reply.get("inference_audio_s"),
                    "runtime": "FunASR ONNX Runtime CPU INT8",
                    "word_spans": [], "timing_quality": "approximate",
                    "session_id": (metadata or {}).get("session_id"),
                    "turn_id": (metadata or {}).get("turn_id")}
        except Exception:
            self._dispose()
            raise
        finally:
            self._lock.release()

    def close(self):
        self.cancel()
        with self._lock:
            self._closed = True
            self._dispose()

    def release(self):
        """Release the native model process while keeping this adapter reusable."""
        with self._lock:
            self._dispose()

    def cancel(self):
        """Request cancellation without blocking the Tk event loop."""
        self._cancel.set()


def transcribe_take(provider, audio_path, *, automatic=False):
    """Save separate transcription evidence, preserving the original metadata."""
    path = Path(audio_path).resolve()
    metadata_path = path.parent / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.exists() else {}
    if automatic and (metadata.get("stop_reason") != "silence_timeout" or metadata.get("overflow_count", 0)):
        raise AsrError("ASR_INCOMPLETE_TURN: 非自然结束或丢帧录音，仅允许人工选择核对")
    result = provider.transcribe(str(path), metadata)
    result.update({"audio_path": str(path), "asr_status": "final", "agent_submitted": False,
                   "capture_started_at_ms": metadata.get("capture_started_at_ms"),
                   "capture_ended_at_ms": metadata.get("capture_ended_at_ms")})
    if automatic and isinstance(metadata.get("last_voice_ended_at_ms"), int):
        result["end_to_text_s"] = max(0, (time.monotonic_ns() // 1000000 - metadata["last_voice_ended_at_ms"]) / 1000)
    destination = path.parent / "transcript.json"
    temporary = destination.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(destination)
    return result


def prepare_model():
    directory = RUNTIME / "models" / "paraformer-zh-onnx-int8"
    directory.mkdir(parents=True, exist_ok=True)
    manifest_path = directory / "download_manifest.json"
    try:
        previous = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = {}
    manifest = {}
    for name in ("config.yaml", "am.mvn", "tokens.json", "model_quant.onnx"):
        path = directory / name
        if path.exists():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if previous.get(name, {}).get("sha256") == digest:
                manifest[name] = previous[name]
                print("已验证本地文件：" + name, flush=True)
                continue
        url = f"https://www.modelscope.cn/models/{MODEL_ID}/resolve/master/{name}"
        temporary = path.with_suffix(path.suffix + ".part")
        print("正在下载官方模型文件：" + name, flush=True)
        digest = hashlib.sha256()
        size = 0
        with urllib.request.urlopen(url, timeout=60) as response, temporary.open("wb") as output:
            expected = int(response.headers.get("Content-Length", 0))
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                output.write(block)
                digest.update(block)
                size += len(block)
                if size % (20 * 1024 * 1024) == 0:
                    print(f"  {name}: {size / 1024 / 1024:.0f} MiB", flush=True)
        if not size or (expected and size != expected) or (name.endswith(".onnx") and size < 1000000):
            raise AsrError(f"ASR_DOWNLOAD_INCOMPLETE: {name}")
        temporary.replace(path)
        manifest[name] = {"url": url, "bytes": size, "sha256": digest.hexdigest()}
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    MODEL_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    config = {"model_id": MODEL_ID, "model_path": str(Path(directory).resolve())}
    MODEL_CONFIG.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    print("模型已下载：" + config["model_path"], flush=True)


def main():
    parser = argparse.ArgumentParser(description="本地中文Paraformer语音识别")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--prepare", action="store_true", help="联网下载模型；不上传录音")
    choice.add_argument("--audio", type=Path)
    choice.add_argument("--latest", action="store_true", help="识别最近保存的一段录音")
    parser.add_argument("--repeat", type=int, default=1, help="模型预热后重复识别并保存耗时报告")
    args = parser.parse_args()
    provider = None
    try:
        if args.prepare:
            prepare_model()
            return
        if args.latest:
            takes = list((RUNTIME / "recordings").glob("take_*/audio.wav"))
            if not takes:
                raise AsrError("ASR_NO_AUDIO: 请先录音")
            path = max(takes, key=lambda item: item.stat().st_mtime)
        else:
            path = args.audio
        print("正在识别：" + str(path), flush=True)
        provider = FunAsrTranscriber()
        if not 1 <= args.repeat <= 20:
            raise ValueError("repeat须在1至20之间")
        warmup_started = time.monotonic()
        provider.warmup()
        load_s = time.monotonic() - warmup_started
        print(f"模型已就绪，加载及预热耗时：{load_s:.2f} 秒", flush=True)
        results = []
        for index in range(args.repeat):
            result = transcribe_take(provider, path)
            results.append(result)
            print(f"第{index+1}次识别文字：" + result["text"], flush=True)
            print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        if args.repeat > 1:
            import importlib.metadata
            report = {"audio_path": str(path), "load_and_warmup_s": load_s,
                      "repeat": args.repeat, "results": results,
                      "median_inference_s": statistics.median(r["inference_s"] for r in results),
                      "max_inference_s": max(r["inference_s"] for r in results),
                      "versions": {name: importlib.metadata.version(name) for name in ("funasr-onnx", "onnxruntime", "numpy")},
                      "accuracy_note": "真实录音转写，无人工参考文字，未据此计算准确率"}
            destination = RUNTIME / "asr_benchmark.json"
            destination.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print("延迟报告：" + str(destination), flush=True)
    except Exception as exc:
        parser.exit(1, f"{exc}\n")
    finally:
        if provider:
            provider.close()


if __name__ == "__main__":
    mp.freeze_support()
    main()
