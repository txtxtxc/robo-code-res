#!/usr/bin/env python3
"""手部关键点工具 · 图形界面（Tkinter，零额外依赖）。

做什么
    选一张图或一整个目录 → 点「开始处理」→ 右边预览关键点图、下面看处理日志。
    背后就是 hand_sketch.py 的同一套逻辑（找手掌 → 21 个关键点 → 画图），
    界面只负责选文件、传参数、显示结果。

用法
    python3 zhike/vision/hand_sketch_gui.py
    python3 zhike/vision/hand_sketch_gui.py --shot 预览.png     # 自动跑一次并截图后退出

为什么用 Tkinter
    标准库自带，Windows 和 Ubuntu 都不用装东西；比赛现场不可控，能少一个依赖就少一个。
"""

from __future__ import annotations

import os
import queue
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (HERE, os.path.dirname(os.path.dirname(HERE))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import hand_sketch as hs

IMG_EXTS = (".jpg", ".jpeg", ".png", ".bmp")
FONT = ("Microsoft YaHei", 10)


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("手部关键点标注工具 · zhike/vision")
        root.geometry("1020x700")
        root.minsize(900, 620)
        self.q: queue.Queue = queue.Queue()
        self.files: list[str] = []
        self.out_dir = os.path.join(os.path.expanduser("~"), "hand_points")
        self.preview_img = None
        self.busy = False

        self._build()
        self.root.after(120, self._pump)

    # ---------------- 界面 ----------------
    def _build(self):
        pad = dict(padx=8, pady=4)

        head = tk.Frame(self.root)
        head.pack(fill="x", **pad)
        tk.Label(head, text="手部关键点标注", font=("Microsoft YaHei", 16, "bold")).pack(side="left")
        tk.Label(head, text="选图 → 出图：21 个关键点，只此一步", font=FONT,
                 fg="#6b7785").pack(side="left", padx=12)

        # 输入
        box = tk.LabelFrame(self.root, text=" 输入 ", font=FONT)
        box.pack(fill="x", **pad)
        row1 = tk.Frame(box); row1.pack(fill="x", padx=8, pady=6)
        tk.Button(row1, text="选择图片…", command=self.pick_images, width=12).pack(side="left")
        tk.Button(row1, text="选择文件夹…", command=self.pick_folder, width=12).pack(side="left", padx=6)
        self.in_var = tk.StringVar(value="（还没选）")
        tk.Label(row1, textvariable=self.in_var, font=FONT, anchor="w").pack(side="left", padx=8, fill="x", expand=True)

        row2 = tk.Frame(box); row2.pack(fill="x", padx=8, pady=(0, 6))
        tk.Label(row2, text="输出目录：", font=FONT).pack(side="left")
        self.out_var = tk.StringVar(value=self.out_dir)
        tk.Label(row2, textvariable=self.out_var, font=FONT, fg="#1b4b6b", anchor="w").pack(
            side="left", fill="x", expand=True)
        tk.Button(row2, text="更改…", command=self.pick_out, width=8).pack(side="left")
        tk.Button(row2, text="打开", command=self.open_out, width=6).pack(side="left", padx=4)

        # 参数
        opt = tk.LabelFrame(self.root, text=" 选项 ", font=FONT)
        opt.pack(fill="x", **pad)
        row3 = tk.Frame(opt); row3.pack(fill="x", padx=8, pady=6)
        self.lines = tk.BooleanVar(value=True)
        self.numbers = tk.BooleanVar(value=False)
        self.recursive = tk.BooleanVar(value=False)
        tk.Checkbutton(row3, text="画骨架线", variable=self.lines, font=FONT).pack(side="left")
        tk.Checkbutton(row3, text="标编号", variable=self.numbers, font=FONT).pack(side="left", padx=10)
        tk.Checkbutton(row3, text="含子目录", variable=self.recursive, font=FONT).pack(side="left")

        tk.Label(row3, text="  手数", font=FONT).pack(side="left", padx=(16, 2))
        self.hands = tk.IntVar(value=2)
        tk.Spinbox(row3, from_=1, to=4, width=4, textvariable=self.hands, font=FONT).pack(side="left")

        tk.Label(row3, text="  置信度", font=FONT).pack(side="left", padx=(12, 2))
        self.conf = tk.StringVar(value="0.10")
        tk.Spinbox(row3, from_=0.05, to=0.9, increment=0.05, width=6,
                   textvariable=self.conf, font=FONT).pack(side="left")

        tk.Label(row3, text="  放大", font=FONT).pack(side="left", padx=(12, 2))
        self.scale = tk.IntVar(value=1)
        tk.Spinbox(row3, from_=1, to=3, width=4, textvariable=self.scale, font=FONT).pack(side="left")

        # 主体：左列表 + 右预览
        body = tk.Frame(self.root)
        body.pack(fill="both", expand=True, **pad)

        left = tk.Frame(body); left.pack(side="left", fill="y")
        tk.Label(left, text="待处理", font=FONT, fg="#6b7785").pack(anchor="w")
        self.listbox = tk.Listbox(left, width=34, height=12, font=FONT, activestyle="none")
        self.listbox.pack(fill="y", expand=True)
        self.listbox.bind("<<ListboxSelect>>", self.on_select)

        right = tk.Frame(body); right.pack(side="left", fill="both", expand=True, padx=10)
        tk.Label(right, text="预览", font=FONT, fg="#6b7785").pack(anchor="w")
        self.canvas = tk.Canvas(right, bg="#f2f5f8", highlightthickness=1,
                               highlightbackground="#d8dee6")
        self.canvas.pack(fill="both", expand=True)

        # 底部：按钮 + 进度 + 日志
        foot = tk.Frame(self.root)
        foot.pack(fill="x", **pad)
        self.run_btn = tk.Button(foot, text="开始处理", command=self.run, width=14,
                                 bg="#d9622b", fg="white", font=("Microsoft YaHei", 11, "bold"))
        self.run_btn.pack(side="left")
        self.prog = ttk.Progressbar(foot, mode="determinate", length=260)
        self.prog.pack(side="left", padx=10)
        self.status = tk.StringVar(value="就绪")
        tk.Label(foot, textvariable=self.status, font=FONT, fg="#2f7d4f").pack(side="left")

        self.log = tk.Text(self.root, height=6, font=("Consolas", 9), bg="#fbfcfd")
        self.log.pack(fill="x", padx=8, pady=(0, 8))

    # ---------------- 交互 ----------------
    def pick_images(self):
        paths = filedialog.askopenfilenames(
            title="选择图片", filetypes=[("图片", "*.jpg *.jpeg *.png *.bmp"), ("全部", "*.*")])
        if paths:
            self.files = list(paths)
            self.in_var.set(os.path.dirname(paths[0]) + f"  （{len(paths)} 张）")
            self._fill_list()

    def pick_folder(self):
        d = filedialog.askdirectory(title="选择包含图片的文件夹")
        if not d:
            return
        self.files = self._scan(d)
        self.in_var.set(d + f"  （{len(self.files)} 张）")
        self._fill_list()

    def _scan(self, d):
        out = []
        if self.recursive.get():
            for root_dir, _, names in os.walk(d):
                out += [os.path.join(root_dir, n) for n in sorted(names)
                        if os.path.splitext(n)[1].lower() in IMG_EXTS]
        else:
            out = [os.path.join(d, n) for n in sorted(os.listdir(d))
                   if os.path.splitext(n)[1].lower() in IMG_EXTS]
        return out

    def pick_out(self):
        d = filedialog.askdirectory(title="选择输出目录")
        if d:
            self.out_dir = d
            self.out_var.set(d)

    def open_out(self):
        os.makedirs(self.out_dir, exist_ok=True)
        try:
            if sys.platform.startswith("win"):
                os.startfile(self.out_dir)          # noqa: S606
            elif sys.platform == "darwin":
                os.system(f'open "{self.out_dir}"')
            else:
                os.system(f'xdg-open "{self.out_dir}"')
        except Exception as e:
            self._log(f"打不开目录：{e}")

    def _fill_list(self):
        self.listbox.delete(0, "end")
        for p in self.files:
            self.listbox.insert("end", "  " + os.path.basename(p))
        self.status.set(f"共 {len(self.files)} 张，点「开始处理」")

    def on_select(self, _evt=None):
        sel = self.listbox.curselection()
        if not sel or not self.files:
            return
        path = self.files[sel[0]]
        stem = os.path.splitext(os.path.basename(path))[0]
        out = os.path.join(self.out_dir, f"{stem}_points.png")
        if os.path.exists(out):
            self.show_preview(out)
        else:
            self.show_preview(path)

    # ---------------- 处理 ----------------
    def run(self):
        if self.busy:
            return
        if not self.files:
            messagebox.showinfo("提示", "先选图片或文件夹")
            return
        self.busy = True
        self.run_btn.config(state="disabled", text="处理中…")
        self.prog.config(maximum=len(self.files), value=0)
        self.log.delete("1.0", "end")
        os.makedirs(self.out_dir, exist_ok=True)
        args = dict(hands=self.hands.get(), min_conf=float(self.conf.get()),
                    model=None, scale=max(1, self.scale.get()),
                    lines=self.lines.get(), numbers=self.numbers.get())
        threading.Thread(target=self._worker, args=(list(self.files), args), daemon=True).start()

    def _worker(self, files, args):
        ok = skip = 0
        last_out = None
        for i, path in enumerate(files, 1):
            stem = os.path.splitext(os.path.basename(path))[0]
            out = os.path.join(self.out_dir, f"{stem}_points.png")
            r = hs.process_one(path, out, **args)
            if r["ok"]:
                ok += 1
                last_out = out
                self.q.put(("log", f"[{i}/{len(files)}] OK    {os.path.basename(path)}  ({r['n_hands']} 只手)"))
            else:
                skip += 1
                self.q.put(("log", f"[{i}/{len(files)}] 跳过  {os.path.basename(path)}  — {r['reason']}"))
            self.q.put(("prog", i))
        self.q.put(("done", (ok, skip, last_out)))

    def _pump(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._log(payload)
                elif kind == "prog":
                    self.prog.config(value=payload)
                elif kind == "done":
                    ok, skip, last_out = payload
                    self.busy = False
                    self.run_btn.config(state="normal", text="开始处理")
                    self.status.set(f"完成：成功 {ok} 张，跳过 {skip} 张")
                    if last_out:
                        self.show_preview(last_out)
        except queue.Empty:
            pass
        self.root.after(120, self._pump)

    # ---------------- 显示 ----------------
    def _log(self, text):
        self.log.insert("end", text + "\n")
        self.log.see("end")

    def show_preview(self, path):
        try:
            from PIL import Image, ImageTk
            im = Image.open(path).convert("RGB")
            cw = max(self.canvas.winfo_width(), 420)
            ch = max(self.canvas.winfo_height(), 300)
            im.thumbnail((cw - 8, ch - 8), Image.LANCZOS)
            self.preview_img = ImageTk.PhotoImage(im)
            self.canvas.delete("all")
            self.canvas.create_image(cw // 2, ch // 2, image=self.preview_img, anchor="center")
        except Exception as e:
            self._log(f"预览失败：{e}")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    shot = None
    if "--shot" in argv:
        i = argv.index("--shot")
        shot = argv[i + 1] if len(argv) > i + 1 else "ui.png"

    root = tk.Tk()
    try:
        root.tk.call("tk", "scaling", 1.25)
    except Exception:
        pass
    app = App(root)

    if shot:
        # 自动跑一张示例并截图，用于自检/文档
        sample = os.path.join(os.path.dirname(os.path.dirname(HERE)),
                              "vision-test-data", "photos-session1", "test1.jpg")
        app.files = [sample]
        app.out_dir = os.path.join(os.environ.get("TEMP", "."), "hand_points_shot")
        app.out_var.set(app.out_dir)
        app.in_var.set(sample)
        app._fill_list()
        root.after(300, app.run)

        def _grab():
            try:
                from PIL import ImageGrab
                x, y = root.winfo_rootx(), root.winfo_rooty()
                w, h = root.winfo_width(), root.winfo_height()
                ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(shot)
                print("saved", shot)
            except Exception as e:
                print("截图失败:", e)
            root.destroy()

        root.after(4200, _grab)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
