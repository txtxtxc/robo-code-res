"""Repeatable GUI entry for continuous, user-armed VAD recording."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import queue
import threading
import uuid

from .recording import DEFAULT_RECORDING_DIR, list_input_devices
from .voice_activity import listen_for_speech
from .asr import FunAsrTranscriber, transcribe_take

SETTINGS_PATH = DEFAULT_RECORDING_DIR.parent / "recorder_settings.json"


def restore_device(devices, settings):
    """Match persisted identity, never reuse an old numeric device index."""
    if settings.get("device_name"):
        matches = [i for i, device in enumerate(devices)
                   if device["name"] == settings["device_name"] and device["hostapi"] == settings.get("hostapi")]
        return matches[0] if len(matches) == 1 else -1
    return next((i for i, device in enumerate(devices) if device["is_default"]), 0 if devices else -1)


def load_settings():
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def launch_gui(enable_asr=False):
    import tkinter as tk
    from tkinter import messagebox, ttk

    root = tk.Tk()
    root.title("声音模块 · 自动录音（无人声超过 5 秒分段）")
    root.geometry("900x690")
    root.minsize(780, 600)
    panel = ttk.Frame(root, padding=18)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="说话自动开始 · 无人声超过 5 秒自动保存", font=("Microsoft YaHei UI", 17)).pack(anchor="w")
    ttk.Label(panel, text="每段保存后继续监听；可启用本地 Paraformer 转文字。首次使用先按说明准备模型，回放前停止监听。").pack(anchor="w", pady=10)
    selector = ttk.Combobox(panel, state="readonly", width=100)
    selector.pack(fill="x")
    controls = ttk.Frame(panel)
    controls.pack(fill="x", pady=10)
    ttk.Label(controls, text="输入通道：").pack(side="left")
    channel = tk.StringVar(value=str(load_settings().get("channel", 1)))
    channel_control = ttk.Spinbox(controls, from_=1, to=64, width=4, textvariable=channel)
    channel_control.pack(side="left")
    ttk.Label(controls, text="   自动结束：连续 >5 秒无人声   前置缓存：0.6 秒   单段上限：60 秒").pack(side="left")
    buttons = ttk.Frame(panel)
    buttons.pack(fill="x", pady=8)
    asr_controls = ttk.Frame(panel)
    asr_controls.pack(fill="x")
    auto_asr = tk.BooleanVar(value=enable_asr)
    ttk.Checkbutton(asr_controls, text="自动转文字（自然静音结束的录音）", variable=auto_asr,
                    command=lambda: warmup_asr() if auto_asr.get() else None).pack(side="left")
    asr_status = tk.StringVar(value="语音识别：尚未启用")
    ttk.Label(asr_controls, textvariable=asr_status).pack(side="left", padx=10)
    status = tk.StringVar(value="正在检查麦克风……")
    ttk.Label(panel, textvariable=status, font=("Microsoft YaHei UI", 12), wraplength=850).pack(anchor="w", pady=10)
    level = ttk.Progressbar(panel, maximum=100)
    level.pack(fill="x")
    ttk.Label(panel, text="本次打开窗口期间保存的录音（最近一段在上方）：").pack(anchor="w", pady=(12, 4))
    history = tk.Listbox(panel, height=6, exportselection=False)
    history.pack(fill="x")
    details = tk.Text(panel, height=12, state="disabled", wrap="word")
    details.pack(fill="both", expand=True, pady=(10, 0))
    devices, takes = [], []
    events = queue.Queue()
    state = {"running": False, "closing": False, "stop": None, "thread": None, "asr_ready": False, "model_loading": False}
    transcriber = FunAsrTranscriber()
    asr_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="asr-dispatch")
    asr_pending = set()
    asr_futures = []

    def show(text):
        details.configure(state="normal")
        details.delete("1.0", "end")
        details.insert("end", text)
        details.configure(state="disabled")

    def show_selected(event=None):
        selected = history.curselection()
        if not selected:
            return
        take = takes[selected[0]]
        transcript = take.get("transcription")
        transcription_text = ("识别文字：" + transcript["text"] + "\n（原始转写，尚未发送给 Agent）\n\n") if transcript else ""
        if transcript and isinstance(transcript.get("inference_s"), (int, float)):
            transcription_text += f"模型识别耗时：{transcript['inference_s']:.3f} 秒（另有5秒静音等待）\n"
            if "end_to_text_s" in transcript:
                transcription_text += f"最后人声到文字：{transcript['end_to_text_s']:.2f} 秒\n"
        transcription_text += ("识别错误：" + take["asr_error"] + "\n\n") if take.get("asr_error") else ""
        show(transcription_text + f"音频：{take['audio_path']}\n\n元数据：{take['metadata_path']}\n\n"
             f"时长（含结束等待）：{take['duration_s']:.2f} 秒\n"
             f"停止原因：{take['stop_reason']}\n"
             f"正常由静音结束：{take['completed_by_silence']}\n"
             f"检测的人声起点：{take['speech_started_at_ms']} ms\n"
             f"最后人声结束：{take['last_voice_ended_at_ms']} ms\n"
             f"turn_id：{take['turn_id']}\n\n" + "\n".join(take['warnings']))

    def request_asr(take, automatic=False):
        if state["closing"] or take["take_id"] in asr_pending:
            return
        if len(asr_pending) >= 4:
            take["asr_error"] = "ASR_QUEUE_FULL: 识别积压，请稍后手动识别；录音已保存。"
            asr_status.set("识别队列已满，音频仍保留")
            return
        asr_pending.add(take["take_id"])
        asr_futures[:] = [future for future in asr_futures if not future.done()]
        take.pop("asr_error", None)
        asr_status.set(f"待识别 {len(asr_pending)} 段（首次加载模型较慢）")
        def job():
            try:
                result = transcribe_take(transcriber, take["audio_path"], automatic=automatic)
                events.put(("asr_done", (take["take_id"], result)))
            except Exception as exc:
                events.put(("asr_error", (take["take_id"], str(exc))))
        asr_futures.append(asr_pool.submit(job))

    def warmup_asr():
        if state["asr_ready"] or state["model_loading"] or state["closing"]:
            return
        state["model_loading"] = True
        asr_status.set("正在预加载模型，完成后再开始说话……")
        def job():
            try:
                transcriber.warmup()
                events.put(("model_ready", None))
            except Exception as exc:
                events.put(("model_error", str(exc)))
        asr_futures.append(asr_pool.submit(job))

    def recognize_selected():
        selection = history.curselection()
        if selection:
            request_asr(takes[selection[0]])

    def refresh():
        try:
            devices[:] = list_input_devices()
            selector["values"] = [f"{d['name']} | {d['hostapi']} | {d['max_input_channels']} 通道" for d in devices]
            selected = restore_device(devices, load_settings())
            if selected >= 0:
                selector.current(selected)
                status.set("已就绪，尚未监听。点击“开始监听”后说话。")
            else:
                selector.set("")
                status.set("上次的麦克风未找到或不唯一，请重新选择设备。" if devices else "没有输入设备，请检查连接后刷新。")
            start_button.configure(state="normal" if devices else "disabled")
        except Exception as exc:
            start_button.configure(state="disabled")
            status.set("设备检查失败")
            show(str(exc))

    def worker(device, input_channel, stop_event):
        try:
            listen_for_speech(device=device, channel=input_channel, stop_event=stop_event,
                              session_id="listen_" + uuid.uuid4().hex,
                              emit=lambda kind, value: events.put((kind, value)))
        except Exception as exc:
            events.put(("error", str(exc)))
        finally:
            events.put(("stopped", None))

    def playback_stop():
        if os.name == "nt":
            import winsound
            winsound.PlaySound(None, 0)

    def start():
        if state["running"] or state["closing"]:
            return
        if auto_asr.get() and not state["asr_ready"]:
            warmup_asr()
            messagebox.showinfo("模型准备中", "请等待语音识别状态显示“模型已就绪”，再开始监听。")
            return
        try:
            if selector.current() < 0:
                raise ValueError("请先选择麦克风。")
            chosen = devices[selector.current()]
            input_channel = int(channel.get())
            if not 1 <= input_channel <= chosen["max_input_channels"]:
                raise ValueError("该麦克风没有所选输入通道。")
            SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
            temporary = SETTINGS_PATH.with_suffix(".tmp")
            temporary.write_text(json.dumps({"device_name": chosen["name"], "hostapi": chosen["hostapi"],
                "channel": input_channel}, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(SETTINGS_PATH)
        except (ValueError, OSError) as exc:
            messagebox.showerror("启动失败", str(exc))
            return
        playback_stop()
        state["running"] = True
        state["stop"] = threading.Event()
        start_button.configure(state="disabled")
        stop_button.configure(state="normal")
        refresh_button.configure(state="disabled")
        play_button.configure(state="disabled")
        selector.configure(state="disabled")
        channel_control.configure(state="disabled")
        status.set("正在打开麦克风……")
        show("检测到人声后自动记录；超过 5 秒没有人声自动保存并继续等待。\n"
             "不足 5 秒的停顿仍属于同一段。点击停止监听可结束本次采集。\n"
             "VAD 不区分讲话者，旁人说话也可能触发。")
        state["thread"] = threading.Thread(target=worker, args=(chosen["index"], input_channel, state["stop"]))
        state["thread"].start()

    def stop():
        if state["running"]:
            state["stop"].set()
            stop_button.configure(state="disabled")
            status.set("正在停止监听并保存已开始的片段……")

    def play():
        selected = history.curselection()
        if state["running"] or not selected:
            return
        try:
            path = takes[selected[0]]["audio_path"]
            if os.name == "nt":
                import winsound
                winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            else:
                messagebox.showinfo("录音位置", path)
        except Exception as exc:
            messagebox.showerror("回放失败", str(exc))

    def folder():
        DEFAULT_RECORDING_DIR.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(DEFAULT_RECORDING_DIR))

    start_button = ttk.Button(buttons, text="开始监听", command=start)
    start_button.pack(side="left", padx=(0, 8))
    stop_button = ttk.Button(buttons, text="停止监听", command=stop, state="disabled")
    stop_button.pack(side="left", padx=8)
    play_button = ttk.Button(buttons, text="回放所选录音", command=play, state="disabled")
    play_button.pack(side="left", padx=8)
    refresh_button = ttk.Button(buttons, text="刷新设备", command=refresh)
    refresh_button.pack(side="left", padx=8)
    ttk.Button(buttons, text="打开录音目录", command=folder).pack(side="left", padx=8)
    ttk.Button(buttons, text="识别所选录音", command=recognize_selected).pack(side="left", padx=8)
    history.bind("<<ListboxSelect>>", show_selected)

    def poll():
        try:
            while True:
                kind, value = events.get_nowait()
                if kind == "status":
                    level["value"] = min(100, value["peak"] * 100)
                    if state["stop"] and not state["stop"].is_set():
                        if value["state"] == "waiting":
                            status.set("正在监听 · 等待说话（不会保存空白录音）")
                        elif value["state"] == "speaking":
                            status.set("检测到人声 · 正在记录")
                        else:
                            status.set(f"等待结束 · 已连续 {value['quiet_ms'] / 1000:.1f} 秒无人声，超过 5 秒自动保存")
                elif kind == "saved":
                    takes.insert(0, value)
                    history.insert(0, f"第 {len(takes)} 段 | {value['duration_s']:.2f} 秒 | {value['stop_reason']} | {value['turn_id'][-8:]}")
                    history.selection_clear(0, "end")
                    history.selection_set(0)
                    show_selected()
                    if auto_asr.get() and value.get("completed_by_silence"):
                        request_asr(value, automatic=True)
                elif kind in ("asr_done", "asr_error"):
                    take_id, result = value
                    asr_pending.discard(take_id)
                    take = next((item for item in takes if item["take_id"] == take_id), None)
                    if take is not None:
                        if kind == "asr_done":
                            take["transcription"] = result
                            print("识别文字：" + result["text"], flush=True)
                            if isinstance(result.get("inference_s"), (int, float)):
                                print(f"模型耗时：{result['inference_s']:.3f} 秒", flush=True)
                        else:
                            take["asr_error"] = result
                    asr_status.set(f"待识别 {len(asr_pending)} 段" if asr_pending else "识别完成" if kind == "asr_done" else "识别失败，见录音详情")
                    show_selected()
                elif kind == "model_ready":
                    state["asr_ready"] = True
                    state["model_loading"] = False
                    asr_status.set("模型已就绪 · 本地 Paraformer INT8")
                elif kind == "model_error":
                    state["model_loading"] = False
                    state["asr_ready"] = False
                    asr_status.set("模型准备失败")
                    show(value + "\n请先运行安装与模型准备CMD，再重开演示。")
                elif kind == "error":
                    show("监听异常：" + value + "\n\n已保存的录音可回放。未完成片段若已保存会标记 capture_error。")
                    state["error"] = value
                elif kind == "stopped":
                    state["running"] = False
                    start_button.configure(state="normal")
                    stop_button.configure(state="disabled")
                    refresh_button.configure(state="normal")
                    play_button.configure(state="normal" if takes else "disabled")
                    selector.configure(state="readonly")
                    channel_control.configure(state="normal")
                    level["value"] = 0
                    status.set("监听因异常停止，请查看下方详情。" if state.pop("error", None) else "监听已停止，麦克风已释放。可以回放或再次开始。")
        except queue.Empty:
            pass
        if state["closing"] and (state["thread"] is None or not state["thread"].is_alive()) and all(f.done() for f in asr_futures):
            asr_pool.shutdown(wait=False, cancel_futures=True)
            transcriber.close()
            root.destroy()
            return
        root.after(80, poll)

    def close():
        state["closing"] = True
        transcriber.cancel()
        for future in asr_futures:
            future.cancel()
        stop()
        playback_stop()
        root.withdraw()

    root.protocol("WM_DELETE_WINDOW", close)
    root.after(100, refresh)
    if enable_asr:
        root.after(200, warmup_asr)
    root.after(80, poll)
    root.mainloop()


def main():
    parser = argparse.ArgumentParser(description="自动录音：检测人声开始，连续超过5秒无人声自动保存")
    parser.add_argument("--list-devices", action="store_true")
    parser.add_argument("--asr", action="store_true", help="预加载Paraformer并默认启用语音转文字")
    args = parser.parse_args()
    if args.list_devices:
        print(json.dumps(list_input_devices(), ensure_ascii=False, indent=2))
        return
    # Windows releases this lock when the process exits, including crashes.
    # Keep one automatic recorder open to prevent competing microphone streams.
    lock = None
    try:
        if os.name == "nt":
            import msvcrt
            SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
            lock = (SETTINGS_PATH.parent / "automatic_recorder.lock").open("a+b")
            if lock.tell() == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                from tkinter import Tk, messagebox
                root = Tk()
                root.withdraw()
                messagebox.showinfo("声音模块已打开", "自动录音窗口已经运行，请切换到已有窗口。")
                root.destroy()
                return
        launch_gui(enable_asr=args.asr)
    finally:
        if lock:
            lock.close()


if __name__ == "__main__":
    main()
