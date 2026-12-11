"""U4a.1：控制台窗口高度可调（滚动区、屏幕夹取、用户尺寸不被覆盖）。

先写测试：当前代码（U4a）窗口最小高 877，本文件 C1/C2/C3 应失败。

    python -m unittest vmgui.tests.test_window_scroll
    QT_SCALE_FACTOR=1.5 python -m unittest vmgui.tests.test_window_scroll
"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QRect, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QFrame, QScrollArea  # noqa: E402

from vmgui.backends.base import Frame  # noqa: E402
from vmgui.console import theme  # noqa: E402
from vmgui.tests.window_base import WindowTestBase  # noqa: E402

MAX_MIN_HEIGHT = 560


class Base(WindowTestBase):
    def _window(self, running=False, width=1280, height=860, show=True,
                do_resize=True):
        return self.make_window(running=running, width=width, height=height,
                                show=show, resize=do_resize)

    def _pages(self, win):
        return [(i, win.tabs.tabText(i), win.tabs.widget(i))
                for i in range(win.tabs.count())]


class TestMinHeight(Base):
    """C1：7 个标签页 × 停止/运行，窗口最小高 ≤ 560。"""

    def _check_state(self, running):
        win = self._window(running=running)
        bad = []
        for index, name, _page in self._pages(win):
            win.tabs.setCurrentIndex(index)
            QTest.qWait(60)
            height = win.minimumSizeHint().height()
            if height > MAX_MIN_HEIGHT:
                bad.append(f"{'running' if running else 'stopped'}:{name} "
                           f"minHint={height}")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_min_height_stopped(self):
        self._check_state(False)

    def test_min_height_running(self):
        self._check_state(True)

    def test_every_tab_is_scrollable_page(self):
        win = self._window()
        for _index, name, page in self._pages(win):
            self.assertIsInstance(page, QScrollArea, f"{name} 页没有滚动区")
            self.assertTrue(page.widgetResizable(), name)
            self.assertEqual(page.frameShape(), QFrame.NoFrame, name)
            self.assertEqual(page.horizontalScrollBarPolicy(),
                             Qt.ScrollBarAlwaysOff, name)

    def test_log_panes_and_canvas_have_lower_floors(self):
        win = self._window()
        self.assertGreaterEqual(win.serial.minimumHeight(), 120)
        self.assertGreaterEqual(win.cmdlog.minimumHeight(), 120)
        self.assertGreaterEqual(win.canvas.minimumHeight(), 160)


class TestResizeSequence(Base):
    """C2：800/700/600/500/400 每一步 = max(h, 最小高度)。"""

    def test_sequence(self):
        win = self._window()
        floor = max(win.minimumHeight(), win.minimumSizeHint().height())
        self.assertGreaterEqual(floor, 420)
        for target in (800, 700, 600, 500, 400):
            win.resize(1280, target)
            self.app.processEvents()
            QTest.qWait(200)
            want = max(target, floor)
            self.assertEqual(win.height(), want,
                             f"resize(1280,{target}) -> {win.height()}")


class FakeScreen:
    def __init__(self, width, height):
        self._geo = QRect(0, 0, width, height)

    def availableGeometry(self):
        return self._geo

    def geometry(self):
        return self._geo

    def size(self):
        return self._geo.size()


class TestScreenClamp(Base):
    """C3：可用高度 680 时 show 后窗口不超过 680，标题栏在屏内。"""

    def test_clamped_to_available_height(self):
        win = self._window(show=False)
        win.screen = lambda: FakeScreen(1280, 680)
        win.resize(1280, 860)
        win.show()
        win.activateWindow()
        QTest.qWait(300)
        self.assertLessEqual(win.height(), 680)
        fg = win.frameGeometry()
        self.assertGreaterEqual(fg.y(), 0, "标题栏跑到屏外上侧")
        self.assertLess(fg.y(), 680, "标题栏跑到屏外下侧")


class TestNoBounce(Base):
    """C4：用户改过高度后，换包/缩放/帧/侧栏开合都不得改高度。"""

    def _trigger(self, win, name, fn):
        before = win.height()
        fn()
        self.app.processEvents()
        QTest.qWait(200)
        self.assertEqual(win.height(), before, f"{name} 改了用户高度")

    def test_triggers_keep_user_height(self):
        win = self._window()
        win.resize(1280, 700)
        self.app.processEvents()
        QTest.qWait(200)
        self.assertEqual(win.height(), 700, "用户高度没能生效")
        frame = Frame(pixels=bytes((40, 60, 90)) * (960 * 480), width=960,
                      height=480, stride=960 * 3, fmt="rgb888")
        self._trigger(win, "frame", lambda: win._on_frame(frame))
        self._trigger(win, "resolution", lambda: win._on_resolution(960, 480))
        self._trigger(win, "_fit_window", win._fit_window)
        self._trigger(win, "zoom 1.0", lambda: win._set_zoom(1.0))
        self._trigger(win, "zoom fit", lambda: win._set_zoom(None))
        self._trigger(win, "drawer close", lambda: win._toggle_drawer(False))
        self._trigger(win, "drawer open", lambda: win._toggle_drawer(True))
        self._trigger(win, "apply_pack", lambda: win._apply_pack("p5"))
        self._trigger(win, "refit frame",
                      lambda: (setattr(win, "_refit_next_frame", True),
                               win._on_frame(frame)))


class TestHeightFloor(Base):
    """U4b 0.1：最小高度 420，且 420 下每页仍可用。"""

    def test_floor(self):
        win = self._window()
        self.assertGreaterEqual(win.minimumHeight(), 420)
        self.assertLessEqual(win.minimumHeight(), MAX_MIN_HEIGHT)
        win.resize(1280, 300)
        self.app.processEvents()
        QTest.qWait(200)
        self.assertEqual(win.height(), 420)

    def test_every_page_usable_at_420(self):
        win = self._window(width=1280, height=420)
        win.resize(1280, 420)
        self.app.processEvents()
        QTest.qWait(200)
        for index, name, page in self._pages(win):
            win.tabs.setCurrentIndex(index)
            QTest.qWait(120)
            self.assertIsInstance(page, QScrollArea, name)
            bar = page.verticalScrollBar()
            self.assertGreaterEqual(bar.maximum(), 0, name)
        win.tabs.setCurrentIndex(4)
        QTest.qWait(150)
        area = win.machine_page
        bar = area.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0, "420 高时配置页应可滚动")
        bar.setValue(bar.maximum())
        QTest.qWait(100)
        pos = win.btn_fresh.mapTo(area.viewport(), QPoint(0, 0))
        self.assertTrue(area.viewport().rect().contains(pos),
                        "420 高时危险卡片滚到底仍不可见")


class TestDefaultSize(Base):
    """U4c B1：默认窗口不撑高，最多占可用高 85%；纵向溢出要可列出，横向不允许。"""

    def test_default_size_respects_85_percent_and_no_horizontal_scroll(self):
        win = self._window(running=True, show=False, do_resize=False)
        win.screen = lambda: FakeScreen(1920, 1080)
        win.show()
        win.activateWindow()
        QTest.qWait(100)
        win._fit_window()
        self.app.processEvents()
        QTest.qWait(300)
        self.assertFalse(win._user_sized, "默认窗口不应被当成用户调整过")
        self.assertLessEqual(win.height(), int(1080 * 0.85),
                             "默认窗口超过了可用高 85%")
        horizontal = []
        for index, name, page in self._pages(win):
            win.tabs.setCurrentIndex(index)
            QTest.qWait(120)
            if page.horizontalScrollBar().maximum() > 0:
                horizontal.append(f"{name}: 横向 {page.horizontalScrollBar().maximum()} px")
        self.assertEqual(horizontal, [], "默认窗口出现横向滚动：\n" + "\n".join(horizontal))


class TestScroll(Base):
    """C5：配置页滚动条、危险卡片可达、Tab 自动滚到可见。"""

    def test_config_scrolls_and_danger_card_reachable(self):
        win = self._window(width=1280, height=560)
        win.tabs.setCurrentIndex(4)
        QTest.qWait(200)
        area = win.machine_page
        self.assertIsInstance(area, QScrollArea)
        bar = area.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0, "配置页内容高于视口却没有滚动条")
        self.assertTrue(bar.isVisible())
        bar.setValue(bar.maximum())
        QTest.qWait(100)
        card = win.btn_fresh
        pos = card.mapTo(area.viewport(), QPoint(0, 0))
        self.assertTrue(area.viewport().rect().contains(pos), "卡片左上不在视口")
        self.assertTrue(area.viewport().rect().contains(
            QPoint(pos.x() + card.width() - 1, pos.y() + card.height() - 1)),
            "卡片右下不在视口（滚到底仍不可达）")
        self.assertTrue(card.isEnabled(), "停机且有状态盘时卡片应可点")

    def test_tab_focus_scrolls_card_into_view(self):
        win = self._window(width=1280, height=560)
        win.tabs.setCurrentIndex(4)
        QTest.qWait(200)
        area = win.machine_page
        bar = area.verticalScrollBar()
        bar.setValue(0)
        QTest.qWait(80)
        win.btn_fresh.setFocus()
        QTest.qWait(150)
        pos = win.btn_fresh.mapTo(area.viewport(), QPoint(0, 0))
        self.assertTrue(area.viewport().rect().contains(pos),
                        "Tab 到危险按钮后视口没有自动滚到位")
        self.assertGreater(bar.value(), 0)

    def test_vertical_scrollbar_uses_theme(self):
        css = theme.stylesheet()
        self.assertIn("QScrollBar:vertical", css)
        self.assertIn("QScrollBar:horizontal", css)


if __name__ == "__main__":
    unittest.main()
