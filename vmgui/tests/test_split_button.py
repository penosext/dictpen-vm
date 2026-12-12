"""U4e B3：分裂按钮的像素规格（DPR 1.0 与 1.5 同一个测试体）。

    python -m unittest vmgui.tests.test_split_button
    QT_SCALE_FACTOR=1.5 python -m unittest vmgui.tests.test_split_button

坐标一律按**逻辑像素**断言，内部乘 devicePixelRatio，所以两种 DPR 跑同一套数。
"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt          # noqa: E402
from PySide6.QtGui import QAction, QColor, QMouseEvent          # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu               # noqa: E402

from vmgui.console import split_button as SB                    # noqa: E402
from vmgui.console import theme                                 # noqa: E402
from vmgui.console.split_button import SplitToolButton          # noqa: E402


def _near(color: QColor, hex_value: str, tol: int = 10) -> bool:
    target = QColor(hex_value)
    return (abs(color.red() - target.red()) <= tol
            and abs(color.green() - target.green()) <= tol
            and abs(color.blue() - target.blue()) <= tol)


class SplitButtonTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        theme.apply(cls.app)

    def make(self, kind="primary", main_enabled=True, text="启动"):
        btn = SplitToolButton()
        act = QAction(text, btn)
        btn.setDefaultAction(act)
        menu = QMenu(btn)
        menu.addAction("启动时预加载扫描翻译")
        btn.setMenu(menu)
        if not main_enabled:
            act.setEnabled(False)
        if kind:
            btn.setProperty("kind", kind)
        btn.setFixedSize(btn.sizeHint())     # 固定尺寸：两次截图必须同宽同高才好逐像素比
        btn.show()
        btn.clearFocus()                 # 焦点环是另一条规格，别混进分隔线/底色的取样
        btn._hover = SB.SEG_NONE         # show() 可能带进一次 Enter，悬停状态由用例自己摆
        btn.update()
        self.app.processEvents()
        self.addCleanup(btn.close)
        return btn

    def shot(self, btn) -> tuple:
        image = btn.grab().toImage()
        return image, image.devicePixelRatio()

    @staticmethod
    def px(image, dpr, x, y) -> QColor:
        return QColor(image.pixel(int(round(x * dpr)), int(round(y * dpr))))

    def separator_x(self, btn, image, dpr, y=None) -> int:
        """在 [w-24, w-14] 里找最接近 hairline 的一列（分隔线）。"""
        y = (btn.height() // 2) if y is None else y
        hair = QColor(theme.TOKENS["hairline"])
        hair_hi = QColor(theme.TOKENS["hairline_hi"])

        def dist(color):
            return min(abs(color.red() - hair.red()) + abs(color.green() - hair.green())
                       + abs(color.blue() - hair.blue()),
                       abs(color.red() - hair_hi.red())
                       + abs(color.green() - hair_hi.green())
                       + abs(color.blue() - hair_hi.blue()))

        best, best_d = -1, 10 ** 9
        for x in range(max(1, btn.width() - 40), btn.width() - 1):
            d = dist(self.px(image, dpr, x, y))
            if d < best_d:
                best, best_d = x, d
        return best if best_d <= 120 else -1


class TestGeometry(SplitButtonTestBase):
    def test_min_height_matches_toolbar_buttons(self):
        btn = self.make()
        self.assertGreaterEqual(btn.height(), theme.MIN_CONTROL_HEIGHT)
        self.assertGreaterEqual(btn.sizeHint().height(),
                                theme.MIN_CONTROL_HEIGHT)

    def test_arrow_segment_width(self):
        btn = self.make()
        image, dpr = self.shot(btn)
        sep = self.separator_x(btn, image, dpr)
        self.assertGreaterEqual(sep, 0, "找不到分隔线")
        arrow_w = btn.width() - sep
        self.assertGreaterEqual(arrow_w, 18, f"箭头段太窄：{arrow_w}")
        self.assertLessEqual(arrow_w, 22, f"箭头段太宽：{arrow_w}")

    def test_separator_runs_whole_height(self):
        """整高连续（最外 2 行是焦点环的地盘：环画在内容之上，见 test_focus_ring）。"""
        btn = self.make()
        image, dpr = self.shot(btn)
        sep = self.separator_x(btn, image, dpr)
        self.assertGreaterEqual(sep, 0)
        hair = QColor(theme.TOKENS["hairline"])
        for y in range(2, btn.height() - 2):
            color = self.px(image, dpr, sep, y)
            dist = (abs(color.red() - hair.red()) + abs(color.green() - hair.green())
                    + abs(color.blue() - hair.blue()))
            self.assertLessEqual(dist, 200, f"分隔线在 y={y} 断了：{color.name()}")

    def test_both_segments_share_top_and_bottom_rows(self):
        btn = self.make()
        image, dpr = self.shot(btn)
        sep = self.separator_x(btn, image, dpr)
        bg = QColor(theme.TOKENS["bg_panel"])

        def span(x):
            rows = [y for y in range(btn.height())
                    if not _near(self.px(image, dpr, x, y), bg.name(), 4)]
            return (min(rows), max(rows)) if rows else None

        self.assertEqual(span(4), span(btn.width() - 6),
                         "两段上下边缘不一致")


class TestSegments(SplitButtonTestBase):
    def _hover(self, btn, x):
        QApplication.sendEvent(btn, QEvent(QEvent.Enter))
        event = QMouseEvent(QEvent.MouseMove, QPointF(x, btn.height() / 2),
                            QPointF(x, btn.height() / 2), Qt.NoButton,
                            Qt.NoButton, Qt.NoModifier)
        QApplication.sendEvent(btn, event)
        self.app.processEvents()

    def _region(self, image, dpr, x0, x1):
        out = []
        for y in range(image.height()):
            for x in range(int(x0 * dpr), int(x1 * dpr)):
                out.append(image.pixel(x, y))
        return out

    def test_enter_sets_main_hover(self):
        btn = self.make(kind="text")
        QApplication.sendEvent(btn, QEvent(QEvent.Enter))
        self.assertEqual(btn._hover, SB.SEG_MAIN)

    def test_hover_main_does_not_touch_arrow(self):
        btn = self.make(kind="text")
        btn._hover = SB.SEG_NONE
        btn.update()
        self.app.processEvents()
        base, dpr = self.shot(btn)
        arrow0 = self._region(base, dpr, btn.width() - 18, btn.width() - 1)
        main0 = self._region(base, dpr, 2, btn.width() - 24)
        btn._hover = SB.SEG_MAIN
        btn.update()
        self.app.processEvents()
        hovered, _ = self.shot(btn)
        arrow1 = self._region(hovered, dpr, btn.width() - 18, btn.width() - 1)
        main1 = self._region(hovered, dpr, 2, btn.width() - 24)
        self.assertEqual(arrow0, arrow1, "悬停主段时箭头段像素变了")
        self.assertNotEqual(main0, main1, "悬停主段没反应")

    def test_hover_arrow_does_not_touch_main(self):
        btn = self.make(kind="text")
        btn._hover = SB.SEG_NONE
        btn.update()
        self.app.processEvents()
        base, dpr = self.shot(btn)
        main0 = self._region(base, dpr, 2, btn.width() - 24)
        arrow0 = self._region(base, dpr, btn.width() - 18, btn.width() - 1)
        btn._hover = SB.SEG_ARROW
        btn.update()
        self.app.processEvents()
        hovered, _ = self.shot(btn)
        main1 = self._region(hovered, dpr, 2, btn.width() - 24)
        arrow1 = self._region(hovered, dpr, btn.width() - 18, btn.width() - 1)
        self.assertEqual(main0, main1, "悬停箭头段时主段像素变了")
        self.assertNotEqual(arrow0, arrow1, "悬停箭头段没反应")

    def test_disabled_main_text_is_disabled_but_chevron_is_normal(self):
        btn = self.make(kind="secondary", main_enabled=False)
        image, dpr = self.shot(btn)
        main = [self.px(image, dpr, x, y)
                for y in range(4, btn.height() - 4, 1)
                for x in range(2, btn.width() - 24)]
        arrow = [self.px(image, dpr, x, y)
                 for y in range(4, btn.height() - 4, 1)
                 for x in range(btn.width() - 19, btn.width() - 1)]
        self.assertTrue(any(_near(c, theme.TOKENS["text_disabled"], 4)
                            for c in main), "主段文字不是 text_disabled")
        self.assertFalse(any(_near(c, theme.TOKENS["text"], 3) for c in main),
                         "主段还残留正常字色")
        self.assertTrue(any(_near(c, theme.TOKENS["text"], 4) for c in arrow),
                        "箭头不是正常字色")

    def test_disabled_main_still_opens_menu(self):
        btn = self.make(main_enabled=False)
        opened = []
        btn.menu().aboutToShow.connect(lambda: opened.append(1))
        btn.showMenu()
        self.app.processEvents()
        self.assertTrue(opened, "主段禁用时菜单打不开")
        btn.menu().close()


class TestKeyboard(SplitButtonTestBase):
    def test_alt_down_opens_menu(self):
        from PySide6.QtTest import QTest
        btn = self.make(main_enabled=False)
        opened = []
        btn.menu().aboutToShow.connect(lambda: opened.append(1))
        btn.setFocus()
        QTest.keyPress(btn, Qt.Key_Down, Qt.AltModifier)
        self.app.processEvents()
        self.assertTrue(opened, "Alt+Down 没打开菜单")
        btn.menu().close()


if __name__ == "__main__":
    unittest.main()
