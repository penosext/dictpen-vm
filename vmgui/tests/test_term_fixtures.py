import re
import unittest
from pathlib import Path

try:
    import pyte  # noqa: F401
    HAVE_PYTE = True
except Exception:  # pragma: no cover
    HAVE_PYTE = False

from vmgui.term.model import TerminalModel

FIX = Path(__file__).with_name("fixtures") / "term"


def read(name: str) -> bytes:
    return (FIX / name).read_bytes()


@unittest.skipUnless(HAVE_PYTE, "pyte 未安装")
class TestTermFixtures(unittest.TestCase):
    def test_total_size(self):
        total = sum(p.stat().st_size for p in FIX.glob("*.raw"))
        self.assertLessEqual(total, 50 * 1024)

    def test_no_mac_or_ipv4(self):
        for p in FIX.glob("*.raw"):
            data = p.read_bytes()
            self.assertIsNone(re.search(rb"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", data), p.name)
            self.assertIsNone(re.search(rb"\b(?:\d{1,3}\.){3}\d{1,3}\b", data), p.name)

    def test_top_fixture(self):
        m = TerminalModel(80, 24)
        m.feed(read("top.raw"))
        text = "\n".join("".join(c.text for c in row) for row in m.snapshot())
        self.assertIn("Mem:", text)
        self.assertIn("PID", text)
        self.assertFalse(m.in_alt_screen)

    def test_htop_fixture(self):
        m = TerminalModel(80, 24)
        m.feed(read("htop.raw"))
        self.assertTrue(m.in_alt_screen)
        text = "\n".join("".join(c.text for c in row) for row in m.snapshot())
        self.assertIn("Tasks:", text)

    def test_less_fixture(self):
        m = TerminalModel(80, 24)
        m.feed(read("less.raw"))
        text = "\n".join("".join(c.text for c in row) for row in m.snapshot())
        self.assertIn("Almond-3566", text)

    def test_watch_fixture(self):
        m = TerminalModel(80, 24)
        m.feed(read("watch.raw"))
        text = "\n".join("".join(c.text for c in row) for row in m.snapshot())
        self.assertIn("Every 1s", text)
        self.assertIn("date", text)

    def test_vi_alt_round_trip(self):
        m = TerminalModel(100, 30)
        m.feed(read("vi_enter.raw"))
        self.assertTrue(m.in_alt_screen)
        text = "\n".join("".join(c.text for c in row) for row in m.snapshot())
        self.assertIn("Almond-3566", text)
        m.feed(read("vi_exit.raw"))
        self.assertFalse(m.in_alt_screen)


if __name__ == "__main__":
    unittest.main()
