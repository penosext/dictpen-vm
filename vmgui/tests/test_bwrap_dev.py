"""Developer session routing and Debian export cache, without a running VM."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import zipfile
import unittest
from unittest import mock

from vmgui.console import harness  # Makes the project's scripts importable.
import amr_watch
import bwrap_dev
import bwrap_launch
import dpctl
from bwrap import boot_state, fbdev


def export(kernel=b"kernel", initrd=b"initrd"):
    digests = [hashlib.sha256(v).hexdigest() for v in (kernel, initrd)]
    return ("%d %d %s %s\n" % (len(kernel), len(initrd), *digests)).encode() + kernel + initrd


class DevBootTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.cache = Path(scratch.name)
        self.host = self.cache / "host.qcow2"
        self.base = self.cache / "debian.qcow2"
        self.host.write_bytes(b"appliance")
        self.base.write_bytes(b"image")

    def session(self, pack="s6pro"):
        return bwrap_dev.DevBoot(Path(tempfile.mkdtemp(dir=self.cache)), self.host, self.base, pack)

    def prime(self, pack="s6pro", data=None):
        session = self.session(pack)
        self.assertIsNone(session.prepare())
        self.assertEqual(session.export.stat().st_size, bwrap_dev.LIMIT)
        session.export.write_bytes(data or export())
        session.finish()
        return session

    def test_exports_from_same_appliance_and_builds_direct_init(self):
        self.assertEqual(bwrap_dev.LIMIT, 128 * 1024 * 1024)
        self.prime()
        session = self.session()
        folder = session.prepare()
        self.assertIsNone(session.export)
        self.assertTrue(folder.is_dir())
        args = bwrap_launch.direct_boot_args(folder, session.temp)
        self.assertEqual(Path(args[1]).read_bytes(), b"kernel")
        payload = Path(args[3]).read_bytes()
        self.assertTrue(payload.startswith(b"initrd"))
        self.assertIn(b"rdinit=/direct-init", args[-1].encode())
        self.assertIn(b"BWRAP_EARLY_INIT", payload)
        before = (folder / "ready.json").stat().st_mtime_ns
        session.finish()
        self.assertEqual(self.session().prepare(), folder)
        self.assertEqual((folder / "ready.json").stat().st_mtime_ns, before)

    def test_direct_session_does_not_revalidate_an_external_change(self):
        self.prime()
        active = self.session()
        self.assertIsNotNone(active.prepare())
        self.host.write_bytes(b"other appliance")
        active.finish()
        self.assertIsNone(self.session().prepare())

    def test_stream_export_and_direct_init_across_chunk_boundaries(self):
        kernel = b"k" * (512 * 1024 + 3)
        initrd = b"i" * (1024 * 1024 + 1)
        read_bytes = Path.read_bytes

        def small_file(path):
            self.assertLess(path.stat().st_size, 512 * 1024)
            return read_bytes(path)

        with mock.patch.object(Path, "read_bytes", small_file):
            self.prime(data=export(kernel, initrd))
            session = self.session()
            args = bwrap_launch.direct_boot_args(session.prepare(), session.temp)
        self.assertEqual(Path(args[1]).read_bytes(), kernel)
        self.assertTrue(Path(args[3]).read_bytes().startswith(initrd + b"\0\0\0" + b"070701"))
        with self.assertRaises(ValueError):
            self.prime("a7p", export(kernel, initrd)[:-2])
        self.assertIsNotNone(self.session().prepare())

    def test_discard_unpublished_partial_exports(self):
        self.session().prepare()
        self.assertIsNone(self.session().prepare())
        self.assertFalse((self.cache / "dev-boot").exists())

    def test_untested_packs_start_normally_and_preserve_matching_pairs(self):
        first = self.prime()
        self.prime("a7p")
        self.assertEqual(self.session().prepare(), first.folder)
        self.assertEqual(self.session("a7p").prepare(), first.folder)
        self.prime("p5", export(b"new", b"modules"))
        self.assertIsNone(self.session().prepare())
        self.assertEqual(self.session("p5").prepare(), first.folder)

    def test_cache_never_publishes_to_a_redirected_directory(self):
        session = self.session()
        session.prepare()
        session.export.write_bytes(export())
        # Simulate both POSIX directory links and Windows junctions without
        # requiring administrator privileges to create either on Windows.
        real = Path.lstat

        def redirected(path):
            if path == session.folder:
                return mock.Mock(st_mode=0o40755, st_file_attributes=0x400)
            return real(path)

        with mock.patch.object(Path, "lstat", redirected), self.assertRaises(ValueError):
            session.finish()
        self.assertFalse(session.folder.exists())

    def test_non_regular_cache_item_requires_a_new_export(self):
        old = self.prime()
        item = old.folder / bwrap_dev.FILES[1]
        item.unlink()
        item.mkdir()
        session = self.session()
        self.assertIsNone(session.prepare())
        session.export.write_bytes(export())
        with self.assertRaises(ValueError):
            session.finish()
        self.assertTrue(item.is_dir())

    def test_changed_disk_or_interrupted_session_requires_normal_boot(self):
        self.prime()
        self.base.write_bytes(b"replacement")
        self.prime()
        self.host.write_bytes(b"changed uncleanly")
        self.assertIsNone(self.session().prepare())

    # 本例只检查缓存缺失和损坏，9 次导出均用小样本，避免申请超过 1 GiB 临时盘。
    # 真实导出盘大小和跨块读写分别在完整导出与分块测试中核对。
    @mock.patch.object(bwrap_dev, "LIMIT", 4096)
    def test_corrupt_or_missing_files_cannot_be_used(self):
        for name in (*bwrap_dev.FILES, "ready.json"):
            session = self.prime()
            target = session.folder / name
            target.write_bytes(b"damage")
            self.assertIsNone(self.session().prepare())
            target.unlink()
            self.assertIsNone(self.session().prepare())

    def test_unexpected_metadata_is_not_a_cache_hit(self):
        for value in ([], {"packs": True}, None):
            session = self.prime()
            if isinstance(value, dict):
                value["source"] = session._source()
            session.stamp.write_text(json.dumps(value))
            self.assertIsNone(self.session().prepare())

    def test_incomplete_and_oversize_export_does_not_replace_valid_pair(self):
        session = self.prime()
        old = {p: p.read_bytes() for p in session.folder.iterdir()}
        for data in (b"bad", b"9" * 1000, export()[:-1], export(b""), export()[:-1] + b"x",
                     export().replace(b"6 6 ", b"123456789 123456789 ")):
            with self.subTest(prefix=data[:20]), self.assertRaises(ValueError):
                self.prime("a7p", data)
            self.assertEqual(old, {p: p.read_bytes() for p in session.folder.iterdir()})
        self.assertEqual(self.session().prepare(), session.folder)


class BuildWatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "counter.amr"
        self.build("one")
        self.watch = amr_watch.BuildWatch(self.path)

    def build(self, label):
        path = self.path.with_suffix(".tmp")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("app.js", label)
        path.replace(self.path)

    def test_only_the_last_complete_build_is_submitted(self):
        self.assertFalse(self.watch.changed())
        self.path.unlink()
        self.assertFalse(self.watch.changed())
        self.path.write_bytes(b"PK\x03\x04...")
        self.assertFalse(self.watch.changed())
        self.assertFalse(self.watch.changed())
        self.build("two")
        self.assertFalse(self.watch.changed())
        self.build("three")
        self.assertFalse(self.watch.changed())
        self.assertTrue(self.watch.changed())
        self.assertFalse(self.watch.changed())

    def test_unstable_or_redirected_file_is_ignored(self):
        import stat
        from types import SimpleNamespace
        self.build("pending")
        self.assertFalse(self.watch.changed())
        with mock.patch("amr_watch.os.fstat", side_effect=PermissionError):
            self.assertFalse(self.watch.changed())
        self.assertTrue(self.watch.changed())
        for mode, flags in [(stat.S_IFLNK, 0), (stat.S_IFREG, stat.FILE_ATTRIBUTE_REPARSE_POINT)]:
            info = SimpleNamespace(st_mode=mode, st_size=42, st_file_attributes=flags)
            with mock.patch.object(Path, "lstat", return_value=info):
                self.assertFalse(self.watch.changed())
                self.assertFalse(self.watch.changed())

    def test_initial_upload_releases_path_and_does_not_lose_next_build(self):
        self.build("while booting")
        with self.watch.payload(initial=True) as payload:
            self.assertFalse(self.watch.changed())
            self.assertFalse(self.watch.changed())
            # Windows raises PermissionError if the SDK output is still open.
            self.build("while sending")
            with zipfile.ZipFile(payload) as archive:
                self.assertEqual(archive.read("app.js"), b"while booting")
        self.assertTrue(payload.closed)
        self.assertFalse(self.watch.changed())
        self.assertTrue(self.watch.changed())
        with self.watch.payload() as payload, zipfile.ZipFile(payload) as archive:
            self.assertEqual(archive.read("app.js"), b"while sending")
        self.assertFalse(self.watch.changed())

    def test_empty_and_incomplete_archives_are_never_submitted(self):
        for build in ("empty", "directory", "truncated"):
            with self.subTest(build=build):
                tmp = self.path.with_suffix(".tmp")
                with zipfile.ZipFile(tmp, "w") as archive:
                    if build == "directory":
                        archive.writestr("assets/", "")
                    if build == "truncated":
                        archive.writestr("app.js", "code")
                if build == "truncated":
                    tmp.write_bytes(tmp.read_bytes()[:-8])
                tmp.replace(self.path)
                with self.assertRaises(ValueError), self.watch.payload(initial=True):
                    self.fail("invalid initial payload")
                self.assertFalse(self.watch.changed())
                self.assertFalse(self.watch.changed())
        self.build("fixed")
        self.assertFalse(self.watch.changed())
        self.assertTrue(self.watch.changed())

    def test_changed_after_probe_does_not_send_the_wrong_file(self):
        self.build("observed")
        self.assertFalse(self.watch.changed())
        self.assertTrue(self.watch.changed())
        self.build("different")
        with self.assertRaises(ValueError), self.watch.payload():
            self.fail("unexpected file")
        self.assertFalse(self.watch.changed())
        self.assertTrue(self.watch.changed())

    def test_wait_for_a_new_build_after_failure_and_stop_cleanly(self):
        done = threading.Event()
        dispatched = []
        def submit(path):
            with zipfile.ZipFile(path) as z:
                dispatched.append(z.read("app.js"))
            if len(dispatched) == 1:
                self.build("latest")
                raise RuntimeError("rejected")
            done.set()
            return "123"

        with contextlib.redirect_stdout(io.StringIO()) as output:
            with self.watch.running(submit):
                self.build("rejected")
                self.assertTrue(done.wait(5))
            self.build("after stop")
        self.assertEqual(dispatched, [b"rejected", b"latest"])
        self.assertIn("自动重载失败", output.getvalue())
        self.assertIn("自动重载成功 appid=123", output.getvalue())


class FbdevTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        (self.folder / "vfb0").write_bytes(b"11112222")
        self.meta = self.folder / "vfb0.meta"

    def pages(self):
        return fbdev.frame_pages(self.folder, 4, 1)

    def test_only_the_displayed_page_is_relayed_after_panning(self):
        self.meta.write_bytes(b"stride=4\nyoffset=0\nxoffset=0\nseq=1\n")
        self.assertEqual(self.pages(), (b"1111", b""))
        (self.folder / "vfb0").write_bytes(b"11113322")
        self.assertEqual(self.pages(), (b"1111", b""))
        (self.folder / "vfb0").write_bytes(b"11113333")
        self.meta.write_bytes(b"stride=4\nyoffset=1\nxoffset=0\nseq=2\n")
        self.assertEqual(self.pages(), (b"3333", b""))

    def test_non_panning_writer_keeps_both_pages(self):
        self.meta.write_bytes(b"stride=4\nyoffset=0\nxoffset=0\nseq=0\n")
        self.assertEqual(self.pages(), (b"1111", b"2222"))

    def test_missing_partial_or_changing_metadata_skips_a_frame(self):
        self.assertEqual(self.pages(), (b"", b""))
        self.meta.write_bytes(b"stride=4\nyoffset=0\nxoffset=0\nseq=")
        self.assertEqual(self.pages(), (b"", b""))
        before = b"stride=4\nyoffset=0\nxoffset=0\nseq=1\n"
        after = b"stride=4\nyoffset=0\nxoffset=0\nseq=3\n"
        with mock.patch.object(Path, "read_bytes", side_effect=[before, after]):
            self.assertEqual(self.pages(), (b"", b""))


class StartupTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.flag = Path(folder.name) / "MiniappCreateFinishFlag"
        self.startup = boot_state.Startup({"amr_phase2_ready_log": "homeModeIconShow="})

    def test_no_notification_from_early_finish_flag_alone(self):
        self.flag.write_bytes(b"Finish\n")
        self.startup.observe(b"WXInstance::onCreateFinish(1)")
        self.assertFalse(self.startup.can_notify(self.flag, 4))
        self.startup.observe(b"desktop homeModeIconShow=1")
        self.assertTrue(self.startup.can_notify(self.flag, 4.1))

    def test_log_can_precede_flag_and_does_not_carry_across_sessions(self):
        self.startup.observe(b"homeModeIconShow=1")
        self.assertFalse(self.startup.can_notify(self.flag, 1))
        self.flag.write_bytes(b"Fin")
        self.assertFalse(self.startup.can_notify(self.flag, 2))
        self.flag.write_bytes(b"Finish")
        self.assertTrue(self.startup.can_notify(self.flag, 3))
        other = boot_state.Startup({"amr_phase2_ready_log": "homeModeIconShow="})
        self.assertFalse(other.can_notify(self.flag, 4))

    def test_missing_icons_stop_before_notifying(self):
        self.flag.write_bytes(b"Finish")
        self.assertFalse(self.startup.can_notify(self.flag, 25))
        with self.assertRaisesRegex(RuntimeError, "未发送二阶段通知"):
            self.startup.can_notify(self.flag, 45)

    def test_late_home_transition_does_not_block_phase_two(self):
        startup = boot_state.Startup({"amr_home_ready_log": "启动结束"})
        self.flag.write_bytes(b"Finish")
        self.assertTrue(startup.can_notify(self.flag, 2))
        self.assertFalse(startup.home_ready())
        startup.observe("启动结束".encode())
        self.assertTrue(startup.home_ready())
        self.assertTrue(boot_state.Startup({}).home_ready())


class FirmwareLogTest(unittest.TestCase):
    def test_firmware_log_is_a_local_file_even_with_commas(self):
        args = bwrap_launch.firmware_log_args(Path("demo,part 1.log"))
        self.assertIn("file,id=fwsink,path=demo,,part 1.log", args)
        self.assertIn("virtio-serial-pci,id=fwbus", args)
        self.assertIn("virtserialport,chardev=fwsink,name=dictpen.log,bus=fwbus.0", args)


class DevCommandTest(unittest.TestCase):
    def invoke(self, *args):
        with mock.patch.object(sys, "argv", ["dpctl", "up", "--pack", "s6pro", *args]), \
                mock.patch.object(dpctl.packlib, "pick_pack"), \
                mock.patch.object(bwrap_launch, "launch", return_value=0) as launcher, \
                contextlib.redirect_stderr(io.StringIO()):
            return dpctl.main(), launcher

    def test_developer_mode_implies_reuse_without_manual_kernel(self):
        rc, launch = self.invoke("--mode", "bwrap", "--amr", "sample.amr", "--dev-session")
        self.assertEqual(rc, 0)
        launch.assert_called_once()
        self.assertEqual(launch.call_args.kwargs,
                         dict(amr="sample.amr", reuse=True, direct_init=None, dev_session=True, watch_amr=False))

    def test_watch_implies_reusable_developer_session(self):
        rc, launch = self.invoke("--mode", "bwrap", "--amr", "sample.amr", "--watch-amr")
        self.assertEqual(rc, 0)
        self.assertEqual(launch.call_args.kwargs,
                         dict(amr="sample.amr", reuse=True, direct_init=None, dev_session=True, watch_amr=True))
        rc, launch = self.invoke("--mode", "bwrap", "--watch-amr")
        self.assertEqual(rc, 2)
        launch.assert_not_called()

    def test_old_routes_are_unchanged(self):
        for flags in ([], ["--direct-init", "kernel"], ["--reuse"],
                      ["--reuse", "--direct-init", "kernel"]):
            rc, launch = self.invoke("--mode", "bwrap", "--amr", "sample.amr", *flags)
            self.assertEqual(rc, 0)
            self.assertEqual(launch.call_args.kwargs,
                             dict(amr="sample.amr", reuse="--reuse" in flags, dev_session=False, watch_amr=False,
                                  direct_init="kernel" if "--direct-init" in flags else None))

    def test_reject_incompatible_flags_before_start(self):
        for args in ([], ["--mode", "bwrap"], ["--mode", "miniapp", "--amr", "a.amr"],
                     ["--mode", "bwrap", "--amr", "a.amr", "--direct-init", "kernel"]):
            rc, launcher = self.invoke("--dev-session", *args)
            self.assertEqual(rc, 2)
            launcher.assert_not_called()
