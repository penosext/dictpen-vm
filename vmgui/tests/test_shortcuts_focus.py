"""U3 C：快捷键、焦点环与 Tab 顺序。"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QToolButton, QWidget  # noqa: E402

from vmgui.config import Config  # noqa: E402
from vmgui.console import theme  # noqa: E402
from vmgui.console import window as W  # noqa: E402
from vmgui.core.session import Session  # noqa: E402


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _window(self):
        cfg = Config.load(cli_overrides={
            "connection": {"uri": "tcp:127.0.0.1:9", "timeout_ms": 200,
                           "reconnect": {"enabled": False}},
            "display": {"frame_poll_ms": 200}}, profiles=[], user_path=os.devnull)
        win = W.ConsoleWindow(cfg, Session(cfg), "p5", autostart=False)
        win._probe_timer.stop()
        win._serial_timer.stop()
        win._rate_timer.stop()
        win.resize(1100, 760)
        win.show()
        win.activateWindow()
        QTest.qWait(50)
        self.addCleanup(win.close)
        self.addCleanup(win.deleteLater)
        return win


class TestFocusRing(Base):
    def test_focus_rules_use_2px_focus_token(self):
        css = theme.stylesheet()
        for selector in ("QPushButton:focus", "QToolButton:focus",
                         "QLineEdit:focus", "QListWidget:focus",
                         "QCheckBox:focus", "QTabBar:focus"):
            self.assertIn(selector, css)
        self.assertIn(f"border: 2px solid {theme.TOKENS['focus']}", css)

    def test_toolbar_buttons_tab_focus(self):
        win = self._window()
        buttons = win.toolbar.findChildren(QToolButton)
        self.assertTrue(buttons)
        self.assertTrue(all(b.focusPolicy() == Qt.TabFocus for b in buttons))


class TestShortcuts(Base):
    def test_reserved_shortcuts(self):
        self.assertEqual(W.RESERVED_TERMINAL_SHORTCUTS,
                         ("Ctrl+B", "Ctrl+`", "F11", "F12"))
        win = self._window()
        self.assertEqual(win.act_drawer.shortcut().toString(), "Ctrl+B")
        self.assertEqual(win.act_terminal.shortcut().toString(), "Ctrl+`")
        self.assertEqual([s.toString() for s in win.act_terminal.shortcuts()],
                         ["Ctrl+`", "F12"])

    def test_f12_toggles_terminal_panel(self):
        win = self._window()
        QTest.keyClick(win, Qt.Key_F12)
        QTest.qWait(30)
        self.assertTrue(win.terminal_panel.isVisible(), "F12 展开终端面板")
        QTest.keyClick(win, Qt.Key_F12)
        QTest.qWait(30)
        self.assertFalse(win.terminal_panel.isVisible(), "F12 收起终端面板")

    def test_tab_in_line_edit_moves_focus_not_drawer(self):
        win = self._window()
        win.tabs.setCurrentIndex(2)                 # 命令页
        QTest.qWait(20)
        win.shell_in.setFocus()
        QTest.qWait(10)
        before = win._drawer_open
        QTest.keyClick(win.shell_in, Qt.Key_Tab)
        QTest.qWait(10)
        self.assertEqual(win._drawer_open, before, "Tab 不该切右侧栏")
        self.assertIsNot(QApplication.focusWidget(), win.shell_in,
                         "焦点应离开文本框")

    def test_ctrl_b_toggles_drawer(self):
        win = self._window()
        before = win._drawer_open
        QTest.keyClick(win, Qt.Key_B, Qt.ControlModifier)
        QTest.qWait(10)
        self.assertNotEqual(win._drawer_open, before)
        QTest.keyClick(win, Qt.Key_B, Qt.ControlModifier)
        QTest.qWait(10)
        self.assertEqual(win._drawer_open, before)


class TestTabOrder(Base):
    def test_focus_chain_no_trap_and_ordered(self):
        win = self._window()
        win.tabs.setCurrentIndex(2)
        QTest.qWait(20)
        order = win._focus_order()
        self.assertGreater(len(order), 5)
        positions = [order.index(w) for w in
                     (order[0], win.canvas, win.tabs.tabBar(), win.shell_in)]
        self.assertEqual(positions, sorted(positions),
                         f"Tab 顺序不是 工具条→画面→标签页→当前页：{positions}")

        # Qt 的复合控件可能把焦点转给内部子件；按“真正接住焦点的对象”建期望集。
        reachable = []
        for widget in order:
            widget.setFocus()
            QTest.qWait(1)
            got = QApplication.focusWidget()
            if got is not None and got not in reachable:
                reachable.append(got)

        order[0].setFocus()
        QTest.qWait(10)
        seen = []
        current = QApplication.focusWidget()
        for _ in range(400):
            if current is None or current in seen:
                break
            seen.append(current)
            win.focusNextPrevChild(True)
            QTest.qWait(1)
            current = QApplication.focusWidget()
        self.assertLess(len(seen), 400, "焦点链绕不回来")
        self.assertIn(current, seen, "焦点链没有闭合成环")
        self.assertEqual(set(seen), set(reachable), "焦点链跳过了可用控件")


if __name__ == "__main__":
    unittest.main()
