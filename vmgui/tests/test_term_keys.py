import unittest

from vmgui.term.keys import encode_key, paste_bytes


class TestEncodeKey(unittest.TestCase):
    def test_arrows_normal_and_application(self):
        cases = {
            "Up": (b"\x1b[A", b"\x1bOA"),
            "Down": (b"\x1b[B", b"\x1bOB"),
            "Right": (b"\x1b[C", b"\x1bOC"),
            "Left": (b"\x1b[D", b"\x1bOD"),
            "Home": (b"\x1b[H", b"\x1bOH"),
            "End": (b"\x1b[F", b"\x1bOF"),
        }
        for key, (normal, app) in cases.items():
            self.assertEqual(encode_key(key), normal)
            self.assertEqual(encode_key(key, application_cursor=True), app)

    def test_navigation_and_function_keys(self):
        cases = {
            "PgUp": b"\x1b[5~", "PgDn": b"\x1b[6~",
            "Ins": b"\x1b[2~", "Del": b"\x1b[3~",
            "F1": b"\x1bOP", "F2": b"\x1bOQ", "F3": b"\x1bOR",
            "F4": b"\x1bOS", "F5": b"\x1b[15~", "F6": b"\x1b[17~",
            "F7": b"\x1b[18~", "F8": b"\x1b[19~", "F9": b"\x1b[20~",
            "F10": b"\x1b[21~", "F11": b"\x1b[23~", "F12": b"\x1b[24~",
        }
        for key, want in cases.items():
            self.assertEqual(encode_key(key), want, key)

    def test_basic_keys(self):
        self.assertEqual(encode_key("Enter"), b"\r")
        self.assertEqual(encode_key("Tab"), b"\t")
        self.assertEqual(encode_key("Tab", {"shift"}), b"\x1b[Z")
        self.assertEqual(encode_key("BackTab"), b"\x1b[Z")
        self.assertEqual(encode_key("Esc"), b"\x1b")
        self.assertEqual(encode_key("Backspace"), b"\x7f")
        self.assertEqual(encode_key("Space"), b" ")
        self.assertEqual(encode_key("Space", {"ctrl"}), b"\x00")

    def test_ctrl_letters_and_symbols(self):
        for ch, code in (("a", 1), ("c", 3), ("z", 26)):
            self.assertEqual(encode_key(ch, {"ctrl"}), bytes([code]))
        self.assertEqual(encode_key("@", {"ctrl"}), b"\x00")
        self.assertEqual(encode_key("[", {"ctrl"}), b"\x1b")
        self.assertEqual(encode_key("?", {"ctrl"}), b"\x7f")

    def test_alt_prefix(self):
        self.assertEqual(encode_key("x", {"alt"}), b"\x1bx")
        # 命名键走 xterm CSI 修饰键编码，不再叠加 ESC 前缀
        self.assertEqual(encode_key("Up", {"alt"}), b"\x1b[1;3A")
        self.assertEqual(encode_key("x", {"alt", "ctrl"}), b"\x1b\x18")

    def test_text_utf8(self):
        self.assertEqual(encode_key("x", text="中"), "中".encode("utf-8"))
        self.assertEqual(encode_key("x", text="中", modifiers={"alt"}),
                         b"\x1b" + "中".encode("utf-8"))

    def test_unknown_key_raises(self):
        with self.assertRaises(ValueError):
            encode_key("NotAKey")

    def test_paste(self):
        self.assertEqual(paste_bytes("a\x1bb"), b"ab")
        self.assertEqual(paste_bytes("abc", bracketed=True),
                         b"\x1b[200~abc\x1b[201~")

    def test_paste_normalizes_newlines_and_controls(self):
        self.assertEqual(paste_bytes("a\r\nb\nc"), b"a\rb\rc")
        self.assertEqual(paste_bytes("a\tb"), b"a\tb")
        self.assertEqual(paste_bytes("a\x1b[31mb\x00c\x7f"), b"a[31mbc")
        self.assertEqual(paste_bytes("a\r\nb\nc", bracketed=True),
                         b"\x1b[200~a\rb\rc\x1b[201~")

    def test_paste_bracketed_does_not_terminate_early(self):
        data = paste_bytes("\x1b[201~", bracketed=True)
        self.assertEqual(data, b"\x1b[200~[201~\x1b[201~")
        self.assertEqual(data.count(b"\x1b[201~"), 1)

    def test_table_application_cursor_only_affects_cursor_keys(self):
        self.assertEqual(encode_key("F5", application_cursor=True), b"\x1b[15~")
        self.assertEqual(encode_key("PgUp", application_cursor=True), b"\x1b[5~")

    def test_named_key_ignores_text(self):
        self.assertEqual(encode_key("Backspace", text="\x08"), b"\x7f")
        self.assertEqual(encode_key("Enter", text="x"), b"\r")
        self.assertEqual(encode_key("Tab", text="x"), b"\t")
        self.assertEqual(encode_key("Esc", text="x"), b"\x1b")

    def test_altgr_is_plain_text(self):
        self.assertEqual(encode_key("@", {"ctrl", "alt"}, text="@"), b"@")
        self.assertEqual(encode_key("a", {"ctrl", "alt"}, text="a"), b"a")

    def test_xterm_modifier_table(self):
        combos = [
            ((), 1), (("shift",), 2), (("alt",), 3), (("ctrl",), 5),
            (("shift", "alt"), 4), (("shift", "ctrl"), 6),
            (("alt", "ctrl"), 7), (("shift", "alt", "ctrl"), 8),
        ]
        cases = []
        for key, final in (("Up", "A"), ("Down", "B"), ("Right", "C"),
                           ("Left", "D"), ("Home", "H"), ("End", "F")):
            for mods, m in combos[1:5]:
                cases.append((key, mods, f"\x1b[1;{m}{final}".encode()))
        for key, num in (("PgUp", 5), ("PgDn", 6), ("Ins", 2), ("Del", 3)):
            for mods, m in combos[1:4]:
                cases.append((key, mods, f"\x1b[{num};{m}~".encode()))
        for key, final in (("F1", "P"), ("F2", "Q"), ("F3", "R"), ("F4", "S")):
            for mods, m in combos[1:3]:
                cases.append((key, mods, f"\x1b[1;{m}{final}".encode()))
        for key, num in (("F5", 15), ("F12", 24)):
            for mods, m in combos[1:3]:
                cases.append((key, mods, f"\x1b[{num};{m}~".encode()))
        self.assertGreaterEqual(len(cases), 40)
        for key, mods, want in cases:
            self.assertEqual(encode_key(key, set(mods)), want,
                             f"{key} {mods}")


if __name__ == "__main__":
    unittest.main()
