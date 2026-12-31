"""Boot verification must cover every byte, including a non-aligned final range."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from vmgui.console import harness
import packlib


class PatchSignature(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.pack = SimpleNamespace(name="demo", dir=self.directory)
        Path(self.directory, "pack.toml").write_bytes(b"[adapt]\n")
        self.sources = []
        for n in range(128):
            target = Path(self.directory, str(n))
            target.write_bytes(str(n).encode())
            self.sources.append(("/patch/" + str(n), str(target), 0o755 if n % 2 else 0o644))
        self.enterContext(mock.patch.object(packlib, "_MD5_CACHE", {}))

    def original(self, sources):
        import struct
        h = hashlib.sha256(b"[adapt]\n")
        for name, file, mode in sources:
            h.update(name.encode())
            h.update(struct.pack("<I", mode))
            with open(file, "rb") as f:
                h.update(hashlib.md5(f.read()).hexdigest().encode())
        return h.hexdigest()

    def test_parallel_matches_original_order_permissions_and_duplicates(self):
        from concurrent.futures import ThreadPoolExecutor
        files = self.sources[::-1] + [("/second", self.sources[0][1], 0o777)]
        expected = self.original(files)
        with mock.patch.object(packlib.os, "name", "nt"), \
             mock.patch("concurrent.futures.ThreadPoolExecutor", wraps=ThreadPoolExecutor) as pool:
            self.assertEqual(packlib.pack_signature(self.pack, files), expected)
            pool.assert_called_once_with(max_workers=4)
        self.assertNotEqual(packlib.pack_signature(self.pack, files[::-1]), expected)

    def test_small_lists_generators_and_other_platforms_stay_serial(self):
        small = self.sources[:14]
        with mock.patch("concurrent.futures.ThreadPoolExecutor") as pool:
            with mock.patch.object(packlib.os, "name", "nt"):
                self.assertEqual(packlib.pack_signature(self.pack, small), self.original(small))
                self.assertEqual(packlib.pack_signature(self.pack, iter(self.sources)), self.original(self.sources))
            with mock.patch.object(packlib.os, "name", "posix"):
                self.assertEqual(packlib.pack_signature(self.pack, self.sources), self.original(self.sources))
            pool.assert_not_called()

    def test_repeated_signature_and_one_changed_file_do_not_start_threads(self):
        with mock.patch.object(packlib.os, "name", "nt"):
            first = packlib.pack_signature(self.pack, self.sources)
            with mock.patch("concurrent.futures.ThreadPoolExecutor") as pool:
                self.assertEqual(packlib.pack_signature(self.pack, self.sources), first)
                with open(self.sources[-1][1], "ab") as f:
                    f.write(b"changed")
                changed = packlib.pack_signature(self.pack, self.sources)
                self.assertNotEqual(changed, first)
                self.assertEqual(changed, self.original(self.sources))
                pool.assert_not_called()

    def test_unavailable_workers_fall_back_without_changing_digest(self):
        with mock.patch.object(packlib.os, "name", "nt"), \
             mock.patch("concurrent.futures.ThreadPoolExecutor", side_effect=RuntimeError) as pool:
            self.assertEqual(packlib.pack_signature(self.pack, self.sources), self.original(self.sources))
            pool.assert_called_once()

    def test_worker_io_errors_cannot_publish_a_partial_signature(self):
        Path(self.sources[110][1]).unlink()
        with mock.patch.object(packlib.os, "name", "nt"):
            with self.assertRaisesRegex(packlib.PackError, "demo.*110"):
                packlib.pack_signature(self.pack, self.sources)
            with open(self.sources[110][1], "wb") as f:
                f.write(b"restored")
            with mock.patch.object(packlib, "md5_of", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    packlib.pack_signature(self.pack, self.sources)


class BootChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.img"
        self.raw = bytes(range(251)) * 139
        self.path.write_bytes(self.raw)
        size = len(self.raw)
        self.target = hashlib.md5(self.raw).hexdigest()
        parts = [hashlib.sha256(self.raw[size*i//4:size*(i+1)//4]).hexdigest() for i in range(4)]
        self.entry = {"bytes": size, "sha256": parts}
        data = {"checks": {"test.img": {"md5": self.target}}, "boot_checks": {self.target: self.entry}}
        self.pack = packlib.Pack("sample", data, temp.name)

    def test_references_are_full_length_and_reproducible(self):
        self.assertEqual(packlib.image_parts(self.path, len(self.raw)), self.entry["sha256"])
        self.assertTrue(packlib._match_parts(self.path, self.entry))
        with mock.patch.object(hashlib, "file_digest", side_effect=AssertionError), \
                mock.patch.object(packlib, "md5_of", side_effect=AssertionError):
            self.assertEqual(self.pack.verify_boot(), [])
        with mock.patch.object(packlib, "image_parts", side_effect=AssertionError):
            self.assertEqual(self.pack.verify_md5(), [])

    def test_unchanged_size_and_mtime_cannot_hide_corruption_in_any_part(self):
        self.assertEqual(self.pack.verify_md5(), [])  # Prime the health check's cache.
        st = self.path.stat()
        for i in (0, 1, 2, 3, 4):
            offset = min(st.st_size-1, st.st_size*i//4)
            data = bytearray(self.raw)
            data[offset] ^= 1
            self.path.write_bytes(data)
            os.utime(self.path, ns=(st.st_atime_ns, st.st_mtime_ns))
            self.assertEqual(self.pack.verify_boot(),
                             [("test.img", self.target, hashlib.md5(data).hexdigest())])

    def test_short_reads_missing_files_and_resized_images(self):
        self.path.write_bytes(self.raw[:-1])
        with self.assertRaises(OSError):
            packlib.image_parts(self.path, len(self.raw))
        self.assertTrue(self.pack.verify_boot())
        self.path.unlink()
        self.assertEqual(self.pack.verify_boot(), [("test.img", self.target, "(缺文件)")])

    def test_no_parts_incomplete_parts_or_worker_error_fall_back_to_full_check(self):
        with mock.patch.object(packlib, "image_parts", side_effect=RuntimeError):
            self.assertEqual(self.pack.verify_boot(), [])
        for table in (None, [], {}, {self.target: {"bytes": 4}}, {self.target: False}):
            self.pack.data["boot_checks"] = table
            self.assertEqual(self.pack.verify_boot(), [])
        self.pack.checks["test.img"] = self.target
        self.assertEqual(self.pack.verify_boot(), [])

    def test_invalid_reference_is_reported_instead_of_becoming_a_lookup_key(self):
        self.pack.checks["test.img"] = {"md5": ["invalid"]}
        mismatch = [("test.img", ["invalid"], self.target)]
        self.assertEqual(self.pack.verify_boot(), mismatch)
        self.assertEqual(self.pack.verify_md5(), mismatch)

    def test_replaced_md5_does_not_reuse_stale_parts(self):
        new = "2"*32
        self.pack.checks["test.img"] = {"md5": new}
        self.assertEqual(self.pack.verify_boot(), [("test.img", new, self.target)])

    def test_file_replaced_during_read_invalidates_split_result(self):
        def changed(path, size):
            self.path.write_bytes(b"changed")
            return self.entry["sha256"]
        with mock.patch.object(packlib, "image_parts", side_effect=changed):
            self.assertTrue(self.pack.verify_boot())
