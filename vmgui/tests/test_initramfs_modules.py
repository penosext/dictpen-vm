"""构建基础 initramfs 时只遍历一次模块目录。无需内核、固件或正在运行的虚拟机。"""
import importlib.util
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
