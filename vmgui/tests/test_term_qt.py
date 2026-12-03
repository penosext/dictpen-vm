import os
if os.environ.get("VMGUI_TEST_REAL_PLATFORM") != "1":
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

import threading
import time
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import (QFontMetricsF, QInputMethodEvent, QKeyEvent,
                           QMouseEvent, QWheelEvent)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from vmgui.console.term_view import TerminalView, map_qt_key
from vmgui.term import FakeSession, encode_key
from vmgui.term.selection import Pos, Selection
from vmgui.term.viewport import grid_size

APP = QApplication.instance() or QApplication([])
# F2：QCursor.setPos 会移动真实指针，只在 offscreen 平台跑。
OFFSCREEN = APP.platformName() == "offscreen"

MOD = {
    "shift": Qt.ShiftModifier, "ctrl": Qt.ControlModifier,
    "alt": Qt.AltModifier,
}


def ev(key, mods=(), text=""):
    flags = Qt.NoModifier
    for m in mods:
        flags |= MOD[m]
    return QKeyEvent(QEvent.KeyPress, key, flags, text)


class TestMapQtKey(unittest.TestCase):
    def test_table(self):
        cases = []
        for key, name in ((Qt.Key_Up, "Up"), (Qt.Key_Down, "Down"),
                          (Qt.Key_Left, "Left"), (Qt.Key_Right, "Right"),
                          (Qt.Key_Home, "Home"), (Qt.Key_End, "End")):
            for mods in ((), ("shift",), ("ctrl",), ("alt",),
                         ("shift", "ctrl")):
                cases.append((key, mods, "", name))
        for key, name in ((Qt.Key_PageUp, "PgUp"), (Qt.Key_PageDown, "PgDn"),
                          (Qt.Key_Insert, "Ins"), (Qt.Key_Delete, "Del"),
                          (Qt.Key_Return, "Enter"), (Qt.Key_Enter, "Enter"),
                          (Qt.Key_Backspace, "Backspace"), (Qt.Key_Tab, "Tab"),
                          (Qt.Key_Escape, "Esc"), (Qt.Key_Space, "Space")):
            cases.append((key, (), "", name))
        for key, name in ((Qt.Key_Backtab, "BackTab"),):
            cases.append((key, ("shift",), "\t", name))
        for i in range(1, 13):
            cases.append((getattr(Qt, f"Key_F{i}"), (), "", f"F{i}"))
        cases += [
            (Qt.Key_C, ("ctrl",), "\x03", "c"),
            (Qt.Key_A, ("ctrl",), "\x01", "a"),
            (Qt.Key_At, ("ctrl", "alt"), "@", "@"),
            (Qt.Key_A, ("ctrl", "alt"), "a", "a"),
            (0, (), "é", "é"),
            (Qt.Key_A, (), "a", "a"),
        ]
        self.assertGreaterEqual(len(cases), 40)
        for key, mods, text, name in cases:
            got = map_qt_key(ev(key, mods, text))
            self.assertEqual(got[0], name, (key, mods, text))
            self.assertEqual(got[1], set(mods), (key, mods, text))
            if "ctrl" in mods and "alt" not in mods and len(name) == 1:
                self.assertIsNone(got[2])
            elif text:
                self.assertEqual(got[2], text)

    def test_encode_end_to_end(self):
        self.assertEqual(encode_key("Backspace", text="\x08"), b"\x7f")
        self.assertEqual(encode_key("BackTab"), b"\x1b[Z")
        self.assertEqual(encode_key("@", {"ctrl", "alt"}, text="@"), b"@")


class TestTerminalView(unittest.TestCase):
    def make(self):
        v = TerminalView()
        s = FakeSession()
        v.attach_session(s)
        v.resize(800, 480)
        v.show()
        QTest.qWait(120)
        return v, s

    def tearDown(self):
        for w in QApplication.topLevelWidgets():
            w.close()
            w.deleteLater()
        QApplication.processEvents()

    def test_tab_is_not_stolen(self):
        v, s = self.make()
        self.assertFalse(v.focusNextPrevChild(True))
        self.assertFalse(v.focusNextPrevChild(False))

    def test_shortcut_override_accepted(self):
        v, s = self.make()
        e = QKeyEvent(QEvent.ShortcutOverride, Qt.Key_W, Qt.ControlModifier)
        self.assertTrue(v.event(e))
        self.assertTrue(e.isAccepted())

    def test_key_input_and_backtab(self):
        v, s = self.make()
        v.keyPressEvent(ev(Qt.Key_Backtab, ("shift",), "\t"))
        self.assertEqual(s.writes[-1], b"\x1b[Z")
        v.keyPressEvent(ev(Qt.Key_C, ("ctrl",), "\x03"))
        self.assertEqual(s.writes[-1], b"\x03")
        v.keyPressEvent(ev(Qt.Key_Return, (), "\r"))
        self.assertEqual(s.writes[-1], b"\r")

    def test_ime_commit_and_query(self):
        v, s = self.make()
        e = QInputMethodEvent()
        e.setCommitString("中文")
        v.inputMethodEvent(e)
        self.assertEqual(s.writes[-1], "中文".encode("utf-8"))
        rect = v.inputMethodQuery(Qt.ImCursorRectangle)
        self.assertGreater(rect.width(), 0)
        self.assertIsNotNone(v.inputMethodQuery(Qt.ImFont))

    def test_paste_normalizes_and_rejects_oversize(self):
        v, s = self.make()
        dropped = []
        v.write_dropped.connect(dropped.append)
        QApplication.clipboard().setText("a\r\nb\nc")
        v.keyPressEvent(ev(Qt.Key_V, ("ctrl",), "\x16"))
        self.assertEqual(s.writes[-1], b"a\rb\rc")
        before = len(s.writes)
        QApplication.clipboard().setText("x" * (1024 * 1024 + 1))
        v.keyPressEvent(ev(Qt.Key_V, ("ctrl",), "\x16"))
        self.assertEqual(len(s.writes), before)
        self.assertTrue(dropped)

    def test_ctrl_c_with_and_without_selection(self):
        v, s = self.make()
        s.push(b"hello")
        QTest.qWait(60)
        v._pump()
        v._selection = Selection(Pos(0, 0), Pos(0, 4))
        QApplication.clipboard().clear()
        v.keyPressEvent(ev(Qt.Key_C, ("ctrl",), "\x03"))
        self.assertEqual(QApplication.clipboard().text(), "hello")
        self.assertFalse(v.has_selection)
        v._selection = None
        v.keyPressEvent(ev(Qt.Key_C, ("ctrl",), "\x03"))
        self.assertEqual(s.writes[-1], b"\x03")

    def test_ctrl_shift_c_keeps_selection(self):
        v, s = self.make()
        s.push(b"hello")
        QTest.qWait(60)
        v._selection = Selection(Pos(0, 1), Pos(0, 3))
        v.keyPressEvent(ev(Qt.Key_C, ("ctrl", "shift"), "\x03"))
        self.assertEqual(QApplication.clipboard().text(), "ell")
        self.assertTrue(v.has_selection)

    def test_wheel_main_and_alt(self):
        v, s = self.make()
        for i in range(100):
            s.push(f"L{i}\r\n".encode())
        QTest.qWait(80)
        self.assertGreater(v._frame.scrollback_len, 0)
        w = QWheelEvent(QPointF(10, 10), QPointF(10, 10), QPoint(0, 0),
                        QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                        Qt.NoScrollPhase, False)
        v.wheelEvent(w)
        self.assertGreater(v._viewport.offset, 0)
        s.push(b"\x1b[?1049h")
        for _ in range(50):
            QTest.qWait(10)
            v._pump()
            if v._frame.in_alt_screen:
                break
        self.assertTrue(v._frame.in_alt_screen)
        before = len(s.writes)
        v.wheelEvent(w)
        self.assertEqual(s.writes[before:], [b"\x1b[A" * 3])

    def test_resize_debounce_single_session_resize(self):
        v, s = self.make()
        base = len(s.resizes)
        v.resize(900, 500)
        v.resize(910, 510)
        v.resize(920, 520)
        QTest.qWait(200)
        self.assertEqual(len(s.resizes), base + 1)
        self.assertEqual(s.resizes[-1], v._cells)

    def test_detach_stops_timers_and_callbacks(self):
        v, s = self.make()
        v.detach()
        self.assertIsNone(s.on_data)
        self.assertIsNone(s.on_close)
        self.assertFalse(v._timer.isActive())
        self.assertFalse(v._debounce.isActive())
        self.assertFalse(v._auto_scroll.isActive())

    def test_selection_keeps_absolute_line_on_output(self):
        v, s = self.make()
        for i in range(40):
            s.push(f"L{i}\r\n".encode())
        QTest.qWait(80)
        frame = v._frame
        line = frame.scrollback_total - 5
        v._selection = Selection(Pos(line, 0), Pos(line, 2))
        s.push(b"more\r\n")
        QTest.qWait(80)
        self.assertIsNotNone(v._selection)
        self.assertEqual(v._selection.start.line, line)

    # ---- T2.1 D：合成事件 ------------------------------------------- #
    @staticmethod
    def _mouse(kind, pos, button=Qt.LeftButton, buttons=Qt.LeftButton,
               mods=Qt.NoModifier):
        return QMouseEvent(kind, QPointF(pos), QPointF(pos), button, buttons,
                           mods)

    @unittest.skipUnless(OFFSCREEN, "QCursor.setPos 会移动真实鼠标")
    def test_autoscroll_when_dragging_below_view(self):
        """D1：先翻到历史里，再拖到控件下沿之外，视口应朝底部滚。"""
        from PySide6.QtGui import QCursor
        v, s = self.make()
        for i in range(100):
            s.push(f"L{i}\r\n".encode())
        QTest.qWait(120)
        self.assertGreater(v._frame.scrollback_len, 5)
        v._viewport = v._viewport.scroll(30, v._frame.scrollback_len)
        v._sync_scrollbar()
        before = v._viewport.offset
        self.assertGreater(before, 0)
        v.mousePressEvent(self._mouse(QEvent.MouseButtonPress, QPoint(8, 8)))
        QCursor.setPos(v.mapToGlobal(QPoint(8, v.height() + 20)))
        v.mouseMoveEvent(self._mouse(QEvent.MouseMove,
                                     QPoint(8, v.height() + 20),
                                     button=Qt.NoButton,
                                     buttons=Qt.LeftButton))
        self.assertTrue(v._auto_scroll.isActive())
        QTest.qWait(220)
        v.mouseReleaseEvent(self._mouse(QEvent.MouseButtonRelease,
                                        QPoint(8, v.height() + 20),
                                        button=Qt.LeftButton,
                                        buttons=Qt.NoButton))
        self.assertLess(v._viewport.offset, before)
        self.assertFalse(v._auto_scroll.isActive())

    def test_double_triple_and_shift_click(self):
        """D2：双击选词、三击选行、Shift+点击扩展。"""
        v, s = self.make()
        s.push(b"abc, def\r\n")
        QTest.qWait(80)
        cw, ch = v._cell_w, v._cell_h

        def click(col, mods=Qt.NoModifier):
            v.mousePressEvent(self._mouse(
                QEvent.MouseButtonPress,
                QPointF((col + 0.5) * cw, 0.5 * ch), mods=mods))

        click(1)                       # 单击
        click(1)                       # 双击：选词
        self.assertEqual(v._selection_text(), "abc")
        click(1)                       # 三击：整行
        self.assertEqual(v._selection.start.col, 0)
        self.assertEqual(v._selection.end.col,
                         len(v._row_at(v._selection.start.line)) - 1)
        v._selection = Selection(Pos(0, 0), Pos(0, 2))
        click(5, Qt.ShiftModifier)     # Shift+点击：保留锚点、移动光标
        self.assertEqual(v._selection.anchor, Pos(0, 0))
        self.assertEqual(v._selection.cursor, Pos(0, 5))

    def test_ime_preedit_update_commit_and_overlay(self):
        """D3：预编辑不发送；提交才发送；下划线叠加层随光标移动。"""
        v, s = self.make()
        s.push(b"\x1b[2;3H")
        QTest.qWait(80)
        v._blink.stop()
        v._blink_on = False
        r0 = v.inputMethodQuery(Qt.ImCursorRectangle)
        before = len(s.writes)
        v.inputMethodEvent(QInputMethodEvent("n", []))
        self.assertEqual(v._preedit, "n")
        self.assertEqual(len(s.writes), before)
        v.inputMethodEvent(QInputMethodEvent("ni", []))
        self.assertEqual(v._preedit, "ni")
        self.assertEqual(len(s.writes), before)
        v.update()
        QTest.qWait(30)
        # 叠加层画在 _paint_preedit；离屏字体可能是 tofu，这里不比像素。
        self.assertEqual(v._preedit, "ni")
        e = QInputMethodEvent("", [])
        e.setCommitString("你好")
        v.inputMethodEvent(e)
        self.assertEqual(v._preedit, "")
        self.assertEqual(s.writes[-1], "你好".encode("utf-8"))
        s.push(b"\x1b[5;10H")
        for _ in range(50):
            QTest.qWait(10)
            v._pump()
            if v._frame.cursor[:2] == (9, 4):
                break
        r1 = v.inputMethodQuery(Qt.ImCursorRectangle)
        self.assertNotEqual((r0.x(), r0.y()), (r1.x(), r1.y()))

    def test_dpr_recomputes_cells_and_grid(self):
        """D4：DPR 变化后 cell 尺寸/网格重算；列线仍按整格对齐。"""
        v, s = self.make()
        width, height = v._content_width(), v.height()
        metrics = []
        with mock.patch.object(QFontMetricsF, "horizontalAdvance",
                               lambda self, text: 8.3):
            for dpr in (1.0, 1.5, 2.0):
                v.devicePixelRatioF = lambda d=dpr: d
                v._recompute_metrics()
                cols, rows = grid_size(width, height, v._cell_w, v._cell_h)
                metrics.append((dpr, v._cell_w, v._cell_h, cols, rows))
                self.assertLessEqual(cols * v._cell_w, width + 1e-6)
                self.assertLess(width - cols * v._cell_w,
                                max(v._cell_w, 1.0))
        self.assertNotEqual(metrics[0][1], metrics[-1][1])
        self.assertNotEqual(metrics[0][3], metrics[-1][3])
        v.devicePixelRatioF = lambda: 2.0
        v._recompute_metrics()
        cols, rows = grid_size(width, height, v._cell_w, v._cell_h)
        v._pending_grid = (cols, rows)
        v._apply_size()
        self.assertEqual((v._model.cols, v._model.rows), (cols, rows))
        self.assertEqual(s.resizes[-1], (cols, rows))

    def test_shift_insert_paste_and_ctrl_insert_copy(self):
        """D5：Shift+Insert 粘贴；Ctrl+Insert 复制并清除选区。"""
        v, s = self.make()
        s.push(b"hello")
        QTest.qWait(60)
        v._selection = Selection(Pos(0, 0), Pos(0, 4))
        QApplication.clipboard().clear()
        v.keyPressEvent(ev(Qt.Key_Insert, ("ctrl",), ""))
        self.assertEqual(QApplication.clipboard().text(), "hello")
        self.assertFalse(v.has_selection)
        QApplication.clipboard().setText("abc")
        v.keyPressEvent(ev(Qt.Key_Insert, ("shift",), ""))
        self.assertEqual(s.writes[-1], b"abc")


if __name__ == "__main__":
    unittest.main()
