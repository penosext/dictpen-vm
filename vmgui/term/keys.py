"""按键 -> 终端字节的纯函数（不依赖 Qt）。

视图负责把 Qt 的 QKeyEvent 映射成这里的抽象键名：
"Up"/"Down"/"Left"/"Right"/"Home"/"End"/"PgUp"/"PgDn"/"Ins"/"Del"/
"F1".."F12"/"Enter"/"Tab"/"BackTab"/"Esc"/"Backspace"/"Space"，
以及单字符（"a"、"中"）。
"""
from __future__ import annotations

from typing import Iterable, Optional

# 普通模式 / 应用光标模式（DECCKM）
_CURSOR = {
    "Up": ("\x1b[A", "\x1bOA"),
    "Down": ("\x1b[B", "\x1bOB"),
    "Right": ("\x1b[C", "\x1bOC"),
    "Left": ("\x1b[D", "\x1bOD"),
    "Home": ("\x1b[H", "\x1bOH"),
    "End": ("\x1b[F", "\x1bOF"),
}

_KEYS = {
    "PgUp": "\x1b[5~", "PgDn": "\x1b[6~", "Ins": "\x1b[2~", "Del": "\x1b[3~",
    "F1": "\x1bOP", "F2": "\x1bOQ", "F3": "\x1bOR", "F4": "\x1bOS",
    "F5": "\x1b[15~", "F6": "\x1b[17~", "F7": "\x1b[18~", "F8": "\x1b[19~",
    "F9": "\x1b[20~", "F10": "\x1b[21~", "F11": "\x1b[23~", "F12": "\x1b[24~",
    "Enter": "\r", "Return": "\r", "Tab": "\t", "BackTab": "\x1b[Z",
    "Esc": "\x1b", "Escape": "\x1b", "Backspace": "\x7f", "Space": " ",
}

_NUM_KEYS = {"PgUp": 5, "PgDn": 6, "Ins": 2, "Del": 3}
_F1_4 = {"F1": "P", "F2": "Q", "F3": "R", "F4": "S"}
_F5_12 = {"F5": 15, "F6": 17, "F7": 18, "F8": 19,
          "F9": 20, "F10": 21, "F11": 23, "F12": 24}

# Ctrl + 符号的标准映射（与 xterm 一致）
_CTRL_SYMBOL = {
    "@": "\x00", " ": "\x00", "[": "\x1b", "\\": "\x1c",
    "]": "\x1d", "^": "\x1e", "_": "\x1f", "?": "\x7f",
}


def _mods(modifiers: Optional[Iterable[str]]) -> set:
    return {str(m).lower() for m in (modifiers or ())}


def _ctrl_byte(ch: str) -> Optional[bytes]:
    if not ch:
        return None
    if ch in _CTRL_SYMBOL:
        return _CTRL_SYMBOL[ch].encode("latin-1")
    upper = ch.upper()
    if "A" <= upper <= "Z":
        return bytes([ord(upper) - 64])
    if ch == "`":
        return b"\x00"
    return None


def _named(name: str):
    for candidate in (name, name.capitalize()):
        if candidate in _CURSOR or candidate in _KEYS:
            return candidate
    return None


def _modifier_code(mods: set) -> Optional[int]:
    if not ({"shift", "alt", "ctrl"} & mods):
        return None
    return 1 + int("shift" in mods) + 2 * int("alt" in mods) + 4 * int("ctrl" in mods)


def _encode_named(name: str, mods: set,
                  application_cursor: bool) -> bytes:
    m = _modifier_code(mods)
    if name in _CURSOR:
        final = {"Up": "A", "Down": "B", "Right": "C",
                 "Left": "D", "Home": "H", "End": "F"}[name]
        if m is not None:
            return f"\x1b[1;{m}{final}".encode()
        normal, app = _CURSOR[name]
        return (app if application_cursor else normal).encode()
    if name in _NUM_KEYS:
        num = _NUM_KEYS[name]
        return (f"\x1b[{num};{m}~".encode() if m is not None
                else _KEYS[name].encode())
    if name in _F1_4:
        final = _F1_4[name]
        return (f"\x1b[1;{m}{final}".encode() if m is not None
                else _KEYS[name].encode())
    if name in _F5_12:
        num = _F5_12[name]
        return (f"\x1b[{num};{m}~".encode() if m is not None
                else _KEYS[name].encode())
    if name == "Tab" and "shift" in mods:
        return b"\x1b[Z"
    data = _KEYS[name].encode("utf-8")
    if name == "Space" and "ctrl" in mods:
        data = b"\x00"
    if name in ("Enter", "Return") and "ctrl" in mods:
        data = b"\r"
    return (b"\x1b" if "alt" in mods else b"") + data


def encode_key(key: str, modifiers: Optional[Iterable[str]] = None,
               text: Optional[str] = None,
               application_cursor: bool = False) -> bytes:
    """把一个抽象按键编码成终端字节。

    * 命名键优先于 text（Backspace 带 text="\\x08" 仍发 0x7f）；
    * AltGr（Ctrl+Alt+单可打印字符）按普通字符发；
    * 方向/Home/End/Pg/Ins/Del/F 带修饰键时发 xterm 的 CSI 1;m / n;m；
    * 普通字符保留 Alt 的 ESC 前缀。
    """
    mods = _mods(modifiers)
    name = str(key)
    named = _named(name)
    if named is not None:
        return _encode_named(named, mods, application_cursor)

    if text is not None and text != "":
        if "ctrl" in mods and "alt" in mods and len(text) == 1 \
                and text.isprintable():
            return text.encode("utf-8")
        if "ctrl" in mods and len(text) == 1:
            ctrl = _ctrl_byte(text)
            if ctrl is not None:
                return (b"\x1b" if "alt" in mods else b"") + ctrl
        raw = text.encode("utf-8")
        return (b"\x1b" if "alt" in mods else b"") + raw

    if len(name) == 1:
        if "ctrl" in mods:
            ctrl = _ctrl_byte(name)
            if ctrl is not None:
                return (b"\x1b" if "alt" in mods else b"") + ctrl
        raw = name.encode("utf-8")
        return (b"\x1b" if "alt" in mods else b"") + raw

    raise ValueError(f"不认识的按键：{key!r}")


def paste_bytes(text: str, bracketed: bool = False) -> bytes:
    """粘贴文本：\\r\\n/\\n -> \\r；去掉 ESC、其它 C0 与 0x7f（保留 \\t 和 \\r）。

    先过滤再包裹，文本里的 "\\x1b[201~" 会变成 "[201~"，不会提前结束括号粘贴。
    """
    normalized = str(text).replace("\r\n", "\r").replace("\n", "\r")
    kept = [ch for ch in normalized
            if ch in ("\t", "\r")
            or (ord(ch) >= 0x20 and ord(ch) != 0x7f)]
    data = "".join(kept).encode("utf-8")
    if not bracketed:
        return data
    return b"\x1b[200~" + data + b"\x1b[201~"
