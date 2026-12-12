"""G1 F1：scripts/ui_rect.py 的合成图单测。"""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def _load_tool():
    path = ROOT / "scripts" / "ui_rect.py"
    spec = importlib.util.spec_from_file_location("ui_rect_tool", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class TestDetectUiRect(unittest.TestCase):
    def test_band_between_gray(self):
        tool = _load_tool()
        image = QImage(960, 480, QImage.Format_RGB32)
        image.fill(QColor(0x7F, 0x7F, 0x7F))
        for y in range(107, 373):
            for x in range(960):
                color = QColor(20 + (x * 7) % 200, 40 + (y * 5) % 180,
                               60 + ((x + y) * 3) % 190)
                image.setPixelColor(x, y, color)
        self.assertEqual(tool.detect_ui_rect(image), (0, 107, 960, 266))

    def test_p5_black_window_spans_full_width(self):
        """p5 真帧的形状：灰带 107 + 黑底窗口 266（铺满整个宽）+ 灰带 107。"""
        tool = _load_tool()
        image = QImage(960, 480, QImage.Format_RGB32)
        image.fill(QColor(0x7F, 0x7F, 0x7F))
        for y in range(107, 373):
            for x in range(960):
                image.setPixelColor(x, y, QColor(0, 0, 0))
        for y in range(130, 360):
            for x in range(20, 940):
                if (x // 60 + y // 40) % 3:
                    image.setPixelColor(x, y, QColor(30, 120, 200))
        self.assertEqual(tool.detect_ui_rect(image), (0, 107, 960, 266))

    def test_black_band_and_side_margin(self):
        tool = _load_tool()
        image = QImage(400, 300, QImage.Format_RGB32)
        image.fill(QColor(0, 0, 0))
        for y in range(50, 250):
            for x in range(30, 370):
                image.setPixelColor(x, y, QColor(200, 100, 50))
        self.assertEqual(tool.detect_ui_rect(image), (30, 50, 340, 200))

    def test_no_band_returns_whole_frame(self):
        tool = _load_tool()
        image = QImage(320, 200, QImage.Format_RGB32)
        for y in range(200):
            for x in range(320):
                image.setPixelColor(x, y, QColor(10, 20, 30))
        self.assertEqual(tool.detect_ui_rect(image), (0, 0, 320, 200))


if __name__ == "__main__":
    unittest.main()
