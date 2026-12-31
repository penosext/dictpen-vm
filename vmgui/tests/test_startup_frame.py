"""Use synthetic pixels only, without starting a guest or mounting anything."""
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from scripts import packlib
from vmgui.tests.test_initramfs_reclaim import SHELL

HOOK = Path(__file__).resolve().parents[2] / "packs/_shared/portrait.sh"
MODELS = {"a6pro": (560, 170, 192, 0), "a7p": (1020, 266, 256, 13),
          "a7pro": (640, 172, 192, 0)}


class StartupFrame(unittest.TestCase):
    def test_only_portrait_packs_include_filter(self):
        for key in packlib.pack_names():
            p = packlib.load_pack(key)
            files = [Path(path).resolve() for name, path, _ in p.patch_sources()
                     if name == "/patches/hooks/portrait.sh"]
            self.assertEqual(files, [HOOK] if key in MODELS else [])
            if files:
                self.assertEqual((p.xres, p.yres), MODELS[key][:2])

    @unittest.skipUnless(SHELL, "requires sh or Git for Windows")
    def test_unknown_asset_does_not_mount_or_modify(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root)
            logo = target / "etc/miniapp/resources/youdao_startup_logo.bmp"
            logo.parent.mkdir(parents=True)
            logo.write_bytes(b"unrecognized")
            hook = HOOK.read_text(encoding="utf-8")
            fixture = """
PACK=a6pro
PANEL=560x170
TARGET=.
mkdir -p usr/bin dev
echo '#!/bin/sh' > usr/bin/perl
chmod 755 usr/bin/perl
mount() { echo tried > mount-call; return 1; }
"""
            subprocess.run([SHELL, "-c", fixture + hook], cwd=root, check=True, timeout=10)
            self.assertEqual(logo.read_bytes(), b"unrecognized")
            self.assertFalse((target / "mount-call").exists())

    @unittest.skipUnless(SHELL, "requires sh or Git for Windows")
    def test_rgb565_corners_pitch_and_padding(self):
        if subprocess.run([SHELL, "-c", "command -v perl >/dev/null"]).returncode:
            self.skipTest("requires perl")
        code = HOOK.read_text(encoding="utf-8").split("/usr/bin/perl -e '", 1)[1].split(
            """' "$width" """, 1)[0]
        for key, (width, height, pitch, top) in MODELS.items():
            with self.subTest(pack=key):
                raw = bytearray(width * pitch * 2)
                # Left/top in the raw portrait maps to right/top in landscape.
                struct.pack_into("<H", raw, 0, 0xf800)
                struct.pack_into("<H", raw, (width - 1) * pitch * 2, 0x07e0)
                last = height - 2 * top - 1
                struct.pack_into("<H", raw, 2 * last, 0x001f)
                struct.pack_into("<H", raw, 2 * (pitch - 1), 0xffff)
                args = [str(v) for v in (width, height, pitch, top)]
                result = subprocess.run([SHELL, "-c", 'exec perl -e "$@"', "test", code, *args],
                                        input=raw, capture_output=True, check=True, timeout=10)
                expected = bytearray(width * height * 4)
                green = top * width * 4
                red = green + (width - 1) * 4
                blue = red + last * 4 * width
                expected[red] = expected[green + 1] = expected[blue + 2] = 255
                self.assertTrue(result.stdout == expected)
