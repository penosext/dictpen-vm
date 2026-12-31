"""T2.5 A3/B2：空格跳过与增量/整屏像素差分。"""
from __future__ import annotations

import dataclasses
import os
import random
import unittest
from pathlib import Path

REAL = os.environ.get("VMGUI_TEST_REAL_PLATFORM") == "1"
if not REAL:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, QRectF
from PySide6.QtGui import QColor, QImage, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from vmgui.console.term_view import TerminalView
from vmgui.term import FakeSession
from vmgui.term.model import Cell
from vmgui.tests.tiers import slow

APP = QApplication.instance() or QApplication([])
FIX = Path(__file__).resolve().parent / "fixtures" / "term"


class FakePainter:
    def __init__(self):
        self.texts = []

    def fillRect(self, *a, **k):
        pass

    def setFont(self, *a, **k):
        pass

    def setPen(self, *a, **k):
        pass

    def drawText(self, *a, **k):
        self.texts.append(a)


class TestBlankSkip(unittest.TestCase):
    def test_blank_row_does_not_call_draw_text(self):
        v = TerminalView()
        v._cell_w, v._cell_h, v._ascent = 8.0, 16.0, 12.0
        blank = [Cell(" ")] * 80
        p = FakePainter()
        v._paint_row(p, 0, 0, blank, None)
        self.assertEqual(p.texts, [])
        v.close()

    def test_text_row_calls_draw_text(self):
        v = TerminalView()
        v._cell_w, v._cell_h, v._ascent = 8.0, 16.0, 12.0
        p = FakePainter()
        v._paint_row(p, 0, 0, [Cell("a")] * 80, None)
        self.assertGreater(len(p.texts), 0)
        v.close()


class TestAnchor(unittest.TestCase):
    """B3(c)：整串绘制的锚点必须落在 ANCHOR_CELLS 的整数格上。"""

    def test_draw_anchors_are_multiples_of_n(self):
        v = TerminalView()
        v._cell_w, v._cell_h, v._ascent = 8.0, 16.0, 12.0
        v._has_glyph = lambda ch: True
        row = [Cell("a")] * 80
        p = FakePainter()
        v._paint_row(p, 0, 0, row, None)
        xs = [pt.x() for pt in (a[0] for a in p.texts)]
        n = TerminalView.ANCHOR_CELLS
        self.assertEqual(xs, [i * n * v._cell_w for i in range(80 // n)])
        v.close()


class TestCombiningCell(unittest.TestCase):
    """T3 1.1：一个格子里多个码点（e + U+0301）整段画在该格起点，不挪到相邻格。"""

    def _view(self):
        v = TerminalView()
        v._cell_w, v._cell_h, v._ascent = 10.0, 16.0, 12.0
        v._has_glyph = lambda ch: True
        return v

    def test_combining_mark_stays_in_its_cell(self):
        v = self._view()
        p = FakePainter()
        row = [Cell("e\u0301"), Cell("x", fg=(255, 0, 0))] + [Cell(" ")] * 6
        v._paint_row(p, 0, 0, row, None)
        xs = [a[0].x() for a in p.texts]
        texts = [a[1] for a in p.texts]
        self.assertEqual(texts, ["e\u0301", "x"])
        self.assertEqual(xs, [0.0, v._cell_w], "x 必须仍在第 2 格起点")
        v.close()

    def test_x_centroid_unchanged_by_combining_mark(self):
        from PySide6.QtGui import QPainter
        v = self._view()
        base = QImage(40, 16, QImage.Format_ARGB32_Premultiplied)
        base.fill(QColor("#000000"))

        def centroid(cells):
            img = base.copy()
            p = QPainter(img)
            v._paint_row(p, 0, 0, cells, None)
            p.end()
            x0, x1 = int(v._cell_w), int(2 * v._cell_w)
            total = sx = 0.0
            for yy in range(img.height()):
                for xx in range(x0, x1):
                    color = QColor(img.pixel(xx, yy))
                    weight = color.red() + color.green() + color.blue()
                    if weight:
                        total += weight
                        sx += xx * weight
            return sx / total if total else 0.0

        plain = [Cell("e"), Cell("x", fg=(255, 0, 0))] + [Cell(" ")] * 2
        combined = [Cell("e\u0301"), Cell("x", fg=(255, 0, 0))] + [Cell(" ")] * 2
        self.assertAlmostEqual(centroid(plain), centroid(combined), delta=0.6,
                               msg="组合字符不得改变第 2 格 x 的墨迹重心")
        v.close()


class TestPartialClip(unittest.TestCase):
    def setUp(self):
        self.v = TerminalView()
        self.addCleanup(self.v.close)
        self.v._cell_w, self.v._cell_h, self.v._ascent = 10., 18., 13.
        self.img = QImage(60, 54, QImage.Format_ARGB32_Premultiplied)
        self.img.fill(QColor("magenta"))

    def test_disjoint_updates_preserve_the_gap(self):
        region = QRegion(0, 0, 60, 18).united(QRegion(0, 36, 60, 18))
        untouched = self.img.copy(0, 18, 60, 18)
        self.v.paint_to(self.img, region)
        self.assertEqual(self.img.copy(0, 18, 60, 18), untouched)
        self.assertEqual(self.img.pixelColor(0, 0), self.v._bg())

    def test_adjacent_wide_cell_respects_dirty_region(self):
        self.v._visible_rows = lambda: [(0, (Cell("W", wide=True),)), (1, ())]
        untouched = self.img.copy(0, 0, 60, 18)
        self.v.paint_to(self.img, QRegion(0, 18, 60, 18))
        self.assertEqual(self.img.copy(0, 0, 60, 18), untouched)

    def test_each_preedit_cell_respects_the_original_clip(self):
        self.v._cursor_cell = lambda: (0, 0)
        self.v._paint_cursor = lambda painter: None
        self.v._preedit = "ABC"
        self.v._frame = self.v.model.take_frame()
        self.v._visible_rows = lambda: []
        painted = self.img.copy()
        self.v.paint_to(painted)
        middle = QRect(10, 0, 10, 18)
        expected = self.img.copy()
        self.v.paint_to(self.img, QRegion(middle))
        self.assertEqual(self.img.copy(middle), painted.copy(middle))
        for x in (0, 20):
            self.assertEqual(self.img.copy(x, 0, 10, 18), expected.copy(x, 0, 10, 18))


class OverflowView(TerminalView):
    """模拟中文字形越过行盒 1px，专门验证 ±1 行规则。"""

    def _paint_row(self, p, y, abs_line, row, sel):
        super()._paint_row(p, y, abs_line, row, sel)
        p.fillRect(QRectF(0, y * self._cell_h - 1, 2, 1), QColor("red"))


class TestPaintDifferential(unittest.TestCase):
    def setUp(self):
        self.v = OverflowView()
        self.v.resize(360, 240)
        self.v.show()
        QTest.qWait(80)
        self.s = FakeSession()
        self.v.attach_session(self.s)

    def tearDown(self):
        self.v.close()

    def render(self, image, region=None):
        self.v.paint_to(image, region)
        return image

    def blank(self):
        img = QImage(self.v.width(), self.v.height(),
                     QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        return img

    def hide_cursor(self):
        self.v._preedit = ""
        if self.v._frame is not None:
            x, y, _ = self.v._frame.cursor
            self.v._frame = dataclasses.replace(self.v._frame,
                                                cursor=(x, y, False))

    @slow("逐块比对增量重绘与整屏重绘（含中文宽字符，约 3.6 s）")
    def test_incremental_matches_full(self):
        rng_chunks = random.Random(7)
        rng_ops = random.Random(11)

        def piece(i):
            row = 1 + (i * 7) % 22
            col = 1 + (i * 11) % 60
            text = "中" if i % 17 == 0 else "abc"
            tail = "\x1b[K" if i % 5 == 0 else ""
            return f"\x1b[{row};{col}H{text}{tail}".encode()

        data = ((FIX / "vi_enter.raw").read_bytes() + b"\x1b[?1049l"
                + b"".join(piece(i) for i in range(12000)))
        chunks = []
        pos = 0
        while pos < len(data):
            size = rng_chunks.randint(1, 2048)
            chunks.append(data[pos:pos + size])
            pos += size
        prev = None
        groups = 0
        for idx, chunk in enumerate(chunks):
            self.s.push(chunk)
            self.v._pump()
            self.hide_cursor()
            if rng_ops.random() < 0.04:
                self.v.resize(rng_ops.choice((300, 360, 420)),
                              rng_ops.choice((200, 240, 280)))
                QTest.qWait(20)
                prev = None
            frame = self.v._frame
            if prev is None or len(frame.dirty) >= frame.rows:
                full = self.render(self.blank())
                prev = full
            else:
                full = self.render(self.blank())
                inc = prev.copy()
                ys = [y for y in frame.dirty if 0 <= y < frame.rows]
                if ys:
                    y0, y1 = min(ys), max(ys)
                    ch = self.v._cell_h
                    rect = QRect(0, int(max(0, y0) * ch),
                                 self.v.width(),
                                 int((y1 - y0 + 1) * ch))
                    self.render(inc, QRegion(rect))
                else:
                    inc = full
                self.assertEqual(inc, full, f"group={idx}")
                prev = full
            groups += 1
        self.assertGreaterEqual(groups, 100)


if __name__ == "__main__":
    unittest.main()
