"""不调用 SDK 或 VM，检查不完整输入、并发替换和产物边界。"""
import json
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from vmgui.console import harness  # 将 scripts 加入导入路径
import watch_source as watcher


class Publication(unittest.TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.project = self.root / "editable"
        self.src = self.project / "src"
        self.src.mkdir(parents=True)
        (self.src / "app.js").write_bytes(b"original")
        (self.src / "app.json").write_bytes(b"{}")
        self.pkg = {"appid": "123456", "version": "1.0.2"}
        (self.project / "package.json").write_text(json.dumps(self.pkg))
        self.inputs = watcher.snapshot(self.project)
        self.target = self.root / "current.amr"
        self.archive = self.root / "generated" / "result.amr"
        self.archive.parent.mkdir()
        (self.archive.parent / "package.json").write_text(json.dumps(self.pkg))
        self.create()

    def create(self, data=b"complete", pkg=None):
        with zipfile.ZipFile(self.archive, "w") as z:
            z.writestr("app.js", data)
            z.writestr("manifest.json", json.dumps(self.pkg if pkg is None else pkg))

    def submit(self, expected=None):
        return watcher.publish(self.project, self.target, expected, self.inputs, self.archive)

    def test_save_by_rename_during_scan(self):
        real = Path.iterdir
        hits = 0

        def replaced(path):
            nonlocal hits
            if path == self.src:
                hits += 1
                if hits == 1:
                    yield path / "saving.file"
            yield from real(path)

        with patch.object(Path, "iterdir", replaced):
            self.assertEqual(watcher.snapshot(self.project), self.inputs)
        self.assertEqual(hits, 2)

    def test_persistent_missing_file_is_reported(self):
        real = Path.iterdir

        def vanished(path):
            if path == self.src:
                yield path / "vanished.tmp"
            yield from real(path)

        with patch.object(Path, "iterdir", vanished):
            with self.assertRaises(FileNotFoundError):
                watcher.snapshot(self.project)

    def test_newer_edit_during_staging(self):
        output = self.root / "stage"
        original = watcher.shutil.copyfileobj

        def copy(src, dst):
            original(src, dst)
            (self.src / "app.js").write_bytes(b"new copy")

        with patch.object(watcher.shutil, "copyfileobj", side_effect=copy):
            self.assertFalse(watcher.stage(self.project, output, self.inputs))
        self.assertFalse(self.target.exists())

    def test_transient_file_lock_is_retried(self):
        opened = Path.open
        target = self.src / "app.js"
        called = 0

        def busy(path, *args, **kwargs):
            nonlocal called
            if path == target:
                called += 1
                if called == 1:
                    raise PermissionError()
            return opened(path, *args, **kwargs)

        with patch.object(Path, "open", busy):
            self.assertTrue(watcher.stage(self.project, self.root / "stage", self.inputs))
        self.assertEqual(called, 2)

    def test_poll_and_notification_errors(self):
        event = threading.Event()
        with patch.object(event, "wait") as wait:
            changes = watcher.Changes(self.project, polling=True)
            changes.wait(event)
            wait.assert_called_once_with(.06)
        for result in (0, 0xffffffff):
            closed = []
            changes.handle = 27
            changes.close_fn = closed.append
            changes.next_fn = lambda handle: 0
            changes.wait_fn = lambda handle, timeout: result
            changes.wait(event)
            changes.close()
            self.assertEqual(closed, [27])
            self.assertIsNone(changes.handle)

    def test_new_and_subsequent_replacement(self):
        self.assertTrue(self.submit())
        original = watcher.output_id(self.target)
        self.create(b"final")
        self.assertTrue(self.submit(original))
        self.assertEqual(self.target.read_bytes(), self.archive.read_bytes())
        self.assertFalse(list(self.root.glob(".amr-*.tmp")))

    def retry(self, wait):
        expected = self.submit()
        self.create(b"replacement")
        return watcher.publish(self.project, self.target, expected, self.inputs, self.archive, wait=wait)

    def test_retry_publish_after_reader_closes(self):
        move = watcher.os.replace
        seen = []

        def first_busy(src, dst):
            seen.append(src)
            if len(seen) == 1:
                raise PermissionError()
            move(src, dst)

        with patch.object(watcher.os, "replace", side_effect=first_busy):
            result = self.retry(lambda delay: False)
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0], seen[1])
        self.assertEqual(result, watcher.output_id(self.target))
        self.assertEqual(self.target.read_bytes(), self.archive.read_bytes())

    def test_persistently_busy_output_keeps_last_package(self):
        old = self.archive.read_bytes()
        with patch.object(watcher.os, "replace", side_effect=PermissionError) as move:
            with self.assertRaises(PermissionError):
                self.retry(lambda delay: False)
        self.assertEqual(move.call_count, 5)
        self.assertEqual(self.target.read_bytes(), old)
        self.assertFalse(list(self.root.glob(".amr-*.tmp")))

    def test_external_edit_during_retry_preserved(self):
        def change(delay):
            if delay:
                self.target.write_bytes(b"manual")

        with patch.object(watcher.os, "replace", side_effect=PermissionError) as move:
            with self.assertRaises(SystemExit):
                self.retry(change)
        move.assert_called_once()
        self.assertEqual(self.target.read_bytes(), b"manual")

    def test_new_save_during_retry_cancels_old_publication(self):
        old = self.archive.read_bytes()

        def save(delay):
            if delay:
                (self.src / "app.js").write_bytes(b"changed again")

        with patch.object(watcher.os, "replace", side_effect=PermissionError) as move:
            self.assertIsNone(self.retry(save))
        move.assert_called_once()
        self.assertEqual(self.target.read_bytes(), old)

    def test_stop_during_publish_retry(self):
        old = self.archive.read_bytes()
        with patch.object(watcher.os, "replace", side_effect=PermissionError) as move:
            self.assertIsNone(self.retry(lambda delay: bool(delay)))
        move.assert_called_once()
        self.assertEqual(self.target.read_bytes(), old)

    def test_immediate_external_replacement_not_adopted(self):
        move = watcher.os.replace

        def substitute(src, dst):
            move(src, dst)
            dst.write_bytes(b"external")

        with patch.object(watcher.os, "replace", side_effect=substitute):
            with self.assertRaises(SystemExit):
                self.retry(lambda delay: False)
        self.assertEqual(self.target.read_bytes(), b"external")

    def test_changed_source_ignored(self):
        (self.src / "app.js").write_bytes(b"new")
        self.assertFalse(self.submit())
        self.assertFalse(self.target.exists())

    def test_edit_during_copy_ignored(self):
        real = watcher.shutil.copyfile
        def copy(src, dst):
            real(src, dst)
            (self.src / "app.js").write_bytes(b"changed")
        with patch.object(watcher.shutil, "copyfile", side_effect=copy):
            self.assertFalse(self.submit())
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.root.glob(".amr-*.tmp")))

    def test_changed_external_file_preserved(self):
        self.submit()
        expected = watcher.output_id(self.target)
        self.target.write_bytes(b"external")
        with self.assertRaises(SystemExit):
            self.submit(expected)
        self.assertEqual(self.target.read_bytes(), b"external")
        self.assertFalse(list(self.root.glob(".amr-*.tmp")))

    def test_wrong_application_or_version(self):
        for key in ("appid", "version"):
            self.create(pkg={**self.pkg, key: "77"})
            with self.assertRaises(ValueError):
                self.submit()
            self.assertFalse(self.target.exists())

    def test_damaged_payload_crc(self):
        self.archive.write_bytes(self.archive.read_bytes().replace(b"complete", b"bad-data"))
        with self.assertRaises(ValueError):
            self.submit()
        self.assertFalse(self.target.exists())

    def test_empty_application(self):
        self.create(b"")
        with self.assertRaises(ValueError):
            self.submit()
        self.assertFalse(self.target.exists())

    def test_missing_source(self):
        (self.src / "app.js").unlink()
        with self.assertRaises(ValueError):
            watcher.snapshot(self.project)

    def test_unsafe_output_components(self):
        for key, value in [("appid", "../bad"), ("appid", 10), ("version", "a/b")]:
            (self.project / "package.json").write_text(json.dumps({**self.pkg, key: value}))
            with self.assertRaises(ValueError):
                watcher.manifest(self.project)

    def test_copy_failure_cleans_only_staging_file(self):
        self.submit()
        expected = watcher.output_id(self.target)
        with patch.object(watcher.shutil, "copyfile", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.submit(expected)
        self.assertEqual(expected, watcher.output_id(self.target))
        self.assertFalse(list(self.root.glob(".amr-*.tmp")))


if __name__ == "__main__":
    unittest.main()
