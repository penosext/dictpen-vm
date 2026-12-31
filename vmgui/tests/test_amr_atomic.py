"""Host-only AMR notification, file integrity, and standby cases."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

from vmgui.console import harness  # Makes the project's scripts importable.
import amr_watch
import dpctl
import fast_amr


class AtomicWatchTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "latest.amr"
        self.publish(b"initial")
        self.watch = amr_watch.BuildWatch(self.path, atomic=True)

    def publish(self, content, *, in_place=False, corrupt=False):
        dst = self.path if in_place else self.path.with_suffix(".new")
        with zipfile.ZipFile(dst, "w") as arc:
            arc.writestr("app.js", content, compress_type=zipfile.ZIP_DEFLATED)
            arc.writestr("asset.bin", b"ASSET-BYTES")
        if corrupt:
            dst.write_bytes(dst.read_bytes().replace(b"ASSET-BYTES", b"ASSET-ERROR"))
        if not in_place:
            dst.replace(self.path)

    def test_only_explicit_new_file_identity_skips_stability_wait(self):
        for atomic, old, new, expected in [
                (True, (1, 3), (1, 5), 0),
                (False, (1, 3), (1, 5), .06),
                (True, (1, 3), (2, 5), .06),
                (True, (1, 3), (1, 3), .06),
                (True, (1, 0), (1, 5), .06),
                (True, (1, 3), (1, 0), .06)]:
            self.watch.atomic = atomic
            self.watch.observed = (*old, 1, 7)
            self.watch.candidate = (*new, 4, 9)
            self.assertEqual(self.watch._delay(), expected)

    def test_in_place_save_still_waits(self):
        self.publish(b"replaced in place", in_place=True)
        self.assertFalse(self.watch.changed())
        self.assertEqual(self.watch._delay(), .06)
        self.assertTrue(self.watch.changed())

    def test_damaged_asset_with_intact_directory_rejected_before_submit(self):
        self.publish(b"valid entry", corrupt=True)
        with zipfile.ZipFile(self.path) as arc:
            self.assertEqual(arc.read("app.js"), b"valid entry")
            self.assertEqual(arc.testzip(), "asset.bin")
        with self.assertRaises(ValueError):
            amr_watch.BuildWatch(self.path, atomic=True).check_initial()
        for initial in (True, False):
            if not initial:
                self.assertFalse(self.watch.changed())
                self.assertTrue(self.watch.changed())
            with self.assertRaises(ValueError), self.watch.payload(initial=initial):
                self.fail("bad archive reached the callback")
        self.publish(b"recovered")
        self.assertFalse(self.watch.changed())
        self.assertTrue(self.watch.changed())
        with self.watch.payload() as payload:
            self.assertEqual(payload.read(), self.path.read_bytes())

    def test_ambiguous_duplicate_member_rejected(self):
        with self.assertWarns(UserWarning), zipfile.ZipFile(self.path, "a") as arc:
            arc.writestr("app.js", b"shadow")
        with self.assertRaises(ValueError), self.watch.payload(initial=True):
            self.fail("ambiguous archive")

    def test_changed_during_crc_never_reaches_submit(self):
        self.publish(b"old")
        self.assertFalse(self.watch.changed())
        self.assertTrue(self.watch.changed())
        original = zipfile.ZipFile.testzip

        def replace(arc):
            self.publish(b"new")
            return original(arc)

        with mock.patch.object(zipfile.ZipFile, "testzip", replace):
            with self.assertRaises(ValueError), self.watch.payload():
                self.fail("old version")
        self.assertFalse(self.watch.changed())
        self.assertTrue(self.watch.changed())

    def test_temporary_sharing_violation_retries_open_only(self):
        self.publish(b"new")
        self.assertFalse(self.watch.changed())
        good = self.path.open("rb")
        with good, mock.patch.object(Path, "open", side_effect=[PermissionError(), good]) as op, \
                mock.patch.object(amr_watch.time, "sleep") as sleep:
            self.assertTrue(self.watch.changed())
        self.assertEqual(op.call_count, 2)
        sleep.assert_called_once_with(.004)

    def test_persistent_lock_returns_to_idle_and_then_recovers(self):
        self.publish(b"locked")
        self.assertFalse(self.watch.changed())
        with mock.patch.object(Path, "open", side_effect=PermissionError) as op:
            self.assertFalse(self.watch.changed())
        self.assertEqual(op.call_count, 2)
        self.assertIsNone(self.watch.candidate)
        self.assertFalse(self.watch.changed())
        self.assertTrue(self.watch.changed())

    def test_standby_begins_during_copy_resume_only_latest(self):
        self.publish(b"first")
        sent = []
        pauses = iter([False, True, True, False])
        calls = 0

        def wait(seconds):
            nonlocal calls
            calls += 1
            if seconds == .15:
                self.publish(b"last")
            return bool(sent) or calls > 50

        def submit(data):
            with zipfile.ZipFile(data) as arc:
                sent.append(arc.read("app.js"))
            return "123"

        with contextlib.redirect_stdout(io.StringIO()):
            self.watch.follow(submit, wait, paused=lambda: next(pauses, False))
        self.assertEqual(sent, [b"last"])

    def test_rejected_install_is_not_replayed(self):
        self.publish(b"once")
        submit = mock.Mock(side_effect=RuntimeError("rejected"))
        count = 0

        def wait(seconds):
            nonlocal count
            count += 1
            return count >= 10

        with mock.patch.object(amr_watch._Changes, "idle", lambda _, stop: stop(.04)), \
                contextlib.redirect_stdout(io.StringIO()):
            self.watch.follow(submit, wait)
        submit.assert_called_once()

    def test_notification_timeout_and_failed_rearm_fall_back(self):
        for result in (0, 0xffffffff):
            changes = amr_watch._Changes(self.path.parent, False)
            events = []
            wait = mock.Mock(return_value=False)
            changes.handle, changes.first = 7, True
            changes.wait_fn = mock.Mock(side_effect=[258, result])
            changes.next_fn = mock.Mock(return_value=False)
            changes.close_fn = events.append
            for _ in range(4):
                self.assertFalse(changes.idle(wait))
            changes.close()
            self.assertEqual(events, [7])
            self.assertEqual(changes.next_fn.call_count, int(result == 0))
            self.assertEqual(wait.call_args_list, [mock.call(0)] * 3 + [mock.call(.04)])

    def test_notification_rearmed_before_sampling_and_closed_on_stop(self):
        changes = amr_watch._Changes(self.path.parent, False)
        changes.handle, changes.first = 9, False
        changes.wait_fn = mock.Mock(return_value=0)
        changes.next_fn = mock.Mock(return_value=True)
        changes.close_fn = mock.Mock()
        with mock.patch.object(amr_watch, "_Changes", return_value=changes):
            self.watch.follow(self.fail, lambda seconds: True)
        changes.next_fn.assert_called_once_with(9)
        changes.close_fn.assert_called_once_with(9)

    def test_cli_only_with_system_fast_and_input(self):
        with mock.patch.object(dpctl, "_preflight_project_ports", return_value=(False, "stop")) as pre, \
                mock.patch.object(fast_amr, "local_file", return_value=self.path) as local, \
                mock.patch.object(amr_watch, "BuildWatch", wraps=amr_watch.BuildWatch) as cls, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            for flags in ([], ["--fast"], ["--amr", "file.amr"],
                          ["--mode", "miniapp", "--amr", "file.amr"],
                          ["--mode", "bwrap", "--amr", "file.amr"]):
                with mock.patch.object(sys, "argv", ["dpctl", "up", "--watch-amr-atomic", *flags]):
                    self.assertEqual(dpctl.main(), 2)
            pre.assert_not_called()
            local.assert_not_called()
            for arg, fast in [("--watch-amr", False), ("--watch-amr-atomic", True)]:
                with mock.patch.object(sys, "argv", ["dpctl", "up", arg, "--fast", "--amr", "file.amr"]):
                    self.assertEqual(dpctl.main(), 1)
                cls.assert_called_with(self.path, atomic=fast)
            self.assertEqual(pre.call_count, 2)
