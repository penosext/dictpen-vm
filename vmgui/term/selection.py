"""终端选区：绝对行号、词边界、取文本；不 import Qt。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional, Sequence, Tuple


@dataclass(frozen=True)
class Pos:
    line: int
    col: int


@dataclass(frozen=True)
class Selection:
    anchor: Pos
    cursor: Pos

    @property
    def start(self) -> Pos:
        return min(self.anchor, self.cursor, key=lambda p: (p.line, p.col))

    @property
    def end(self) -> Pos:
        return max(self.anchor, self.cursor, key=lambda p: (p.line, p.col))

    @property
    def empty(self) -> bool:
        return self.anchor == self.cursor

    def contains(self, line: int, col: int) -> bool:
        if self.empty:
            return False
        return (self.start.line, self.start.col) <= (line, col) \
            <= (self.end.line, self.end.col)

    def clipped(self, total: int, scrollback_len: int,
                screen_rows: int) -> Optional["Selection"]:
        """把被挤出回滚区 / 超出屏幕的部分裁掉；完全不可见返回 None。"""
        low = int(total) - max(0, int(scrollback_len))
        high = int(total) + max(0, int(screen_rows)) - 1

        def clamp(pos: Pos) -> Pos:
            return Pos(min(max(pos.line, low), high), max(0, pos.col))

        anchor, cursor = clamp(self.anchor), clamp(self.cursor)
        if max(self.start.line, low) > min(self.end.line, high):
            return None
        if anchor == cursor:
            return None
        return Selection(anchor, cursor)


def selection_text(sel: Selection,
                   fetch_row: Callable[[int], Sequence]) -> str:
    """按绝对行号取行；宽字符续格跳过，每行 rstrip，行间用 \\n。"""
    if sel is None or sel.empty:
        return ""
    lines = []
    for line in range(sel.start.line, sel.end.line + 1):
        row = fetch_row(line)
        if not row:
            lines.append("")
            continue
        c0 = sel.start.col if line == sel.start.line else 0
        c1 = sel.end.col if line == sel.end.line else len(row) - 1
        c1 = min(c1, len(row) - 1)
        chars = []
        for col in range(max(0, c0), c1 + 1):
            cell = row[col]
            if getattr(cell, "continuation", False):
                continue
            chars.append(getattr(cell, "text", ""))
        lines.append("".join(chars).rstrip())
    return "\n".join(lines)


def _classify(ch: str) -> str:
    if ch.isspace():
        return "space"
    if ord(ch) >= 0x2E80:
        return "cjk"
    if ch.isalnum() or ch == "_":
        return "word"
    return "punct"


def columns_text(row: Sequence) -> str:
    """一行 Cell -> 每列一个字符的字符串（宽字符续格补占位符）。

    续格本身没有文字，直接 ``"".join(c.text)`` 会让下标比列号短，
    ``word_span`` 就会按字符下标去找列，宽字符后面整体错位。
    这里让字符串长度 == len(row)，续格用与前一个字符同类的占位符。
    """
    placeholders = {"space": " ", "cjk": "中", "word": "x", "punct": "."}
    out = []
    prev_kind = "space"
    for cell in row:
        if getattr(cell, "continuation", False):
            out.append(placeholders[prev_kind])
            continue
        ch = getattr(cell, "text", "") or " "
        out.append(ch)
        prev_kind = _classify(ch)
    return "".join(out)


def word_span(text: str, col: int) -> Tuple[int, int]:
    """双击选词，返回半开区间 [start, end)。

    规则：字母/数字/下划线连续；CJK 连续；空白连续；其它标点连续。
    """
    if not text:
        return 0, 0
    col = min(max(0, int(col)), len(text) - 1)
    kind = _classify(text[col])
    start = col
    while start > 0 and _classify(text[start - 1]) == kind:
        start -= 1
    end = col + 1
    while end < len(text) and _classify(text[end]) == kind:
        end += 1
    return start, end


def line_cols(row: Sequence) -> int:
    return len(row)
