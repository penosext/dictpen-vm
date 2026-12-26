"""T2.4 A：视图缓存 vs 模型快照差分。"""
from __future__ import annotations

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import random
import unittest
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from vmgui.console.term_view import TerminalView
from vmgui.term import FakeSession
from vmgui.tests.tiers import slow

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "vmgui" / "tests" / "fixtures" / "term"
APP = QApplication.instance() or QApplication([])


class Base(unittest.TestCase):
    def make(self):
        v = TerminalView()
        s = FakeSession()
        v.attach_session(s)
        v.resize(800, 480)
        v.show()
        QTest.qWait(80)
        return v, s

    def tearDown(self):
        for w in QApplication.topLevelWidgets():
            w.close()
            w.deleteLater()
        QApplication.processEvents()


class TestDifferential(Base):
    def check(self, chunks, seed=1234, label=""):
        v, s = self.make()
        rng = random.Random(seed)
        first_bad = None
        step = 0

        def verify():
            """A1/A4：每次 _pump 之后立刻取模型快照逐行比对。"""
            snap = v._model.snapshot()
            frame = v._frame
            if frame is None:
                return None
            if v._viewport.following:
                for y in range(frame.rows):
                    if tuple(v._rows_cache[y]) != tuple(snap[y]):
                        return (step, y, "rows_cache", label)
                vis = v._visible_rows()
                for y, (abs_line, row) in enumerate(vis):
                    if tuple(row) != tuple(snap[y]):
                        return (step, y, "visible", label)
            else:
                top = v._viewport.top_absolute()
                hist_count = max(0, min(frame.rows,
                                       v._model.scrollback_total - top))
                if hist_count:
                    _start, rows = v._model.scrollback_rows_abs(top, hist_count)
                    vis = v._visible_rows()
                    for i, row in enumerate(rows):
                        if tuple(vis[i][1]) != tuple(row):
                            return (step, i, "history", label)
            return None

        def pump():
            v._pump()
            return verify()

        for data in chunks:
            step += 1
            s.push(data)
            if rng.random() < 0.5:
                first_bad = pump()
                if first_bad:
                    break
            if rng.random() < 0.08:
                cols = rng.choice([40, 60, 80, 100])
                rows = rng.choice([12, 16, 24, 30])
                v._pending_grid = (cols, rows)
                v._apply_size()
                first_bad = pump()
                if first_bad:
                    break
            if rng.random() < 0.08:
                length = v._frame.scrollback_len if v._frame else 0
                v._viewport = v._viewport.scroll(
                    rng.randint(1, max(1, length)), length)
                first_bad = pump()
                if first_bad:
                    break
            if rng.random() < 0.05:       # 再回到底部
                v._viewport = v._viewport.to_bottom()
                v._sync_scrollbar()
                first_bad = pump()
                if first_bad:
                    break
            first_bad = pump()
            if first_bad:
                break
        v.close()
        v.deleteLater()
        return first_bad

    @staticmethod
    def random_chunks(data, seed):
        """D1：固定种子、1–2048 字节混合块，覆盖全部字节。"""
        rng = random.Random(seed)
        out = []
        pos = 0
        while pos < len(data):
            size = rng.randint(1, 2048)
            out.append(data[pos:pos + size])
            pos += size
        return out

    def test_all_fixtures_random_chunks(self):
        data = b"".join(p.read_bytes() for p in sorted(FIX.glob("*.raw")))
        self.assertIsNone(self.check(self.random_chunks(data, 7), 7,
                                     "all-fixtures"))

    @slow("400 块 scroll/alt/光标混合流做差分回放，每块都比全量重绘（约 11 s）")
    def test_synthetic_scroll_edits_alt_resize(self):
        rng = random.Random(99)
        chunks = []
        for i in range(400):
            kind = rng.randrange(8)
            if kind == 0:
                chunks.append(b"\x1b[H")
            elif kind == 1:
                chunks.append(b"\x1b[K")
            elif kind == 2:
                chunks.append(b"\x1b[J")
            elif kind == 3:
                chunks.append(b"\x1b[?1049h")
            elif kind == 4:
                chunks.append(b"\x1b[?1049l")
            elif kind == 5:
                chunks.append(f"\x1b[{rng.randint(1, 20)};{rng.randint(1, 70)}H"
                              .encode())
            else:
                line = (f"{i:04d} " + "x" * rng.randint(0, 60) + "\r\n").encode()
                chunks.append(line)
            if rng.random() < 0.2:
                chunks.append(b"\r\n" * rng.randint(1, 4))
        self.assertIsNone(self.check(chunks, 22, "synthetic"))

    def test_synthetic_random_chunks_second_seed(self):
        """D1：另一固定种子的 1–2048 混合块，压同一段合成输入。"""
        rng = random.Random(5)
        parts = []
        for i in range(300):
            parts.append((f"{i:04d} " + "y" * rng.randint(0, 60) + "\r\n").encode())
            if i % 5 == 0:
                parts.append(b"\x1b[K")
            if i % 11 == 0:
                parts.append(b"\x1b[?1049h")
            if i % 13 == 0:
                parts.append(b"\x1b[?1049l")
            if i % 17 == 0:
                parts.append(f"\x1b[{rng.randint(1, 20)};{rng.randint(1, 70)}H"
                             .encode())
        data = b"".join(parts)
        self.assertIsNone(self.check(self.random_chunks(data, 5), 5,
                                     "synthetic-random"))

    def test_tab_is_one_write(self):
        v, s = self.make()
        QTest.keyClick(v, Qt.Key_Tab)
        self.assertEqual(s.writes, [b"\t"])
        for key in (Qt.Key_Return, Qt.Key_Backspace,
                    Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right):
            before = len(s.writes)
            QTest.keyClick(v, key)
            self.assertEqual(len(s.writes), before + 1,
                             f"{key} writes={s.writes[before:]}")
        self.assertEqual(s.writes, [
            b"\t", b"\r", b"\x7f",
            b"\x1b[A", b"\x1b[B", b"\x1b[D", b"\x1b[C",
        ])
