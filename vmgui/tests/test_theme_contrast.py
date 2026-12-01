"""U3 A：真实前景/背景组合的 WCAG 对比度，以及 QSS 里不得有颜色字面量。"""
from __future__ import annotations

import re
import unittest

from vmgui.console import theme


def _lum(color: str) -> float:
    h = color.lstrip("#")
    ch = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    ch = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
          for c in ch]
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]


def ratio(fg: str, bg: str) -> float:
    a, b = _lum(fg), _lum(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


REQUIRED = (
    "text_faint", "text_disabled", "danger_text", "danger_border",
    "success", "focus", "border_control", "selection_bg", "selection_text",
)

# 每条都对应 QSS 里的一条真实规则（前景令牌 × 背景令牌）。
PAIRS = (
    ("text_faint", "bg", 4.5),
    ("text_faint", "bg_panel", 4.5),
    ("text_disabled", "bg_raised", 3.0),
    ("text_disabled", "bg_panel", 3.0),
    ("danger_text", "bg", 4.5),
    ("danger_text", "bg_panel", 4.5),
    ("danger_border", "bg", 3.0),
    ("success", "bg", 4.5),
    ("focus", "bg", 3.0),
    ("focus", "bg_panel", 3.0),
    ("focus", "bg_raised", 3.0),
    ("focus", "bg_sunken", 3.0),
    ("border_control", "bg", 3.0),
    ("border_control", "bg_panel", 3.0),
    ("border_control", "bg_sunken", 3.0),
    ("selection_text", "selection_bg", 4.5),
)


class TestThemeContrast(unittest.TestCase):
    def test_required_tokens_exist(self):
        missing = [n for n in REQUIRED if n not in theme.TOKENS]
        self.assertEqual(missing, [], f"缺少令牌：{missing}")

    def test_contrast_pairs(self):
        bad = []
        for fg, bg, need in PAIRS:
            got = ratio(theme.TOKENS[fg], theme.TOKENS[bg])
            if got < need:
                bad.append(f"{fg} on {bg}: {got:.2f} < {need}")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_disabled_range_and_below_faint(self):
        t = theme.TOKENS
        bad = []
        for bg in ("bg_raised", "bg_panel"):
            got = ratio(t["text_disabled"], t[bg])
            if not 3.0 <= got <= 3.6:
                bad.append(f"disabled on {bg}: {got:.2f} 不在 3.0–3.6")
            gap = ratio(t["text_faint"], t[bg]) - got
            if gap < 1.0:
                bad.append(f"disabled 比 faint 只低 {gap:.2f}（{bg}）")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_qss_has_no_hex_literals(self):
        found = re.findall(r"#[0-9a-fA-F]{3,8}", theme._QSS)
        self.assertEqual(found, [], f"QSS 里还有颜色字面量：{found}")


if __name__ == "__main__":
    unittest.main()
