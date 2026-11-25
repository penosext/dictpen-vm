import unittest

from vmgui.term import Cell
from vmgui.term.selection import (Pos, Selection, selection_text,
                                  word_span)


def row(text, wide_at=None):
    cells = []
    for ch in text:
        cells.append(Cell(text=ch))
        if ch == "中":
            cells.append(Cell(text="", continuation=True))
    return tuple(cells)


class TestSelection(unittest.TestCase):
    def test_normalized_and_contains(self):
        sel = Selection(Pos(5, 3), Pos(2, 1))
        self.assertEqual(sel.start, Pos(2, 1))
        self.assertEqual(sel.end, Pos(5, 3))
        self.assertTrue(sel.contains(3, 0))
        self.assertTrue(sel.contains(2, 1))
        self.assertFalse(sel.contains(5, 4))
        self.assertFalse(Selection(Pos(1, 1), Pos(1, 1)).contains(1, 1))

    def test_clip_to_retained_and_screen(self):
        sel = Selection(Pos(2, 0), Pos(9, 2))
        clipped = sel.clipped(total=10, scrollback_len=3, screen_rows=4)
        self.assertEqual(clipped.start.line, 7)
        self.assertEqual(clipped.end.line, 9)
        self.assertIsNone(Selection(Pos(0, 0), Pos(2, 0))
                          .clipped(10, 3, 4))

    def test_text_wides_trailing_and_newlines(self):
        rows = {
            0: row("中A   "),
            1: row("B  "),
            2: row("C"),
        }
        sel = Selection(Pos(0, 0), Pos(2, 0))
        self.assertEqual(selection_text(sel, rows.get), "中A\nB\nC")

    def test_text_partial_columns(self):
        rows = {0: row("abcdef")}
        sel = Selection(Pos(0, 1), Pos(0, 3))
        self.assertEqual(selection_text(sel, rows.get), "bcd")

    def test_word_span_ascii_punctuation_cjk(self):
        self.assertEqual(word_span("abc, def", 1), (0, 3))
        self.assertEqual(word_span("abc, def", 5), (5, 8))
        self.assertEqual(word_span("abc...def", 4), (3, 6))
        self.assertEqual(word_span("中文测试", 2), (0, 4))
        self.assertEqual(word_span("中A文", 1), (1, 2))
        self.assertEqual(word_span("  ", 0), (0, 2))
        self.assertEqual(word_span("", 0), (0, 0))

    def test_word_span_mixed_cjk_ascii(self):
        """T2.1 D2：中英混合时按字符种类分段，不把整行算成一个词。"""
        text = "中A文, b"
        self.assertEqual(word_span(text, 0), (0, 1))
        self.assertEqual(word_span(text, 1), (1, 2))
        self.assertEqual(word_span(text, 2), (2, 3))
        self.assertEqual(word_span(text, 3), (3, 4))
        self.assertEqual(word_span(text, 5), (5, 6))


if __name__ == "__main__":
    unittest.main()
