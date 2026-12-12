"""U4e C4：标签栏横向滚动的行为测试（DPR 1.0 / 1.5 同一套断言，坐标按逻辑像素）。

动画一律手动 `strip.step(ms)` 推进，不用真实定时器；默认 reduce_motion=True
（与 window_base 的约定一致），需要缓动的用例自己打开。
"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt                  # noqa: E402
from PySide6.QtGui import QWheelEvent                           # noqa: E402
from PySide6.QtTest import QTest                                # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel              # noqa: E402

from vmgui.console import tabs as TB                            # noqa: E402
from vmgui.console import theme                                 # noqa: E402
from vmgui.console.tabs import ScrollableTabs                   # noqa: E402

LABELS = ("串口", "客机应用", "命令", "文件", "配置", "蓝牙", "声音")


class TabStripTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        theme.apply(cls.app)

    def make(self, width=300):
        tabs = ScrollableTabs()
        for label in LABELS:
            page = QLabel(label)
            tabs.addTab(page, label)
        tabs.resize(width, 160)
        tabs.show()
        self.app.processEvents()
        strip = tabs.strip
        strip.reduce_motion = True                 # 默认：立即滚动（可预期）
        strip.sync()
        self.app.processEvents()
        self.addCleanup(tabs.close)
        return tabs

    def drag(self, strip, start, delta, steps=4):
        bar = strip.bar
        QTest.mousePress(bar, Qt.LeftButton, Qt.NoModifier, start)
        pos = QPoint(start)
        for _ in range(steps):
            pos = QPoint(pos.x() + delta // steps, pos.y())
            event = QApplication.instance()
            from PySide6.QtGui import QMouseEvent
            move = QMouseEvent(QMouseEvent.MouseMove, QPointF(pos),
                               QPointF(bar.mapToGlobal(pos)), Qt.NoButton,
                               Qt.LeftButton, Qt.NoModifier)
            event.sendEvent(bar, move)
        QTest.mouseRelease(bar, Qt.LeftButton, Qt.NoModifier, pos)
        self.app.processEvents()


class TestScroll(TabStripTestBase):
    def test_overflow_exists_at_300(self):
        tabs = self.make(240)
        self.assertGreater(tabs.strip.max_offset(), 0)
        self.assertTrue(tabs.strip.fade_right.isVisible())
        self.assertFalse(tabs.strip.fade_left.isVisible())

    def test_no_overflow_hides_both_fades(self):
        tabs = self.make(600)
        self.assertEqual(tabs.strip.max_offset(), 0)
        self.assertFalse(tabs.strip.fade_left.isVisible())
        self.assertFalse(tabs.strip.fade_right.isVisible())

    def test_middle_overflow_shows_both(self):
        tabs = self.make(240)
        strip = tabs.strip
        strip.set_offset(strip.max_offset() / 2)
        self.app.processEvents()
        self.assertTrue(strip.fade_left.isVisible())
        self.assertTrue(strip.fade_right.isVisible())

    def test_right_end_shows_only_left(self):
        tabs = self.make(240)
        strip = tabs.strip
        strip.set_offset(strip.max_offset())
        self.app.processEvents()
        self.assertTrue(strip.fade_left.isVisible())
        self.assertFalse(strip.fade_right.isVisible())

    def test_clamped_to_edges(self):
        tabs = self.make(240)
        strip = tabs.strip
        strip.scroll_by(-1000)
        self.assertEqual(strip.offset, 0.0)
        strip.scroll_by(10 ** 6)
        self.assertAlmostEqual(strip.offset, strip.max_offset(), places=3)

    def test_chevron_scrolls_about_60_percent(self):
        tabs = self.make(240)
        strip = tabs.strip
        before = strip.offset
        QTest.mouseClick(strip.fade_right, Qt.LeftButton, Qt.NoModifier,
                         QPoint(10, strip.fade_right.height() // 2))
        self.app.processEvents()
        moved = strip.offset - before
        self.assertAlmostEqual(moved, min(0.6 * strip.width(), strip.max_offset()),
                               delta=2)

    def test_wheel_scrolls_without_switching(self):
        tabs = self.make(240)
        strip = tabs.strip
        index = tabs.currentIndex()
        before = strip.offset
        event = QWheelEvent(QPointF(50, 10), QPointF(strip.bar.mapToGlobal(QPoint(50, 10))),
                            QPoint(0, 0), QPoint(0, 120), Qt.NoButton,
                            Qt.NoModifier, Qt.NoScrollPhase, False)
        self.app.sendEvent(strip, event)
        self.app.processEvents()
        self.assertGreater(strip.offset, before)
        self.assertEqual(tabs.currentIndex(), index, "滚轮不许切标签")

    def test_keyboard_and_ctrl_pages(self):
        tabs = self.make(240)
        bar = tabs.tabBar()
        tabs.setCurrentIndex(0)
        QTest.keyClick(bar, Qt.Key_Right)
        self.assertEqual(tabs.currentIndex(), 1)
        QTest.keyClick(bar, Qt.Key_Left)
        self.assertEqual(tabs.currentIndex(), 0)
        QTest.keyClick(bar, Qt.Key_PageUp, Qt.ControlModifier)
        self.assertEqual(tabs.currentIndex(), len(LABELS) - 1, "Ctrl+PgUp 应循环到最后一个")
        QTest.keyClick(bar, Qt.Key_PageDown, Qt.ControlModifier)
        self.assertEqual(tabs.currentIndex(), 0)

    def test_qt_scroll_buttons_never_used(self):
        tabs = self.make(240)
        self.assertFalse(tabs.tabBar().usesScrollButtons())


class TestDrag(TabStripTestBase):
    def test_click_switches_tab(self):
        tabs = self.make(240)
        bar = tabs.tabBar()
        tabs.setCurrentIndex(0)
        rect = bar.tabRect(1)
        QTest.mouseClick(bar, Qt.LeftButton, Qt.NoModifier, rect.center())
        self.app.processEvents()
        self.assertEqual(tabs.currentIndex(), 1)

    def test_tiny_jitter_still_switches(self):
        tabs = self.make(240)
        bar = tabs.tabBar()
        tabs.setCurrentIndex(0)
        rect = bar.tabRect(1)
        center = rect.center()
        QTest.mousePress(bar, Qt.LeftButton, Qt.NoModifier, center)
        from PySide6.QtGui import QMouseEvent
        move = QMouseEvent(QMouseEvent.MouseMove, QPointF(center + QPoint(3, 0)),
                           QPointF(bar.mapToGlobal(center + QPoint(3, 0))),
                           Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(bar, move)
        QTest.mouseRelease(bar, Qt.LeftButton, Qt.NoModifier, center + QPoint(3, 0))
        self.app.processEvents()
        self.assertEqual(tabs.currentIndex(), 1, "3 px 抖动不算拖动")

    def test_drag_beyond_threshold_keeps_current_tab(self):
        tabs = self.make(240)
        bar = tabs.tabBar()
        tabs.setCurrentIndex(0)
        before = tabs.strip.offset
        center = bar.tabRect(1).center()
        self.drag(tabs.strip, center, -40)
        self.assertGreater(tabs.strip.offset, before, "拖动没滚")
        self.assertEqual(tabs.currentIndex(), 0, "拖动结束不许切标签")
        self.assertEqual(bar.cursor().shape(), Qt.ArrowCursor, "松手后光标要还原")

    def test_drag_shows_closed_hand(self):
        tabs = self.make(240)
        bar = tabs.tabBar()
        QTest.mousePress(bar, Qt.LeftButton, Qt.NoModifier, QPoint(180, 12))
        from PySide6.QtGui import QMouseEvent
        move = QMouseEvent(QMouseEvent.MouseMove, QPointF(160, 12),
                           QPointF(bar.mapToGlobal(QPoint(160, 12))),
                           Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(bar, move)
        self.assertEqual(bar.cursor().shape(), Qt.ClosedHandCursor)
        QTest.mouseRelease(bar, Qt.LeftButton, Qt.NoModifier, QPoint(160, 12))


class TestMotion(TabStripTestBase):
    def test_reduce_motion_jumps_immediately(self):
        tabs = self.make(240)
        strip = tabs.strip
        strip.reduce_motion = True
        strip.set_offset(100)
        self.assertAlmostEqual(strip.offset, min(100.0, strip.max_offset()),
                               places=3)

    def test_easing_is_gradual_then_lands(self):
        tabs = self.make(240)
        strip = tabs.strip
        strip.reduce_motion = False
        target = strip.max_offset()
        strip.set_offset(target)
        self.assertLess(strip.offset, 5, "缓动第一帧就到终点了")
        for _ in range(40):
            strip.step(16)
        self.assertAlmostEqual(strip.offset, target, places=3)

    def test_pulse_three_cycles_then_rest(self):
        tabs = self.make(240)
        strip = tabs.strip
        strip.reduce_motion = False
        strip.pulse()
        seen = []
        for _ in range(int(TB.PULSE_CYCLES * TB.PULSE_PERIOD_MS / 16) + 4):
            strip.step(16)
            seen.append(strip.fade_opacity())
        self.assertLess(min(seen), 0.5, "脉冲没降到 40%")
        self.assertGreater(max(seen), 0.95, "脉冲没升到 100%")
        self.assertFalse(strip.pulse_active(), "脉冲没有自己停")
        self.assertAlmostEqual(strip.fade_opacity(), TB.PULSE_REST, places=2)

    def test_pulse_paused_when_window_inactive(self):
        tabs = self.make(240)
        strip = tabs.strip
        strip.reduce_motion = False
        strip.pulse()
        strip.set_active(False)
        strip.step(16)
        self.assertEqual(strip.fade_opacity(), TB.PULSE_LOW,
                         "失活后还在推进脉冲")
        strip.set_active(True)

    def test_reduce_motion_disables_pulse(self):
        tabs = self.make(240)
        strip = tabs.strip
        strip.reduce_motion = True
        strip.pulse()
        self.assertFalse(strip.pulse_active())
        self.assertEqual(strip.fade_opacity(), 1.0)


if __name__ == "__main__":
    unittest.main()
