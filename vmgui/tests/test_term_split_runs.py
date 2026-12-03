"""T2.5 A1：split_runs 纯逻辑。"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from vmgui.console.term_view import split_runs
from vmgui.term.model import Cell


def row(text, **kw):
    return [Cell(ch, **kw) for ch in text]


class TestSplitRuns(unittest.TestCase):
    def test_attribute_change_breaks(self):
        cells = [Cell("a")] * 4 + [Cell("b", bold=True)] * 4
        self.assertEqual(split_runs(cells, 8, lambda ch: True),
                         [(0, 4), (4, 8)])

    def test_wide_cell_is_alone_and_continuation_skipped(self):
        cells = [Cell("a"), Cell("b"), Cell("中", wide=True),
                 Cell("", continuation=True), Cell("d")]
        self.assertEqual(split_runs(cells, 8, lambda ch: True),
                         [(0, 2), (2, 3), (4, 5)])

    def test_exact_n_breaks(self):
        cells = row("abcdefghij")
        self.assertEqual(split_runs(cells, 4, lambda ch: True),
                         [(0, 4), (4, 8), (8, 10)])

    def test_missing_glyph_is_alone(self):
        cells = row("ab中d")
        self.assertEqual(split_runs(cells, 8, lambda ch: ch != "中"),
                         [(0, 2), (2, 3), (3, 4)])

    def test_ascii_does_not_ask_has_glyph(self):
        asked = []
        cells = row("abc XYZ")
        self.assertEqual(split_runs(cells, 8,
                                    lambda ch: asked.append(ch) or True),
                         [(0, 7)])
        self.assertEqual(asked, [])

    def test_cell_field_order_is_frozen(self):
        self.assertEqual(
            Cell._fields,
            ("text", "fg", "bg", "bold", "underline", "reverse",
             "wide", "continuation"))

    def test_continuation_never_enters_text(self):
        cells = [Cell("", continuation=True)] * 3
        self.assertEqual(split_runs(cells, 8, lambda ch: True), [])

    def test_n_one_splits_each_cell(self):
        cells = row("abc")
        self.assertEqual(split_runs(cells, 1, lambda ch: True),
                         [(0, 1), (1, 2), (2, 3)])


if __name__ == "__main__":
    unittest.main()
