"""T2.5 D：演示窗口的 cells、线程回调与关闭收摊。"""
import os
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThread, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from vmgui.console import term_demo as TD
from vmgui.console.term_demo import DemoWindow
from vmgui.console.term_view import TerminalView

APP = QApplication.instance() or QApplication([])


class DummyView:
    def __init__(self):
        self.called = False

    def shutdown(self):
        self.called = True


class TestDemoWindow(unittest.TestCase):
    def test_cells_property(self):
        v = TerminalView()
        self.assertEqual(v.cells, v._cells)
        v.close()

    def test_ready_signal_queues_to_gui_thread(self):
        win = DemoWindow()
        seen = []

        def slot():
            seen.append(QThread.currentThread())

        win.ready.connect(slot, Qt.QueuedConnection)
        t = threading.Thread(target=win.ready.emit)
        t.start()
        t.join()
        QTest.qWait(50)
        self.assertEqual(seen, [QApplication.instance().thread()])

    def test_close_calls_shutdown(self):
        win = DemoWindow()
        view = DummyView()
        win.view = view
        win.close()
        self.assertTrue(view.called)


class TestSshTitle(unittest.TestCase):
    """U4c F2：标题用 harness 当前固件包，不写死 p5。"""

    def test_title_follows_current_pack(self):
        with mock.patch.object(TD, "current_pack", return_value="x5pro"):
            self.assertEqual(TD.ssh_title(), "终端演示 — x5pro")

    def test_title_falls_back_when_no_pack(self):
        with mock.patch.object(TD, "current_pack", return_value=""):
            self.assertEqual(TD.ssh_title(), "终端演示 — 固件包")


if __name__ == "__main__":
    unittest.main()
