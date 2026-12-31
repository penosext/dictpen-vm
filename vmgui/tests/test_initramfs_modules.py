"""构建基础 initramfs 时只遍历一次模块目录。无需内核、固件或正在运行的虚拟机。"""
import contextlib
import importlib.util
import io
import tempfile
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

from scripts import packlib


class ModuleLookup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[2] / "scripts" / "build-initramfs.py"
        spec = importlib.util.spec_from_file_location("build_initramfs", path)
        cls.builder = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {"packlib": packlib}):
            spec.loader.exec_module(cls.builder)

    def test_report_only_suppresses_confirmed_builtins_and_optional_crc(self):
        names = ["virtio.ko", "crc32c_arm64.ko", "crc32c_generic.ko", "ext4.ko"]
        with tempfile.TemporaryDirectory() as root, mock.patch.object(self.builder, "MODULES", names):
            def report(found):
                err, out = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.builder.report_missing_modules(found, root)
                return err.getvalue().splitlines(), out.getvalue()

            self.assertEqual(len(report({})[0]), 4)
            Path(root, "modules.builtin").write_text("kernel/drivers/virtio/virtio.ko\n")
            warnings, info = report({"crc32c_generic.ko": "generic"})
            self.assertEqual(warnings, ["warn: module ext4.ko not found"])
            self.assertIn("kernel includes virtio.ko", info)
            self.assertIn("generic CRC32C", info)
            self.assertIn("warn: module crc32c_arm64.ko not found", report({})[0])

    def test_single_walk_keeps_first_exact_match_and_omits_missing(self):
        tree = [
            ("v1", [], ["a.ko", "extra.ko", "b.ko.xz"]),
            ("v2", [], ["a.ko", "b.ko", "c.KO"]),
        ]
        with mock.patch.object(os, "walk", return_value=iter(tree)) as walk:
            paths = self.builder.find_modules("modules", ["b.ko", "a.ko", "c.ko"])
        walk.assert_called_once_with("modules")
        self.assertEqual(paths, {"a.ko": os.path.join("v1", "a.ko"),
                                 "b.ko": os.path.join("v2", "b.ko")})

    def test_stops_when_complete_and_does_not_cache_between_builds(self):
        def directories():
            yield "new", [], ["a.ko"]
            self.fail("all modules were already found")

        with mock.patch.object(os, "walk", side_effect=[directories(), iter(())]):
            first = self.builder.find_modules("modules", ["a.ko"])
            second = self.builder.find_modules("modules", ["a.ko"])
        self.assertEqual(first, {"a.ko": os.path.join("new", "a.ko")})
        self.assertEqual(second, {})
