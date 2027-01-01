"""发布 ZIP 的边界和跨平台权限。在临时目录中生成，不读取用户固件。"""
import contextlib
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts import package


class ReleasePackage(unittest.TestCase):
    def test_full_package_skips_images_disks_and_local_sdk(self):
        for path in ("packs/demo/images/boot", "packs/demo/IMAGES/tree/rootfs.bin",
                     "packs/demo/disk.QCOW2", "packs/demo/state.raw", "packs/demo/init.CPIO.GZ",
                     "packs/demo/patches/apps.tmp", "packs/demo/patches/dump.log",
                     "scripts/node_modules/local/index.js", "examples/counter/build/out.amr",
                     "vm/state.img", "tools/ssh/id_devvm"):
            with self.subTest(path=path):
                self.assertFalse(package.wanted(path, {}, full=True))
                self.assertFalse(package.wanted(path, {}))
        self.assertTrue(package.wanted("vmgui/tests/fixtures/term/less.raw", {}, full=True))
        self.assertTrue(package.wanted("packs/demo/patches/libdemo.so", {}, full=True))
        self.assertFalse(package.wanted("packs/demo/patches/libdemo.so", {}))

    def test_full_package_rejects_build_paths_in_debug_data(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(package, "ROOT", tmp):
            name = "packs/demo/patches/libvmstorage.so"
            lib = Path(tmp) / name
            lib.parent.mkdir(parents=True)
            for directory in (b"Q:" + br"\Users\builder", b"Y:" + b"/Download/work"):
                lib.write_bytes(b"\x7fELF\0" + directory + b"\0")
                problems, _ = package.self_check([name], {}, full=True)
                self.assertEqual(len(problems), 1)
                self.assertIn(name, problems[0])
                self.assertNotIn("builder", problems[0])
            lib.write_bytes(b"\x7fELF\0./dictpen-vm\0")
            self.assertEqual(package.self_check([name], {}, full=True)[0], [])

    def test_zip_contains_entrypoints_and_unix_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wanted = ("vm-console.sh", "requirements.txt", "examples/counter/src/app.js",
                      "examples/counter/src/pages/index/index.vue", "scripts/miniapp_build.cjs")
            for name in wanted:
                (root / name).parent.mkdir(exist_ok=True, parents=True)
                (root / name).write_bytes(b"test\n")
            with patch.object(package, "ROOT", tmp), patch.object(package, "dist_plan", return_value={}), \
                    patch.object(sys, "argv", ["package.py", "--full", "--out", "out.zip"]), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(package.main(), 0)
            with zipfile.ZipFile(root / "out.zip") as z:
                self.assertEqual(set(z.namelist()), set(wanted))
                wrapper = z.getinfo("vm-console.sh")
                self.assertEqual(wrapper.create_system, 3)
                self.assertEqual(wrapper.external_attr >> 16, 0o100755)
