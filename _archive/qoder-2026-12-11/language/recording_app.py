"""Step one: user-operated microphone check; starts no recording on launch."""
from __future__ import annotations

import argparse
import json
import os
import queue
import threading
import uuid
from pathlib import Path

from .recording import DEFAULT_RECORDING_DIR, list_input_devices, record_microphone


def launch_gui():
    import tkinter as tk
    from tkinter import messagebox, ttk

    root = tk.Tk()
    root.title("声音模块 · 第一步：麦克风录音检查")
    root.geometry("820x620")
    root.minsize(700, 540)
    panel = ttk.Frame(root, padding=18)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="录一句话，回放检查声音", font=("Microsoft YaHei UI", 17)).pack(anchor="w")
    ttk.Label(panel, text="仅在点击开始后录音，最长 30 秒；音频保存在本机。本步骤尚未进行语音识别。").pack(anchor="w", pady=(6, 16))
    devices = []
    events = queue.Queue()
    state = {"thread": None, "stop": None, "result": None, "closing": False}
    session_id = "miccheck_" + uuid.uuid4().hex
    selector = ttk.Combobox(panel, state="readonly", width=90)
    selector.pack(fill="x")
    options = ttk.Frame(panel)
    options.pack(fill="x", pady=12)
    ttk.Label(options, text="输入通道（通常为 1）：").pack(side="left")
    channel = tk.StringVar(value="1")
    ttk.Spinbox(options, from_=1, to=64, textvariable=channel, width=4).pack(side="left")
    ttk.Label(options, text="    最长录音秒数：").pack(side="left")
    duration = tk.StringVar(value="10")
    ttk.Spinbox(options, from_=1, to=30, textvariable=duration, width=4).pack(side="left")
    buttons = ttk.Frame(panel)
    buttons.pack(fill="x", pady=8)
    status = tk.StringVar(value="请选择麦克风，然后点击开始录音。")
    ttk.Label(panel, textvariable=status, wraplength=760).pack(anchor="w", pady=10)
    level = ttk.Progressbar(panel, maximum=100)
    level.pack(fill="x")
    ttk.Label(panel, text="建议依次录制：① 我要两瓶水  ② 不要两瓶，改成一瓶  ③ 这个来两份").pack(anchor="w", pady=10)
    details = tk.Text(panel, height=15, wrap="word", state="disabled")
    details.pack(fill="both", expand=True)

    def show(text):
        details.configure(state="normal")
        details.delete("1.0", "end")
        details.insert("end", text)
        details.configure(state="disabled")

    def refresh():
        try:
            devices[:] = list_input_devices()
            selector["values"] = [
                f"{d['index']} | {d['name']} | {d['hostapi']} | {d['max_input_channels']} 通道"
                for d in devices
            ]
            if not devices:
                start_button.configure(state="disabled")
                status.set("未发现输入设备：检查连接和 Windows 麦克风权限，再刷新。")
                return
            default = next((i for i, d in enumerate(devices) if d["is_default"]), 0)
            selector.current(default)
            start_button.configure(state="normal")
            status.set("设备已就绪；点击开始后，看到“正在录音”再说话。")
        except Exception as exc:
            start_button.configure(state="disabled")
            status.set("设备检测失败")
            show(str(exc))

    def playback_stop():
        if os.name == "nt":
            import winsound
            winsound.PlaySound(None, 0)

    def worker(device, selected_channel, seconds):
        try:
            result = record_microphone(
                device=device, channel=selected_channel, duration_s=seconds,
                session_id=session_id, stop_event=state["stop"],
                progress=lambda elapsed, peak: events.put(("level", (elapsed, peak))),
            )
            events.put(("done", result))
        except Exception as exc:
            events.put(("error", str(exc)))

    def start():
        try:
            selected_channel, seconds = int(channel.get()), float(duration.get())
            if selector.current() < 0 or not 1 <= seconds <= 30:
                raise ValueError("请选择麦克风，录音时长须为 1–30 秒。")
            device = devices[selector.current()]["index"]
        except (ValueError, IndexError) as exc:
            messagebox.showerror("设置有误", str(exc))
            return
        playback_stop()
        state["result"] = None
        state["stop"] = threading.Event()
        start_button.configure(state="disabled")
        refresh_button.configure(state="disabled")
        play_button.configure(state="disabled")
        stop_button.configure(state="normal")
        selector.configure(state="disabled")
        status.set("正在打开麦克风，请稍候……")
        show("录制示例：我要两瓶水。\n说完后点击“停止并保存”，或等待自动结束。")
        state["thread"] = threading.Thread(target=worker, args=(device, selected_channel, seconds))
        state["thread"].start()

    def stop():
        if state["stop"]:
            state["stop"].set()
            stop_button.configure(state="disabled")
            status.set("正在停止并保存……")

    def play():
        if not state["result"]:
            return
        try:
            if os.name == "nt":
                import winsound
                winsound.PlaySound(state["result"]["audio_path"], winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            else:
                messagebox.showinfo("音频位置", state["result"]["audio_path"])
        except Exception as exc:
            messagebox.showerror("回放失败", str(exc))

    def open_folder():
        DEFAULT_RECORDING_DIR.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(DEFAULT_RECORDING_DIR))
        else:
            messagebox.showinfo("录音目录", str(DEFAULT_RECORDING_DIR))

    start_button = ttk.Button(buttons, text="开始录音", command=start)
    start_button.pack(side="left", padx=(0, 8))
    stop_button = ttk.Button(buttons, text="停止并保存", command=stop, state="disabled")
    stop_button.pack(side="left", padx=8)
    play_button = ttk.Button(buttons, text="回放这段录音", command=play, state="disabled")
    play_button.pack(side="left", padx=8)
    refresh_button = ttk.Button(buttons, text="刷新设备", command=refresh)
    refresh_button.pack(side="left", padx=8)
    ttk.Button(buttons, text="打开录音目录", command=open_folder).pack(side="left", padx=8)

    def poll():
        try:
            while True:
                kind, value = events.get_nowait()
                if kind == "level":
                    elapsed, peak = value
                    level["value"] = min(100, peak * 100)
                    if not state["stop"].is_set():
                        status.set(f"正在录音：{elapsed:.1f} 秒，现在可以说话。")
                else:
                    stop_button.configure(state="disabled")
                    refresh_button.configure(state="normal")
                    start_button.configure(state="normal")
                    selector.configure(state="readonly")
                    if kind == "done":
                        state["result"] = value
                        play_button.configure(state="normal")
                        status.set(f"已保存 {value['duration_s']:.2f} 秒录音；请回放检查。这不是语音识别结果。")
                        warnings = "\n".join(value["warnings"]) or "未触发音量诊断提示，仍需回放检查人声。"
                        show(f"{warnings}\n\n音频：{value['audio_path']}\n\n元数据：{value['metadata_path']}\n\n"
                             f"原始采样率：{value['source_sample_rate']} Hz → 输出：16000 Hz / 单声道 / PCM16\n"
                             f"输入通道：{value['selected_channel']}\n"
                             f"session_id：{value['session_id']}\nturn_id：{value['turn_id']}\n\n"
                             "回放检查：声音是否清晰？开头和结尾是否完整？有没有明显噪声或失真？")
                    else:
                        status.set("录音失败，没有可交付的录音结果。")
                        show(value + "\n\n请检查设备、权限和输入通道。尝试选择同名设备的 WASAPI 或 MME 条目。")
        except queue.Empty:
            pass
        if state["closing"] and (state["thread"] is None or not state["thread"].is_alive()):
            root.destroy()
            return
        root.after(80, poll)

    def close():
        state["closing"] = True
        playback_stop()
        stop()
        root.withdraw()

    root.protocol("WM_DELETE_WINDOW", close)
    root.after(100, refresh)
    root.after(80, poll)
    root.mainloop()


def main():
    parser = argparse.ArgumentParser(description="第一步：真实麦克风录音检查（不运行 ASR）")
    parser.add_argument("--list-devices", action="store_true", help="仅列出设备，不采集声音")
    parser.add_argument("--seconds", type=float, help="命令行定时录音；省略则打开图形界面")
    parser.add_argument("--device", type=int)
    parser.add_argument("--channel", type=int, default=1)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_RECORDING_DIR)
    args = parser.parse_args()
    try:
        if args.list_devices:
            print(json.dumps(list_input_devices(), ensure_ascii=False, indent=2))
        elif args.seconds is not None:
            print("即将开始录音；按 Ctrl+C 可中止。", flush=True)
            print(json.dumps(record_microphone(device=args.device, channel=args.channel,
                  duration_s=args.seconds, output_dir=args.output_dir), ensure_ascii=False, indent=2))
        else:
            launch_gui()
    except Exception as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
