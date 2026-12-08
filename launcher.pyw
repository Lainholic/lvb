# -*- coding: utf-8 -*-
"""바탕화면에서 더블클릭: 한글 문장 입력 -> make_video.py 를 창 없이 돌리고 진행 상황을 보여줌."""
import os, queue, subprocess, sys, threading, tkinter as tk
from tkinter import scrolledtext
from pathlib import Path

BASE = Path(__file__).resolve().parent
PY = Path(sys.executable).with_name("python.exe")
q = queue.Queue()
state = {"out": None, "running": False}


def run(text):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    p = subprocess.Popen([str(PY), "-u", str(BASE / "make_video.py"), text], cwd=str(BASE),
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                         creationflags=0x08000000, text=True, encoding="utf-8", errors="replace")
    for line in p.stdout:
        q.put(line)
    q.put(("done", p.wait()))


def start():
    text = entry.get().strip()
    if not text or state["running"]:
        return
    state["running"] = True
    btn.config(state="disabled")
    log.insert("end", f"시작: {text}\n")
    threading.Thread(target=run, args=(text,), daemon=True).start()


def pump():
    try:
        while True:
            item = q.get_nowait()
            if isinstance(item, tuple):
                state["running"] = False
                btn.config(state="normal")
                log.insert("end", "\n끝났어요.\n" if item[1] == 0 else "\n실패했어요. 위 내용을 확인해 주세요.\n")
                if state["out"]:
                    open_btn.config(state="normal")
            else:
                if item.startswith("OUTPUT_DIR="):
                    state["out"] = item.split("=", 1)[1].strip()
                else:
                    log.insert("end", item)
                log.see("end")
    except queue.Empty:
        pass
    root.after(300, pump)


root = tk.Tk()
root.title("한글로 영상 만들기")
root.geometry("640x420")
tk.Label(root, text="만들고 싶은 장면을 한글로 적어 주세요 (예: 고양이가 구르면서 장난치는 영상을 만들어줘)").pack(anchor="w", padx=8, pady=(8, 2))
entry = tk.Entry(root, font=("Malgun Gothic", 11))
entry.pack(fill="x", padx=8)
entry.bind("<Return>", lambda e: start())
row = tk.Frame(root); row.pack(fill="x", padx=8, pady=6)
btn = tk.Button(row, text="만들기", command=start, width=12); btn.pack(side="left")
open_btn = tk.Button(row, text="결과 폴더 열기", state="disabled",
                     command=lambda: os.startfile(state["out"]) if state["out"] else None)
open_btn.pack(side="left", padx=6)
log = scrolledtext.ScrolledText(root, font=("Malgun Gothic", 9)); log.pack(fill="both", expand=True, padx=8, pady=(0, 8))
log.insert("end", "그림 1장 약 1분 + 영상 약 10~15분 걸려요. 이 창은 닫지 마세요.\n\n")
entry.focus_set()
root.after(300, pump)
root.mainloop()
