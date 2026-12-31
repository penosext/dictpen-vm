"""Check the A7 miniapp restart command without running the guest init script."""
from pathlib import Path
import re
import shlex
import unittest


class A7RestartTheme(unittest.TestCase):
    def test_restart_keeps_the_a7_display_theme(self):
        patches = Path(__file__).resolve().parents[2] / "packs" / "a7pro" / "patches"
        first = (patches / "runDictPen.sh").read_text(encoding="utf-8")
        theme = re.findall(r"^export MOCK_THEME=(\S+)$", first, re.MULTILINE)
        self.assertEqual(theme, ["theme-y09"])
        restart = (patches / "S50vm-keys").read_text(encoding="utf-8")
        commands = [shlex.split(line, comments=True) for line in restart.splitlines()
                    if "setsid /usr/bin/miniapp" in line]
        self.assertEqual(len(commands), 1)
        env = commands[0][:commands[0].index("setsid")]
        self.assertIn("MOCK_THEME=" + theme[0], env)
