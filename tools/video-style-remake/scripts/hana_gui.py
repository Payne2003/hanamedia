r"""Giao diện độc lập (Tkinter) chọn 5 đầu vào (Video mẫu, Dự án Hana, Thư mục clip, Thoại, Nhạc)
rồi tạo `Kịch bản\<dự án>\hana_job.json` và gọi Claude Code.

Dùng trên Windows PowerShell:
  $env:PYTHONUTF8=1
  python tools\video-style-remake\scripts\hana_gui.py
"""
from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "runner" / "style_remake.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from runner.style_remake import launch_claude_code_remake, setup_hana_job  # noqa: E402


def main() -> None:
    root = tk.Tk()
    root.title("HanaMedia × video-style-remake — Chọn 5 đầu vào")
    root.geometry("760x420")

    default_work = r"D:\Edit" if (sys.platform == "win32" and Path("D:/").exists()) else str(Path.home() / "HanaEdit")
    vars_map = {
        "sample": tk.StringVar(),
        "hana": tk.StringVar(),
        "clips": tk.StringVar(),
        "voice": tk.StringVar(),
        "music": tk.StringVar(),
        "root": tk.StringVar(value=default_work),
    }
    labels = [
        ("sample", "1. Video mẫu (.mp4) *", True),
        ("hana", "2. Thư mục dự án Hana (output\\<dự án>) *", False),
        ("clips", "3. Thư mục clip Studio (.mp4)", False),
        ("voice", "4. Thư mục lời thoại (tùy chọn)", False),
        ("music", "5. Thư mục nhạc thương mại (tùy chọn)", False),
        ("root", "Thư mục làm việc (Kịch bản / Final)", False),
    ]

    frm = tk.Frame(root, padx=14, pady=12)
    frm.pack(fill=tk.BOTH, expand=True)

    for idx, (key, title, is_file) in enumerate(labels):
        tk.Label(frm, text=title, anchor="w").grid(row=idx, column=0, sticky="w", pady=4)
        tk.Entry(frm, textvariable=vars_map[key], width=54).grid(row=idx, column=1, sticky="ew", padx=6, pady=4)

        def _browse(k=key, f=is_file):
            p = (filedialog.askopenfilename(filetypes=[("Video", "*.mp4 *.mov *.mkv *.webm"), ("All", "*.*")])
                 if f else filedialog.askdirectory())
            if p:
                vars_map[k].set(p)

        tk.Button(frm, text="Chọn file" if is_file else "Chọn thư mục", command=_browse, width=14).grid(row=idx, column=2, pady=4)

    frm.columnconfigure(1, weight=1)
    status = tk.Text(frm, height=7, wrap="word")
    status.grid(row=len(labels) + 1, column=0, columnspan=3, sticky="nsew", pady=(8, 4))
    frm.rowconfigure(len(labels) + 1, weight=1)

    state = {"project": "", "work_root": default_work}

    def _run_setup():
        try:
            res = setup_hana_job(
                sample=vars_map["sample"].get().strip(),
                hana_dir=vars_map["hana"].get().strip(),
                clips_dir=vars_map["clips"].get().strip() or None,
                voice_dir=vars_map["voice"].get().strip() or None,
                music_dir=vars_map["music"].get().strip() or None,
                work_root=vars_map["root"].get().strip() or default_work,
            )
            state["project"] = res["project"]
            state["work_root"] = res["work_root"]
            status.delete("1.0", tk.END)
            status.insert(
                tk.END,
                f"Đã ghi: {res['job_path']}\n"
                f"Khớp clip: {res['matched_scenes']}/{res['total_scenes']}"
                + (f" (THIẾU: {res['missing_scenes']})" if res["missing_scenes"] else "")
                + f"\nCâu lệnh Claude Code:\n{res['claude_prompt']}\n",
            )
        except Exception as err:
            messagebox.showerror("Lỗi tạo hana_job.json", str(err))

    def _run_claude():
        if not state["project"]:
            _run_setup()
        if not state["project"]:
            return
        res = launch_claude_code_remake(state["work_root"], state["project"])
        root.clipboard_clear()
        root.clipboard_append(res["prompt"])
        msg = "Đã mở Claude Code!" if res["opened"] else (res["note"] or "Đã sao chép câu lệnh vào clipboard.")
        messagebox.showinfo("Claude Code", msg)

    btn_row = tk.Frame(frm)
    btn_row.grid(row=len(labels), column=0, columnspan=3, sticky="w", pady=(8, 4))
    tk.Button(btn_row, text="1. Tạo hana_job.json", command=_run_setup, width=22).pack(side=tk.LEFT, padx=(0, 8))
    tk.Button(btn_row, text="2. Gọi Claude Code", command=_run_claude, width=22).pack(side=tk.LEFT)

    root.mainloop()


if __name__ == "__main__":
    main()
