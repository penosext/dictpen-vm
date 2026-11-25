"""终端视口的纯逻辑：滚动偏移、绝对行锚点、字符网格换算。

这里不 import Qt；视图只把计算结果翻译成像素/滚动条。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import Tuple


@dataclass(frozen=True)
class Viewport:
    """offset = 顶行向上翻过的回滚行数；0 表示贴在屏幕底部。"""

    offset: int = 0
    total: int = 0
    following: bool = True

    def clamped(self, scrollback_len: int) -> "Viewport":
        off = min(max(0, int(self.offset)), max(0, int(scrollback_len)))
        return replace(self, offset=off, following=off == 0)

    def scroll(self, delta: int, scrollback_len: int) -> "Viewport":
        """delta > 0 往历史里翻，< 0 往底部翻。"""
        return replace(self, offset=self.offset + int(delta)).clamped(scrollback_len)

    def to_bottom(self) -> "Viewport":
        return replace(self, offset=0, following=True)

    def on_frame(self, total: int, scrollback_len: int) -> "Viewport":
        """新输出到来：翻历史时用绝对行号钉住顶行，不被新行推走。"""
        if self.following:
            return Viewport(offset=0, total=int(total), following=True)
        top_abs = self.total - self.offset
        offset = int(total) - top_abs
        return Viewport(offset=offset, total=int(total),
                        following=False).clamped(scrollback_len)

    def top_absolute(self) -> int:
        """当前视口顶行的绝对行号。"""
        return self.total - self.offset

    def visible_abs(self, rows: int) -> Tuple[int, ...]:
        top = self.top_absolute()
        return tuple(range(top, top + max(0, int(rows))))


def grid_size(width: float, height: float, cell_w: float, cell_h: float,
              min_cols: int = 20, min_rows: int = 5) -> Tuple[int, int]:
    """像素尺寸 -> (cols, rows)；向下取整，再夹到最小值。"""
    if cell_w <= 0 or cell_h <= 0:
        return min_cols, min_rows
    cols = max(min_cols, int(math.floor(width / cell_w)))
    rows = max(min_rows, int(math.floor(height / cell_h)))
    return cols, rows
