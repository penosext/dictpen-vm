"""U3 D2：QSS 只许用 4px 栅格与 12/13/15 字号。"""
from __future__ import annotations

import re
import unittest

from vmgui.console import theme

FONT = re.compile(r"font-size\s*:\s*([0-9.]+)px")
BOX = re.compile(
    r"(?:padding(?:-top|-right|-bottom|-left)?|margin(?:-top|-right|-bottom|-left)?"
    r"|spacing)\s*:\s*([^;]+)")
NUM = re.compile(r"-?[0-9.]+px")


def _box_values(css: str):
    for expr in BOX.findall(css):
        for token in expr.split():
            if token == "0":
                yield 0.0
            elif NUM.fullmatch(token):
                yield abs(float(token[:-2]))


class TestThemeSpacing(unittest.TestCase):
    def setUp(self):
        self.css = theme.stylesheet()

    def test_font_sizes_are_12_13_15(self):
        found = {float(x) for x in FONT.findall(self.css)}
        self.assertEqual(found, set(theme.FONT_SIZES))

    def test_padding_margin_spacing_on_grid(self):
        bad = sorted({v for v in _box_values(self.css)
                      if v not in theme.SPACING and v != 0})
        self.assertEqual(bad, [], f"不在 4px 栅格上的间距：{bad}")

    def test_min_control_height_28(self):
        self.assertEqual(theme.MIN_CONTROL_HEIGHT, 28)
        self.assertGreaterEqual(self.css.count("min-height: 28px"), 7)

    def test_no_qss_gap_property(self):
        # Qt QSS 没有 gap；间距只能用 spacing/padding/margin。
        self.assertNotRegex(self.css, r"(?m)^\s*gap\s*:")


if __name__ == "__main__":
    unittest.main()
