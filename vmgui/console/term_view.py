"""Qt 终端控件：QPainter 自绘 + 键盘/输入法/选区/回滚。

纯逻辑在 vmgui/term/viewport.py 与 selection.py；这里只做 Qt 胶水。
"""
from __future__ import annotations

import math
import time
from typing import Optional

from PySide6.QtCore import (QEvent, QPointF, QRect, QRectF, QSize, Qt, QTimer,
                            Signal)
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontMetrics,
                           QFontMetricsF, QInputMethodEvent, QKeyEvent,
                           QKeySequence, QPainter, QPen, QRegion)

try:
    from wcwidth import wcwidth
except Exception:  # pragma: no cover
    def wcwidth(ch: str) -> int:
        return 2 if ord(ch) >= 0x2E80 else 1
from PySide6.QtWidgets import QApplication, QMenu, QScrollBar, QWidget

from vmgui.console import theme
from vmgui.term import Cell, Frame, TerminalModel, encode_key, paste_bytes
from vmgui.term.selection import (Pos, Selection, columns_text,
                                  selection_text, word_span)
from vmgui.term.viewport import Viewport, grid_size

COPY_ON_CTRL_C = True
BLINK_MS = 530
DEBOUNCE_MS = 80
UPDATE_MS = 16
PASTE_LIMIT = 1024 * 1024
ANCHOR_CELLS = 16
RUN_CACHE_MAX = 512


def _ascii_printable(text):
    """0x20–0x7E 的可打印 ASCII：主字体一定有字形，不用查。"""
    return text.isascii() and text.isprintable()


def split_runs(row, n, has_glyph):
    """把一行切成 drawText 的 run；纯函数，不依赖 Qt。

    断开点：属性变化、宽字符、每 n 格、缺字形字符。续格不进入任何 run。
    run 为 (start, end) 半开区间；宽字符 run 的 end == start + 1。
    """
    runs = []
    size = len(row)
    limit = max(1, int(n))
    i = 0
    while i < size:
        cell = row[i]
        if cell.continuation:
            i += 1
            continue
        if cell.wide:
            runs.append((i, i + 1))
            i += 2
            continue
        start = i
        j = i
        base = cell[1:6]          # (fg, bg, bold, underline, reverse)
        while j < size:
            nxt = row[j]
            if nxt.continuation or nxt.wide:
                break
            if j > start and nxt[1:6] != base:
                break
            text = nxt.text
            if not text:
                missing = True
            elif text.isascii() and text.isprintable():
                missing = False
            else:
                missing = any(not has_glyph(ch) for ch in text)
            if missing:
                if j == start:
                    j += 1
                break
            if j - start >= limit:
                break
            j += 1
        runs.append((start, j))
        i = j
    return runs

# theme 令牌：光标与选区颜色；term_view 不再保留本地颜色常量。
CURSOR_COLOR = theme.TOKENS["term_cursor"]
SELECTION_COLOR = theme.TOKENS["term_selection"]


def _mono_family() -> str:
    available = set(QFontDatabase.families())
    for name in ("Cascadia Mono", "Consolas", "DejaVu Sans Mono"):
        if name in available:
            return name
    family = QFontDatabase.systemFont(QFontDatabase.FixedFont).family()
    return family or "monospace"


def _font_px() -> int:
    text = str(theme.TOKENS.get("fs", "13px")).strip()
    digits = "".join(ch for ch in text if ch.isdigit())
    return int(digits or 13)


_NAMED = {
    Qt.Key_Up: "Up", Qt.Key_Down: "Down",
    Qt.Key_Left: "Left", Qt.Key_Right: "Right",
    Qt.Key_Home: "Home", Qt.Key_End: "End",
    Qt.Key_PageUp: "PgUp", Qt.Key_PageDown: "PgDn",
    Qt.Key_Insert: "Ins", Qt.Key_Delete: "Del",
    Qt.Key_Return: "Enter", Qt.Key_Enter: "Enter",
    Qt.Key_Backspace: "Backspace", Qt.Key_Tab: "Tab",
    Qt.Key_Backtab: "BackTab", Qt.Key_Escape: "Esc",
    Qt.Key_Space: "Space",
}
for _i in range(1, 13):
    _NAMED[getattr(Qt, f"Key_F{_i}")] = f"F{_i}"

_MODS = ((Qt.ShiftModifier, "shift"), (Qt.ControlModifier, "ctrl"),
         (Qt.AltModifier, "alt"), (Qt.MetaModifier, "meta"))


def map_qt_key(event: QKeyEvent):
    """Qt 事件 -> (key_name, modifiers, text)；不认识的返回 (None, mods, None)。"""
    mods = {name for flag, name in _MODS if event.modifiers() & flag}
    key = event.key()
    text = event.text() or None

    # Ctrl+字母：Qt 的 text 是控制字符，用 key() 还原字母。
    if "ctrl" in mods and "alt" not in mods and Qt.Key_A <= key <= Qt.Key_Z:
        return chr(key).lower(), mods, None

    named = _NAMED.get(key)
    if named is not None:
        return named, mods, text

    if text:
        return text, mods, text

    if Qt.Key_A <= key <= Qt.Key_Z:
        return chr(key).lower(), mods, None
    if Qt.Key_0 <= key <= Qt.Key_9:
        return chr(key), mods, None
    return None, mods, None


class TerminalView(QWidget):
    ANCHOR_CELLS = ANCHOR_CELLS

    closed = Signal(str)
    write_dropped = Signal(int)
    input_while_closed = Signal()
    title_changed = Signal(str)
    selection_changed = Signal(bool)
    size_changed = Signal(int, int)

    _wake = Signal()
    _closed_internal = Signal(int, str)

    def __init__(self, parent=None, model: Optional[TerminalModel] = None) -> None:
        super().__init__(parent)
        self._model = model or TerminalModel(80, 24,
                                            on_input=self._model_input)
        if model is not None:
            model.set_on_input(self._model_input)
        self._session = None
        self._session_owner = False
        self._attachment = 0
        self._close_handler = None
        self._closed = False
        self._input_closed_notified = False
        self._frame: Optional[Frame] = None
        self._rows_cache: list = []
        self._viewport = Viewport()
        self._selection: Optional[Selection] = None
        self._selection_anchor: Optional[Pos] = None
        self._dragging = False
        self._auto_scroll = QTimer(self)
        self._auto_scroll.setInterval(50)
        self._auto_scroll.timeout.connect(self._auto_scroll_step)
        self._focus = False
        self._blink_on = True
        self._cursor_blink = True
        self._preedit = ""
        self._preedit_cursor = 0
        self._pending = False
        self._sel_color = QColor(SELECTION_COLOR)
        self._sel_color.setAlpha(70)
        self._cells = (80, 24)
        self._pending_grid = None
        self._last_title = ""
        self.last_take_frame_ms = 0.0
        self._wheel_accum = 0.0
        self._passthrough = []

        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_InputMethodEnabled, True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setMouseTracking(True)

        self._font = QFont(_mono_family())
        self._font.setPixelSize(_font_px())
        self._base_font = QFont(self._font)
        self._cell_w = 8.0
        self._cell_h = 16.0
        self._ascent = 12.0
        self._recompute_metrics()

        self._sb = QScrollBar(Qt.Vertical, self)
        self._sb.setInvertedAppearance(True)
        self._sb.setRange(0, 0)
        self._sb.valueChanged.connect(self._on_scrollbar)

        self._timer = QTimer(self)
        self._timer.setInterval(UPDATE_MS)
        self._timer.timeout.connect(self._pump)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(DEBOUNCE_MS)
        self._debounce.timeout.connect(self._apply_size)
        self._blink = QTimer(self)
        self._blink.setInterval(BLINK_MS)
        self._blink.timeout.connect(self._toggle_blink)
        self._blink.start()
        self._wake.connect(self._on_wake)
        self._closed_internal.connect(self._on_closed_internal,
                                      Qt.QueuedConnection)
        self._syncing_sb = False

    # ---- 对外接口 -------------------------------------------------- #
    @property
    def model(self) -> TerminalModel:
        return self._model

    @property
    def cells(self):
        """当前网格 (cols, rows)，供建连时使用。"""
        return self._cells

    @property
    def has_selection(self) -> bool:
        return bool(self._selection and not self._selection.empty)

    def attach_session(self, session) -> None:
        self.detach()
        self._pending = False
        self._closed = False
        self._input_closed_notified = False
        self._session = session
        self._session_owner = True
        session.on_data = self._session_data
        attachment = self._attachment
        self._close_handler = lambda reason: self._session_closed(attachment, reason)
        session.on_close = self._close_handler
        # 会话可能还没连上；resize 会被 SshPtySession 记住，连上后补发。
        try:
            session.resize(*self._cells)
        except Exception:
            pass
        self._request_update()

    def detach(self) -> None:
        # 即使已解绑，旧会话仍可能持有回调，或已将关闭信号排入 GUI 队列。
        self._attachment += 1
        session = self._session
        if session is not None and self._session_owner:
            if getattr(session, "on_data", None) == self._session_data:
                session.on_data = None
            if getattr(session, "on_close", None) is self._close_handler:
                session.on_close = None
        self._close_handler = None
        self._session = None
        self._session_owner = False
        self._pending = False
        self._timer.stop()
        self._debounce.stop()
        self._auto_scroll.stop()

    def shutdown(self) -> None:
        """幂等收摊：detach + 关会话。嵌入控件不会收到 closeEvent，T3 要显式调。"""
        session = self._session
        self.detach()
        self._closed = True
        if session is not None:
            try:
                session.close()
            except Exception:
                pass

    # ---- 会话回调（读线程） ---------------------------------------- #
    def _session_data(self, data: bytes) -> None:
        try:
            self._model.feed_chunked(data, 4096)
            self._request_update()
        except RuntimeError:
            # 控件已 deleteLater：读线程继续来数据也不能把线程带走。
            return

    def _session_closed(self, attachment: int, reason: str) -> None:
        try:
            self._closed_internal.emit(attachment, reason)
        except RuntimeError:
            pass

    def _on_closed_internal(self, attachment: int, reason: str) -> None:
        if attachment != self._attachment:
            return
        self._closed = True
        try:
            self._request_update()
            self.closed.emit(reason)
        except RuntimeError:
            pass

    def _model_input(self, data: bytes) -> None:
        """模型对 \\x1b[6n / \\x1b[c 的回应；不得走会 scroll_to_bottom 的 _send。"""
        if self._closed:
            return
        session = self._session
        if session is None:
            return
        try:
            session.write(data)
        except RuntimeError:
            pass

    def _request_update(self) -> None:
        # 合并更新：一个原子标志 + 一次排队信号
        if getattr(self, "_pending", False):
            return
        self._pending = True
        try:
            self._wake.emit()
        except RuntimeError:
            pass

    def _on_wake(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    # ---- 帧泵 ------------------------------------------------------ #
    def _pump(self) -> None:
        self._pending = False
        t0 = time.perf_counter()
        frame = self._model.take_frame()
        self.last_take_frame_ms = (time.perf_counter() - t0) * 1000.0
        old_total = self._frame.scrollback_total if self._frame else 0
        self._frame = frame
        if len(self._rows_cache) != frame.rows:
            self._rows_cache = [()] * frame.rows
        for y, row in frame.dirty.items():
            if 0 <= y < frame.rows:
                self._rows_cache[y] = row
        self._active_row_ids = {id(r) for r in self._rows_cache if r}
        self._viewport = self._viewport.on_frame(frame.scrollback_total,
                                                 frame.scrollback_len)
        self._sync_scrollbar()
        if self._selection is not None:
            clipped = self._selection.clipped(frame.scrollback_total,
                                              frame.scrollback_len,
                                              frame.rows)
            if clipped is None:
                self._selection = None
                self.selection_changed.emit(False)
            else:
                self._selection = clipped
        if frame.title != self._last_title:
            self._last_title = frame.title
            self.title_changed.emit(frame.title)
        if self._viewport.following:
            dirty = frame.dirty
            if len(dirty) >= frame.rows:
                self.update()
            else:
                ch = self._cell_h
                for y in dirty:
                    if 0 <= y < frame.rows:
                        self.update(0, int(y * ch), self._content_width(),
                                    int(math.ceil(ch)))
        else:
            self.update()
        if old_total != frame.scrollback_total:
            self.update()
        if not getattr(self, "_pending", False):
            self._timer.stop()

    def _sync_scrollbar(self) -> None:
        frame = self._frame
        if frame is None:
            return
        self._syncing_sb = True
        try:
            self._sb.setRange(0, max(0, frame.scrollback_len))
            self._sb.setPageStep(max(1, frame.rows - 1))
            self._sb.setValue(max(0, min(self._viewport.offset,
                                        frame.scrollback_len)))
        finally:
            self._syncing_sb = False
        # 常驻显示，避免首次出现回滚时滚动条显隐导致一次重排/整窗重绘。
        self._sb.setVisible(True)

    # ---- 绘制 ------------------------------------------------------ #
    def _recompute_metrics(self) -> None:
        # 必须从**不带字间距**的基准字体重建：self._font 上一轮已经被设过
        # AbsoluteSpacing，再拿它取 advance 会把间距算成 0，DPR 1.25/1.5
        # 下第二次调用就会让字形逐渐漂离格子。
        base = QFont(self._base_font)
        fm = QFontMetricsF(base)
        dpr = max(1.0, float(self.devicePixelRatioF()))
        adv = fm.horizontalAdvance("M") or 8.0
        dev = max(1, int(round(adv * dpr)))
        self._cell_w = dev / dpr
        self._cell_h = max(1.0, round(fm.height() * dpr) / dpr)
        self._ascent = fm.ascent()
        sp = self._cell_w - adv
        base.setLetterSpacing(QFont.AbsoluteSpacing, sp)
        self._font = base
        self._fm = QFontMetricsF(base)
        self._bold = QFont(base)
        self._bold.setBold(True)
        self._underline = QFont(base)
        self._underline.setUnderline(True)
        self._bold_underline = QFont(self._bold)
        self._bold_underline.setUnderline(True)
        self._glyph_fm = QFontMetrics(base)
        self._glyph_cache = {}
        self._run_cache = {}

    def _content_width(self) -> int:
        return max(0, self.width() - self._sb.width())

    def _fg(self) -> QColor:
        return QColor(theme.TOKENS["text"])

    def _bg(self) -> QColor:
        return QColor(theme.TOKENS["bg_sunken"])

    def _font_for(self, bold: bool, underline: bool) -> QFont:
        if bold and underline:
            return self._bold_underline
        if bold:
            return self._bold
        if underline:
            return self._underline
        return self._font

    def _visible_rows(self):
        frame = self._frame
        if frame is None:
            return []
        top = self._viewport.top_absolute()
        model_total = self._model.scrollback_total
        hist_count = max(0, min(frame.rows, model_total - top))
        if hist_count:
            hist_start, history = self._model.scrollback_rows_abs(top, hist_count)
        else:
            hist_start, history = top, ()
        out = []
        for y in range(frame.rows):
            abs_line = top + y
            if abs_line < hist_start:
                out.append((abs_line, ()))
            elif abs_line < hist_start + len(history):
                out.append((abs_line, history[abs_line - hist_start]))
            else:
                sy = abs_line - frame.scrollback_total
                row = self._rows_cache[sy] if 0 <= sy < len(self._rows_cache) else ()
                out.append((abs_line, row))
        return out

    def paintEvent(self, event) -> None:
        self.paint_to(self, event.region())

    def paint_to(self, device, region=None) -> None:
        p = QPainter(device)
        if region is None:
            region = QRegion(0, 0, device.width(), device.height())
        rect = region.boundingRect() if not region.isEmpty() else device.rect()
        # 合并的刷新区可能有空隙。清背景和绘制字符都要遵守同一块裁剪区。
        p.setClipRegion(region, Qt.IntersectClip)
        p.fillRect(rect, self._bg())
        p.setFont(self._font)
        ch = self._cell_h
        rows = self._visible_rows()
        y0 = max(0, int(rect.top() // max(1.0, ch)))
        y1 = min(len(rows) - 1, int(rect.bottom() // max(1.0, ch)))
        # 中文字形可能超出行盒：多画上下各一行，避免局部重绘把上一行的
        # 下缘/下一行的上缘削掉（DPR 1.25/1.5 下尤其明显）。
        for y in range(max(0, y0 - 1), min(len(rows) - 1, y1 + 1) + 1):
            abs_line, row = rows[y]
            self._paint_row(p, y, abs_line, row, self._selection)
        self._paint_cursor(p)
        self._paint_preedit(p)
        p.end()

    def _paint_row(self, p: QPainter, y: int, abs_line: int, row,
                   sel: Optional[Selection]) -> None:
        if not row:
            return
        cw, ch = self._cell_w, self._cell_h
        # 选区叠加层
        if sel is not None and not sel.empty:
            start = None
            for x in range(len(row)):
                hit = sel.contains(abs_line, x)
                if hit and start is None:
                    start = x
                elif not hit and start is not None:
                    p.fillRect(QRectF(start * cw, y * ch,
                                      (x - start) * cw, ch),
                               self._sel_color)
                    start = None
            if start is not None:
                p.fillRect(QRectF(start * cw, y * ch,
                                  (len(row) - start) * cw, ch),
                           self._sel_color)
        for i, j in self._runs_for(row):
            cell = row[i]
            if cell.wide:
                self._paint_cell(p, i, y, cell, 2)
                continue
            fg, bg = self._colors(cell)
            if bg is not None:
                p.fillRect(QRectF(i * cw, y * ch, (j - i) * cw, ch), bg)
            text = (cell.text if j - i == 1
                    else "".join(c.text for c in row[i:j]))
            if not text:
                continue
            default = (cell.fg is None and cell.bg is None
                       and not cell.underline and not cell.reverse)
            if default and not text.strip():
                continue
            p.setFont(self._font_for(cell.bold, cell.underline))
            p.setPen(fg if fg is not None else self._fg())
            if j - i == 1 and not (text.isascii() and text.isprintable()):
                # T3 1.1：一个格子里有多个码点（组合字符/变体选择符）时整段画在
                # 该格起点，绝不把后续码点挪到相邻格。
                p.drawText(QPointF(i * cw, y * ch + self._ascent), text)
            else:
                # 每 N 格在新 run 起点重新锚定，避免 advance 误差跨 80 列累积。
                p.drawText(QPointF(i * cw, y * ch + self._ascent), text)

    def _runs_for(self, row):
        """按行缓存 run 切分；只缓存当前活动行，历史行不插入。"""
        cache = getattr(self, "_run_cache", None)
        if cache is None:
            cache = self._run_cache = {}
        hit = cache.get(id(row))
        if hit is not None and hit[0] is row and hit[1] == self.ANCHOR_CELLS:
            self._run_hits = getattr(self, "_run_hits", 0) + 1
            return hit[2]
        self._run_misses = getattr(self, "_run_misses", 0) + 1
        runs = split_runs(row, self.ANCHOR_CELLS, self._has_glyph)
        if id(row) in getattr(self, "_active_row_ids", ()):
            if len(cache) >= RUN_CACHE_MAX:
                cache.pop(next(iter(cache)))
            cache[id(row)] = (row, self.ANCHOR_CELLS, runs)
        return runs

    def _has_glyph(self, ch: str) -> bool:
        if _ascii_printable(ch):
            return True
        cache = getattr(self, "_glyph_cache", None)
        if cache is None:
            self._glyph_fm = QFontMetrics(self._font)
            cache = self._glyph_cache = {}
        hit = cache.get(ch)
        if hit is None:
            hit = self._glyph_fm.inFontUcs4(ord(ch))
            cache[ch] = hit
        return hit

    def _colors(self, cell: Cell):
        fg = QColor(*cell.fg) if cell.fg else None
        bg = QColor(*cell.bg) if cell.bg else None
        if cell.reverse:
            fg2 = bg if bg is not None else self._bg()
            bg2 = fg if fg is not None else self._fg()
            return fg2, bg2
        return fg, bg

    def _paint_cell(self, p: QPainter, x: int, y: int, cell: Cell,
                    width_cells: int) -> None:
        cw, ch = self._cell_w, self._cell_h
        fg, bg = self._colors(cell)
        rect = QRectF(x * cw, y * ch, width_cells * cw, ch)
        if bg is not None:
            p.fillRect(rect, bg)
        p.save()
        p.setClipRect(rect, Qt.IntersectClip)
        p.setFont(self._font_for(cell.bold, cell.underline))
        p.setPen(fg if fg is not None else self._fg())
        p.drawText(QPointF(x * cw, y * ch + self._ascent), cell.text)
        p.restore()

    def _cursor_cell(self):
        frame = self._frame
        if frame is None:
            return None
        x, y, visible = frame.cursor
        if not visible:
            return None
        if self._viewport.offset and not self._viewport.following:
            row_abs = frame.scrollback_total + y
            vy = row_abs - self._viewport.top_absolute()
        else:
            vy = y
        if not (0 <= vy < frame.rows and 0 <= x < frame.cols):
            return None
        return x, vy

    def _paint_cursor(self, p: QPainter) -> None:
        cell = self._cursor_cell()
        if cell is None:
            return
        x, y = cell
        rect = QRectF(x * self._cell_w, y * self._cell_h,
                      self._cell_w, self._cell_h)
        focused = self._focus or self.hasFocus()
        if not focused:
            p.setPen(QPen(QColor(CURSOR_COLOR), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))
            return
        if not self._blink_on:
            return
        p.fillRect(rect, QColor(CURSOR_COLOR))
        frame = self._frame
        if frame is not None:
            row = self._rows_cache[frame.cursor[1]] if 0 <= frame.cursor[1] < len(self._rows_cache) else ()
            if 0 <= frame.cursor[0] < len(row):
                p.setPen(self._bg())
                p.setFont(self._font)
                p.drawText(QPointF(x * self._cell_w,
                                   y * self._cell_h + self._ascent),
                           row[frame.cursor[0]].text)

    def _paint_preedit(self, p: QPainter) -> None:
        if not self._preedit:
            return
        cell = self._cursor_cell()
        if cell is None:
            return
        frame = self._frame
        max_cols = frame.cols if frame is not None else cell[0] + 1
        x, y = cell
        for ch in self._preedit:
            w = max(1, int(wcwidth(ch) or 1))
            if x + w > max_cols:
                break                       # 超出本行右边界：裁到行尾
            rect = QRectF(x * self._cell_w, y * self._cell_h,
                          w * self._cell_w, self._cell_h)
            p.save()
            p.fillRect(rect, self._bg())    # 先盖掉右侧原有文字
            p.setClipRect(rect, Qt.IntersectClip)
            p.setFont(self._underline)
            p.setPen(self._fg())
            p.drawText(QPointF(x * self._cell_w,
                               y * self._cell_h + self._ascent), ch)
            p.restore()
            x += w

    def _preedit_cells(self, text: str) -> int:
        return sum(max(1, int(wcwidth(ch) or 1)) for ch in text)

    def _toggle_blink(self) -> None:
        if not self._cursor_blink:
            return
        self._blink_on = not self._blink_on
        cell = self._cursor_cell()
        if cell is not None:
            self.update(int(cell[0] * self._cell_w), int(cell[1] * self._cell_h),
                        int(math.ceil(self._cell_w)),
                        int(math.ceil(self._cell_h)))

    # ---- 尺寸 / 滚动条 --------------------------------------------- #
    def resizeEvent(self, event) -> None:
        self._recompute_metrics()
        self._sb.setGeometry(max(0, self.width() - self._sb.sizeHint().width()),
                             0, self._sb.sizeHint().width(), self.height())
        cols, rows = grid_size(self._content_width(), self.height(),
                               self._cell_w, self._cell_h)
        if (cols, rows) != self._cells:
            self._pending_grid = (cols, rows)
            self._debounce.start()
        self.update()

    def _apply_size(self) -> None:
        grid = self._pending_grid
        self._pending_grid = None
        if grid is None or grid == self._cells:
            return
        self._cells = grid
        self._model.resize(*grid)
        if self._session is not None:
            self._session.resize(*grid)
        self.size_changed.emit(*grid)

    def _on_scrollbar(self, value: int) -> None:
        if self._syncing_sb:
            return
        frame = self._frame
        total = frame.scrollback_total if frame else 0
        self._viewport = Viewport(offset=value, total=total,
                                  following=value == 0)
        self.update()

    def scroll_to_bottom(self) -> None:
        self._viewport = self._viewport.to_bottom()
        self._sync_scrollbar()
        self.update()

    def wheelEvent(self, event) -> None:
        frame = self._frame
        if frame is None:
            return
        pixel = event.pixelDelta().y()
        angle = event.angleDelta().y()
        if pixel:
            self._wheel_accum += pixel / max(1.0, self._cell_h)
        elif angle:
            self._wheel_accum += angle / 120.0 * 3.0
        else:
            return
        whole = int(self._wheel_accum)
        self._wheel_accum -= whole
        if whole == 0:
            event.accept()
            return
        if frame.in_alt_screen:
            seq = encode_key("Up" if whole > 0 else "Down",
                             application_cursor=frame.application_cursor)
            self._send(seq * abs(whole), scroll=False)
        else:
            self._viewport = self._viewport.scroll(whole, frame.scrollback_len)
            self._sync_scrollbar()
            self.update()
        event.accept()

    # ---- 键盘 ------------------------------------------------------ #
    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        if key in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt,
                   Qt.Key_Meta, Qt.Key_CapsLock, Qt.Key_NumLock):
            return
        # T3 1.3：放行的窗口级快捷键（Ctrl+B / Ctrl+` / F11）不在这里吞掉；
        # Ctrl+B / Ctrl+` 由 QAction 快捷键接走，F11 交回父窗口切全屏。
        for seq in self._passthrough:
            if (seq.count() and seq[0].key() == key
                    and seq[0].keyboardModifiers() == mods):
                event.ignore()
                return
        if self._handle_clipboard_key(event):
            return
        name, modifiers, text = map_qt_key(event)
        if name is None:
            event.ignore()
            return
        app_cursor = bool(self._frame and self._frame.application_cursor)
        data = encode_key(name, modifiers, text=text,
                          application_cursor=app_cursor)
        self._send(data)
        event.accept()

    def _handle_clipboard_key(self, event: QKeyEvent) -> bool:
        key, mods = event.key(), event.modifiers()
        if mods & Qt.AltModifier:
            # AltGr 在 Windows 上通常报成 Ctrl+Alt：这一路必须交给文本输入，
            # 不能把 Ctrl+Alt+C / Ctrl+Alt+V 吃成复制/粘贴。
            return False
        ctrl = bool(mods & Qt.ControlModifier)
        shift = bool(mods & Qt.ShiftModifier)
        if ctrl and key == Qt.Key_C:
            if shift:
                self._copy(clear=False)
                return True
            if not COPY_ON_CTRL_C:
                self._send(b"\x03")
                return True
            if self.has_selection:
                self._copy(clear=True)
            else:
                self._send(b"\x03")
            return True
        if ctrl and key == Qt.Key_Insert:
            self._copy(clear=True)
            return True
        if (ctrl and key == Qt.Key_V) or (shift and key == Qt.Key_Insert):
            self._paste()
            return True
        return False

    def focusNextPrevChild(self, next: bool) -> bool:
        return False

    def set_passthrough_shortcuts(self, sequences) -> None:
        """这些窗口级快捷键在终端聚焦时放行给 QShortcut，其余仍被终端吞掉。"""
        self._passthrough = [QKeySequence(s) for s in (sequences or [])]

    def event(self, event) -> bool:
        if event.type() == QEvent.ShortcutOverride:
            kc = event.keyCombination()
            for seq in self._passthrough:
                if (seq.count() and seq[0].key() == kc.key()
                        and seq[0].keyboardModifiers() == kc.keyboardModifiers()):
                    event.ignore()
                    return False
            event.accept()
            return True
        return super().event(event)

    # ---- 复制 / 粘贴 ----------------------------------------------- #
    def _selection_text(self) -> str:
        if not self.has_selection:
            return ""
        frame = self._frame
        total = frame.scrollback_total if frame else 0
        sel = self._selection.clipped(total,
                                      frame.scrollback_len if frame else 0,
                                      frame.rows if frame else 0)
        if sel is None:
            return ""

        def fetch(abs_line: int):
            if abs_line < self._model.scrollback_total:
                start, rows = self._model.scrollback_rows_abs(abs_line, 1)
                return rows[0] if rows and start == abs_line else ()
            sy = abs_line - total
            return self._rows_cache[sy] if 0 <= sy < len(self._rows_cache) else ()

        return selection_text(sel, fetch)

    def _copy(self, clear: bool = True) -> None:
        text = self._selection_text()
        if text:
            QApplication.clipboard().setText(text)
        if clear and self._selection is not None:
            self._selection = None
            self.selection_changed.emit(False)
            self.update()

    def _paste(self) -> None:
        text = QApplication.clipboard().text()
        if not text:
            return
        size = len(text.encode("utf-8"))
        if size > PASTE_LIMIT:
            self.write_dropped.emit(size)
            return
        bracketed = bool(self._frame and self._frame.bracketed_paste)
        data = paste_bytes(text, bracketed=bracketed)
        self._send(data)

    def _send(self, data: bytes, scroll: bool = True) -> None:
        if self._closed:
            if not self._input_closed_notified:
                self._input_closed_notified = True
                self.input_while_closed.emit()
            return
        if scroll:
            self.scroll_to_bottom()
        session = self._session
        if session is None:
            return
        if not session.write(data):
            self.write_dropped.emit(len(data))

    # ---- 鼠标 / 选区 ----------------------------------------------- #
    def _pos_at(self, pos) -> Pos:
        frame = self._frame
        top = self._viewport.top_absolute()
        line = top + int(pos.y() // max(1.0, self._cell_h))
        col = int(pos.x() // max(1.0, self._cell_w))
        total = frame.scrollback_total if frame else 0
        low = total - (frame.scrollback_len if frame else 0)
        high = total + (frame.rows if frame else 0) - 1
        line = min(max(line, low), high)
        col = max(0, col)
        return Pos(line, col)

    def _row_at(self, line: int):
        frame = self._frame
        if frame is None:
            return ()
        if line < self._model.scrollback_total:
            start, rows = self._model.scrollback_rows_abs(line, 1)
            return rows[0] if rows and start == line else ()
        sy = line - frame.scrollback_total
        return self._rows_cache[sy] if 0 <= sy < len(self._rows_cache) else ()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            return
        self.setFocus(Qt.MouseFocusReason)
        now = time.monotonic()
        same = (now - getattr(self, "_last_click", 0.0) < 0.4
                and (event.position().toPoint() -
                     getattr(self, "_last_pos", event.position().toPoint())).manhattanLength() < 4)
        self._clicks = getattr(self, "_clicks", 0) + 1 if same else 1
        self._last_click = now
        self._last_pos = event.position().toPoint()
        pos = self._pos_at(event.position())
        shift = bool(event.modifiers() & Qt.ShiftModifier)
        if shift and self._selection is not None:
            self._selection = Selection(self._selection.anchor, pos)
        elif self._clicks >= 3:
            self._selection = Selection(Pos(pos.line, 0),
                                        Pos(pos.line, max(0, len(self._row_at(pos.line)) - 1)))
        elif self._clicks == 2:
            text = columns_text(self._row_at(pos.line))
            start, end = word_span(text, pos.col)
            self._selection = Selection(Pos(pos.line, start),
                                        Pos(pos.line, max(start, end - 1)))
        else:
            self._selection_anchor = pos
            self._selection = None
            self._dragging = True
        self.selection_changed.emit(self.has_selection)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if not self._dragging or self._selection_anchor is None:
            return
        pos = self._pos_at(event.position())
        self._selection = Selection(self._selection_anchor, pos)
        self.selection_changed.emit(self.has_selection)
        y = event.position().y()
        outside_y = y < 0 or y >= self.height()
        if outside_y and not self._auto_scroll.isActive():
            self._auto_scroll.start()
        elif not outside_y:
            self._auto_scroll.stop()
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            return
        self._dragging = False
        self._selection_anchor = None
        self._auto_scroll.stop()
        if self._selection is not None and self._selection.empty:
            self._selection = None
        self.selection_changed.emit(self.has_selection)
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        self.mousePressEvent(event)

    def _auto_scroll_step(self) -> None:
        if not self._dragging:
            self._auto_scroll.stop()
            return
        frame = self._frame
        if frame is None:
            return
        y = self.mapFromGlobal(self.cursor().pos()).y()
        if 0 <= y < self.height():
            # 只有 x 越界时不动；y 回到控件内也停掉定时器。
            self._auto_scroll.stop()
            return
        # 拖到上沿之外 = 往历史里翻（offset +1）；拖到下沿之外 = 往底部翻（offset -1）。
        # 旧写法把这两个方向写反了，拖下沿反而越拖越往历史里跑。
        step = 1 if y < 0 else -1
        self._viewport = self._viewport.scroll(step, frame.scrollback_len)
        self._sync_scrollbar()
        top = self._viewport.top_absolute()
        col = self._selection.cursor.col if self._selection else 0
        line = top if step > 0 else top + frame.rows - 1
        if self._selection is not None:
            self._selection = Selection(self._selection.anchor, Pos(line, col))
            self.selection_changed.emit(self.has_selection)
        self.update()

    def _build_context_menu(self) -> QMenu:
        menu = QMenu(self)
        copy = menu.addAction("复制")
        paste = menu.addAction("粘贴")
        select_all = menu.addAction("全选")
        menu.addSeparator()
        clear = menu.addAction("清除回滚")
        copy.setEnabled(self.has_selection)
        paste.setEnabled(bool(QApplication.clipboard().text()))
        copy.triggered.connect(lambda: self._copy(clear=False))
        paste.triggered.connect(self._paste)
        select_all.triggered.connect(self._select_all)
        clear.triggered.connect(self._clear_scrollback)
        return menu

    def _select_all(self) -> None:
        frame = self._frame
        if frame is None:
            return
        total = self._model.scrollback_total
        self._selection = Selection(Pos(total - frame.scrollback_len, 0),
                                    Pos(total + frame.rows - 1,
                                        max(0, frame.cols - 1)))
        self.selection_changed.emit(True)
        self.update()

    def _clear_scrollback(self) -> None:
        self._model.clear_scrollback()
        self._selection = None
        self.scroll_to_bottom()
        self.selection_changed.emit(False)

    def contextMenuEvent(self, event) -> None:
        menu = self._build_context_menu()
        menu.exec(event.globalPos())

    # ---- 输入法 ---------------------------------------------------- #
    def inputMethodEvent(self, event: QInputMethodEvent) -> None:
        commit = event.commitString()
        pre = event.preeditString()
        cursor = len(pre)
        for attr in event.attributes():
            if attr.type == QInputMethodEvent.Cursor:
                cursor = min(max(0, int(attr.start)), len(pre))
                break
        # 先发提交，再保存同一事件里的新预编辑；反过来会把 "hao" 清掉。
        if commit:
            self._send(commit.encode("utf-8"))
        self._preedit = pre
        self._preedit_cursor = cursor
        self.update()
        event.accept()

    def inputMethodQuery(self, query):
        if query == Qt.ImCursorRectangle:
            cell = self._cursor_cell()
            if cell is None:
                return QRect(0, 0, int(self._cell_w), int(self._cell_h))
            x, y = cell
            if self._preedit:
                before = self._preedit[:self._preedit_cursor]
                frame = self._frame
                max_col = (frame.cols - 1) if frame is not None else x
                x = min(x + self._preedit_cells(before), max(0, max_col))
            return QRect(int(x * self._cell_w),
                         int(y * self._cell_h),
                         int(self._cell_w), int(self._cell_h))
        if query == Qt.ImFont:
            return self._font
        return super().inputMethodQuery(query)

    # ---- 焦点 / 销毁 ----------------------------------------------- #
    def focusInEvent(self, event) -> None:
        self._focus = True
        self._blink_on = True
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:
        self._focus = False
        self._preedit = ""
        self._preedit_cursor = 0
        super().focusOutEvent(event)
        self.update()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(800, 480)


def set_terminal_title(view: TerminalView, text: str) -> None:
    """演示窗口用的小工具；正式接入由 title_changed 信号处理。"""
    view.setWindowTitle(text)
