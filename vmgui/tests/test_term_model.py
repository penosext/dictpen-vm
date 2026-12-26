import unittest

try:
    import pyte  # noqa: F401
    HAVE_PYTE = True
except Exception:  # pragma: no cover
    HAVE_PYTE = False

from vmgui.term.model import TerminalModel, color_to_rgb
from vmgui.term import model as model_mod
from vmgui.term.errors import TerminalUnavailable
from vmgui.tests.tiers import slow


@unittest.skipUnless(HAVE_PYTE, "pyte 未安装")
class TestTerminalModel(unittest.TestCase):
    def test_incremental_utf8(self):
        m = TerminalModel(10, 2)
        raw = "中".encode("utf-8")
        m.feed(raw[:1])
        m.feed(raw[1:])
        self.assertEqual(m.line(0)[0].text, "中")

    def test_wide_char_two_cells(self):
        m = TerminalModel(10, 2)
        m.feed("中A".encode("utf-8"))
        row = m.line(0)
        self.assertTrue(row[0].wide)
        self.assertFalse(row[0].continuation)
        self.assertTrue(row[1].continuation)
        self.assertEqual(row[2].text, "A")

    def test_scrollback(self):
        m = TerminalModel(10, 3, scrollback=5)
        m.feed(b"A\r\nB\r\nC\r\nD")
        self.assertEqual(m.scrollback_len, 1)
        self.assertEqual([c.text for c in m.scrollback_line(0)][:2], ["A", " "])
        self.assertEqual(m.line(0)[0].text, "B")
        self.assertEqual(m.line(2)[0].text, "D")

    def test_dirty_lines_clear(self):
        m = TerminalModel(10, 2)
        m.feed(b"x")
        self.assertIn(0, m.dirty_lines())
        self.assertEqual(m.dirty_lines(), [])

    def test_resize_shrink_grow(self):
        m = TerminalModel(10, 4)
        m.feed(b"aa\r\nbb\r\ncc\r\ndd")
        m.resize(5, 2)
        self.assertEqual((m.cols, m.rows), (5, 2))
        x, y, _ = m.cursor()
        self.assertLessEqual(x, 4)
        self.assertLessEqual(y, 1)
        m.resize(8, 4)
        self.assertEqual((m.cols, m.rows), (8, 4))
        self.assertEqual(len(m.snapshot()), 4)

    def test_alt_1049_restores_screen_and_cursor(self):
        m = TerminalModel(20, 4)
        m.feed(b"hello")
        self.assertEqual(m.cursor()[:2], (5, 0))
        m.feed(b"\x1b[?1049hALT")
        self.assertTrue(m.in_alt_screen)
        self.assertEqual(m.line(0)[0].text, "A")
        m.feed(b"\x1b[?1049l")
        self.assertFalse(m.in_alt_screen)
        self.assertEqual(m.cursor()[:2], (5, 0))
        self.assertEqual([c.text for c in m.line(0)][:5], list("hello"))

    def test_alt_47_and_1047_variants(self):
        for seq in (b"\x1b[?47h", b"\x1b[?1047h"):
            m = TerminalModel(10, 2)
            m.feed(b"main")
            m.feed(seq)
            self.assertTrue(m.in_alt_screen)
            m.feed(b"alt")
            self.assertEqual(m.line(0)[0].text, "a")
            leave = seq[:-1] + b"l"
            m.feed(leave)
            self.assertFalse(m.in_alt_screen)
            self.assertEqual(m.line(0)[0].text, "m")

    def test_repeated_alt_enter_is_ignored(self):
        m = TerminalModel(10, 2)
        m.feed(b"\x1b[?1049hA\x1b[?1049hB")
        self.assertTrue(m.in_alt_screen)
        self.assertEqual(m.line(0)[0].text, "A")
        self.assertEqual(m.line(0)[1].text, "B")

    def test_alt_resize_and_no_scrollback(self):
        m = TerminalModel(10, 2, scrollback=10)
        m.feed(b"\x1b[?1049h" + b"\r\n".join([b"1", b"2", b"3"]))
        self.assertGreaterEqual(m.scrollback_len, 0)
        self.assertEqual(m.scrollback_len, 0)
        m.resize(12, 3)
        self.assertEqual((m.cols, m.rows), (12, 3))

    def test_device_status_and_attributes(self):
        got = []
        m = TerminalModel(10, 4, on_input=got.append)
        m.feed(b"\x1b[2;3H\x1b[6n\x1b[c")
        self.assertIn(b"\x1b[2;3R", got)
        self.assertIn(b"\x1b[?6c", got)

    def test_colors(self):
        self.assertEqual(color_to_rgb("red"), (205, 0, 0))
        self.assertEqual(color_to_rgb("cd0000"), (205, 0, 0))
        self.assertIsNone(color_to_rgb("default"))
        m = TerminalModel(10, 2)
        m.feed(b"\x1b[38;2;1;2;3mX")
        self.assertEqual(m.line(0)[0].fg, (1, 2, 3))
        m2 = TerminalModel(10, 2)
        m2.feed(b"\x1b[38;5;196mY")
        self.assertIsNotNone(m2.line(0)[0].fg)

    def test_attrs_reverse_bold_underline(self):
        m = TerminalModel(10, 2)
        m.feed(b"\x1b[1;4;7mX")
        c = m.line(0)[0]
        self.assertTrue(c.bold)
        self.assertTrue(c.underline)
        self.assertTrue(c.reverse)

    def test_title_and_application_cursor(self):
        m = TerminalModel(10, 2)
        m.feed(b"\x1b]0;hello\x07\x1b[?1h")
        self.assertEqual(m.title, "hello")
        self.assertTrue(m.application_cursor)
        m.feed(b"\x1b[?1l")
        self.assertFalse(m.application_cursor)

    def test_cursor_visibility(self):
        m = TerminalModel(10, 2)
        m.feed(b"\x1b[?25l")
        self.assertFalse(m.cursor()[2])
        m.feed(b"\x1b[?25h")
        self.assertTrue(m.cursor()[2])

    def test_missing_pyte_raises_unavailable(self):
        saved = model_mod._PYTE_OK
        try:
            model_mod._PYTE_OK = False
            with self.assertRaises(TerminalUnavailable) as ctx:
                TerminalModel()
            self.assertIn("requirements.txt", str(ctx.exception))
        finally:
            model_mod._PYTE_OK = saved

    def test_sparse_row_after_clear_and_cursor(self):
        m = TerminalModel(80, 24)
        m.feed(b"\x1b[2J\x1b[5;20Hxyz")
        row = m.line(4)
        self.assertEqual(row[19].text, "x")
        self.assertEqual(row[20].text, "y")
        self.assertEqual(row[21].text, "z")
        self.assertEqual(row[0].text, " ")
        self.assertEqual(row[18].text, " ")
        self.assertEqual(row[22].text, " ")

    def test_alt_mode_does_not_drop_other_modes(self):
        m = TerminalModel(20, 5)
        m.feed(b"\x1b[?25l")                     # 先隐藏
        m.feed(b"\x1b[?25;1049h")                # 25h=显示，同时进备用屏
        self.assertTrue(m.in_alt_screen)
        self.assertTrue(m.cursor()[2])
        m.feed(b"\x1b[?1049l")
        self.assertFalse(m.in_alt_screen)

        m2 = TerminalModel(20, 5)
        m2.feed(b"\x1b[?25h")                    # 先显示
        m2.feed(b"\x1b[?1049;25l")               # 退出备用屏 + 25l=隐藏
        self.assertFalse(m2.in_alt_screen)
        self.assertFalse(m2.cursor()[2])

        m3 = TerminalModel(20, 5)
        m3.feed(b"\x1b[?1;1049h")
        self.assertTrue(m3.in_alt_screen)
        self.assertTrue(m3.application_cursor)

    def test_global_modes_survive_alt_switch(self):
        m = TerminalModel(20, 5)
        m.feed(b"\x1b[?1h\x1b[?1049h")
        self.assertTrue(m.application_cursor)
        m.feed(b"\x1b[?1049l")
        self.assertTrue(m.application_cursor)
        m.feed(b"\x1b[?1l")
        self.assertFalse(m.application_cursor)

        m.feed(b"\x1b[?2004h\x1b[?1049h")
        self.assertTrue(m.bracketed_paste)
        m.feed(b"\x1b[?1049l")
        self.assertTrue(m.bracketed_paste)
        m.feed(b"\x1b[?2004l")
        self.assertFalse(m.bracketed_paste)

    @slow("多线程 feed + 快照压力循环（约 8 s）")
    def test_thread_safety_stress(self):
        import random
        import threading
        import time

        rng = random.Random(1234)
        parts = [b"line \xe4\xb8\xad\xe6\x96\x87\r\n", b"\x1b[31mred\x1b[0m ",
                 b"\x1b[2J", b"\x1b[5;20Hxyz", b"abc\n"]
        data = b"".join(rng.choice(parts) for _ in range(150000))[:1024 * 1024]
        self.assertEqual(len(data), 1024 * 1024)
        m = TerminalModel(80, 24, scrollback=500)
        errors = []
        stop = threading.Event()

        def feeder():
            try:
                end = time.time() + 3.0
                while time.time() < end:
                    m.feed_chunked(data)
            except BaseException as exc:  # 线程里的异常要带回来断言
                errors.append(("feed", exc))

        def reader():
            try:
                while not stop.is_set():
                    m.snapshot()
                    m.dirty_lines()
                    m.scrollback_line(0)
            except BaseException as exc:
                errors.append(("read", exc))

        t1 = threading.Thread(target=feeder)
        t2 = threading.Thread(target=reader)
        t1.start()
        t2.start()
        t1.join()
        stop.set()
        t2.join()
        self.assertEqual(errors, [])

    def test_feed_chunked_exists_and_works(self):
        m = TerminalModel(20, 4)
        m.feed_chunked("中文abc".encode("utf-8"), chunk=1)
        text = "".join(c.text for c in m.line(0))
        self.assertTrue(text.startswith("中文abc"))

    def test_resize_keeps_prompt_line(self):
        m = TerminalModel(10, 4)
        m.feed(b"A\r\nB\r\nC\r\nPROMPT")
        self.assertEqual(m.cursor()[1], 3)
        m.resize(10, 2)
        text = "".join(c.text for c in m.line(1))
        self.assertIn("PROMPT", text)
        self.assertEqual(m.cursor()[1], 1)

    # ---- T1.2 A：快照原子性 / Frame / 分块一致性 -------------------- #
    @slow("线程竞争窗口里反复 feed + snapshot（约 3 s）")
    def test_snapshot_is_atomic_across_feed(self):
        import threading
        import time

        cols, rows = 10, 8
        m = TerminalModel(cols, rows)

        def screen(ch):
            return (b"\x1b[H" + (ch * cols + b"\r\n") * (rows - 1)
                    + ch * cols)

        frames = [screen(b"A"), screen(b"B")]
        stop = threading.Event()
        violations = []
        errors = []
        counts = {"feed": 0, "snap": 0}

        def writer():
            try:
                i = 0
                end = time.time() + 3.0
                while time.time() < end:
                    m.feed(frames[i % 2])
                    i += 1
                    counts["feed"] += 1
            except BaseException as exc:
                errors.append(("feed", exc))

        def reader():
            try:
                while not stop.is_set():
                    snap = m.snapshot()
                    counts["snap"] += 1
                    # T2.1：必须检查**整份快照**所有格子属于同一次 feed。
                    # 只看每行内部会漏掉“上 A 下 B”的撕裂 —— 每行仍是单一字符。
                    chars = {c.text for row in snap for c in row}
                    if len(chars) != 1:
                        violations.append(
                            (len(chars), "".join(sorted(chars))[:8]))
                        return
            except BaseException as exc:
                errors.append(("read", exc))

        t1 = threading.Thread(target=writer)
        t2 = threading.Thread(target=reader)
        t1.start()
        t2.start()
        t1.join()
        stop.set()
        t2.join()
        self.assertEqual(errors, [])
        self.assertEqual(violations, [])
        self.assertGreater(counts["feed"], 0)
        self.assertGreater(counts["snap"], 0)

    @slow("两帧整屏竞争下反复 take_frame（约 3 s）")
    def test_take_frame_cursor_and_rows_are_from_same_feed(self):
        """T2.1 B4：Frame 的光标位置与脏行必须来自同一次 feed。

        两帧整屏写入：A 把光标放在最后一行，B 把光标放在第一行。
        若 take_frame 在锁外读光标，读者会拿到“A 的行 + B 的光标”（或反之）。
        """
        import threading
        import time

        cols, rows = 12, 10
        m = TerminalModel(cols, rows, scrollback=50)

        def screen(ch: bytes, cursor_row: int) -> bytes:
            body = (ch * cols + b"\r\n") * (rows - 1) + ch * cols
            return b"\x1b[H" + body + f"\x1b[{cursor_row};1H".encode()

        frames = [screen(b"A", rows), screen(b"B", 1)]
        # 先吃掉首帧，避免把初始空格屏算成一次 feed。
        m.feed(frames[0])
        m.take_frame()

        stop = threading.Event()
        violations = []
        errors = []
        counts = {"feed": 0, "frame": 0}

        def writer():
            try:
                i = 0
                end = time.time() + 3.0
                while time.time() < end:
                    m.feed(frames[i % 2])
                    i += 1
                    counts["feed"] += 1
            except BaseException as exc:
                errors.append(("feed", exc))

        def reader():
            try:
                while not stop.is_set():
                    f = m.take_frame()
                    counts["frame"] += 1
                    if not f.dirty:
                        continue
                    texts = {c.text for row in f.dirty.values() for c in row}
                    cy = f.cursor[1]
                    want = "A" if cy == rows - 1 else "B" if cy == 0 else None
                    if want is None or texts != {want}:
                        violations.append((cy, "".join(sorted(texts))[:8]))
                        return
            except BaseException as exc:
                errors.append(("read", exc))

        t1 = threading.Thread(target=writer)
        t2 = threading.Thread(target=reader)
        t1.start()
        t2.start()
        t1.join()
        stop.set()
        t2.join()
        self.assertEqual(errors, [])
        self.assertEqual(violations, [])
        self.assertGreater(counts["feed"], 0)
        self.assertGreater(counts["frame"], 0)

    def test_take_frame_first_call_full_then_empty(self):
        m = TerminalModel(10, 4)
        m.feed(b"abc")
        f1 = m.take_frame()
        self.assertEqual((f1.cols, f1.rows), (10, 4))
        self.assertEqual(sorted(f1.dirty), [0, 1, 2, 3])
        self.assertEqual([c.text for c in f1.dirty[0]][:3], ["a", "b", "c"])
        f2 = m.take_frame()
        self.assertEqual(f2.dirty, {})

    def test_take_frame_fields(self):
        m = TerminalModel(10, 4, scrollback=5)
        m.feed(b"\x1b]0;TITLE\x07\x1b[?1h\x1b[?2004h\x1b[2;3HXY")
        f = m.take_frame()
        self.assertEqual(f.cursor, (4, 1, True))
        self.assertFalse(f.in_alt_screen)
        self.assertTrue(f.application_cursor)
        self.assertTrue(f.bracketed_paste)
        self.assertEqual(f.title, "TITLE")
        self.assertEqual(f.scrollback_len, 0)
        self.assertGreater(f.generation, 0)

    def test_take_frame_generation_and_resize_dirty(self):
        m = TerminalModel(10, 4)
        g0 = m.take_frame().generation
        m.feed(b"x")
        f1 = m.take_frame()
        self.assertGreater(f1.generation, g0)
        self.assertEqual(sorted(f1.dirty), [0])
        g1 = f1.generation
        m.resize(10, 6)
        f2 = m.take_frame()
        self.assertGreater(f2.generation, g1)
        self.assertEqual(sorted(f2.dirty), [0, 1, 2, 3, 4, 5])
        self.assertEqual(m.take_frame().dirty, {})

    def test_feed_chunked_matches_feed_on_fixtures(self):
        from pathlib import Path

        fix = Path(__file__).with_name("fixtures") / "term"
        for name in ("vi_enter.raw", "vi_exit.raw", "top.raw", "htop.raw",
                     "less.raw", "watch.raw"):
            raw = (fix / name).read_bytes()
            base = TerminalModel(80, 24)
            base.feed(raw)
            for chunk in (1, 7):
                m = TerminalModel(80, 24)
                m.feed_chunked(raw, chunk=chunk)
                self.assertEqual(m.snapshot(), base.snapshot(),
                                 f"{name} chunk={chunk}")
                self.assertEqual(m.cursor(), base.cursor(),
                                 f"{name} chunk={chunk}")
                self.assertEqual(m.in_alt_screen, base.in_alt_screen,
                                 f"{name} chunk={chunk}")

    def test_feed_chunked_matches_feed_utf8(self):
        raw = ("\x1b[31m中文ABC\x1b[0m\r\n\x1b[2J\x1b[3;5H中"
               .encode("utf-8"))
        base = TerminalModel(20, 6)
        base.feed(raw)
        for chunk in (1, 2, 3, 7):
            m = TerminalModel(20, 6)
            m.feed_chunked(raw, chunk=chunk)
            self.assertEqual(m.snapshot(), base.snapshot(), f"chunk={chunk}")
            self.assertEqual(m.cursor(), base.cursor(), f"chunk={chunk}")

    # ---- T1.2 B：resize 语义 ---------------------------------------- #
    @staticmethod
    def _fill_rows(m, count, cols=10, start=ord("A")):
        lines = [bytes([start + i]) * cols for i in range(count)]
        m.feed(b"\x1b[H" + b"\r\n".join(lines))

    def test_resize_keeps_prompt_when_cursor_at_top(self):
        m = TerminalModel(10, 24)
        m.feed(b"\x1b[2J\x1b[HPROMPT")
        self.assertEqual(m.cursor()[1], 0)
        m.resize(10, 10)
        self.assertIn("PROMPT", "".join(c.text for c in m.line(0)))
        self.assertEqual(m.cursor()[1], 0)

    def test_resize_scrolls_top_rows_to_history(self):
        m = TerminalModel(10, 24)
        self._fill_rows(m, 13)                 # A..M，行 0..12
        m.feed(b"\x1b[13;1H")
        self.assertEqual(m.cursor()[1], 12)
        m.resize(10, 8)
        self.assertEqual(m.scrollback_len, 5)
        for offset, ch in enumerate(("E", "D", "C", "B", "A")):
            self.assertEqual(m.scrollback_line(offset)[0].text, ch)
        for y in range(8):
            self.assertEqual(m.line(y)[0].text, chr(ord("F") + y))
        self.assertEqual(m.cursor()[1], 7)

    def test_resize_crops_bottom_when_cursor_above(self):
        m = TerminalModel(10, 24)
        self._fill_rows(m, 16)                 # A..P，行 0..15
        m.feed(b"\x1b[6;1H")                   # y=5
        before = m.scrollback_len
        m.resize(10, 12)
        self.assertEqual(m.scrollback_len, before)
        for y in range(12):
            self.assertEqual(m.line(y)[0].text, chr(ord("A") + y))
        self.assertEqual(m.cursor()[1], 5)

    def test_resize_grow_keeps_content_and_pads(self):
        m = TerminalModel(10, 10)
        self._fill_rows(m, 3)
        m.feed(b"\x1b[2;1H")
        before = m.scrollback_len
        m.resize(10, 20)
        self.assertEqual([m.line(y)[0].text for y in range(3)],
                         ["A", "B", "C"])
        for y in range(3, 20):
            self.assertEqual("".join(c.text for c in m.line(y)), " " * 10)
        self.assertEqual(m.cursor()[1], 1)
        self.assertEqual(m.scrollback_len, before)

    def test_resize_alt_keeps_top_and_never_scrolls(self):
        m = TerminalModel(10, 10)
        m.feed(b"\x1b[?1049h")
        self._fill_rows(m, 10)                 # A..J
        m.feed(b"\x1b[8;1H")                   # y=7
        m.resize(10, 4)
        self.assertTrue(m.in_alt_screen)
        self.assertEqual(m.scrollback_len, 0)
        self.assertEqual([m.line(y)[0].text for y in range(4)],
                         list("ABCD"))
        self.assertEqual(m.cursor()[1], 3)
        m.resize(10, 8)
        self.assertEqual([m.line(y)[0].text for y in range(4)],
                         list("ABCD"))
        for y in range(4, 8):
            self.assertEqual("".join(c.text for c in m.line(y)), " " * 10)
        self.assertEqual(m.scrollback_len, 0)

    def test_resize_columns_crop_and_pad_without_reflow(self):
        m = TerminalModel(10, 4)
        m.feed(b"ABCDEFGHIJ\x1b[1;10H")
        self.assertEqual(m.cursor()[0], 9)
        m.resize(6, 4)
        self.assertEqual("".join(c.text for c in m.line(0)), "ABCDEF")
        self.assertEqual(m.cursor()[0], 5)
        m.resize(12, 4)
        self.assertEqual("".join(c.text for c in m.line(0)),
                         "ABCDEF" + " " * 6)
        self.assertEqual(m.cursor()[0], 5)

    # ---- T1.3 A：回滚锚点与原子窗口 -------------------------------- #
    def test_scrollback_total_counts_all_rows(self):
        m = TerminalModel(10, 3, scrollback=5)
        self.assertEqual(m.take_frame().scrollback_total, 0)
        for i in range(10):
            m.feed(f"L{i}\r\n".encode())
        f = m.take_frame()
        self.assertEqual(f.scrollback_total, 8)
        self.assertEqual(m.scrollback_len, 5)
        for i in range(10, 20):
            m.feed(f"L{i}\r\n".encode())
        self.assertEqual(m.take_frame().scrollback_total, 18)
        self.assertEqual(m.scrollback_len, 5)

    def test_scrollback_total_ignores_alt_screen(self):
        m = TerminalModel(10, 3, scrollback=5)
        m.feed(b"\x1b[?1049h")
        for i in range(10):
            m.feed(f"a{i}\r\n".encode())
        self.assertEqual(m.take_frame().scrollback_total, 0)
        self.assertEqual(m.scrollback_len, 0)

    def test_resize_scroll_adds_to_scrollback_total(self):
        m = TerminalModel(10, 24, scrollback=100)
        self._fill_rows(m, 13)
        m.feed(b"\x1b[13;1H")
        before = m.take_frame().scrollback_total
        m.resize(10, 8)
        self.assertEqual(m.take_frame().scrollback_total, before + 5)
        self.assertEqual(m.scrollback_len, 5)

    def test_scrollback_slice_matches_lines(self):
        m = TerminalModel(10, 3, scrollback=10)
        for i in range(8):
            m.feed(f"L{i}\r\n".encode())
        n = m.scrollback_len
        self.assertGreater(n, 0)
        self.assertEqual(m.scrollback_slice(0, 2),
                         (m.scrollback_line(0), m.scrollback_line(1)))
        self.assertEqual(len(m.scrollback_slice(0, 100)), n)
        self.assertEqual(m.scrollback_slice(n, 5), ())
        self.assertEqual(m.scrollback_slice(-1, 2), ())
        self.assertEqual(m.scrollback_slice(n - 1, 5),
                         (m.scrollback_line(n - 1),))

    @slow("feed 线程下反复取 scrollback 切片（约 3 s）")
    def test_scrollback_slice_is_atomic_under_feed(self):
        import threading
        import time

        m = TerminalModel(20, 5, scrollback=300)
        stop = threading.Event()
        errors = []
        produced = [0]

        def writer():
            try:
                i = 0
                end = time.time() + 3.0
                while time.time() < end:
                    i += 1
                    m.feed_chunked(f"{i:06d}\r\n".encode(), chunk=3)
                produced[0] = i
            except BaseException as exc:
                errors.append(("feed", exc))

        def reader():
            try:
                while not stop.is_set():
                    rows = m.scrollback_slice(0, 50)
                    nums = []
                    for row in rows:
                        text = "".join(c.text for c in row).strip()
                        if not text.isdigit():
                            errors.append(("bad", text))
                            return
                        nums.append(int(text))
                    for a, b in zip(nums, nums[1:]):
                        if b != a - 1:
                            errors.append(("gap", nums[:5]))
                            return
            except BaseException as exc:
                errors.append(("read", exc))

        t1 = threading.Thread(target=writer)
        t2 = threading.Thread(target=reader)
        t1.start()
        t2.start()
        t1.join()
        stop.set()
        t2.join()
        self.assertEqual(errors, [])
        self.assertGreater(produced[0], 0)

    # ---- T1.3 B：终端语义 ------------------------------------------- #
    def test_tab_stops_follow_resize(self):
        m = TerminalModel(80, 5)
        m.feed(b"\x1b[1;80H")
        self.assertEqual(m.cursor()[0], 79)
        m.resize(120, 5)
        m.feed(b"\t")
        self.assertEqual(m.cursor()[0], 80)
        m.feed(b"\t")
        self.assertEqual(m.cursor()[0], 88)
        m.resize(80, 5)
        m.resize(120, 5)
        m.feed(b"\t")
        self.assertEqual(m.cursor()[0], 80)
        m.feed(b"\t")
        self.assertEqual(m.cursor()[0], 88)

    def test_cursor_hidden_is_global_across_alt(self):
        m = TerminalModel(20, 5)
        m.feed(b"\x1b[?25l\x1b[?1049h")
        self.assertFalse(m.cursor()[2])
        self.assertFalse(m.take_frame().cursor[2])
        m.feed(b"\x1b[?25h")
        self.assertTrue(m.cursor()[2])

        m2 = TerminalModel(20, 5)
        m2.feed(b"\x1b[?1049h\x1b[?25l\x1b[?1049l")
        self.assertFalse(m2.cursor()[2])
        m2.feed(b"\x1b[?25h")
        self.assertTrue(m2.cursor()[2])

    def test_ris_clears_global_modes_and_alt(self):
        m = TerminalModel(20, 5)
        m.feed(b"\x1b[?1h\x1b[?2004h")
        self.assertTrue(m.application_cursor)
        self.assertTrue(m.bracketed_paste)
        m.feed(b"\x1bc")
        self.assertFalse(m.application_cursor)
        self.assertFalse(m.bracketed_paste)
        self.assertTrue(m.cursor()[2])
        self.assertFalse(m.in_alt_screen)

        m2 = TerminalModel(20, 5)
        m2.feed(b"\x1b[?1049h\x1b[?1h\x1bc")
        self.assertFalse(m2.in_alt_screen)
        self.assertFalse(m2.application_cursor)

    def test_alt_resize_then_leave_primary(self):
        m = TerminalModel(10, 24)
        m.feed(b"\x1b[20;1HPROMPT")
        m.feed(b"\x1b[?1049h")
        m.resize(10, 10)
        m.feed(b"\x1b[?1049l")
        self.assertFalse(m.in_alt_screen)
        x, y, _ = m.cursor()
        self.assertTrue(0 <= x < 10)
        self.assertTrue(0 <= y < 10)
        self.assertIn("PROMPT", "".join(c.text for c in m.line(9)))

    def test_alt_resize_columns_then_leave(self):
        m = TerminalModel(80, 24)
        m.feed(b"\x1b[20;70HPROMPT")
        m.feed(b"\x1b[?1049h")
        m.resize(40, 24)
        m.feed(b"\x1b[?1049l")
        x, y, _ = m.cursor()
        self.assertTrue(0 <= x < 40)
        self.assertTrue(0 <= y < 24)

    # ---- T1.3 C：回调隔离 ------------------------------------------- #
    def test_on_input_exception_does_not_break_feed(self):
        errors = []

        def callback(data):
            errors.append(("cb", data))
            raise RuntimeError("boom")

        m = TerminalModel(20, 4, on_input=callback)
        m.feed(b"\x1b[6nabc")
        self.assertEqual(errors[0][0], "cb")
        self.assertIsInstance(m.last_callback_error, RuntimeError)
        text = "".join(c.text for c in m.line(0))
        self.assertIn("abc", text)

    def test_on_input_can_call_snapshot(self):
        seen = []

        def callback(data):
            seen.append(len(m.snapshot()))

        m = TerminalModel(20, 4, on_input=callback)
        m.feed(b"\x1b[6n")
        self.assertEqual(seen, [4])


if __name__ == "__main__":
    unittest.main()
