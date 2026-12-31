"""The fast-system route transfers only to this launch's VM and checks both replies."""
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from vmgui.console import harness
import dpctl
import fast_amr as amr


class BootWorkDispatch(unittest.TestCase):
    def test_hints_are_only_for_standalone_windows_system_amr_restores(self):
        import qemu_cpu
        restore = ["--fast", "--amr", "a.amr"]
        for standalone, windows, options, enabled in [
                (True, True, restore, True),
                (True, True, restore + ["--watch-amr"], True),
                (False, True, restore, False),
                (True, False, restore, False),
                (True, True, ["--fast"], False),
                (True, True, [], False),
                (True, True, ["--mode", "bwrap", "--amr", "a.amr"], False)]:
            with self.subTest(standalone=standalone, windows=windows, options=options), \
                 mock.patch.object(sys, "argv", ["dpctl.py", "up", "--pack", "a7pro", *options]), \
                 mock.patch.object(dpctl, "cmd_up", return_value=17) as up, \
                 mock.patch.object(dpctl, "is_windows", return_value=windows):
                self.assertEqual(dpctl.main(standalone=standalone), 17)
            up.assert_called_once()
            self.assertEqual(up.call_args.kwargs,
                             {"boot_work": qemu_cpu.interactive_boot_work} if enabled else {})


class SnapshotTouch(unittest.TestCase):
    def setUp(self):
        self.dp = mock.Mock(QMP_PORT=4096)
        self.dp.qmp_send.return_value = [{"return": {}}]
        self.dp._port_owned_by.return_value = True
        self.pack = SimpleNamespace(name="s6pro", xres=640, yres=260)
        self.layout = {"height": 260, "cuts": [202, 387]}
        self.alive = mock.Mock(return_value=True)
        self.frame = self.screen(b"\x14\x37\xce")

    @staticmethod
    def screen(first):
        row = first * 196 + bytes(3 * 13) + b"\x24\x51\xfb" * 172 + bytes(3 * 13) + b"\x88\x22\xbb" * 246
        return b"P6\n640 260\n255\n" + row * 240 + bytes(640 * 20 * 3)

    def prepare(self, capture):
        with mock.patch.object(amr.time, "sleep"):
            amr.prepare_touch(self.dp, 17, self.alive, capture, self.pack, self.layout)

    def test_known_gap_down_and_up_recheck_owner(self):
        capture = mock.Mock(return_value=self.frame)
        self.prepare(capture)
        self.assertEqual(capture.call_count, 4)
        self.assertEqual(self.dp._port_owned_by.call_args_list,
                         [mock.call(self.dp.QMP_PORT, 17, "snapshot")] * 2)
        packets = [call.args[0][0]["arguments"]["events"] for call in self.dp.qmp_send.call_args_list]
        self.assertEqual([p[-1]["data"]["down"] for p in packets], [True, False])
        for packet in packets:
            self.assertEqual([r["data"]["value"] for r in packet[:2]],
                             [round(32767 * 205 / 640), round(32767 * 246 / 260)])

    def test_blank_or_obstructed_screen_refused(self):
        blocked = bytearray(self.frame)
        blocked[-640 * 260 * 3 + (246 * 640 + 205) * 3] = 255
        for frame in (b"", self.frame[:-3], bytes(blocked)):
            with self.assertRaises(ValueError):
                self.prepare(lambda: frame)
        self.dp.qmp_send.assert_not_called()

    def test_no_other_layout_or_pack(self):
        for name, width in [("a7pro", 640), ("s6pro", 800)]:
            self.pack.name, self.pack.xres = name, width
            with self.assertRaises(ValueError):
                self.prepare(lambda: self.frame)
        self.pack.xres = 640
        self.layout["cuts"] = [190, 410]
        with self.assertRaises(ValueError):
            self.prepare(lambda: self.frame)
        self.dp.qmp_send.assert_not_called()

    def test_no_input_after_owner_change_and_no_publish_on_qmp_error(self):
        self.dp._port_owned_by.return_value = False
        with self.assertRaises(OSError):
            self.prepare(lambda: self.frame)
        self.dp.qmp_send.assert_not_called()
        self.dp._port_owned_by.return_value = True
        self.dp.qmp_send.return_value = [{"error": {}}]
        with self.assertRaises(OSError):
            self.prepare(lambda: self.frame)

    def test_desktop_transition_cancels_save(self):
        capture = mock.Mock(side_effect=[self.frame, self.screen(b"\xe1\x11\x10")])
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.prepare(capture)

    def test_x7_gradient_gap_requires_both_cards(self):
        self.pack = SimpleNamespace(name="x7", xres=960, yres=266)
        self.layout = {"height": 266, "cuts": [401, 600, 780], "joined": True}
        row = (b"\xf0\xac\x24" * 391 + b"\x21\x1c\x10" * 20 + b"\xec\xb5\x30" * 189
               + b"\xc4\x19\xe8" * 180 + b"\x13\xc1\x24" * 180)
        header = b"P6\n960 266\n255\n"
        frame = header + row * 266
        self.prepare(lambda: frame)
        self.assertEqual(self.dp.qmp_send.call_count, 2)
        events = self.dp.qmp_send.call_args.args[0][0]["arguments"]["events"]
        self.assertEqual([e["data"]["value"] for e in events[:2]],
                         [round(32767 * 402 / 960), round(32767 * 188 / 266)])
        self.dp.reset_mock()
        for x, color in [(402, b"\xff" * 3), (387, bytes(3)), (418, bytes(3))]:
            bad = bytearray(frame)
            start = len(header) + (960 * 188 + x) * 3
            bad[start:start + 3] = color
            with self.assertRaises(ValueError):
                self.prepare(lambda: bytes(bad))
        self.dp.qmp_send.assert_not_called()

    def test_only_opt_in_and_require_local_tools(self):
        with mock.patch.object(dpctl, "_build_fast_snapshot") as build, \
                mock.patch.object(sys, "argv", ["dpctl", "fast", "status", "--for-miniapp"]), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(dpctl.main(), 2)
            with mock.patch.object(amr.shutil, "which", return_value=None):
                code, msg = dpctl.save_fast_snapshot("a6pro", for_miniapp=True)
            self.assertEqual(code, 1)
            self.assertIn("ssh", msg)
            build.assert_not_called()


class FastAMR(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "test sample ; 中文.amr"
        self.path.write_bytes(b"demo")
        self.dp = mock.Mock(SSH_PORT=31337, KEY=str(self.path), KEY_ECDSA="missing.test")
        self.dp.ssh_base.return_value = ["ssh", "-T", "-p", "31337", "root@127.0.0.1"]
        self.dp.own_qemu_pid.return_value = 9
        self.owned = {31337: [SimpleNamespace(pid=9)]}
        self.foreign = {31337: [SimpleNamespace(pid=10)]}
        self.dp.procutil.listeners.return_value = self.owned
        self.ok = subprocess.CompletedProcess([], 0, b'log\n{"ret":0, "appid":"123"}\n')

    @mock.patch("fast_amr.shutil.which", return_value="ssh")
    def test_validate_before_boot(self, _ssh):
        self.assertEqual(amr.local_file(self.dp, self.path), self.path.resolve())
        for path in [self.path.with_suffix(".zip"), self.path.with_name("missing.amr")]:
            with self.assertRaises(ValueError):
                amr.local_file(self.dp, path)
        self.dp.KEY = "missing.test"
        with self.assertRaises(ValueError):
            amr.local_file(self.dp, self.path)
        self.path.write_bytes(b"")
        with self.assertRaises(ValueError):
            amr.local_file(self.dp, self.path)

    def test_ready_is_checked_without_uploading_or_launching_an_app(self):
        for rc, data, message in [(0, b"dp-amr-ready\n", None), (41, b"", "调试服务不可用"),
                                  (43, b"", "找不到 miniapp_cli"), (0, b"", "没有确认")]:
            with self.subTest(rc=rc, data=data), \
                    mock.patch.object(amr.subprocess, "run",
                                      return_value=subprocess.CompletedProcess([], rc, data)) as run:
                if message:
                    with self.assertRaisesRegex(RuntimeError, message):
                        amr.ready(self.dp, 9)
                else:
                    amr.ready(self.dp, 9)
                command = run.call_args.args[0][-1]
                self.assertIn("test -S /var/run/miniapp-dbg.socket", command)
                self.assertNotIn("miniapp_cli install", command)
                self.assertNotIn("miniapp_cli start", command)
                self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def compat_launch(self):
        """Keep exercising the two-command fallback independently of SSH negotiation."""
        with self.path.open("rb") as source:
            return amr._launch_open(self.dp, 9, source)

    def test_only_this_vm_and_this_file(self):
        sent = []

        def run(argv, *, stdin, capture_output, timeout):
            sent.append((argv, None if stdin == subprocess.DEVNULL else stdin.read()))
            return self.ok

        with mock.patch.object(amr.subprocess, "run", side_effect=run):
            self.assertEqual(self.compat_launch(), "123")
        self.assertEqual(len(sent), 2)
        self.assertEqual(self.dp.guest_endpoint_check.call_args_list, [mock.call("ssh")] * 2)
        self.assertEqual(sent[0][1], b"demo")
        self.assertIsNone(sent[1][1])
        for argv, _ in sent:
            self.assertEqual(argv[:3], ["ssh", "-F", "none"])
            self.assertIn("IdentityAgent=none", argv)
            self.assertIn("IdentitiesOnly=yes", argv)
            self.assertNotIn(self.path.name, " ".join(argv))
        cmd = sent[0][0][-1]
        self.assertIn("mktemp -d", cmd)
        self.assertIn(' -eq 4 ]', cmd)
        self.assertIn('trap ', cmd)
        self.assertIn("miniapp_cli install", cmd)
        self.assertEqual(sent[1][0][-1], "miniapp_cli start 123")

    def test_refuse_unknown_stopped_or_foreign_listener(self):
        mixed = {31337: [*self.owned[31337], *self.foreign[31337]]}
        for pid, snap in [(None, self.owned), (8, self.owned), (9, None),
                          (9, self.foreign), (9, mixed)]:
            with self.subTest(pid=pid, snap=snap), mock.patch.object(amr.subprocess, "run") as run:
                self.dp.own_qemu_pid.return_value = pid
                self.dp.procutil.listeners.return_value = snap
                with self.assertRaises(RuntimeError):
                    self.compat_launch()
                run.assert_not_called()

    def test_deferred_listen_and_deadline(self):
        self.dp.procutil.listeners.side_effect = [{}, self.owned, {}]
        with mock.patch.object(amr.time, "sleep") as sleep:
            amr._wait_ssh(self.dp, 9)
            sleep.assert_called_once()
            with self.assertRaisesRegex(RuntimeError, "超时"):
                amr._wait_ssh(self.dp, 9, timeout=0)

    def test_recheck_owner_before_start(self):
        self.dp.procutil.listeners.side_effect = [self.owned, self.foreign]
        with mock.patch.object(amr.subprocess, "run", return_value=self.ok) as run:
            with self.assertRaises(RuntimeError):
                self.compat_launch()
        run.assert_called_once()

    def test_never_start_from_untrusted_install_reply(self):
        for data in [b"", b"partial\n{", b'{"ret":false}', b'{"ret":8,"appid":"123"}',
                     b'{"ret":0}', b'{"ret":0, "appid":123}', b'{"ret":0,"appid":"123;exit"}',
                     b'{"ret":0,"appid":"12\\n"}', b'{"ret":0,"appid":"\\uff11"}']:
            with self.subTest(data=data), mock.patch.object(amr.subprocess, "run",
                    return_value=subprocess.CompletedProcess([], 0, data)) as run:
                with self.assertRaises(RuntimeError):
                    self.compat_launch()
                run.assert_called_once()

    def test_ssh_diagnostics_expose_neither_paths_nor_commands(self):
        for error, message in [(b"Connection timed out during banner exchange", "握手超时"),
                               (b"Permission denied (publickey)", "身份验证失败")]:
            result = subprocess.CompletedProcess([], 255, b"", error + b" /private/test")
            with mock.patch.object(amr.subprocess, "run", return_value=result) as run:
                with self.assertRaisesRegex(RuntimeError, message) as caught:
                    self.compat_launch()
                self.assertNotIn("/private", str(caught.exception))
                run.assert_called_once()
        with mock.patch.object(amr.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired(["ssh", "/private/test"], 200)):
            with self.assertRaisesRegex(RuntimeError, "回执超时") as caught:
                self.compat_launch()
            self.assertNotIn("/private", str(caught.exception))

    def test_transport_and_start_errors(self):
        for replies in [[subprocess.CompletedProcess([], 1, self.ok.stdout)],
                        [self.ok, subprocess.CompletedProcess([], 0, b'{"ret":1}')],
                        [self.ok, subprocess.CompletedProcess([], 0, b"no confirmation")]]:
            with mock.patch.object(amr.subprocess, "run", side_effect=replies) as run:
                with self.assertRaises(RuntimeError):
                    self.compat_launch()
                self.assertEqual(run.call_count, len(replies))

    def test_watcher_only_submits_to_original_process(self):
        proc = mock.Mock(pid=9)
        proc.poll.side_effect = [None, 0]
        watcher = mock.Mock()
        def follow(submit, wait, *, paused):
            self.assertTrue(callable(paused))
            self.assertFalse(wait(0))
            with self.path.open("rb") as src:
                self.assertEqual(submit(src), "123")
            self.assertTrue(wait(0))
            raise KeyboardInterrupt

        watcher.follow.side_effect = follow
        with mock.patch.object(amr.subprocess, "run", return_value=self.ok) as run, \
                contextlib.redirect_stdout(io.StringIO()):
            amr.watch(proc, watcher, lambda src: amr._launch_open(self.dp, proc.pid, src),
                      pid_file=self.path.with_suffix(".pid"))
        self.assertEqual(run.call_count, 2)
        proc.terminate.assert_not_called()
        proc.kill.assert_not_called()

    def test_reject_watch_without_compatible_vm_and_file(self):
        with mock.patch.object(dpctl, "_preflight_project_ports") as pre, \
                mock.patch.object(amr, "local_file") as local, \
                contextlib.redirect_stderr(io.StringIO()):
            for flags in [[], ["--fast"], ["--amr", "file.amr"],
                          ["--mode", "miniapp", "--amr", "file.amr"],
                          ["--fast", "--amr", "file.amr", "--dev-session"],
                          ["--mode", "bwrap", "--direct-init", "path", "--amr", "file.amr"]]:
                with mock.patch.object(sys, "argv", ["dpctl", "up", "--watch-amr", *flags]):
                    self.assertEqual(dpctl.main(), 2)
            pre.assert_not_called()
            local.assert_not_called()

    def test_unfinished_initial_archive_does_not_start_a_vm(self):
        with mock.patch.object(dpctl, "_preflight_project_ports") as pre, \
                mock.patch.object(amr, "local_file", return_value=self.path), \
                mock.patch.object(sys, "argv", ["dpctl", "up", "--fast", "--watch-amr",
                                                "--amr", str(self.path)]), \
                contextlib.redirect_stderr(io.StringIO()) as log:
            self.assertEqual(dpctl.main(), 2)
        self.assertIn("完整 ZIP", log.getvalue())
        pre.assert_not_called()

    def test_reject_cold_launch_or_existing_vm(self):
        with mock.patch.object(dpctl, "vm_running", return_value=True), \
                mock.patch.object(dpctl, "_preflight_project_ports", return_value=(True, "")), \
                mock.patch.object(dpctl, "cmd_attach") as attach, \
                mock.patch.object(amr, "local_file", return_value=self.path), \
                mock.patch.object(amr, "launch") as launch, \
                contextlib.redirect_stderr(io.StringIO()):
            for flags, expected in [([], 2), (["--fast"], 1)]:
                with mock.patch.object(sys, "argv", ["dpctl", "up", "--amr", str(self.path), *flags]):
                    self.assertEqual(dpctl.main(), expected)
            attach.assert_not_called()
            launch.assert_not_called()
