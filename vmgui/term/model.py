"""pyte 终端模型：主屏 + 备用屏 + 回滚 + 只读快照。

设计要点（T0 实测）：
* pyte 0.8.2 忽略 ?1049/?47/?1047，所以这里用两块 Screen 自己切；
* pyte 的 `write_process_input` 是空实现，这里接到可注入回调，用于 6n/DA 回应；
* pyte 没有回滚，主屏 `index()` 滚出顶行时由这里收进 deque；
* 备用屏的输出不进入回滚。
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from functools import lru_cache
import threading
from typing import Callable, NamedTuple, Optional

from .errors import TerminalUnavailable

try:  # 缺依赖时模块仍可导入
    import pyte
    from pyte import modes as _mo

    _PYTE_OK = True
except Exception:  # pragma: no cover - 只在缺依赖时走
    pyte = None  # type: ignore[assignment]
    _mo = None  # type: ignore[assignment]
    _PYTE_OK = False

_ALT_ENTER = (47, 1047, 1049)
_ALT_LEAVE = (47, 1047, 1049)
_DECCKM = 1 << 5                     # pyte 私有模式 1 的移位值


class Cell(NamedTuple):
    text: str
    fg: Optional[tuple] = None
    bg: Optional[tuple] = None
    bold: bool = False
    underline: bool = False
    reverse: bool = False
    wide: bool = False
    continuation: bool = False


@dataclass(frozen=True)
class Frame:
    """一次原子读取的屏幕帧；视图以后只消费它。"""

    cols: int
    rows: int
    cursor: tuple                      # (x, y, visible)
    in_alt_screen: bool
    application_cursor: bool
    bracketed_paste: bool
    title: str
    scrollback_len: int
    scrollback_total: int
    dirty: dict                        # y -> tuple[Cell, ...]
    generation: int
    scroll_shift: int = 0


_ANSI = {
    "black": (0, 0, 0), "red": (205, 0, 0), "green": (0, 205, 0),
    "brown": (205, 205, 0), "yellow": (205, 205, 0), "blue": (0, 0, 238),
    "magenta": (205, 0, 205), "cyan": (0, 205, 205), "white": (229, 229, 229),
    "brightblack": (127, 127, 127), "brightred": (255, 0, 0),
    "brightgreen": (0, 255, 0), "brightbrown": (255, 255, 0),
    "brightyellow": (255, 255, 0), "brightblue": (92, 92, 255),
    "brightmagenta": (255, 0, 255), "bfightmagenta": (255, 0, 255),
    "brightcyan": (0, 255, 255), "brightwhite": (255, 255, 255),
}


@lru_cache(maxsize=256)
def color_to_rgb(value):
    """pyte 的颜色名 / 6 位十六进制 -> (r,g,b)；默认色 -> None。"""
    if value is None or value == "default":
        return None
    if isinstance(value, tuple):
        return value if len(value) == 3 else None
    text = str(value).strip().lower()
    if text in _ANSI:
        return _ANSI[text]
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 3 and all(c in "0123456789abcdef" for c in text):
        text = "".join(c * 2 for c in text)
    if len(text) == 6 and all(c in "0123456789abcdef" for c in text):
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    return None


if _PYTE_OK:
    class _Screen(pyte.Screen):
        """带回滚/备用屏/设备回应的 pyte Screen。"""

        def __init__(self, model: "TerminalModel", columns: int, lines: int,
                     alt: bool = False) -> None:
            self._model = None
            self.is_alt = alt
            super().__init__(columns, lines)
            self._model = model
            self.title = ""

        def reset(self) -> None:
            super().reset()
            model = self._model
            if (model is not None and not model._internal_reset
                    and getattr(model, "_active", None) is self):
                model._reset_state(self)

        def set_title(self, param: str) -> None:
            self._model._title = param
            self.title = param

        def set_mode(self, *modes, **kwargs) -> None:
            private = bool(kwargs.get("private"))
            if private:
                self._model._update_global_modes(modes, True)
                for mode in modes:
                    if mode in _ALT_ENTER:
                        self._model._enter_alt(mode)
                        break
            super().set_mode(*modes, **kwargs)
            if private and 25 in modes:
                self._model._set_cursor_hidden(self.cursor.hidden)

        def reset_mode(self, *modes, **kwargs) -> None:
            private = bool(kwargs.get("private"))
            if private:
                self._model._update_global_modes(modes, False)
                for mode in modes:
                    if mode in _ALT_LEAVE:
                        self._model._leave_alt(mode)
                        break
            super().reset_mode(*modes, **kwargs)
            if private and 25 in modes:
                self._model._set_cursor_hidden(self.cursor.hidden)

        def index(self) -> None:
            if not self.is_alt:
                self._model._capture_scroll(self)
            super().index()

        def write_process_input(self, data: str) -> None:
            self._model._process_input(data)
else:  # pragma: no cover
    _Screen = object  # type: ignore[assignment]


class _Target:
    """让同一个 pyte.Stream 在两块 Screen 之间切换。

    pyte 的 Stream 在 attach 时把监听器的方法**静态绑定**下来（0.6+），
    所以不能靠 __getattr__ 动态转发；这里为 Stream.events 里每个事件生成一个
    显式方法，调用时再按 self.screen 取当前屏的方法。
    """

    def __init__(self, screen) -> None:
        self.screen = screen


def _make_target_method(name):
    def method(self, *args, **kwargs):
        return getattr(self.screen, name)(*args, **kwargs)

    method.__name__ = name
    return method


if _PYTE_OK:
    for _event in pyte.Stream.events:
        setattr(_Target, _event, _make_target_method(_event))
    del _event


class TerminalModel:
    """一块终端屏幕的只读模型；视图只读它，输入走 session。"""

    def __init__(self, cols: int = 80, rows: int = 24, scrollback: int = 2000,
                 on_input: Optional[Callable[[bytes], None]] = None) -> None:
        if not _PYTE_OK:
            raise TerminalUnavailable("缺少 pyte 终端模型库")
        if cols <= 0 or rows <= 0:
            raise ValueError("cols/rows 必须为正")
        self._cols = int(cols)
        self._rows = int(rows)
        self._scrollback = max(0, int(scrollback))
        self._history: deque = deque(maxlen=self._scrollback or 1)
        self._scrollback_total = 0
        self._pending_shift = 0
        self._last_frame_rows = None
        self._last_raw_rows = None
        self._last_frame_cols = 0
        self._title = ""
        self._global_modes: set = set()
        self._hidden = False
        self._internal_reset = False
        self._generation = 0
        self._full_frame_pending = True
        self._lock = threading.RLock()
        self._on_input = on_input
        self.last_callback_error = None
        self._primary = _Screen(self, self._cols, self._rows, alt=False)
        self._alt = _Screen(self, self._cols, self._rows, alt=True)
        self._active = self._primary
        self._target = _Target(self._primary)
        self._stream = pyte.ByteStream(self._target)

    # ---- 输入 ------------------------------------------------------ #
    def feed(self, data) -> None:
        """喂原始字节；ByteStream 自己处理被拆开的 UTF-8 多字节字符。"""
        if isinstance(data, str):
            data = data.encode("utf-8")
        with self._lock:
            self._stream.feed(bytes(data))
            self._generation += 1

    def feed_chunked(self, data, chunk: int = 8192) -> None:
        """分块喂；块与块之间释放锁，让 snapshot/line 有机会插队。"""
        if isinstance(data, str):
            data = data.encode("utf-8")
        data = bytes(data)
        step = max(1, int(chunk))
        for start in range(0, len(data), step):
            with self._lock:
                self._stream.feed(data[start:start + step])
                self._generation += 1

    def _process_input(self, data: str) -> None:
        """on_input 回调：必须快速返回、不得阻塞（它在模型锁内被调用）。

        回调异常不打断本次 feed，记录到 last_callback_error 后继续解析。
        """
        if self._on_input is None:
            return
        try:
            self._on_input(data.encode("utf-8"))
        except Exception as exc:
            self.last_callback_error = exc

    def set_on_input(self, callback: Optional[Callable[[bytes], None]]) -> None:
        with self._lock:
            self._on_input = callback

    # ---- 只读接口 -------------------------------------------------- #
    @property
    def cols(self) -> int:
        with self._lock:
            return self._cols

    @property
    def rows(self) -> int:
        with self._lock:
            return self._rows

    @property
    def in_alt_screen(self) -> bool:
        with self._lock:
            return self._active is self._alt

    @property
    def title(self) -> str:
        with self._lock:
            return self._title

    @property
    def application_cursor(self) -> bool:
        with self._lock:
            return 1 in self._global_modes

    @property
    def bracketed_paste(self) -> bool:
        with self._lock:
            return 2004 in self._global_modes

    def cursor(self) -> tuple:
        with self._lock:
            c = self._active.cursor
            return (c.x, c.y, not self._hidden)

    def line(self, y: int) -> tuple:
        with self._lock:
            if not 0 <= y < self._rows:
                return ()
            raw = self._raw_row(self._active, self._active.buffer[y],
                                self._cols)
            cols = self._cols
        return self._cells_from_raw(raw, cols)

    def snapshot(self) -> tuple:
        with self._lock:
            cols = self._cols
            raw = tuple(self._raw_row(self._active, self._active.buffer[y],
                                      cols)
                        for y in range(self._rows))
        return tuple(self._cells_from_raw(row, cols) for row in raw)

    def dirty_lines(self) -> list:
        with self._lock:
            dirty = sorted(self._active.dirty)
            self._active.dirty.clear()
            return dirty

    def take_frame(self) -> Frame:
        """一次加锁浅拷贝脏行，Cell 转换放在锁外；滚屏时复用上一帧行缓存。"""
        with self._lock:
            screen = self._active
            cols = self._cols
            rows_n = self._rows
            full = self._full_frame_pending
            shift = 0
            if full:
                rows = range(rows_n)
                self._pending_shift = 0
            else:
                shift = min(self._pending_shift, rows_n)
                self._pending_shift = 0
                if (shift and shift < rows_n
                        and self._last_frame_rows is not None
                        and self._last_raw_rows is not None
                        and self._last_frame_cols == cols):
                    top_now = tuple(
                        self._raw_row(screen, screen.buffer[y], cols)
                        for y in range(rows_n - shift))
                    if top_now == self._last_raw_rows[shift:]:
                        rows = range(rows_n - shift, rows_n)
                    else:
                        shift = 0
                        rows = sorted(y for y in screen.dirty
                                      if 0 <= y < rows_n)
                else:
                    shift = 0
                    rows = sorted(y for y in screen.dirty
                                  if 0 <= y < rows_n)
            raw = {y: self._raw_row(screen, screen.buffer[y], cols)
                   for y in rows}
            screen.dirty.clear()
            self._full_frame_pending = False
            c = screen.cursor
            meta = (cols, rows_n, c.x, c.y, not self._hidden,
                    screen is self._alt, 1 in self._global_modes,
                    2004 in self._global_modes, self._title,
                    len(self._history), self._scrollback_total,
                    self._generation, shift)
        (cols, rows_n, cx, cy, visible, alt, app_cursor, bracket,
         title, hist_len, total, generation, shift) = meta
        dirty = {y: self._cells_from_raw(row, cols)
                 for y, row in raw.items()}
        if full:
            merged = [()] * rows_n
            for y, row in dirty.items():
                merged[y] = row
            self._last_frame_rows = tuple(merged)
            self._last_raw_rows = tuple(raw[i] for i in range(rows_n))
            self._last_frame_cols = cols
        elif shift:
            merged = list(self._last_frame_rows[shift:]) + [()] * shift
            for y, row in dirty.items():
                merged[y] = row
            self._last_frame_rows = tuple(merged)
            self._last_raw_rows = (tuple(self._last_raw_rows[shift:])
                                   + tuple(raw[y] for y in
                                           range(rows_n - shift, rows_n)))
            self._last_frame_cols = cols
        else:
            self._last_frame_rows = None
            self._last_raw_rows = None
        return Frame(
            cols=cols,
            rows=rows_n,
            cursor=(cx, cy, visible),
            in_alt_screen=alt,
            application_cursor=app_cursor,
            bracketed_paste=bracket,
            title=title,
            scrollback_len=hist_len,
            scrollback_total=total,
            dirty=dirty,
            generation=generation,
            scroll_shift=shift,
        )

    @property
    def scrollback_len(self) -> int:
        with self._lock:
            return len(self._history)

    @property
    def scrollback_total(self) -> int:
        """当前回滚累计行数；绝对行号的上界（不含屏幕行）。"""
        with self._lock:
            return self._scrollback_total

    def scrollback_rows_abs(self, start_abs: int, count: int) -> tuple:
        """一次加锁按**绝对行号**取回滚行，返回 ``(真实起点, rows)``。

        起点已被挤出时，真实起点会右移到最老的可取行；返回空 tuple 表示
        起点已经 >= 当前 total。视图必须在读取时用模型**当前** total，
        不能拿上一帧的 total 算相对偏移 —— 两次 pump 之间输出还会前进。
        """
        count = int(count)
        if count <= 0:
            return int(start_abs), ()
        with self._lock:
            total = self._scrollback_total
            oldest = max(0, total - len(self._history))
            start = max(int(start_abs), oldest)
            if start >= total:
                return start, ()
            end = min(total, start + count)
            cols = self._cols
            raw = tuple(self._raw_row(self._primary,
                                      self._history[i - total], cols)
                        for i in range(start, end))
        return start, tuple(self._cells_from_raw(row, cols) for row in raw)

    def scrollback_line(self, offset: int) -> tuple:
        """offset=0 是离屏幕最近的一行，1 是再上一行。"""
        with self._lock:
            if offset < 0 or offset >= len(self._history):
                return ()
            raw = self._raw_row(self._primary,
                                self._history[-1 - offset], self._cols)
            cols = self._cols
        return self._cells_from_raw(raw, cols)

    def scrollback_slice(self, offset: int, count: int) -> tuple:
        """一次加锁取连续 count 行；offset=0 是最新一行，越界返回实际可取的。"""
        with self._lock:
            total = len(self._history)
            offset, count = int(offset), int(count)
            if offset < 0 or count <= 0 or offset >= total:
                return ()
            end = min(total, offset + count)
            cols = self._cols
            raw = tuple(self._raw_row(self._primary,
                                      self._history[-1 - i], cols)
                        for i in range(offset, end))
        return tuple(self._cells_from_raw(row, cols) for row in raw)

    def clear_scrollback(self) -> None:
        """清空回滚内容；scrollback_total 保持单调，选区由视图负责裁剪。"""
        with self._lock:
            self._history.clear()

    def _row_cells(self, screen, row) -> tuple:
        return self._cells_from_raw(self._raw_row(screen, row, self._cols),
                                    self._cols)

    @staticmethod
    def _raw_row(screen, row, cols: int) -> tuple:
        """锁内浅拷贝：pyte 的 Char 是不可变 namedtuple，行字典之后改写也不影响。"""
        if isinstance(row, tuple):
            default = screen.default_char
            return tuple(row[x] if x < len(row) else default
                         for x in range(cols))
        return tuple(row[x] for x in range(cols))

    @staticmethod
    def _cells_from_raw(raw, cols: int) -> tuple:
        cells = []
        ch = raw[0]
        for x in range(cols):
            nxt = raw[x + 1] if x + 1 < cols else None
            text = ch.data
            continuation = text == ""
            wide = (not continuation and nxt is not None
                    and nxt.data == "")
            cells.append(Cell(
                text=text,
                fg=color_to_rgb(ch.fg),
                bg=color_to_rgb(ch.bg),
                bold=bool(ch.bold),
                underline=bool(ch.underscore),
                reverse=bool(ch.reverse),
                wide=wide,
                continuation=continuation,
            ))
            ch = nxt
        return tuple(cells)

    def _update_global_modes(self, modes, enabled: bool) -> None:
        for mode in modes:
            if mode in (1, 2004):
                if enabled:
                    self._global_modes.add(mode)
                else:
                    self._global_modes.discard(mode)

    def _set_cursor_hidden(self, hidden: bool) -> None:
        """光标可见性是终端级状态，不随主/备用屏切换。"""
        self._hidden = hidden

    # ---- 备用屏 / 回滚 / 缩放 --------------------------------------- #
    def _enter_alt(self, mode: int) -> None:
        if self._active is self._alt:
            return
        if mode == 1049:
            self._primary.save_cursor()
        # 内部切屏 reset 不能触发 RIS 的全局清理
        self._internal_reset = True
        try:
            self._alt.reset()
        finally:
            self._internal_reset = False
        self._alt.is_alt = True
        self._active = self._alt
        self._target.screen = self._alt
        self._alt.dirty.update(range(self._rows))
        self._pending_shift = 0
        self._last_frame_rows = None
        self._last_raw_rows = None

    def _leave_alt(self, mode: int) -> None:
        if self._active is not self._alt:
            return
        if mode == 1049:
            self._primary.restore_cursor()
        self._active = self._primary
        self._target.screen = self._primary
        self._primary.dirty.update(range(self._rows))
        self._pending_shift = 0
        self._last_frame_rows = None
        self._last_raw_rows = None

    def _reset_state(self, current) -> None:
        """RIS（ESC c）：清全局模式、回主屏，另一块屏也 reset。"""
        other = self._alt if current is self._primary else self._primary
        self._internal_reset = True
        try:
            other.reset()
        finally:
            self._internal_reset = False
        self._active = self._primary
        self._target.screen = self._primary
        self._global_modes.clear()
        self._hidden = False
        self._full_frame_pending = True
        self._pending_shift = 0
        self._last_frame_rows = None
        self._last_raw_rows = None

    def _capture_scroll(self, screen) -> None:
        if screen is not self._primary:
            return
        top, bottom = screen.margins or (0, screen.lines - 1)
        if screen.cursor.y != bottom or top != 0 or bottom != screen.lines - 1:
            return
        self._pending_shift += 1
        if not self._scrollback:
            return
        # pyte 的 index() 是把行字典重新指向，不会回头改旧行，所以直接存引用（O(1)）。
        self._history.append(screen.buffer[0])
        self._scrollback_total += 1

    def _resize_lines(self, screen, rows: int) -> None:
        """按规则 R 调整行数；列变化仍交给 pyte（不 reflow）。"""
        old_rows = screen.lines
        if rows == old_rows:
            return
        if rows < old_rows:
            keep_from = 0
            if not screen.is_alt:
                y = screen.cursor.y
                if y >= rows:
                    keep_from = y - (rows - 1)
                keep_from = max(0, min(keep_from, old_rows - rows))
                if self._scrollback:
                    for i in range(keep_from):
                        self._history.append(screen.buffer[i])
                    self._scrollback_total += keep_from
            kept = [screen.buffer[keep_from + i] for i in range(rows)]
            screen.buffer.clear()
            for y, line in enumerate(kept):
                screen.buffer[y] = line
        screen.lines = rows
        screen.cursor.y = min(screen.cursor.y, rows - 1)
        screen.set_margins()

    def resize(self, cols: int, rows: int) -> None:
        cols, rows = int(cols), int(rows)
        if cols <= 0 or rows <= 0:
            raise ValueError("cols/rows 必须为正")
        with self._lock:
            if (cols, rows) == (self._cols, self._rows):
                return
            for screen in (self._primary, self._alt):
                self._resize_lines(screen, rows)
                screen.resize(lines=rows, columns=cols)
                # 取舍：resize 重建默认 8 列 tab stop（xterm 行为），
                # 用户在会话里用 HTS/TBC 设过的自定义停靠位会被丢弃。
                screen.tabstops = set(range(8, cols, 8))
                screen.cursor.x = min(screen.cursor.x, cols - 1)
                screen.cursor.y = min(screen.cursor.y, rows - 1)
                screen.dirty.update(range(rows))
            self._cols, self._rows = cols, rows
            self._generation += 1
            self._full_frame_pending = True
            self._pending_shift = 0
            self._last_frame_rows = None
            self._last_raw_rows = None
