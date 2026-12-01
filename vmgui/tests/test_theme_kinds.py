"""U3 B3：按钮档位切换后必须真的重算样式（用 grab 像素判定）。"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton, QToolButton  # noqa: E402

from vmgui.console import theme  # noqa: E402
from vmgui.console import window as W  # noqa: E402


def _rgb(color: QColor) -> tuple[int, int, int]:
    return color.red(), color.green(), color.blue()


def _hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


class TestSetKind(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._old = self.app.styleSheet()
        self.app.setStyleSheet(theme.stylesheet())

    def tearDown(self):
        self.app.setStyleSheet(self._old)

    def _pixel(self, widget):
        widget.resize(120, 40)
        widget.show()
        QTest.qWait(30)
        return _rgb(widget.grab().toImage().pixelColor(6, 6))

    def test_pushbutton_repaints_on_kind_change(self):
        button = QPushButton("示例")
        self.addCleanup(button.deleteLater)
        W.set_kind(button, "secondary")
        secondary = self._pixel(button)
        W.set_kind(button, "primary")
        primary = self._pixel(button)
        self.assertNotEqual(secondary, primary, "切换 kind 后样式没有重算")
        self.assertEqual(secondary, _hex_rgb(theme.TOKENS["bg_raised"]))
        self.assertEqual(primary, _hex_rgb(theme.TOKENS["accent"]))

    def test_toolbutton_repaints_on_kind_change(self):
        button = QToolButton()
        button.setText("示例")
        self.addCleanup(button.deleteLater)
        W.set_kind(button, "secondary")
        secondary = self._pixel(button)
        W.set_kind(button, "danger")
        danger = self._pixel(button)
        self.assertNotEqual(secondary, danger, "切换 kind 后样式没有重算")

    def test_primary_object_name_still_compatible(self):
        button = QPushButton("旧用法")
        button.setObjectName("primary")
        self.addCleanup(button.deleteLater)
        self.assertEqual(self._pixel(button), _hex_rgb(theme.TOKENS["accent"]))

    def test_unknown_kind_rejected(self):
        with self.assertRaises(ValueError):
            W.set_kind(QPushButton("x"), "ghost")


if __name__ == "__main__":
    unittest.main()
