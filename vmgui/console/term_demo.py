"""独立终端演示窗口（不接入 window.py）。

用法：
  python -m vmgui.console.term_demo --fake vi
  python -m vmgui.console.term_demo --ssh
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QApplication, QMainWindow

from vmgui.console import theme
from vmgui.console.term_defaults import default_ssh_params
from vmgui.console.term_view import TerminalView
from vmgui.term import FakeSession, SshPtySession

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "vmgui" / "tests" / "fixtures" / "term"


class DemoWindow(QMainWindow):
    """建连回调来自工作线程，必须经排队信号回到 GUI 线程。"""

    ready = Signal()
    failed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.view = None

    def closeEvent(self, event) -> None:
        if self.view is not None:
            self.view.shutdown()
        super().closeEvent(event)


def current_pack() -> str:
    """终端演示连的是 harness 当前的固件包；标题跟着它，不写死 p5。"""
    from vmgui.console import harness

    return harness.current_pack() or ""


def ssh_title() -> str:
    return f"终端演示 — {current_pack() or '固件包'}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", nargs="?", const="vi",
                    choices=("vi", "top", "htop", "less", "watch"),
                    help="重放夹具，默认 vi")
    ap.add_argument("--ssh", action="store_true", help="连接正在运行的 p5")
    args = ap.parse_args(argv)
    if not args.fake and not args.ssh:
        args.fake = "vi"

    app = QApplication(sys.argv[:1])
    theme.apply(app)
    win = DemoWindow()
    view = TerminalView(win)
    win.view = view
    win.setCentralWidget(view)
    win.resize(1000, 620)
    win.setWindowTitle("终端核心演示")

    if args.fake:
        raw = (FIX / f"{args.fake}.raw").read_bytes()
        session = FakeSession()
        view.attach_session(session)
        session.push(raw)
        win.setWindowTitle(f"终端演示 — {args.fake}")
        win.show()
        return app.exec()

    params = default_ssh_params()
    session = SshPtySession(params["port"], params["keys"])
    view.attach_session(session)

    def on_ready():
        win.ready.emit()

    def on_error(exc):
        win.failed.emit(str(exc))

    def gui_ready():
        win.setWindowTitle(ssh_title())

    def gui_failed(reason):
        win.setWindowTitle(f"连接失败：{reason}")
        print("连接失败：", reason)

    win.ready.connect(gui_ready, Qt.QueuedConnection)
    win.failed.connect(gui_failed, Qt.QueuedConnection)

    # D1：窗口显示并处理一次 resizeEvent 后，按视图当前格子建连。
    win.show()
    app.processEvents()
    if view._pending_grid is not None:
        view._apply_size()
    session.start_async(*view.cells, on_ready, on_error)
    return app.exec()
