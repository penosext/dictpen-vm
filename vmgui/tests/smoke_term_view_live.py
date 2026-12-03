"""T-f p5 live：真实 SSH + TerminalView（offscreen 事件循环，便于自动化）。

  python vmgui/tests/smoke_term_view_live.py
"""
from __future__ import annotations

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from vmgui.console.term_defaults import default_ssh_params
from vmgui.console.term_view import TerminalView
from vmgui.term import SshPtySession
from vmgui.term.selection import Pos, Selection, word_span


def main() -> int:
    app = QApplication([])
    params = default_ssh_params()
    session = SshPtySession(params["port"], params["keys"])
    view = TerminalView()
    view.attach_session(session)
    view.resize(1060, 340)
    view.show()
    ready, errors = threading.Event(), []
    session.start_async(80, 24, ready.set, errors.append)
    end = time.time() + 30
    while not ready.is_set() and time.time() < end and not errors:
        app.processEvents()
        time.sleep(0.02)
    if errors or not ready.is_set():
        print("连接失败：", errors)
        return 1

    def pump(sec):
        end = time.time() + sec
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    def text():
        rows = view._visible_rows()
        return "\n".join("".join(c.text for c in row) for _, row in rows)

    def wait_for(needle, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            pump(0.05)
            if needle in text():
                return True
        return False

    def key(key, mods=(), chars=""):
        flags = Qt.NoModifier
        if "ctrl" in mods:
            flags |= Qt.ControlModifier
        if "shift" in mods:
            flags |= Qt.ShiftModifier
        view.keyPressEvent(QKeyEvent(QEvent.KeyPress, key, flags, chars))

    checks = {}
    pump(1.0)
    session.write(b"echo READY_T2\n")
    checks["ready"] = wait_for("READY_T2")

    session.write(b"cd /et")
    pump(0.5)
    key(Qt.Key_Tab, (), "\t")
    pump(0.8)
    checks["tab 补全"] = "/etc/" in text() or "/etc" in text()
    session.write(b"\x03cd ~\n")
    pump(0.5)

    session.write(b"echo HIST_T2\n")
    checks["history 第一次"] = wait_for("HIST_T2")
    pump(0.5)
    key(Qt.Key_Up, (), "")
    pump(0.3)
    key(Qt.Key_Return, (), "\r")
    pump(1.0)
    checks["history 上下键"] = text().count("HIST_T2") >= 2

    session.write(b"top\n")
    pump(2.5)
    checks["top 进入"] = "top" in text() or "Mem" in text()
    session.resize(100, 30)
    view.model.resize(100, 30)
    pump(3.0)
    checks["top 缩放"] = view.model.cols == 100
    session.write(b"q")
    pump(1.0)

    session.write(b"vi /etc/hostname\n")
    pump(2.0)
    checks["vi 进入备用屏"] = view.model.in_alt_screen
    view.model.resize(90, 28)
    session.resize(90, 28)
    pump(1.0)
    session.write(b":q!\n")
    pump(1.0)
    checks["vi 退出备用屏"] = not view.model.in_alt_screen

    session.write(b"cat\n")
    pump(0.5)
    session.write(b"hello-t2\n")
    pump(0.5)
    key(Qt.Key_C, ("ctrl",), "\x03")
    pump(0.5)
    session.write(b"echo AFTER_CAT\n")
    checks["cat Ctrl+C"] = wait_for("AFTER_CAT")

    session.write(b"echo COPYME_T2\n")
    checks["copy 源文本"] = wait_for("COPYME_T2")
    pump(0.5)
    line = None
    for y, row in enumerate(view._rows_cache):
        s = "".join(c.text for c in row)
        if "COPYME_T2" in s:
            line = view._frame.scrollback_total + y
            row_text = s
            break
    if line is not None:
        col = row_text.index("COPYME_T2")
        view._selection = Selection(Pos(line, col),
                                    Pos(line, col + len("COPYME_T2") - 1))
        view._copy(clear=False)
    checks["复制"] = "COPYME_T2" in QApplication.clipboard().text()

    QApplication.clipboard().setText("PASTED_T2")
    session.write(b"cat\n")
    pump(0.5)
    key(Qt.Key_V, ("ctrl",), "\x16")
    pump(0.8)
    checks["粘贴"] = "PASTED_T2" in text()
    session.write(b"\n")
    pump(0.3)
    key(Qt.Key_C, ("ctrl",), "\x03")
    pump(0.5)

    QApplication.clipboard().setText("ML1\nML2\n")
    session.write(b"cat\n")
    pump(0.5)
    key(Qt.Key_V, ("ctrl",), "\x16")
    pump(0.8)
    checks["多行粘贴"] = "ML1" in text() and "ML2" in text()
    key(Qt.Key_C, ("ctrl",), "\x03")
    pump(0.5)

    session.write(b"seq 1 120\n")
    pump(1.5)
    length = view._frame.scrollback_len
    view._viewport = view._viewport.scroll(20, length)
    before = view._viewport.top_absolute()
    session.write(b"echo NEW_WHILE_SCROLL\n")
    pump(1.0)
    after = view._viewport.top_absolute()
    checks["回滚锚点"] = abs(after - before) <= 1
    view.scroll_to_bottom()
    checks["回到底部"] = view._viewport.following

    view.close()
    pump(0.5)
    checks["关闭会话"] = session._closed
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "dpctl.py"),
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
