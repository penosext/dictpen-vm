"""U3/U3.1 A/D：从 QSS 自动提取前景/背景配对并校验 WCAG 阈值。"""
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
    "term_cursor", "term_selection",
)

# D2：只写 color 不写 background 的规则必须在这里显式声明背景。
# 顺序匹配；最后两条只给窗口根控件兜底。
TEXT_BACKGROUNDS = (
    ("QToolTip", "bg_tooltip"),
    ("QPlainTextEdit", "bg_sunken"),
    ("QLineEdit", "bg_sunken"),
    ("QListWidget", "bg_sunken"),
    ("QStatusBar", "bg_panel"),
    ("QCheckBox", "bg_panel"),
    ("QTabBar", "bg_panel"),
    ("QMenu", "bg_panel"),
    ("identityNote", "bg_panel"),
    ("fileSection", "bg_panel"),
    ("spaceNote", "bg_panel"),
    ("QSlider", "bg_panel"),
    ("QToolBar", "bg"),
    ("QPushButton", "bg_raised"),
    ("QToolButton", "bg_raised"),
    ("QLabel", "bg"),
    ("QWidget", "bg"),
    ("QDialog", "bg"),
    ("QMainWindow", "bg"),
)

# D1：只有这些控件的边框算“控件边界”；按钮靠填充与文字识别。
BORDER_CONTROLS = ("QLineEdit", "QCheckBox::indicator", "QSlider::groove",
                   "QSlider::handle")

RULE = re.compile(r"([^{}]+)\{([^{}]*)\}", re.S)
TOKEN = re.compile(r"@([a-z0-9_]+)")


def _rules():
    return [(sel.strip(), body) for sel, body in RULE.findall(theme._QSS)]


def _decls(body: str):
    out = {}
    for part in body.split(";"):
        if ":" not in part:
            continue
        key, value = part.split(":", 1)
        out.setdefault(key.strip(), value.strip())
    return out


def _token(value: str):
    m = TOKEN.search(value)
    return m.group(1) if m else None


def _assumed_bg(selector: str):
    for needle, bg in TEXT_BACKGROUNDS:
        if needle in selector:
            return bg
    return None


class TestThemeContrast(unittest.TestCase):
    def test_required_tokens_exist(self):
        missing = [n for n in REQUIRED if n not in theme.TOKENS]
        self.assertEqual(missing, [], f"缺少令牌：{missing}")

    def test_qss_has_no_hex_literals(self):
        found = re.findall(r"#[0-9a-fA-F]{3,8}", theme._QSS)
        self.assertEqual(found, [], f"QSS 里还有颜色字面量：{found}")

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

    def test_text_pairs_from_qss(self):
        t = theme.TOKENS
        bad = []
        for selector, body in _rules():
            decls = _decls(body)
            color = decls.get("color")
            if not color:
                continue
            fg = _token(color)
            if fg is None:
                continue
            bg_value = decls.get("background") or decls.get("background-color")
            bg = _token(bg_value) if bg_value else None
            if not bg:
                bg = _assumed_bg(selector)
            if not bg:
                bad.append(f"{selector}: color 依赖的背景未声明")
                continue
            got = ratio(t[fg], t[bg])
            disabled = ":disabled" in selector
            if disabled and bg in ("bg_raised", "bg_panel"):
                ok = 3.0 <= got <= 3.6
            else:
                ok = got >= (3.0 if disabled else 4.5)
            if not ok:
                bad.append(f"{selector}: {fg} on {bg} = {got:.2f}")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_control_borders_from_qss(self):
        t = theme.TOKENS
        bad = []
        for selector, body in _rules():
            if ":disabled" in selector:
                continue
            if not any(name in selector for name in BORDER_CONTROLS):
                continue
            decls = _decls(body)
            border = decls.get("border") or decls.get("border-color")
            if not border:
                continue
            token = _token(border)
            if token is None:
                continue
            # 控件边界落在父容器上，不取该规则自己的填充色。
            for bg in ("bg", "bg_panel", "bg_sunken"):
                got = ratio(t[token], t[bg])
                if got < 3.0:
                    bad.append(f"{selector}: border {token} on {bg} = {got:.2f}")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_terminal_tokens(self):
        """T3 1.2：光标对 bg_sunken ≥3:1；选区上的文字 ≥4.5:1。"""
        t = theme.TOKENS
        cursor = ratio(t["term_cursor"], t["bg_sunken"])
        selected = ratio(t["text"], t["term_selection"])
        self.assertGreaterEqual(cursor, 3.0, f"term_cursor on bg_sunken = {cursor:.2f}")
        self.assertGreaterEqual(selected, 4.5, f"text on term_selection = {selected:.2f}")


if __name__ == "__main__":
    unittest.main()
