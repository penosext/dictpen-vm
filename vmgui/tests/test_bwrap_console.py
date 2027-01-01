"""控制台两条小程序路径和 bwrap 首页的路由回归，无需固件。

M1 起 bwrap 入口是「启动 ▾」菜单项（不是工具条按钮）；窗口测试统一走
`window_base`：`autostart=False` 由基类注入，模态框统一从 `self.dialogs()` 换桩。
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, Signal  # noqa: E402
from PySide6.QtTest import QSignalSpy, QTest  # noqa: E402
from PySide6.QtWidgets import QLabel, QWidget  # noqa: E402

from vmgui.console import harness, texts as T  # noqa: E402
from vmgui.console import window as W  # noqa: E402
from vmgui.console import window_bwrap as WB  # noqa: E402
from vmgui.console.bwrap_view import BwrapView  # noqa: E402
from vmgui.tests.test_toolbar_overflow import CASES_REAL, ITEM_NAMES  # noqa: E402
from vmgui.tests.window_base import FixedWidths, WindowTestBase  # noqa: E402
from bwrap_launch import amr_failure_detail  # noqa: E402


class FakeBwrapView(QWidget):
    """生命周期用例的替身：不建 QProcess、不起进程，只记录 start/stop。"""

    finished = Signal(int, str)

    def __init__(self, pack, amr, *, reuse=False, direct_init=None):
        super().__init__()
        self.pack = pack
        self.amr = amr
        self.reuse = reuse
        self.direct_init = direct_init
        self.argv = ["fake", "--pack", pack] + (["--reuse"] if reuse else [])
        self.caption = QLabel(f"{pack} · {amr or ''}", self)
        self.started = 0
        self.stopped = 0

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1


class TestBwrapFailureDetail(unittest.TestCase):
    def test_exit_139_suggests_full_vm_without_hiding_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "session.log"
            log.write_text("firmware exited: 139\nPower down\n", encoding="utf-8")
            detail = amr_failure_detail(log)
            self.assertIn("firmware exited: 139", detail)
            self.assertIn("开发快照", detail)
            self.assertNotIn("Power down", detail)
            log.write_text("firmware exited: 1\nPower down\n", encoding="utf-8")
            self.assertNotIn("开发快照", amr_failure_detail(log))

    def test_guest_error_before_shutdown_is_visible(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "session.log"
            log.write_text("AMR: install ok\nTraceback (most recent call last):\n"
                           "RuntimeError: no firmware frame in 90 seconds\n"
                           + "Stopping service\n" * 100 + "Power down\n", encoding="utf-8")
            detail = amr_failure_detail(log)
        self.assertIn("RuntimeError: no firmware frame in 90 seconds", detail)
        self.assertNotIn("Power down", detail)


class BwrapTestBase(WindowTestBase):
    def setUp(self):
        super().setUp()
        stub = mock.patch.object(harness, "bwrap_pack_names", return_value=["s6pro"])
        stub.start()
        self.addCleanup(stub.stop)

    def window(self, **kwargs):
        kwargs.setdefault("width_source", FixedWidths())
        return self.make_window(**kwargs)

    def open_bwrap(self, win, *, item=("s6pro", True), view_cls=FakeBwrapView):
        with self.dialogs(item=item), mock.patch.object(WB, "BwrapView", view_cls):
            win.act_bwrap.trigger()
        return win._bwrap_view


class TestBwrapConsole(BwrapTestBase):
    """真实 BwrapView 的路由用例（不启动 QProcess，只构造）。"""

    def test_homepage_has_no_amr_and_returns_to_console(self):
        win = self.window()
        with self.dialogs(item=("s6pro", True)) as dlg, \
                mock.patch.object(BwrapView, "start"):
            win.act_bwrap.trigger()
        view = win._bwrap_view
        dlg.open_file.assert_not_called()
        self.assertEqual(view.argv[-5:], ["up", "--mode", "bwrap", "--pack", "s6pro"])
        self.assertIs(win.pages.currentWidget(), view)
        view.finished.emit(0, "")
        self.assertEqual(win.pages.currentIndex(), 0)

    def test_reuse_uses_existing_canvas_for_second_package(self):
        win = self.window()
        picks = [(T.DLG_MINIAPP_REUSE_LABEL, True), ("s6pro", True)]
        with self.dialogs(item=picks, open_file=("/first.amr", "")), \
                mock.patch.object(BwrapView, "start"):
            win.act_miniapp.trigger()
        view = win._bwrap_view
        self.assertIn("--reuse", view.argv)
        self.assertFalse(view.open_button.isEnabled())
        with self.dialogs(open_file=("/second app.amr", "")), \
                mock.patch.object(view.process, "write") as write:
            view._open_amr()
        write.assert_called_once_with(b'open "/second app.amr"\n')
        self.assertIs(win.pages.currentWidget(), view)
        view.finished.emit(0, "")

    def test_menu_opens_reusable_session_directly(self):
        win = self.window()
        with self.dialogs(item=("s6pro", True), open_file=("/first.amr", "")) as dlg, \
                mock.patch.object(BwrapView, "start"):
            win.act_miniapp_reuse.trigger()
        dlg.item.assert_called_once()
        view = win._bwrap_view
        self.assertIn("--reuse", view.argv)
        self.assertIn("/first.amr", view.argv)
        self.assertIs(win.pages.currentWidget(), view)
        view.finished.emit(0, "")

    def test_external_directory_keeps_linux_command(self):
        win = self.window()
        picks = [(T.DLG_MINIAPP_EXTERNAL_LABEL, True), ("s6pro", True)]
        with self.dialogs(item=picks, directory="/local/runtime",
                          open_file=("/local/my app.amr", "")), \
                mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(harness, "miniapp_pack_names", return_value=["s6pro"]), \
                mock.patch.object(harness, "miniapp_runtime_dir", return_value=""), \
                mock.patch("vmgui.console.window.threading.Thread") as worker:
            win.act_miniapp.trigger()
        self.assertEqual(worker.call_args.kwargs["args"], (["up", "--mode", "miniapp",
                         "--pack", "s6pro", "--runtime-dir", "/local/runtime",
                         "--amr", "/local/my app.amr"],))
        worker.return_value.start.assert_called_once()
        self.assertIsNone(win._bwrap_view)

    def test_title_follows_view_and_restores(self):
        """bwrap 页标题 = 视图标题行；会结束后恢复原标题（reuse 与非 reuse 各一遍）。"""
        for entry in ("act_bwrap", "act_miniapp_reuse"):
            with self.subTest(entry=entry):
                win = self.window()
                original = win.windowTitle()
                dialogs = {"item": ("s6pro", True)}
                if entry == "act_miniapp_reuse":
                    dialogs["open_file"] = ("/first.amr", "")
                with self.dialogs(**dialogs), mock.patch.object(BwrapView, "start"):
                    getattr(win, entry).trigger()
                view = win._bwrap_view
                self.assertEqual(win.windowTitle(), view.caption.text())
                view.finished.emit(0, "")
                self.assertEqual(win.windowTitle(), original)

    def test_close_before_first_frame(self):
        # 子进程等待输入管道 EOF，验证刚点启动就关窗也会等到启动器退出。
        # 这里只验证 QProcess 的关闭时序，跑的是 `python -c read()`，不是 bwrap。
        win = self.window()
        argv = [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"]
        with mock.patch.object(harness, "bwrap_console_argv", return_value=argv), \
                self.dialogs(item=("s6pro", True)):
            win.act_bwrap.trigger()
            finished = QSignalSpy(win._bwrap_view.finished)
            win.close()
        self.assertTrue(finished.count() or finished.wait(5000))
        self.assertFalse(win.isVisible())
        self.assertIsNone(win._bwrap_view)


class TestLaunchMenu(BwrapTestBase):
    def test_menu_order_separator_and_toolbar_absence(self):
        win = self.window()
        actions = list(win.start_menu.actions())
        self.assertEqual([a.text() for a in actions],
                         [T.TB_SCAN_LABEL, "", T.TB_BWRAP_BTN,
                          T.TB_MINIAPP_BTN, T.TB_MINIAPP_REUSE_BTN])
        self.assertTrue(actions[1].isSeparator())
        present = set(win.toolbar.actions())
        for name, action in (("act_bwrap", win.act_bwrap),
                             ("act_miniapp", win.act_miniapp),
                             ("act_miniapp_reuse", win.act_miniapp_reuse)):
            self.assertNotIn(action, present, f"{name} 不许进工具条")
            self.assertNotIn(name, win._tb_order)
            self.assertNotIn(name, win._tb_actions)

    def test_bwrap_uses_shared_toolbar_width_table(self):
        for width, collapsed in CASES_REAL.items():
            win = self.window(width=width, height=700)
            win._update_overflow()
            present = set(win.toolbar.actions())
            visible = {n for n in ITEM_NAMES
                       if n in win._tb_actions and win._tb_actions[n] in present}
            self.assertEqual(set(ITEM_NAMES) - visible, collapsed,
                             f"{width} px 的收起集合与工具栏布局不一致")


class TestBwrapLifecycle(BwrapTestBase):
    def test_view_restores_toolbar_status_and_user_height(self):
        win = self.window(width=1000, height=640)
        win._height_locked = True          # 沿用高度锁：用户定过高度，任何自动逻辑都不改
        win._user_sized = True
        win.resize(1000, 640)
        self.app.processEvents()
        view = self.open_bwrap(win)
        self.assertFalse(win.toolbar.isVisible())
        self.assertFalse(win.statusBar().isVisible())
        view.finished.emit(0, "")
        self.app.processEvents()
        self.assertTrue(win.toolbar.isVisible())
        self.assertTrue(win.statusBar().isVisible())
        self.assertEqual(win.height(), 640)

    def test_narrow_overflow_and_separator_invariants_after_return(self):
        win = self.window(width=900, height=700)
        view = self.open_bwrap(win)
        view.finished.emit(0, "")
        win.resize(900, 700)
        self.app.processEvents()
        win._update_overflow()
        overflow = win.toolbar.widgetForAction(win._tb_actions["btn_overflow"])
        self.assertIsNotNone(overflow)
        self.assertTrue(overflow.isVisible(), "窄窗口必须有 ⋯")
        # nav 组整体收起 → sep2 不画；画面组还在 → sep3 画；尾线与 ⋯ 前的线永不画。
        self.assertFalse(win._tb_separators[1].isVisible())
        self.assertTrue(win._tb_separators[2].isVisible())
        self.assertFalse(win._tb_separators[3].isVisible())
        self.assertFalse(win._tb_separators[4].isVisible())

    def test_view_raises_no_stray_window(self):
        win = self.window()
        self.guard.reset()
        view = self.open_bwrap(win)
        self.app.processEvents()
        self.assertEqual(self.guard.violations, [], self.guard.report())
        view.finished.emit(0, "")

    def test_close_is_ignored_until_session_finishes(self):
        win = self.window()
        view = self.open_bwrap(win)
        win.close()
        self.assertTrue(win._close_after_bwrap)
        self.assertEqual(view.stopped, 1, "关窗要先请求停止会话")
        self.assertTrue(win.isVisible(), "会话还在时关窗必须被忽略")
        view.finished.emit(0, "")
        self.app.processEvents()
        self.assertFalse(win.isVisible(), "会话结束后才真正关窗")
        self.assertIsNone(win._bwrap_view)

    def test_ctrl_b_does_not_touch_hidden_drawer(self):
        """bwrap 页在前时 Ctrl+B 不报错、也不改隐藏侧栏的状态。

        期望行为：快捷键仍然送达窗口，但右侧栏属于控制台页，状态与勾选都保持不变；
        回到控制台页时侧栏还是用户离开前的样子。
        """
        win = self.window()
        view = self.open_bwrap(win)
        self.assertTrue(win._drawer_open)
        QTest.keyClick(win, Qt.Key_B, Qt.ControlModifier)
        self.app.processEvents()
        self.assertTrue(win._drawer_open)
        win.act_drawer.trigger()           # 快捷键在 QAction 层的等价路径
        self.assertTrue(win._drawer_open)
        self.assertTrue(win.act_drawer.isChecked())
        view.finished.emit(0, "")
        self.assertTrue(win._drawer_open)


if __name__ == "__main__":
    unittest.main()
