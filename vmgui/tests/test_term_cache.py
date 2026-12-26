"""T2.7 A3：往回翻 10000 行时 run 缓存必须有上限。"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from vmgui.console.term_view import RUN_CACHE_MAX, TerminalView  # noqa: E402
from vmgui.term import FakeSession  # noqa: E402
from vmgui.tests.tiers import slow  # noqa: E402

APP = QApplication.instance() or QApplication([])


class TestRunCacheBound(unittest.TestCase):
    def test_small_sample_scrollback_keeps_cache_bounded(self):
        """T4.1：10000 行那条的快速等价版——刚过上限一点就能看出有没有淘汰。"""
        v = TerminalView()
        s = FakeSession()
        v.attach_session(s)
        v.resize(800, 480)
        v.show()
        QTest.qWait(60)
        lines = RUN_CACHE_MAX + 80
        for i in range(lines):
            v._model.feed((f"{i:05d} history " + "x" * 40 + "\r\n").encode())
            if i % 5 == 0:
                v._pump()
                for row in v._rows_cache:
                    if row:
                        v._runs_for(row)
        v._pump()
        self.assertLessEqual(len(v._run_cache), RUN_CACHE_MAX,
                             f"收到 {lines} 行后缓存 {len(v._run_cache)} 条")
        self.assertGreater(getattr(v, "_run_misses", 0), 0)
        v.close()

    @slow("整类：feed 10000 行 scrollback 并逐段验证缓存上限（约 11 s）")
    def test_scrollback_10000_keeps_cache_bounded(self):
        v = TerminalView()
        s = FakeSession()
        v.attach_session(s)
        v.resize(800, 480)
        v.show()
        QTest.qWait(80)
        for i in range(10000):
            v._model.feed((f"{i:05d} history " + "x" * 40 + "\r\n").encode())
        v._pump()
        img = QImage(v.width(), v.height(), QImage.Format_ARGB32_Premultiplied)
        max_entries = len(v._run_cache)
        top = 0
        length = v._frame.scrollback_total
        step = v._frame.rows
        n = 0
        while top < 10000:
            # 回翻的同时继续收到新输出：活动行对象不断更换，缓存上限才有意义
            for _ in range(3):
                v._model.feed((f"new {n} " + "y" * 40 + "\r\n").encode())
            v._pump()
            for row in v._rows_cache:
                if row:
                    v._runs_for(row)      # 模拟绘制当前活动行（底部屏）
            v._viewport = v._viewport.scroll(min(step, 10000 - top), length)
            v._sync_scrollbar()
            v.paint_to(img)
            max_entries = max(max_entries, len(v._run_cache))
            top += step
            n += 1
        self.assertLessEqual(max_entries, 512)
        self.assertLessEqual(len(v._run_cache), 512)
        self.assertGreater(getattr(v, "_run_misses", 0), 0)
        v.close()


if __name__ == "__main__":
    unittest.main()
