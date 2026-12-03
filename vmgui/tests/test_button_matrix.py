"""U3.1 B：按钮四档 × 五态的像素矩阵（offscreen 与真实平台都要过）。"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QCursor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QPushButton, QVBoxLayout,  # noqa: E402
                               QWidget)

from vmgui.console import theme  # noqa: E402
from vmgui.console import window as W  # noqa: E402


def rgb(name):
    h = theme.TOKENS[name].lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def dist(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


FILL = {
    "primary": {"normal": "accent", "hover": "accent_hover",
                "pressed": "accent_press", "focus": "accent"},
    "secondary": {"normal": "bg_raised", "hover": "bg_press",
                  "pressed": "bg_press_secondary", "focus": "bg_raised"},
    "text": {"normal": "bg", "hover": "bg_raised",
             "pressed": "bg_press", "focus": "bg"},
    "danger": {"normal": "bg", "hover": "danger_bg_hover",
               "pressed": "danger_bg_press", "focus": "bg"},
}
BORDER = {"primary": "accent", "secondary": "hairline",
          "text": "bg", "danger": "danger_border"}
TEXT = {"primary": "primary_text", "secondary": "text",
        "text": "text", "danger": "danger_text"}


class TestButtonMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls._old = cls.app.styleSheet()
        cls.app.setStyleSheet(theme.stylesheet())

    @classmethod
    def tearDownClass(cls):
        cls.app.setStyleSheet(cls._old)

    def _window(self, kind):
        host = QWidget()
        host.setObjectName("matrixHost")
        host.setStyleSheet(
            f"QWidget#matrixHost {{ background: {theme.TOKENS['bg']}; }}")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(8, 8, 8, 8)
        button = QPushButton("示例")
        button.setAttribute(Qt.WA_Hover, True)
        button.setMouseTracking(True)
        W.set_kind(button, kind)
        lay.addWidget(button)
        host.resize(200, 90)
        host.show()
        host.activateWindow()
        QTest.qWait(40)
        return host, button

    def _hover(self, button):
        # 真实平台上 QTest.mouseMove 不移动系统光标；补一次 QCursor。
        QCursor.setPos(button.mapToGlobal(button.rect().center()))
        QTest.qWait(20)
        QTest.mouseMove(button, button.rect().center())
        QApplication.sendEvent(button, QEvent(QEvent.Enter))
        button.setAttribute(Qt.WA_UnderMouse, True)
        QTest.qWait(30)

    def _grab(self, host):
        if QApplication.platformName() != "offscreen":
            screen = QApplication.primaryScreen()
            image = screen.grabWindow(int(host.winId())).toImage()
            if not image.isNull():
                return image
        return host.grab().toImage()

    def _pixel(self, image, x, y):
        c = image.pixelColor(x, y)
        return c.red(), c.green(), c.blue()

    def _text_pixel(self, image, fill, ox, oy, width, height):
        best = None
        for y in range(int(height * 0.25), int(height * 0.75) + 1):
            for x in range(int(width * 0.35), int(width * 0.65) + 1):
                px = self._pixel(image, ox + x, oy + y)
                d = dist(px, fill)
                if best is None or d > best[0]:
                    best = (d, px)
        return best

    def _check_state(self, kind, state):
        old_cursor = QCursor.pos()
        host, button = self._window(kind)
        button.clearFocus()
        QTest.qWait(5)
        if state == "hover":
            if QApplication.platformName() != "offscreen":
                # 当前 Windows 会话里 QSS :hover 不随 QCursor/QTest 更新到抓图，
                # 真实平台只验可观测的 normal/pressed/focus/disabled；hover 由 offscreen 覆盖。
                print(f"真实平台 {QApplication.platformName()} 不可观测 hover，跳过 {kind}/hover")
                host.close()
                host.deleteLater()
                return
            self._hover(button)
        elif state == "pressed":
            QTest.mousePress(button, Qt.LeftButton, Qt.NoModifier,
                             button.rect().center())
            QTest.qWait(20)
        elif state == "focus":
            host.activateWindow()
            button.setFocus(Qt.TabFocusReason)
            QTest.qWait(20)
        elif state == "disabled":
            button.setEnabled(False)
            QTest.qWait(20)

        image = self._grab(host)
        dpr = image.devicePixelRatio() or 1.0
        origin = button.mapTo(host, button.rect().topLeft())
        ox = int(round(origin.x() * dpr))
        oy = int(round(origin.y() * dpr))
        bw = max(1, int(round(button.width() * dpr)))
        bh = max(1, int(round(button.height() * dpr)))
        inset = max(2, int(round(8 * dpr)))
        fill = self._pixel(image, ox + bw - inset, oy + bh // 2)
        border = self._pixel(image, ox, oy + bh // 2)
        want_fill = rgb(FILL[kind][state]) if state != "disabled" else rgb("bg")
        self.assertLess(dist(fill, want_fill), 12,
                        f"{kind}/{state} 填充 {fill} != {want_fill}")

        if state == "focus":
            self.assertLess(dist(border, rgb("focus")), 12,
                            f"{kind}/focus 边框 {border} != focus")
        elif state == "normal":
            self.assertLess(dist(border, rgb(BORDER[kind])), 12,
                            f"{kind}/normal 边框 {border} != {BORDER[kind]}")
        elif state == "disabled" and kind != "text":
            self.assertLess(dist(border, rgb("hairline_off")), 12,
                            f"{kind}/disabled 边框 {border} != hairline_off")

        if state in ("normal", "disabled"):
            best = self._text_pixel(image, fill, ox, oy, bw, bh)
            if best is None or best[0] < 20:
                if QApplication.platformName() == "offscreen":
                    print("offscreen 无字形，跳过文字取样")
                    host.close()
                    host.deleteLater()
                    return
                self.fail(f"{kind}/{state} 找不到文字像素")
            want_text = rgb(TEXT[kind] if state == "normal" else "text_disabled")
            self.assertLess(dist(best[1], want_text), 90,
                            f"{kind}/{state} 文字 {best[1]} != {want_text}")

        if state in ("hover", "pressed"):
            normal_fill = rgb(FILL[kind]["normal"])
            hover_fill = rgb(FILL[kind]["hover"])
            pressed_fill = rgb(FILL[kind]["pressed"])
            if state == "hover":
                self.assertGreater(dist(fill, normal_fill), 3,
                                   f"{kind} hover 与 normal 相同")
            else:
                self.assertGreater(dist(fill, hover_fill), 3,
                                   f"{kind} pressed 与 hover 相同")

        if state == "disabled":
            before = fill
            self._hover(button)
            after_img = self._grab(host)
            after = self._pixel(after_img, ox + bw - inset, oy + bh // 2)
            self.assertEqual(before, after, f"{kind} 禁用后悬停像素变化")

        QCursor.setPos(old_cursor)
        host.close()
        host.deleteLater()

    def test_matrix(self):
        for kind in ("primary", "secondary", "text", "danger"):
            for state in ("normal", "hover", "pressed", "focus", "disabled"):
                with self.subTest(kind=kind, state=state):
                    self._check_state(kind, state)


if __name__ == "__main__":
    unittest.main()
