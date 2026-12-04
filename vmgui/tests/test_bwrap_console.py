"""控制台两条小程序路径和 bwrap 首页的路由回归，无需固件。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog

from vmgui.config import Config
from vmgui.console import harness, texts as T
from vmgui.console.bwrap_view import BwrapView
from vmgui.console.window import ConsoleWindow
from vmgui.core.session import Session
from bwrap_launch import amr_failure_detail


class TestBwrapFailureDetail(unittest.TestCase):
    def test_guest_error_before_shutdown_is_visible(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "session.log"
            log.write_text("AMR: install ok\nTraceback (most recent call last):\n"
                           "RuntimeError: no firmware frame in 90 seconds\n"
                           + "Stopping service\n" * 100 + "Power down\n", encoding="utf-8")
            detail = amr_failure_detail(log)
        self.assertIn("RuntimeError: no firmware frame in 90 seconds", detail)
        self.assertNotIn("Power down", detail)


class TestBwrapConsole(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        cfg = Config.load(profiles=[], user_path=os.devnull)
        self.enterContext(patch.object(ConsoleWindow, "_kick_probe"))
        self.win = ConsoleWindow(cfg, Session(cfg), "s6pro")
        self.addCleanup(self.win.close)
        self.enterContext(patch.object(harness, "bwrap_pack_names", return_value=["s6pro"]))

    def test_homepage_has_no_amr_and_returns_to_console(self):
        with patch.object(BwrapView, "start"), patch.object(QInputDialog, "getItem",
                return_value=("s6pro", True)), patch.object(QFileDialog, "getOpenFileName") as picker:
            self.win.act_bwrap.trigger()
        view = self.win._bwrap_view
        picker.assert_not_called()
        self.assertEqual(view.argv[-5:], ["up", "--mode", "bwrap", "--pack", "s6pro"])
        self.assertIs(self.win.pages.currentWidget(), view)
        view.finished.emit(0, "")
        self.assertEqual(self.win.pages.currentIndex(), 0)

    def test_reuse_uses_existing_canvas_for_second_package(self):
        picks = [(T.DLG_MINIAPP_REUSE_LABEL, True), ("s6pro", True)]
        with patch.object(BwrapView, "start"), patch.object(QInputDialog, "getItem", side_effect=picks), \
             patch.object(QFileDialog, "getOpenFileName", return_value=("/first.amr", "")):
            self.win.act_miniapp.trigger()
        view = self.win._bwrap_view
        self.assertIn("--reuse", view.argv)
        self.assertFalse(view.open_button.isEnabled())
        with patch.object(QFileDialog, "getOpenFileName", return_value=("/second app.amr", "")), \
             patch.object(view.process, "write") as write:
            view._open_amr()
        write.assert_called_once_with(b'open "/second app.amr"\n')
        self.assertIs(self.win.pages.currentWidget(), view)
        view.finished.emit(0, "")

    def test_toolbar_opens_reusable_session_directly(self):
        with patch.object(BwrapView, "start"), patch.object(QInputDialog, "getItem",
                return_value=("s6pro", True)) as picker, patch.object(QFileDialog, "getOpenFileName",
                return_value=("/first.amr", "")):
            self.win.act_miniapp_reuse.trigger()
        picker.assert_called_once()
        view = self.win._bwrap_view
        self.assertIn("--reuse", view.argv)
        self.assertIn("/first.amr", view.argv)
        self.assertIs(self.win.pages.currentWidget(), view)
        view.finished.emit(0, "")

    def test_external_directory_keeps_linux_command(self):
        picks = [(T.DLG_MINIAPP_EXTERNAL_LABEL, True), ("s6pro", True)]
        with patch.object(sys, "platform", "linux"), patch.object(QInputDialog, "getItem", side_effect=picks), \
             patch.object(harness, "miniapp_pack_names", return_value=["s6pro"]), \
             patch.object(harness, "miniapp_runtime_dir", return_value=""), \
             patch.object(QFileDialog, "getExistingDirectory", return_value="/local/runtime"), \
             patch.object(QFileDialog, "getOpenFileName", return_value=("/local/my app.amr", "")), \
             patch("vmgui.console.window.threading.Thread") as worker:
            self.win.act_miniapp.trigger()
        self.assertEqual(worker.call_args.kwargs["args"], (["up", "--mode", "miniapp",
                         "--pack", "s6pro", "--runtime-dir", "/local/runtime",
                         "--amr", "/local/my app.amr"],))
        worker.return_value.start.assert_called_once()
        self.assertIsNone(self.win._bwrap_view)

    def test_close_before_first_frame(self):
        # 子进程等待输入管道 EOF，验证刚点启动就关窗也会等到启动器退出。
        argv = [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"]
        with patch.object(harness, "bwrap_console_argv", return_value=argv), \
             patch.object(QInputDialog, "getItem", return_value=("s6pro", True)):
            self.win.show()
            self.win.act_bwrap.trigger()
            finished = QSignalSpy(self.win._bwrap_view.finished)
            self.win.close()
        self.assertTrue(finished.count() or finished.wait(5000))
        self.assertFalse(self.win.isVisible())
        self.assertIsNone(self.win._bwrap_view)
