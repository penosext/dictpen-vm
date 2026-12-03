"""U3.1 A：焦点环不得改变 sizeHint / geometry / 内容区。"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QLineEdit,  # noqa: E402
                               QListWidget, QPlainTextEdit, QPushButton,
                               QSlider, QTabBar, QTabWidget, QToolButton,
                               QVBoxLayout, QWidget)

from vmgui.console import theme  # noqa: E402
from vmgui.console import window as W  # noqa: E402


class TestFocusLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls._old = cls.app.styleSheet()
        cls.app.setStyleSheet(theme.stylesheet())

    @classmethod
    def tearDownClass(cls):
        cls.app.setStyleSheet(cls._old)

    def _measure(self, widget, focus):
        widget.clearFocus()
        QTest.qWait(5)
        if focus:
            widget.setFocus()
            QTest.qWait(5)
        return (widget.sizeHint().width(), widget.sizeHint().height(),
                widget.geometry().getRect(), widget.contentsRect().getRect())

    def _check(self, widget):
        before = self._measure(widget, False)
        after = self._measure(widget, True)
        self.assertEqual(before, after, f"{type(widget).__name__} 焦点前后布局变化")

    def _host(self, widget):
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(widget)
        host.resize(360, 260)
        host.show()
        host.activateWindow()
        QTest.qWait(30)
        self.addCleanup(host.close)
        self.addCleanup(host.deleteLater)
        return host

    def test_pushbutton_kinds(self):
        for kind in ("primary", "secondary", "text", "danger"):
            with self.subTest(kind=kind):
                button = QPushButton("示例")
                W.set_kind(button, kind)
                self._host(button)
                self._check(button)

    def test_toolbutton(self):
        button = QToolButton()
        button.setText("示例")
        self._host(button)
        self._check(button)

    def test_line_edit(self):
        edit = QLineEdit("示例")
        self._host(edit)
        self._check(edit)

    def test_plain_text_edit(self):
        edit = QPlainTextEdit("示例")
        self._host(edit)
        self._check(edit)

    def test_list_widget(self):
        listing = QListWidget()
        listing.addItem("示例")
        self._host(listing)
        self._check(listing)

    def test_checkbox(self):
        box = QCheckBox("示例")
        self._host(box)
        self._check(box)

    def test_slider(self):
        slider = QSlider()
        self._host(slider)
        self._check(slider)

    def test_tabbar_current_tab(self):
        tabs = QTabWidget()
        tabs.addTab(QWidget(), "一")
        tabs.addTab(QWidget(), "二")
        self._host(tabs)
        self._check(tabs.tabBar())


if __name__ == "__main__":
    unittest.main()
