"""Options specific to full-system cold boots."""
from contextlib import redirect_stderr
from io import StringIO
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from vmgui.console import harness

DP = harness.DPCTL


class BootOptions(unittest.TestCase):
    def test_auto_initrd_reserves_state_and_falls_back_on_small_vms(self):
        # Windows 的 CRT 还原空值时会删除变量。只替换 Python 的查询表，
        # 避免影响后续子进程继承的 Git 等工具的环境。
        with patch.object(os, "environ", {"DICTPEN_LOADVM": "", "DICTPEN_SNAPSHOT": ""}), \
                patch.object(DP.shutil, "disk_usage") as usage:
            args = SimpleNamespace(fast=False, raw_initrd=None)
            usage.return_value = SimpleNamespace(free=3072 * 1024**2)
            self.assertTrue(DP._use_raw_initrd(args, "2G", 1024))
            self.assertFalse(DP._use_raw_initrd(args, "2G", 1025))
            self.assertFalse(DP._use_raw_initrd(args, "1024M", 0))
            usage.side_effect = OSError("unknown")
            self.assertFalse(DP._use_raw_initrd(args, "2G", 0))
            args.raw_initrd = True
            self.assertTrue(DP._use_raw_initrd(args, "2G", 0))
            args.raw_initrd = False
            self.assertFalse(DP._use_raw_initrd(args, "2G", 0))

    def test_linux_direct_boot_and_snapshot_display_rom(self):
        panel = SimpleNamespace(xres=560, yres=170)
        legacy = "bochs-display,xres=560,yres=170"

        def option(snapshot=None):
            ctx = DP.BootContext(display_rom=DP._display_rom(snapshot))
            return DP.runtimes.Runtime.display_args(panel, ctx)[1]

        with patch.object(DP.sys, "platform", "linux"), patch.object(os.path, "isfile") as exists:
            exists.return_value = False
            self.assertEqual(option(), legacy + ",romfile=")
            self.assertEqual(option({}), legacy)
            exists.side_effect = lambda p: p.startswith("/usr/share/seabios/")
            self.assertEqual(option({"display_rom": True}),
                             legacy + ",romfile=/usr/share/seabios/vgabios-bochs-display.bin")
            self.assertEqual(option({"display_rom": False}), legacy + ",romfile=")
            exists.side_effect = None
            exists.return_value = True
            self.assertEqual(option({}), legacy)
        with patch.object(DP.sys, "platform", "win32"):
            self.assertEqual(option(), legacy)
            self.assertEqual(option({"display_rom": False}), legacy + ",romfile=")

    def test_snapshots_keep_gzip_layout(self):
        args = SimpleNamespace(fast=True, raw_initrd=None)
        with patch.object(DP.shutil, "disk_usage", side_effect=AssertionError):
            self.assertFalse(DP._use_raw_initrd(args, "2G", 0))
            args.fast = False
            with patch.object(os, "environ", {"DICTPEN_SNAPSHOT": "1"}):
                self.assertFalse(DP._use_raw_initrd(args, "2G", 0))
            with patch.object(os, "environ", {"DICTPEN_LOADVM": "home"}):
                self.assertFalse(DP._use_raw_initrd(args, "2G", 0))

    def test_cold_options_rejected_before_fast_or_app_launch(self):
        for mode in ("system", "bwrap", "miniapp"):
            for flag in ("ap", "raw_initrd"):
                with self.subTest(mode=mode, flag=flag), redirect_stderr(StringIO()):
                    args = SimpleNamespace(mode=mode, fast=mode == "system", **{flag: False})
                    self.assertEqual(DP.cmd_up(args), 2)
