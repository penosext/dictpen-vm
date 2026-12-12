"""U4d D2：docs/界面设计.md 的令牌表必须与 theme.TOKENS 逐项一致。"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from vmgui.console import theme

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "界面设计.md"

TOKEN_ROW = re.compile(r"^\|\s+`([a-z0-9_]+)`\s+\|\s+`([^`]+)`\s+\|")
SPEC_ROW = re.compile(r"^\|\s*(\d+)\s*\|")


def _section(title_part: str):
    """返回该 `##` 小节里的行（直到下一个 `##`）。"""
    lines = DOC.read_text(encoding="utf-8").splitlines()
    inside = False
    out = []
    for line in lines:
        if line.startswith("## "):
            inside = title_part in line
            continue
        if inside:
            out.append(line)
    return out


class TestDesignDoc(unittest.TestCase):
    def test_token_table_matches_theme(self):
        rows = {}
        for line in _section("令牌表"):
            match = TOKEN_ROW.match(line)
            if match:
                rows[match.group(1)] = match.group(2)
        self.assertTrue(rows, "文档里没找到令牌表")
        self.assertEqual(set(rows), set(theme.TOKENS),
                         "文档令牌表与 theme.TOKENS 的键不一致")
        bad = [f"{name}: 文档 {rows[name]!r} != 令牌 {theme.TOKENS[name]!r}"
               for name in theme.TOKENS if rows.get(name) != theme.TOKENS[name]]
        self.assertEqual(bad, [], "文档令牌值过期：\n" + "\n".join(bad))

    def test_visual_spec_lists_fourteen_items(self):
        numbers = []
        for line in _section("视觉规范"):
            match = SPEC_ROW.match(line)
            if match:
                numbers.append(int(match.group(1)))
        self.assertEqual(numbers, list(range(1, 15)),
                         "视觉规范落地表必须正好 14 条")

    def test_decisions_and_deviations_present(self):
        text = DOC.read_text(encoding="utf-8")
        for needle in ("Ctrl+B", "Ctrl+`", "QSplitter", "90",
                       "0.85", "text_disabled", "N 项警告", "内边距"):
            self.assertIn(needle, text, f"设计文档缺少：{needle}")


if __name__ == "__main__":
    unittest.main()
