"""T2.2 回归测试：终端控件修正（B1–B3 先行）。"""
from __future__ import annotations

import os
if os.environ.get("VMGUI_TEST_REAL_PLATFORM") != "1":
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

import math
import time
import threading
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import (QKeyEvent, QCursor, QMouseEvent, QWheelEvent,
                           QKeySequence, QShortcut, QFocusEvent,
                           QInputMethodEvent, QImage, QColor, QRegion)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow

from vmgui.console import term_view as tv
from vmgui.console.term_view import TerminalView, _mono_family
from vmgui.term import FakeSession, Cell, TerminalModel
from vmgui.term.selection import Pos, Selection, columns_text, word_span

APP = QApplication.instance() or QApplication([])
# F2：QCursor.setPos 会移动真实指针，只在 offscreen 平台跑。
OFFSCREEN = APP.platformName() == "offscreen"
MOD = {"shift": Qt.ShiftModifier, "ctrl": Qt.ControlModifier,
       "alt": Qt.AltModifier}


def ev(key, mods=(), text=""):
    flags = Qt.NoModifier
    for m in mods:
        flags |= MOD[m]
    return QKeyEvent(QEvent.KeyPress, key, flags, text)


class FakeCursor:
    def __init__(self, pos):
        self._pos = pos

    def pos(self):
        return self._pos


class Base(unittest.TestCase):
    def make(self, cols=80, rows=24):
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


class TestAutoScroll(Base):
    def test_up_down_x_only_and_bottom(self):
        v, s = self.make()
        for i in range(200):
            s.push(f"L{i}\r\n".encode())
        QTest.qWait(150)
        v._viewport = v._viewport.scroll(50, v._frame.scrollback_len)
        v._dragging = True
        v._selection = Selection(Pos(v._viewport.top_absolute(), 0),
                                 Pos(v._viewport.top_absolute(), 0))

        # 上沿之上：往历史翻，选区末端=可见顶行。
        with mock.patch.object(TerminalView, "cursor",
                               lambda self: FakeCursor(QPoint(8, -20))):
            before = v._viewport.offset
            for _ in range(3):
                v._auto_scroll_step()
            self.assertEqual(v._viewport.offset, before + 3)
            self.assertEqual(v._selection.cursor.line,
                             v._viewport.top_absolute())

        # 下沿之下：往底部翻，选区末端=可见底行。
        v._viewport = v._viewport.scroll(-20, v._frame.scrollback_len)
        v._selection = Selection(Pos(v._viewport.top_absolute(), 0),
                                 Pos(v._viewport.top_absolute(), 0))
        with mock.patch.object(TerminalView, "cursor",
                               lambda self: FakeCursor(QPoint(8, 9999))):
            before = v._viewport.offset
            for _ in range(3):
                v._auto_scroll_step()
            self.assertEqual(v._viewport.offset, before - 3)
            self.assertEqual(v._selection.cursor.line,
                             v._viewport.top_absolute() + v._frame.rows - 1)

        # 只有 x 越界、y 在范围内：不启动自动滚动。
        v._dragging = True
        v._selection_anchor = Pos(0, 0)
        v._selection = Selection(Pos(0, 0), Pos(0, 0))
        v._auto_scroll.stop()
        e = QMouseEvent(QEvent.MouseMove, QPointF(-10, 20),
                        QPointF(-10, 20), Qt.NoButton, Qt.LeftButton,
                        Qt.NoModifier)
        v.mouseMoveEvent(e)
        self.assertFalse(v._auto_scroll.isActive())

        # offset=0 时向下拖：不变成负数。
        v._viewport = v._viewport.to_bottom()
        with mock.patch.object(TerminalView, "cursor",
                               lambda self: FakeCursor(QPoint(8, 9999))):
            for _ in range(3):
                v._auto_scroll_step()
        self.assertEqual(v._viewport.offset, 0)

    @unittest.skipUnless(OFFSCREEN, "QCursor.setPos 会移动真实鼠标")
    def test_autoscroll_real_timer(self):
        v, s = self.make()
        for i in range(200):
            s.push(f"L{i}\r\n".encode())
        QTest.qWait(150)
        v._viewport = v._viewport.scroll(30, v._frame.scrollback_len)
        v._dragging = True
        v._selection_anchor = Pos(v._viewport.top_absolute(), 0)
        v._selection = Selection(Pos(v._viewport.top_absolute(), 0),
                                 Pos(v._viewport.top_absolute(), 0))
        QCursor.setPos(v.mapToGlobal(QPoint(8, v.height() + 10)))
        v.mouseMoveEvent(QMouseEvent(QEvent.MouseMove,
                                     QPointF(8, v.height() + 10),
                                     QPointF(8, v.height() + 10),
                                     Qt.NoButton, Qt.LeftButton,
                                     Qt.NoModifier))
        self.assertTrue(v._auto_scroll.isActive())
        before = v._viewport.offset
        QTest.qWait(180)
        self.assertLess(v._viewport.offset, before)
        v.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease,
                                        QPointF(8, v.height() + 10),
                                        QPointF(8, v.height() + 10),
                                        Qt.LeftButton, Qt.NoButton,
                                        Qt.NoModifier))

    @unittest.skipUnless(OFFSCREEN, "QCursor.setPos 会移动真实鼠标")
    def test_real_cursor_offset_zero_and_oldest_clamp(self):
        v, s = self.make()
        for i in range(200):
            s.push(f"L{i}\r\n".encode())
        QTest.qWait(150)
        v.move(100, 200)
        QTest.qWait(50)
        # 不用 mock cursor()：把指针放到窗口上沿之上，再验证 mapFromGlobal。
        g = v.mapToGlobal(QPoint(8, -20))
        QCursor.setPos(g)
        self.assertEqual(v.mapFromGlobal(QCursor.pos()), QPoint(8, -20))
        v._viewport = v._viewport.to_bottom()
        v._dragging = True
        v._selection_anchor = Pos(v._viewport.top_absolute(), 0)
        v._selection = Selection(Pos(0, 0), Pos(0, 0))
        v._auto_scroll_step()
        self.assertEqual(v._viewport.offset, 1)
        # 到最老行后继续上拖：offset 不超过 scrollback_len，选区夹在最早行。
        v._viewport = v._viewport.scroll(v._frame.scrollback_len,
                                         v._frame.scrollback_len)
        v._selection = Selection(Pos(0, 0), Pos(0, 0))
        for _ in range(5):
            v._auto_scroll_step()
        self.assertLessEqual(v._viewport.offset, v._frame.scrollback_len)
        self.assertEqual(v._selection.cursor.line,
                         v._viewport.top_absolute())


class TestClipboardAlt(Base):
    def test_altgr_c_and_v_are_text(self):
        v, s = self.make()
        v.keyPressEvent(ev(Qt.Key_C, ("ctrl", "alt"), "ć"))
        self.assertEqual(s.writes[-1], "ć".encode("utf-8"))
        v.keyPressEvent(ev(Qt.Key_V, ("ctrl", "alt"), "v"))
        self.assertEqual(s.writes[-1], b"v")

    def test_ctrl_c_without_alt_still_works(self):
        v, s = self.make()
        s.push(b"hi")
        QTest.qWait(60)
        v._selection = Selection(Pos(0, 0), Pos(0, 1))
        v.keyPressEvent(ev(Qt.Key_C, ("ctrl",), "\x03"))
        self.assertEqual(QApplication.clipboard().text(), "hi")
        self.assertFalse(v.has_selection)


class TestCopyOnCtrlC(Base):
    def test_false_means_ctrl_c_always_sigint(self):
        v, s = self.make()
        s.push(b"hi")
        QTest.qWait(60)
        v._selection = Selection(Pos(0, 0), Pos(0, 1))
        QApplication.clipboard().clear()
        with mock.patch.object(tv, "COPY_ON_CTRL_C", False):
            v.keyPressEvent(ev(Qt.Key_C, ("ctrl",), "\x03"))
            self.assertEqual(s.writes, [b"\x03"])
            self.assertEqual(QApplication.clipboard().text(), "")
            self.assertTrue(v.has_selection)

    def test_ctrl_shift_c_never_sigint_and_keeps_selection(self):
        v, s = self.make()
        s.push(b"hi")
        QTest.qWait(60)
        before = len(s.writes)
        v._selection = None
        v.keyPressEvent(ev(Qt.Key_C, ("ctrl", "shift"), "\x03"))
        self.assertEqual(len(s.writes), before)
        v._selection = Selection(Pos(0, 0), Pos(0, 1))
        QApplication.clipboard().clear()
        v.keyPressEvent(ev(Qt.Key_C, ("ctrl", "shift"), "\x03"))
        self.assertEqual(QApplication.clipboard().text(), "hi")
        self.assertTrue(v.has_selection)


class TestWideWord(unittest.TestCase):
    @staticmethod
    def row(text):
        cells = []
        for ch in text:
            cells.append(Cell(text=ch))
            if ord(ch) >= 0x2E80:
                cells.append(Cell(text="", continuation=True))
        return tuple(cells)

    def test_columns_text_and_word_span(self):
        row = self.row("中文 abc def")
        self.assertEqual(len(columns_text(row)), len(row))
        # 点 b 所在列 6 -> abc 三列
        self.assertEqual(word_span(columns_text(row), 6), (5, 8))
        # 点“文”的左半格 2 与右半格 3 -> 都选“中文”
        self.assertEqual(word_span(columns_text(row), 2), (0, 4))
        self.assertEqual(word_span(columns_text(row), 3), (0, 4))
        # 中文后紧跟 ASCII
        r2 = self.row("中a")
        self.assertEqual(word_span(columns_text(r2), 2), (2, 3))
        # ASCII 后紧跟中文
        r3 = self.row("a中")
        self.assertEqual(word_span(columns_text(r3), 1), (1, 3))
        self.assertEqual(word_span(columns_text(r3), 2), (1, 3))

    def test_view_double_click_wide(self):
        v = TerminalView()
        s = FakeSession()
        v.attach_session(s)
        v.resize(800, 480)
        v.show()
        s.push("中文 abc def".encode())
        QTest.qWait(100)
        v._pump()
        cw, ch = v._cell_w, v._cell_h

        def dbl(col):
            v._clicks = 0
            v._last_click = 0
            pos = QPointF((col + 0.5) * cw, 0.5 * ch)
            for _ in range(2):
                v.mousePressEvent(QMouseEvent(
                    QEvent.MouseButtonPress, pos, pos, Qt.LeftButton,
                    Qt.LeftButton, Qt.NoModifier))

        dbl(6)                       # b 所在列 -> abc 5..7
        self.assertEqual(v._selection.start.col, 5)
        self.assertEqual(v._selection.end.col, 7)
        dbl(3)                       # “文”的右半格 -> 中文 0..3
        self.assertEqual(v._selection.start.col, 0)
        self.assertEqual(v._selection.end.col, 3)
        v.close()
        v.deleteLater()


class TestAbsoluteRows(unittest.TestCase):
    def test_scrollback_rows_abs(self):
        m = TerminalModel(20, 5, scrollback=10)
        for i in range(30):
            m.feed(f"{i:06d}\r\n".encode())
        total = m.take_frame().scrollback_total
        start, rows = m.scrollback_rows_abs(total - 3, 3)
        self.assertEqual(start, total - 3)
        self.assertEqual(["".join(c.text for c in r).strip() for r in rows],
                         [f"{i:06d}" for i in range(total - 3, total)])
        oldest = total - m.scrollback_len
        start2, rows2 = m.scrollback_rows_abs(total - 100, 4)
        self.assertEqual(start2, oldest)
        self.assertGreaterEqual(len(rows2), 1)


class TestVisibleAbsoluteRows(Base):
    def test_visible_rows_match_abs_line_under_feed(self):
        v, s = self.make()
        for i in range(80):
            s.push(f"{i:06d}\r\n".encode())
        QTest.qWait(120)
        v._viewport = v._viewport.scroll(40, v._frame.scrollback_len)
        v._pump()
        # 制造“frame 之后模型又前进”的窗口。
        for i in range(80, 100):
            s.push(f"{i:06d}\r\n".encode())
        total = v._model._scrollback_total
        for abs_line, row in v._visible_rows():
            text = "".join(c.text for c in row).strip()
            if not text.isdigit() or abs_line >= total:
                continue
            self.assertEqual(text, f"{abs_line:06d}",
                             f"abs_line={abs_line} got={text!r}")
        # _row_at 也必须按绝对行号取
        self.assertEqual(
            "".join(c.text for c in v._row_at(total - 1)).strip(),
            f"{total - 1:06d}")
        # 选区跨 3 行，流式输出后行号仍连续
        v._selection = Selection(Pos(total - 5, 0), Pos(total - 3, 5))
        text = v._selection_text().splitlines()
        self.assertEqual(text, [f"{i:06d}" for i in range(total - 5, total - 2)])


class TestPendingAfterDetach(Base):
    def test_attach_after_pending_starts_timer(self):
        v, s = self.make()
        old_gen = v._frame.generation if v._frame else -1
        v._request_update()
        v.detach()
        s2 = FakeSession()
        v.attach_session(s2)
        s2.push(b"hello")
        QTest.qWait(150)
        self.assertGreater(v._frame.generation, old_gen)
        joined = "".join("".join(c.text for c in row) for row in v._rows_cache)
        self.assertIn("hello", joined)


class TestLifecycle(Base):
    def test_closed_signal_on_gui_thread(self):
        v, s = self.make()
        seen = []
        v.closed.connect(lambda reason: seen.append((reason, threading.get_ident())))
        t = threading.Thread(target=lambda: s.simulate_close("x"))
        t.start()
        t.join()
        QTest.qWait(100)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], "x")
        self.assertEqual(seen[0][1], threading.get_ident())

    def test_shutdown_idempotent(self):
        v, s = self.make()
        self.assertTrue(hasattr(v, "shutdown"))
        v.shutdown()
        v.shutdown()
        self.assertEqual(s.close_calls, 1)

    def test_deleted_widget_worker_callbacks_safe(self):
        v = TerminalView()
        s = FakeSession()
        v.attach_session(s)
        v.show()
        QTest.qWait(50)
        on_data, on_close = s.on_data, s.on_close
        v.deleteLater()
        QApplication.processEvents()
        QTest.qWait(50)
        errors = []
        old_hook = threading.excepthook

        def hook(args):
            errors.append(args.exc_value)

        threading.excepthook = hook
        try:
            t = threading.Thread(target=lambda: (on_data(b"x"), on_close("x")))
            t.start()
            t.join()
        finally:
            threading.excepthook = old_hook
        self.assertEqual(errors, [])


class TestClosedInput(Base):
    def test_closed_input_signal_once(self):
        v, s = self.make()
        events, drops = [], []
        self.assertTrue(hasattr(v, "input_while_closed"))
        v.input_while_closed.connect(lambda: events.append(1))
        v.write_dropped.connect(drops.append)
        s.simulate_close("eof")
        QTest.qWait(60)
        v.keyPressEvent(ev(Qt.Key_A, (), "a"))
        v.keyPressEvent(ev(Qt.Key_B, (), "b"))
        self.assertEqual(events, [1])
        self.assertEqual(drops, [])

    def test_reattach_resets_closed(self):
        v, s = self.make()
        events = []
        v.input_while_closed.connect(lambda: events.append(1))
        s.simulate_close("eof")
        QTest.qWait(60)
        v.keyPressEvent(ev(Qt.Key_A, (), "a"))
        self.assertEqual(events, [1])
        s2 = FakeSession()
        v.attach_session(s2)
        v.keyPressEvent(ev(Qt.Key_B, (), "b"))
        self.assertEqual(s2.writes[-1], b"b")

    def test_queue_full_uses_write_dropped(self):
        class Full(FakeSession):
            def write(self, data):
                return False

        v = TerminalView()
        s = Full()
        v.attach_session(s)
        v.show()
        QTest.qWait(50)
        events, drops = [], []
        v.input_while_closed.connect(lambda: events.append(1))
        v.write_dropped.connect(drops.append)
        v.keyPressEvent(ev(Qt.Key_A, (), "a"))
        self.assertEqual(events, [])
        self.assertEqual(drops, [1])


class TestWheel(Base):
    @staticmethod
    def wheel(angle_y=0, pixel_y=0):
        return QWheelEvent(QPointF(10, 10), QPointF(10, 10),
                           QPoint(0, pixel_y), QPoint(0, angle_y),
                           Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase,
                           False)

    def test_angle_120_is_three_lines_and_40_accumulates(self):
        v, s = self.make()
        for i in range(100):
            s.push(f"L{i}\r\n".encode())
        QTest.qWait(100)
        v.wheelEvent(self.wheel(angle_y=120))
        self.assertEqual(v._viewport.offset, 3)
        v.scroll_to_bottom()
        for _ in range(3):
            v.wheelEvent(self.wheel(angle_y=40))
        self.assertEqual(v._viewport.offset, 3)
        self.assertFalse(v._viewport.following)

    def test_pixel_delta_accumulates_by_cell_height(self):
        v, s = self.make()
        for i in range(100):
            s.push(f"L{i}\r\n".encode())
        QTest.qWait(100)
        v.wheelEvent(self.wheel(pixel_y=int(v._cell_h * 3)))
        self.assertEqual(v._viewport.offset, 3)

    def test_alt_screen_honours_application_cursor(self):
        v, s = self.make()
        s.push(b"\x1b[?1h\x1b[?1049h")
        QTest.qWait(80)
        before = len(s.writes)
        v.wheelEvent(self.wheel(angle_y=120))
        self.assertEqual(s.writes[before:], [b"\x1bOA" * 3])


class TestPaintRegion(Base):
    def test_partial_render_only_touches_row_region(self):
        class Counting(TerminalView):
            def __init__(self):
                super().__init__()
                self.painted = []

            def _paint_row(self, p, y, abs_line, row, sel):
                self.painted.append(y)
                super()._paint_row(p, y, abs_line, row, sel)

        v = Counting()
        s = FakeSession()
        v.attach_session(s)
        v.resize(800, 480)
        v.show()
        lines = [
            "中文 abc def",
            "\x1b[7mREVERSE 反显\x1b[0m",
            "\x1b[4mUNDER 下划线\x1b[0m",
        ]
        s.push(("\x1b[H" + "\r\n".join(lines)).encode())
        QTest.qWait(150)
        v._blink.stop()
        v._blink_on = False
        v._timer.stop()
        v._debounce.stop()
        v.repaint()
        QTest.qWait(30)
        # 1) 一次局部 update 只处理相交行
        v.painted.clear()
        row = 4
        v.update(0, int(row * v._cell_h), v._content_width(), 1)
        QTest.qWait(60)
        self.assertIn(row, v.painted)
        self.assertTrue(set(v.painted) <= {row - 1, row, row + 1})
        # 说明：Qt 6.11 的 QWidget.render(target, ..., QRegion) 会先贴
        # backing store/背景，区域外无法保持哨兵色；同一控件内 render
        # 行区域也不能稳定复现“只画该行”。因此“只处理相交行”由上面的
        # CountingView 断言；真实 DPR 的金字塔在 b9_dpr_render.py。
        v.close()
        v.deleteLater()


class TestMetrics(Base):
    def test_repeated_recompute_is_stable(self):
        for dpr in (1.0, 1.25, 1.5, 2.0):
            v = TerminalView()
            v.resize(800, 480)
            v.show()
            v.devicePixelRatioF = lambda d=dpr: d
            vals = []
            for _ in range(3):
                v._recompute_metrics()
                vals.append((round(v._cell_w, 6),
                             round(v._font.letterSpacing(), 6),
                             round(v._fm.horizontalAdvance("M"), 6)))
            self.assertEqual(len(set(vals)), 1, f"DPR {dpr}: {vals}")
            self.assertAlmostEqual(vals[0][2], vals[0][0], delta=0.05,
                                   msg=f"DPR {dpr}: advance != cell_w")
            v.close()
            v.deleteLater()

    def test_ink_centroid_matches_cell_center(self):
        if _mono_family() == "monospace":
            self.skipTest("offscreen 没有等宽字体，字形全是 tofu，无法量墨迹")
        from PySide6.QtGui import QColor
        for dpr in (1.0, 1.25, 1.5, 2.0):
            v = TerminalView()
            v.devicePixelRatioF = lambda d=dpr: d
            v._recompute_metrics()
            v._recompute_metrics()          # 第二次曾把间距算成 0
            cols = 80
            v.resize(int(cols * v._cell_w + v._sb.sizeHint().width()),
                     int(8 * v._cell_h))
            v.show()
            s = FakeSession()
            v.attach_session(s)
            s.push(b"\x1b[H" + b"|" * cols)
            QTest.qWait(120)
            v._blink.stop()
            v._blink_on = False
            img = v.grab().toImage()
            ratio = img.width() / max(1, v.width())
            for col in range(cols):
                x0 = int(col * v._cell_w * ratio)
                x1 = int((col + 1) * v._cell_w * ratio)
                xs = []
                for x in range(x0, min(x1, img.width())):
                    for y in range(0, int(v._cell_h * ratio)):
                        c = img.pixelColor(x, y)
                        if (c.red() + c.green() + c.blue()) > 180:
                            xs.append(x)
                self.assertTrue(xs, f"dpr={dpr} col={col} no ink")
                cx = sum(xs) / len(xs)
                want = (col + 0.5) * v._cell_w * ratio
                self.assertLessEqual(abs(cx - want), 1.5,
                                     f"dpr={dpr} col={col} cx={cx} want={want}")
            v.close()
            v.deleteLater()


class TestPassthroughShortcuts(unittest.TestCase):
    def test_passthrough_ctrl_backtick(self):
        win = QMainWindow()
        v = TerminalView()
        win.setCentralWidget(v)
        win.resize(600, 400)
        win.show()
        v.setFocus()
        QTest.qWait(80)
        fired = []
        sc = QShortcut(QKeySequence("Ctrl+`"), win)
        sc.activated.connect(lambda: fired.append("backtick"))
        sc2 = QShortcut(QKeySequence("Ctrl+W"), win)
        sc2.activated.connect(lambda: fired.append("w"))
        v.setFocus()
        QTest.keyClick(v, Qt.Key_QuoteLeft, Qt.ControlModifier)
        QTest.qWait(50)
        self.assertEqual(fired, [])
        self.assertTrue(hasattr(v, "set_passthrough_shortcuts"))
        v.set_passthrough_shortcuts([QKeySequence("Ctrl+`")])
        QTest.keyClick(v, Qt.Key_QuoteLeft, Qt.ControlModifier)
        QTest.qWait(50)
        self.assertEqual(fired, ["backtick"])
        QTest.keyClick(v, Qt.Key_W, Qt.ControlModifier)
        QTest.qWait(50)
        self.assertEqual(fired, ["backtick"])
        win.close()
        win.deleteLater()


class TestContextMenu(Base):
    def test_select_all_includes_scrollback_and_paste_disabled(self):
        v, s = self.make()
        for i in range(60):
            s.push(f"L{i}\r\n".encode())
        QTest.qWait(100)
        v._viewport = v._viewport.scroll(10, v._frame.scrollback_len)
        self.assertTrue(hasattr(v, "_build_context_menu"))
        QApplication.clipboard().clear()
        menu = v._build_context_menu()
        actions = {a.text(): a for a in menu.actions() if a.text()}
        self.assertFalse(actions["粘贴"].isEnabled())
        actions["全选"].trigger()
        total = v._model.scrollback_total
        self.assertEqual(v._selection.start.line,
                         total - v._frame.scrollback_len)
        self.assertEqual(v._selection.end.line, total + v._frame.rows - 1)
        menu.deleteLater()


class TestDeviceQueries(Base):
    def test_dsr_and_da_are_answered(self):
        v, s = self.make()
        s.push(b"\x1b[2;3H\x1b[6n")
        QTest.qWait(80)
        self.assertIn(b"\x1b[2;3R", s.writes)
        s.push(b"\x1b[c")
        QTest.qWait(60)
        self.assertIn(b"\x1b[?6c", s.writes)
        s.push(b"\x1b[0c")
        QTest.qWait(60)
        self.assertGreaterEqual(s.writes.count(b"\x1b[?6c"), 2)

    def test_query_without_session_does_not_raise(self):
        v = TerminalView()
        v._model.feed(b"\x1b[6n")
        v.show()
        QTest.qWait(30)

    def test_query_does_not_scroll(self):
        v, s = self.make()
        for i in range(100):
            s.push(f"L{i}\r\n".encode())
        QTest.qWait(100)
        v._viewport = v._viewport.scroll(20, v._frame.scrollback_len)
        before = v._viewport.offset
        s.push(b"\x1b[6n")
        QTest.qWait(60)
        self.assertEqual(v._viewport.offset, before)


class TestSessionResize(Base):
    def test_resize_before_connect_is_applied_on_start(self):
        import queue
        from vmgui.term import SshPtySession

        class Ch:
            def __init__(self):
                self.q = queue.Queue()
                self.sent = []
                self.resized = []

            def recv(self, n):
                item = self.q.get(timeout=2)
                return b"" if item is None else item

            def sendall(self, data):
                self.sent.append(bytes(data))

            def resize_pty(self, width, height):
                self.resized.append((width, height))

            def close(self):
                self.q.put(None)

        class Cl:
            def get_transport(self):
                return None

            def close(self):
                pass

        ch = Ch()

        def connect(cols, rows):
            time.sleep(0.2)
            return Cl(), ch

        s = SshPtySession(port=2222, keys=["k"], connect=connect)
        ready = []
        s.start_async(80, 24, lambda: ready.append(1))
        time.sleep(0.05)
        s.resize(120, 30)
        deadline = time.time() + 2
        while not ready and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(ready, [1])
        self.assertEqual(ch.resized, [(120, 30)])
        self.assertEqual(s.size, (120, 30))
        s.close()


class TestIME(Base):
    def test_commit_and_new_preedit_same_event(self):
        v, s = self.make()
        before = len(s.writes)
        e = QInputMethodEvent("hao", [])
        e.setCommitString("你")
        v.inputMethodEvent(e)
        self.assertEqual(s.writes[before:], ["你".encode("utf-8")])
        self.assertEqual(v._preedit, "hao")
        self.assertEqual(v._preedit_cursor, 3)

    def test_candidate_rect_follows_preedit_width(self):
        v, s = self.make()
        s.push(b"\x1b[H")
        QTest.qWait(60)
        cw = v._cell_w
        for pre, cells in (("ni", 2), ("你好", 4), ("a你", 3)):
            v.inputMethodEvent(QInputMethodEvent(pre, []))
            rect = v.inputMethodQuery(Qt.ImCursorRectangle)
            self.assertEqual(rect.x(), int(cells * cw), pre)
        attr = QInputMethodEvent.Attribute(QInputMethodEvent.Cursor, 1, 0, 0)
        v.inputMethodEvent(QInputMethodEvent("ni", [attr]))
        self.assertEqual(v.inputMethodQuery(Qt.ImCursorRectangle).x(),
                         int(1 * cw))
        e = QInputMethodEvent("", [])
        e.setCommitString("你")
        v.inputMethodEvent(e)
        self.assertEqual(v.inputMethodQuery(Qt.ImCursorRectangle).x(), 0)

    def test_preedit_overlay_and_focus_out(self):
        class PaintView(TerminalView):
            def __init__(self):
                super().__init__()
                self.preedits = []

            def _paint_preedit(self, p):
                self.preedits.append(self._preedit)
                super()._paint_preedit(p)

        v = PaintView()
        v.resize(800, 480)
        v.show()
        s = FakeSession()
        v.attach_session(s)
        s.push(b"\x1b[HXXXX")
        QTest.qWait(80)
        v._blink.stop()
        v._blink_on = False
        v.inputMethodEvent(QInputMethodEvent("ni", []))
        v.update()
        QTest.qWait(60)
        self.assertIn("ni", v.preedits)
        v.focusOutEvent(QFocusEvent(QEvent.FocusOut))
        self.assertEqual(v._preedit, "")
        self.assertEqual(v._preedit_cursor, 0)

    def test_candidate_rect_is_logical_pixels(self):
        v = TerminalView()
        v.devicePixelRatioF = lambda: 1.5
        v._recompute_metrics()
        v.resize(400, 200)
        v.show()
        s = FakeSession()
        v.attach_session(s)
        s.push(b"\x1b[H")
        QTest.qWait(60)
        v.inputMethodEvent(QInputMethodEvent("a你", []))
        rect = v.inputMethodQuery(Qt.ImCursorRectangle)
        self.assertEqual(rect.x(), int(3 * v._cell_w))
        self.assertLess(rect.x(), 3 * v._cell_w * 1.5 + 1)

    def test_preedit_longer_than_remaining_cells_is_clipped(self):
        v, s = self.make()
        cols = v._model.cols
        s.push(f"\x1b[1;{cols}H".encode())   # 光标在最后一列
        QTest.qWait(80)
        cw = v._cell_w
        last = v._frame.cols - 1
        v.inputMethodEvent(QInputMethodEvent("你好", []))  # 4 格
        rect = v.inputMethodQuery(Qt.ImCursorRectangle)
        self.assertEqual(rect.x(), int(last * cw))  # 夹在最后一列
        # 预编辑中途失焦：清空并回到光标
        v.inputMethodEvent(QInputMethodEvent("ni", []))
        v.focusOutEvent(QFocusEvent(QEvent.FocusOut))
        self.assertEqual(v._preedit, "")
        self.assertEqual(v.inputMethodQuery(Qt.ImCursorRectangle).x(),
                         int(last * cw))
