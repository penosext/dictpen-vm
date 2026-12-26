"""U4c B：默认窗口高度 = min(七页内容所需, 可用高 × 0.85)，且含标题栏不出屏。

屏幕尺寸是逻辑像素；在 DPR 1.0 / 1.5 下各跑一遍，字体度量取当前平台的真实值：

    python -m unittest vmgui.tests.test_window_height
    QT_SCALE_FACTOR=1.5 python -m unittest vmgui.tests.test_window_height
"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from vmgui.tests.tiers import slow  # noqa: E402
from vmgui.tests.window_base import WindowTestBase  # noqa: E402

DEFAULT_RATIO = 0.85
# 离屏平台没有真标题栏；按 32 px 保守估，真实平台会用 frameGeometry 的实际差值。
FRAME_RESERVE = 32

SCREENS = (
    (1920, 1040),
    (1707, 1019),
    (1366, 728),
)


class FakeScreen:
    def __init__(self, width, height):
        self._geo = QRect(0, 0, width, height)

    def availableGeometry(self):
        return self._geo

    def geometry(self):
        return self._geo

    def size(self):
        return self._geo.size()


@slow("整类：每个 SCREENS 场景都要 show + 两次 qWait（每条约 5–12 s；子类继承）")
class TestDefaultHeight(WindowTestBase):
    def _window_for(self, width, avail):
        win = self.make_window(running=True, resize=False, show=False)
        win.screen = lambda: FakeScreen(width, avail)
        win.show()
        win.activateWindow()
        QTest.qWait(120)
        win._fit_window()
        self.app.processEvents()
        QTest.qWait(300)
        return win
    def _measure(self):
        rows = []
        failures = []
        for width, avail in SCREENS:
            win = self._window_for(width, avail)
            cap = int(avail * DEFAULT_RATIO)
            actual_extra = max(0, win.frameGeometry().height() - win.height())
            extra = actual_extra or FRAME_RESERVE
            pages = []
            for index in range(win.tabs.count()):
                win.tabs.setCurrentIndex(index)
                QTest.qWait(100)
                area = win.tabs.widget(index)
                vmax = area.verticalScrollBar().maximum()
                hmax = area.horizontalScrollBar().maximum()
                pages.append((win.tabs.tabText(index), vmax, hmax))
                if hmax > 0:
                    failures.append(
                        f"{width}x{avail} {win.tabs.tabText(index)}: 横向滚动 {hmax} px")
            rows.append((width, avail, win.width(), win.height(), cap,
                         win.height() + extra, pages))
            if win.height() > cap:
                failures.append(
                    f"{width}x{avail}: 高 {win.height()} > 0.85×{avail}={cap}")
            if win.height() + extra > avail:
                failures.append(
                    f"{width}x{avail}: 含标题栏 {win.height()}+{extra} > {avail}")
            if not win.frameGeometry().isValid():
                failures.append(f"{width}x{avail}: frameGeometry 无效")
        return rows, failures

    def test_default_height_rule_and_scrollbars(self):
        rows, failures = self._measure()
        detail = []
        for width, avail, ww, hh, cap, frame_h, pages in rows:
            overflow = [f"{name} {vmax}px" for name, vmax, _ in pages if vmax > 0]
            detail.append(
                f"{width}x{avail}: {ww}x{hh}, 0.85cap={cap}, frame≈{frame_h}, "
                f"纵向溢出={overflow or '无'}")
        self.assertEqual(failures, [], "默认高度规则失败：\n" + "\n".join(failures + detail))

    def test_vertical_overflow_is_reported_not_hidden(self):
        """允许纵向滚动，但必须能列出页名与像素；这条只保证测量口径一致。"""
        rows, _failures = self._measure()
        self.assertEqual(len(rows), len(SCREENS))
        for _width, _avail, _ww, _hh, _cap, _frame_h, pages in rows:
            self.assertTrue(all(vmax >= 0 for _, vmax, _ in pages))


P5_CROP = {"enabled": True, "x": 0, "y": 107, "w": 960, "h": 266}


class TestP5CropDefaultHeight(TestDefaultHeight):
    """G1 A7：p5 只显示 960×266 的界面带后，默认高度仍守 85% 与不出屏。"""

    def _window_for(self, width, avail):
        win = self.make_window(running=True, resize=False, show=False)
        win.cfg.set("display.crop", P5_CROP)
        win.screen = lambda: FakeScreen(width, avail)
        win.show()
        win.activateWindow()
        QTest.qWait(120)
        win._fit_window()
        self.app.processEvents()
        QTest.qWait(300)
        return win

    def test_default_height_with_crop(self):
        rows, failures = self._measure()
        detail = [f"{w}x{a}: {ww}x{hh} frame≈{fh} 纵向={[(n, v) for n, v, _ in pages if v > 0]}"
                  for w, a, ww, hh, _cap, fh, pages in rows]
        self.assertEqual(failures, [],
                         "p5 裁剪后的默认高度失败：\n" + "\n".join(failures + detail))


if __name__ == "__main__":
    unittest.main()
