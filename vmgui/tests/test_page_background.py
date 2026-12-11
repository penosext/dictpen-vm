"""U4c H1.2：七个标签页与命令页输入条的底色必须是令牌色（不许露系统浅灰）。

覆盖：7 页 × {停止, 运行}；每页取视口左下、右下、底部中点三个 9×9 色块的主色，
必须是 bg / bg_panel / bg_sunken 之一。DPR 由 QT_SCALE_FACTOR 决定，1.0 与 1.5
各跑一遍本文件。
"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402

from vmgui.console import theme  # noqa: E402
from vmgui.tests.window_base import WindowTestBase  # noqa: E402

TOKENS = {theme.TOKENS[name].lower()
          for name in ("bg", "bg_panel", "bg_sunken")}


def _mode_color(img, ratio, x, y, half=4):
    """取 (x, y) 周围 9×9 的主色，避开文字/抗锯齿的少数像素。"""
    counts = {}
    for dx in range(-half, half + 1):
        for dy in range(-half, half + 1):
            px = int(round((x + dx) * ratio))
            py = int(round((y + dy) * ratio))
            if 0 <= px < img.width() and 0 <= py < img.height():
                color = QColor(img.pixel(px, py)).name().lower()
                counts[color] = counts.get(color, 0) + 1
    if not counts:
        return None
    return max(counts, key=counts.get)


class TestPageBackground(WindowTestBase):
    def _check_pages(self, running: bool):
        win = self.make_window(running=running, width=1280, height=1000)
        img = QWidget.grab(win).toImage()
        ratio = img.width() / max(1, win.width())
        bad = []
        for index in range(win.tabs.count()):
            win.tabs.setCurrentIndex(index)
            QTest.qWait(80)
            area = win.tabs.widget(index)
            vp = area.viewport()
            origin = vp.mapTo(win, QPoint(0, 0))
            rect = (origin.x(), origin.y(), vp.width(), vp.height())
            left = (rect[0] + 6, rect[1] + rect[3] - 7)
            right = (rect[0] + rect[2] - 7, rect[1] + rect[3] - 7)
            mid = (rect[0] + rect[2] // 2, rect[1] + rect[3] - 7)
            for label, point in (("left", left), ("mid", mid),
                                 ("right", right)):
                color = _mode_color(img, ratio, *point)
                if color not in TOKENS:
                    bad.append(f"{win.tabs.tabText(index)} [{label}] "
                               f"{color} @ {point}")
        return bad

    def test_seven_page_bottoms_are_token_colors(self):
        bad = self._check_pages(False) + self._check_pages(True)
        self.assertEqual(bad, [], "页面底部露出非令牌底色：\n" + "\n".join(bad))

    def test_command_input_strip_container_is_token_color(self):
        win = self.make_window(running=True, width=1280, height=1000)
        win.tabs.setCurrentIndex(2)
        QTest.qWait(120)
        img = QWidget.grab(win).toImage()
        ratio = img.width() / max(1, win.width())
        shell = win.shell_in
        top_left = shell.mapTo(win, QPoint(0, 0))
        # 输入框上方那条留白（QHBoxLayout 的 4+2 px 边距），就是浅灰带。
        y = top_left.y() - 3
        points = (("left", top_left.x() + 6),
                  ("mid", top_left.x() + shell.width() // 2),
                  ("right", top_left.x() + shell.width() - 7))
        bad = []
        for label, x in points:
            color = _mode_color(img, ratio, x, y, half=1)
            if color not in TOKENS:
                bad.append(f"命令页输入条 [{label}] {color} @ ({x}, {y})")
        self.assertEqual(bad, [], "命令页输入条容器露出非令牌底色：\n"
                         + "\n".join(bad))

    def test_scrollbar_groove_is_token_color(self):
        """H1.3：滚动条槽也必须落在令牌色里（原先透明，会透出浅灰）。"""
        win = self.make_window(running=True, width=1280, height=420)
        win.tabs.setCurrentIndex(4)
        QTest.qWait(150)
        area = win.tabs.widget(4)
        bar = area.verticalScrollBar()
        self.assertTrue(bar.isVisible(), "内容超长时应有纵向滚动条")
        bar.setValue(0)
        QTest.qWait(60)
        img = QWidget.grab(win).toImage()
        ratio = img.width() / max(1, win.width())
        point = bar.mapTo(win, QPoint(bar.width() // 2, bar.height() - 4))
        color = _mode_color(img, ratio, point.x(), point.y(), half=2)
        self.assertIn(color, TOKENS, f"滚动条槽颜色 {color} 不是令牌色")


if __name__ == "__main__":
    unittest.main()
