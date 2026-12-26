"""U4d B2：浅色系统调色板下，theme.apply 的令牌兜底必须让界面仍是深色。

先 app.setPalette(浅色) 再 theme.apply；随后对七页底部、命令页输入条、
QMessageBox、QMenu、QToolTip、QScrollBar 槽与一个没写 QSS 背景的普通控件
取像素，颜色必须落在 bg / bg_panel / bg_sunken 里。
"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QPalette  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QLabel, QMenu, QMessageBox,  # noqa: E402
                               QToolTip, QWidget)

from vmgui.console import theme  # noqa: E402
from vmgui.tests.test_page_background import _mode_color  # noqa: E402
from vmgui.tests.tiers import slow  # noqa: E402
from vmgui.tests.window_base import WindowTestBase  # noqa: E402

# B2 只要求“落在底色令牌里”——提示框有自己的一枚 bg_tooltip；
# 焦点/选中文字用的 #ffffff 不算底色。
SURFACE_TOKENS = {theme.TOKENS[name].lower()
                  for name in ("bg", "bg_panel", "bg_sunken", "bg_raised",
                               "bg_press", "bg_press_secondary", "bg_tooltip")}


@slow("整类：浅色调色板下建整窗、逐页取色并泵事件（约 4–6 s）")
class TestPaletteFallback(WindowTestBase):
    def setUp(self):
        super().setUp()
        self._old_palette = QPalette(self.app.palette())
        self._old_style_name = self.app.style().objectName()
        light = QPalette(self.app.palette())
        light.setColor(QPalette.Window, QColor("#ffffff"))
        light.setColor(QPalette.WindowText, QColor("#000000"))
        light.setColor(QPalette.Base, QColor("#ffffff"))
        light.setColor(QPalette.Text, QColor("#000000"))
        light.setColor(QPalette.Button, QColor("#efefef"))
        light.setColor(QPalette.ButtonText, QColor("#000000"))
        self.app.setPalette(light)
        theme.apply(self.app)                    # 兜底：Fusion + 令牌调色板
        self.addCleanup(self._restore_palette)

    def _restore_palette(self):
        self.app.setStyle(self._old_style_name)
        self.app.setPalette(self._old_palette)
        self.app.setStyleSheet(theme.stylesheet())

    # ------------------------------------------------------------------ #
    def test_palette_roles_come_from_tokens(self):
        palette = self.app.palette()
        pairs = (
            (QPalette.Window, "bg"),
            (QPalette.WindowText, "text"),
            (QPalette.Base, "bg_sunken"),
            (QPalette.AlternateBase, "bg_panel"),
            (QPalette.Text, "text"),
            (QPalette.Button, "bg_raised"),
            (QPalette.ButtonText, "text"),
            (QPalette.Highlight, "accent"),
            (QPalette.ToolTipBase, "bg_tooltip"),
            (QPalette.ToolTipText, "text"),
            (QPalette.PlaceholderText, "text_faint"),
        )
        bad = []
        for role, token in pairs:
            got = palette.color(role).name().lower()
            want = theme.TOKENS[token].lower()
            if got != want:
                bad.append(f"{role}: {got} != {want}（{token}）")
        for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText,
                     QPalette.PlaceholderText):
            got = palette.color(QPalette.Disabled, role).name().lower()
            want = theme.TOKENS["text_disabled"].lower()
            if got != want:
                bad.append(f"Disabled {role}: {got} != {want}")
        self.assertEqual(bad, [], "调色板没有按令牌兜底：\n" + "\n".join(bad))

    # ------------------------------------------------------------------ #
    def _sample(self, image, ratio, x, y, half=2):
        return _mode_color(image, ratio, x, y, half)

    def test_pages_and_input_strip(self):
        for running in (False, True):
            win = self.make_window(running=running, width=1280, height=1000)
            image = QWidget.grab(win).toImage()
            ratio = image.width() / max(1, win.width())
            bad = []
            for index in range(win.tabs.count()):
                win.tabs.setCurrentIndex(index)
                QTest.qWait(70)
                area = win.tabs.widget(index)
                vp = area.viewport()
                origin = vp.mapTo(win, QPoint(0, 0))
                points = (("left", origin.x() + 6),
                          ("mid", origin.x() + vp.width() // 2),
                          ("right", origin.x() + vp.width() - 7))
                y = origin.y() + vp.height() - 7
                for label, x in points:
                    color = self._sample(image, ratio, x, y)
                    if color not in SURFACE_TOKENS:
                        bad.append(f"{win.tabs.tabText(index)} [{label}] {color}")
            self.assertEqual(bad, [], "页面底部不是令牌色：\n" + "\n".join(bad))
            win.close()

        win = self.make_window(running=True, width=1280, height=1000)
        win.tabs.setCurrentIndex(2)
        QTest.qWait(120)
        image = QWidget.grab(win).toImage()
        ratio = image.width() / max(1, win.width())
        top_left = win.shell_in.mapTo(win, QPoint(0, 0))
        color = self._sample(image, ratio, top_left.x() + win.shell_in.width() // 2,
                             top_left.y() - 3, half=1)
        self.assertIn(color, SURFACE_TOKENS, f"命令页输入条容器 {color} 不是令牌色")
        win.close()

    def test_message_box_menu_tooltip_and_scrollbar(self):
        win = self.make_window(running=True, width=1280, height=420)
        bad = []

        # QMessageBox 正文区（对话框底色）
        box = QMessageBox(win)
        box.setWindowTitle("示例")
        box.setText("正文区域")
        box.setInformativeText("第二行说明")
        box.addButton("关闭", QMessageBox.AcceptRole)
        box.show()
        QTest.qWait(120)
        image = box.grab().toImage()
        ratio = image.width() / max(1, box.width())
        color = self._sample(image, ratio, 6, 6, half=1)
        if color not in SURFACE_TOKENS:
            bad.append(f"QMessageBox {color}")
        box.close()

        # QMenu
        menu = QMenu(win)
        menu.addAction("示例项")
        menu.show()
        QTest.qWait(80)
        image = menu.grab().toImage()
        ratio = image.width() / max(1, menu.width())
        color = self._sample(image, ratio, 6, 6, half=1)
        if color not in SURFACE_TOKENS:
            bad.append(f"QMenu {color}")
        menu.close()

        # QToolTip
        QToolTip.showText(QPoint(20, 20), "示例提示", win)
        QTest.qWait(120)
        tip = None
        for widget in QApplication.topLevelWidgets():
            if (widget.isVisible() and isinstance(widget, QLabel)
                    and widget.windowType() == Qt.ToolTip):
                tip = widget
                break
        if tip is None:
            bad.append("QToolTip 没有出现")
        else:
            image = tip.grab().toImage()
            color = QColor(image.pixel(3, 3)).name().lower()
            if color not in SURFACE_TOKENS:
                bad.append(f"QToolTip {color}")
        QToolTip.hideText()

        # QScrollBar 槽
        win.tabs.setCurrentIndex(4)
        QTest.qWait(120)
        bar = win.tabs.widget(4).verticalScrollBar()
        if not bar.isVisible():
            bad.append("QScrollBar 没有出现")
        else:
            bar.setValue(0)
            QTest.qWait(50)
            image = QWidget.grab(win).toImage()
            ratio = image.width() / max(1, win.width())
            point = bar.mapTo(win, QPoint(bar.width() // 2, bar.height() - 4))
            color = self._sample(image, ratio, point.x(), point.y())
            if color not in SURFACE_TOKENS:
                bad.append(f"QScrollBar 槽 {color}")

        # 没写 QSS 背景的普通控件（autoFillBackground）—— 调色板兜底的兜底
        probe = QWidget()
        probe.setAutoFillBackground(True)
        probe.resize(80, 60)
        self.guard.allow(probe)          # U4e A3：这条用例就是要看一个裸顶层 QWidget
        probe.show()
        QTest.qWait(60)
        image = probe.grab().toImage()
        color = QColor(image.pixel(4, 4)).name().lower()
        if color not in SURFACE_TOKENS:
            bad.append(f"普通 QWidget {color}")
        probe.close()

        win.close()
        self.assertEqual(bad, [], "浅色调色板下露出非令牌颜色：\n" + "\n".join(bad))


if __name__ == "__main__":
    unittest.main()
