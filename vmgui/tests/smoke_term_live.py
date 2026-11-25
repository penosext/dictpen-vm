"""T1 live：真机 p5 上的终端核心验证（不被 unittest discover 收集）。

没有 VM 时打印原因并退出 0。
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from vmgui.console.term_defaults import default_ssh_params
from vmgui.term import SshPtySession, TerminalModel


def port_open(port=2222):
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=1)
        s.close()
        return True
    except OSError:
        return False


def main() -> int:
    if not port_open():
        print("VM 未运行（127.0.0.1:2222 未开放），跳过 live 验证。")
        return 0

    raw = []
    closed = []

    params = default_ssh_params()
    session = SshPtySession(params["port"], params["keys"],
                            on_close=closed.append)
    model = TerminalModel(80, 24, on_input=session.write)

    def on_data(data):
        raw.append(data)
        model.feed(data)

    session.on_data = on_data

    def pump(seconds):
        end = time.time() + seconds
        while time.time() < end:
            time.sleep(0.05)

    def wait_for(text, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if text in "".join(c.text for row in model.snapshot() for c in row):
                return True
            time.sleep(0.05)
        return False

    try:
        session.start(80, 24)
    except Exception as exc:
        print("连接失败：", exc)
        return 1
    pump(1.0)
    session.write(b"echo TERM=$TERM; stty size; tty\n")
    pump(1.5)
    text = "".join(c.text for row in model.snapshot() for c in row)
    checks = {
        "TERM=xterm-256color": "xterm-256color" in text,
        "stty 24 80": "24 80" in text,
        "pty": "/dev/pts/" in text,
    }

    session.write(b"vi /etc/hostname\n")
    pump(2.0)
    checks["vi 进入备用屏"] = model.in_alt_screen
    checks["vi 读到主机名"] = "Almond-3566" in "".join(
        c.text for row in model.snapshot() for c in row)
    session.write(b":q!\n")
    pump(1.0)
    checks["vi 退出备用屏"] = not model.in_alt_screen

    session.write(b"top\n")
    pump(2.0)
    session.resize(120, 40)
    model.resize(120, 40)
    pump(6.0)
    checks["top 重绘到 40 行"] = any(
        c.text.strip() for c in model.line(39))
    session.write(b"q")
    pump(1.0)
    session.write(b"stty size\n")
    pump(1.0)
    checks["resize 到 40 120"] = "40 120" in "".join(
        c.text for row in model.snapshot() for c in row)

    session.close()
    pump(0.5)
    checks["on_close 触发"] = bool(closed)
    checks["读线程已退出"] = session._reader is not None and not session._reader.is_alive()

    p = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "dpctl.py"),
                        "sh", "-c", "ps | grep -- -sh"],
                       capture_output=True, text=True, timeout=30, cwd=ROOT)
    leftover = [ln for ln in p.stdout.splitlines()
                if ln.split() and ln.split()[-1] == "-sh"
                and "sh -c" not in ln and "grep" not in ln]
    checks["无遗留 -sh"] = not leftover

    for name, ok in checks.items():
        print(("PASS " if ok else "FAIL ") + name)
    print("leftover:", leftover)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
