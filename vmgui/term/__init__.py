"""无界面终端核心：会话层、pyte 终端模型、按键编码。

这里不引入 Qt；视图只消费 `TerminalModel` 的只读接口与 `encode_key` 的字节。
"""
from __future__ import annotations

from .errors import SessionError, TerminalUnavailable
from .keys import encode_key, paste_bytes
from .model import Cell, Frame, TerminalModel
from .selection import Pos, Selection, selection_text, word_span
from .session import FakeSession, SshPtySession, TerminalSession
from .viewport import Viewport, grid_size

__all__ = [
    "TerminalUnavailable",
    "SessionError",
    "TerminalSession",
    "SshPtySession",
    "FakeSession",
    "TerminalModel",
    "Cell",
    "Frame",
    "Viewport",
    "grid_size",
    "Pos",
    "Selection",
    "selection_text",
    "word_span",
    "encode_key",
    "paste_bytes",
]
