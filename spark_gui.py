# -*- coding: utf-8 -*-
"""续火花助手 —— 图形界面

三件事：今天有没有续上、一键补发、扫码后扫描好友并勾选续火花对象。
真正的发送/扫描由同目录的 spark_auto.py 完成（Playwright + Edge）。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import queue
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk

APP_TITLE = "续火花助手"
CREATE_NO_WINDOW = 0x08000000


# ---------- 定位脚本与解释器 ----------

def app_root() -> Path:
    env = os.environ.get("SPARK_ROOT")
    if env and (Path(env) / "spark_auto.py").exists():
        return Path(env)
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) \
        else Path(__file__).resolve().parent
    for cand in (base, base.parent, Path(__file__).resolve().parent):
        if (cand / "spark_auto.py").exists():
            return cand
    return base


def python_exe() -> str:
    """找 python.exe：先看目录里的 python-path.txt，再按常见安装位置找。"""
    override = ROOT / "python-path.txt"
    if override.exists():
        try:
            t = override.read_text(encoding="utf-8-sig", errors="ignore").strip().strip('"')
            if t and Path(t).exists():
                return t
        except Exception:
            pass
    cands = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cands.append(Path(local) / "Programs" / "Python" / "Python312" / "python.exe")
    cands += [Path(r"C:\Python312\python.exe"), Path(r"C:\Python311\python.exe")]
    for c in cands:
        if c.exists():
            return str(c)
    # 脚本可能是从别的账号拷来的，扫一遍本机所有用户的 Python
    try:
        for p in sorted(Path(r"C:\Users").glob("*/AppData/Local/Programs/Python/Python31*/python.exe"),
                        reverse=True):
            if p.exists():
                return str(p)
    except Exception:
        pass
    for name in ("python.exe", "py.exe"):
        w = shutil.which(name)
        if w:
            return w
    return "python"


ROOT = app_root()
SCRIPT = ROOT / "spark_auto.py"
TARGETS_FILE = ROOT / "targets.json"
PY = python_exe()
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", SPARK_ROOT=str(ROOT))


def run_capture(args: list[str], timeout: int = 60) -> str:
    p = subprocess.run(
        [PY, str(SCRIPT)] + args,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=ENV, cwd=str(ROOT), timeout=timeout, creationflags=CREATE_NO_WINDOW,
    )
    return (p.stdout or "") + (p.stderr or "")


def first_json(text: str) -> dict | None:
    for line in reversed([l.strip() for l in text.splitlines() if l.strip()]):
        if line.startswith("{"):
            try:
                return json.loads(line)
            except Exception:
                continue
    return None


def read_targets() -> list[str]:
    try:
        data = json.loads(TARGETS_FILE.read_text(encoding="utf-8-sig"))
        return [str(x) for x in data if str(x).strip()]
    except Exception:
        return []


def write_targets(names: list[str]) -> None:
    TARGETS_FILE.write_text(json.dumps(names, ensure_ascii=False, indent=2), encoding="utf-8")


def fetch_status() -> dict:
    st = first_json(run_capture(["statusjson"]))
    if not st:
        raise RuntimeError("状态输出解析失败")
    return st


# ---------- 选对象对话框 ----------

class SelectDialog(tk.Toplevel):
    def __init__(self, app: "App", data: dict):
        super().__init__(app.root)
        self.app = app
        self.title("选择续火花对象")
        self.geometry("520x620")
        self.transient(app.root)
        self.grab_set()

        friends = data.get("friends", [])
        groups = data.get("groups", [])
        scanned = {f["name"] for f in friends}
        current = read_targets()

        head = ttk.Frame(self, padding=(14, 12, 14, 8))
        head.pack(fill="x")
        ttk.Label(head, text=f"扫描到好友 {len(friends)} 个（群聊 {len(groups)} 个已自动忽略）",
                  font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
        ttk.Label(head, text="勾选后保存，即为自动续火花对象（定时任务同此名单）",
                  foreground="#777777").pack(anchor="w")

        body = ttk.Frame(self, padding=(10, 0, 6, 0))
        body.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(body, highlightthickness=0)
        bar = ttk.Scrollbar(body, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self.inner.bind("<Configure>",
                        lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

        self.vars: list[tuple[str, tk.BooleanVar]] = []
        for f in friends:
            self._add_row(f["name"], f.get("sub", ""), f["name"] in current)
        missing = [t for t in current if t not in scanned]
        if missing:
            ttk.Separator(self.inner, orient="horizontal").pack(fill="x", pady=6)
            ttk.Label(self.inner, text="以下对象这次没扫到（仍保留勾选）",
                      foreground="#c0392b").pack(anchor="w", padx=6)
            for name in missing:
                self._add_row(name, "列表中未出现", True)

        foot = ttk.Frame(self, padding=12)
        foot.pack(fill="x")
        ttk.Button(foot, text="全选", command=lambda: self._set_all(True)).pack(side="left")
        ttk.Button(foot, text="清空", command=lambda: self._set_all(False)).pack(side="left", padx=6)
        ttk.Button(foot, text="取消", command=self.destroy).pack(side="right")
        ttk.Button(foot, text="保存", command=self.save).pack(side="right", padx=(0, 6))

    def _wheel(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120), "units")

    def _add_row(self, name: str, sub: str, checked: bool):
        row = ttk.Frame(self.inner)
        row.pack(fill="x", padx=6, pady=2)
        var = tk.BooleanVar(value=checked)
        ttk.Checkbutton(row, text=name, variable=var).pack(anchor="w")
        if sub:
            ttk.Label(row, text="    " + sub[:60], foreground="#888888",
                      font=("Microsoft YaHei UI", 8)).pack(anchor="w")
        self.vars.append((name, var))

    def _set_all(self, value: bool):
        for _n, v in self.vars:
            v.set(value)

    def save(self):
        names = [n for n, v in self.vars if v.get()]
        if not names:
            messagebox.showwarning(APP_TITLE, "至少勾选一个对象。", parent=self)
            return
        write_targets(names)
        self.destroy()
        self.app.refresh()
        messagebox.showinfo(APP_TITLE, "已保存，续火花对象：\n" + "、".join(names))


# ---------- 主界面 ----------

class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.q: "queue.Queue[str]" = queue.Queue()
        self.busy = False
        self.last_job = ""

        root.title(APP_TITLE)
        root.geometry("640x640")
        root.minsize(560, 560)

        try:
            ttk.Style().theme_use("vista")
        except Exception:
            pass

        wrap = ttk.Frame(root, padding=14)
        wrap.pack(fill="both", expand=True)

        self.banner = tk.Label(wrap, text="读取中…", font=("Microsoft YaHei UI", 20, "bold"),
                               fg="#666666", anchor="w")
        self.banner.pack(fill="x")
        self.sub = tk.Label(wrap, text="", font=("Microsoft YaHei UI", 9),
                            fg="#777777", anchor="w")
        self.sub.pack(fill="x", pady=(2, 10))

        self.targets_box = ttk.LabelFrame(wrap, text=" 续火花对象 ", padding=10)
        self.targets_box.pack(fill="x")
        self.target_rows: list[tk.Widget] = []

        self.meta = tk.Label(wrap, text="", font=("Microsoft YaHei UI", 9), fg="#555555",
                             anchor="w", justify="left")
        self.meta.pack(fill="x", pady=(8, 10))

        btns = ttk.Frame(wrap)
        btns.pack(fill="x")
        self.btn_run = ttk.Button(btns, text="一键续火花", command=lambda: self.start_job("run"))
        self.btn_run.pack(side="left")
        self.btn_all = ttk.Button(btns, text="全部重发", command=lambda: self.start_job("sendall"))
        self.btn_all.pack(side="left", padx=(8, 0))
        self.btn_scan = ttk.Button(btns, text="扫描好友并勾选",
                                   command=lambda: self.start_job("friendsjson"))
        self.btn_scan.pack(side="left", padx=(8, 0))
        self.btn_refresh = ttk.Button(btns, text="刷新", command=self.refresh)
        self.btn_refresh.pack(side="left", padx=(8, 0))

        btns2 = ttk.Frame(wrap)
        btns2.pack(fill="x", pady=(8, 10))
        self.btn_login = ttk.Button(btns2, text="扫码登录（登录后自动扫描）",
                                    command=lambda: self.start_job("login"))
        self.btn_login.pack(side="left")
        self.btn_log = ttk.Button(btns2, text="打开日志", command=self.open_logs)
        self.btn_log.pack(side="right")

        self.log = scrolledtext.ScrolledText(wrap, height=13, font=("Consolas", 9),
                                             state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True)

        self.friends_data: dict | None = None

        root.after(120, self.refresh)
        root.after(150, self.pump)

    # ---- 状态渲染 ----

    def refresh(self):
        try:
            self.render(fetch_status())
        except Exception as e:
            self.banner.config(text="状态读取失败", fg="#c0392b")
            self.sub.config(text=str(e)[:200])

    def render(self, st: dict):
        done, total = st.get("doneCount", 0), st.get("total", 0)
        if total == 0:
            self.banner.config(text="还没有续火花对象", fg="#e08b00")
        elif done >= total:
            self.banner.config(text=f"今天已续 {done}/{total}  ✓", fg="#1e8e3e")
        elif done:
            self.banner.config(text=f"今天只续了 {done}/{total}", fg="#e08b00")
        else:
            self.banner.config(text=f"今天还没续  0/{total}", fg="#c0392b")
        self.sub.config(text=f"现在 {st.get('now','')}    上次执行 {st.get('lastRun') or '—'}")

        for w in self.target_rows:
            w.destroy()
        self.target_rows.clear()
        targets = st.get("targets", [])
        if not targets:
            lab = tk.Label(self.targets_box, text="还没有对象，点「扫描好友并勾选」添加",
                           font=("Microsoft YaHei UI", 10), fg="#c0392b", anchor="w")
            lab.pack(fill="x")
            self.target_rows.append(lab)
        for t in targets:
            if t.get("done"):
                text, color = f"✔  {t['name']}    已发 {t.get('sentAt','')}", "#1e8e3e"
            else:
                text, color = f"✖  {t['name']}    今天未发", "#c0392b"
            lab = tk.Label(self.targets_box, text=text, font=("Microsoft YaHei UI", 11),
                           fg=color, anchor="w")
            lab.pack(fill="x", pady=1)
            self.target_rows.append(lab)

        sched = " / ".join(st.get("schedule") or []) or "—"
        login = "正常" if st.get("sessionExists") and st.get("cookies") else "需要重新登录"
        self.meta.config(text=f"计划时刻：{sched}    登录态：{login}    浏览器：Edge")

    def set_log(self, text: str):
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.config(state="disabled")

    def append_log(self, line: str):
        self.log.config(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.config(state="disabled")

    # ---- 后台任务 ----

    def start_job(self, cmd: str, ask: bool = True):
        if self.busy:
            return
        labels = {"run": "一键续火花", "sendall": "全部重发",
                  "login": "扫码登录", "friendsjson": "扫描好友"}
        if cmd in ("run", "sendall") and not read_targets():
            messagebox.showwarning(APP_TITLE, "还没有续火花对象。\n先点「扫描好友并勾选」选人保存。")
            return
        if ask:
            tip = {"login": "会弹出 Edge 让你扫码登录。",
                   "friendsjson": "会打开抖音会话列表逐个读取好友（约 1 分钟）。",
                   "run": "会给今天还没续的对象发送「续火花」表情。",
                   "sendall": "会给所有对象再发一次「续火花」表情。"}.get(cmd, "")
            if not messagebox.askokcancel(APP_TITLE, f"要执行「{labels.get(cmd, cmd)}」吗？\n{tip}"):
                return
        self.busy = True
        self.last_job = cmd
        self.set_buttons(False)
        self.append_log(f"\n===== 开始：{labels.get(cmd, cmd)} =====")
        threading.Thread(target=self.worker, args=(cmd,), daemon=True).start()

    def set_buttons(self, enabled: bool):
        state = "normal" if enabled else "disabled"
        for b in (self.btn_run, self.btn_all, self.btn_scan, self.btn_refresh, self.btn_login):
            b.config(state=state)

    def worker(self, cmd: str):
        buf: list[str] = []
        try:
            p = subprocess.Popen(
                [PY, str(SCRIPT), cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", env=ENV, cwd=str(ROOT),
                creationflags=CREATE_NO_WINDOW,
            )
            assert p.stdout is not None
            for line in p.stdout:
                line = line.rstrip("\n")
                buf.append(line)
                if not line.strip().startswith("{"):
                    self.q.put(line)
            p.wait()
            if cmd == "friendsjson":
                data = first_json("\n".join(buf))
                if data:
                    self.q.put("__FRIENDS__" + json.dumps(data, ensure_ascii=False))
            self.q.put(f"__DONE__{p.returncode}")
        except Exception as e:
            self.q.put(f"__ERR__{e}")

    def pump(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if msg.startswith("__DONE__"):
                    code = msg[len("__DONE__"):]
                    self.append_log(f"===== 结束（退出码 {code}） =====")
                    self.busy = False
                    self.set_buttons(True)
                    if self.last_job == "login" and code == "0":
                        self.append_log("登录完成，开始扫描好友…")
                        self.root.after(3000, lambda: self.start_job("friendsjson", ask=False))
                    else:
                        self.refresh()
                elif msg.startswith("__FRIENDS__"):
                    self.on_friends(json.loads(msg[len("__FRIENDS__"):]))
                elif msg.startswith("__ERR__"):
                    self.append_log("启动失败：" + msg[len("__ERR__"):])
                    self.busy = False
                    self.set_buttons(True)
                else:
                    self.append_log(msg)
        except queue.Empty:
            pass
        self.root.after(150, self.pump)

    def on_friends(self, data: dict):
        self.refresh()
        if data.get("error"):
            self.append_log("扫描失败：" + str(data["error"]))
            messagebox.showerror(APP_TITLE, data["error"])
            return
        SelectDialog(self, data)

    def open_logs(self):
        target = ROOT / "logs"
        try:
            os.startfile(str(target if target.exists() else ROOT))
        except Exception as e:
            messagebox.showerror(APP_TITLE, f"打不开：{e}")


def main():
    if "--selftest" in sys.argv:
        out = {"status": fetch_status(), "targets": read_targets(),
               "python": PY, "root": str(ROOT)}
        Path(ROOT / "gui-selftest.json").write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print("selftest ok")
        return 0
    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
