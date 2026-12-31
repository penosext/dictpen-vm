"""Persistent SSH is usable only for its original, verified development VM."""
import io
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from vmgui.console import harness  # Make scripts importable.
from vmgui.tests.test_initramfs_reclaim import SHELL
import fast_amr
import fast_ssh


class WatchChannel(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "counter.amr"
        self.payload = b"PK\x03\x04\x00\n\x80\x99\xff"
        self.path.write_bytes(self.payload)
        self.dp = mock.Mock(SSH_PORT=13333)
        self.dp.ssh_base.return_value = ["ssh", "-o", "ConnectTimeout=8", "-T", "root@127.0.0.1"]
        self.dp.own_qemu_pid.return_value = 234
        self.own = {13333: [SimpleNamespace(pid=234)]}
        self.dp.procutil.listeners.return_value = self.own
        self.channel = fast_ssh.Session(self.dp, 234)
        self.addCleanup(self.channel.close)
        self.launch = mock.patch.object(fast_ssh.subprocess, "Popen")
        self.Popen = self.launch.start()
        self.addCleanup(self.launch.stop)
        token = mock.patch.object(fast_ssh.secrets, "token_hex", return_value="record")
        token.start()
        self.addCleanup(token.stop)
        self.ack = b"\nDPrecord 0\n"
        self.install = b'{"ret":0,"appid":"4567"}\n' + self.ack
        self.start = b'{"ret":0}' + self.ack

    def command(self, output):
        data = io.BytesIO()
        data.close = lambda: None
        client = mock.Mock(stdin=data, stdout=io.BytesIO(output))
        client.poll.return_value = None
        self.Popen.return_value = client
        return client

    def submit(self):
        with self.path.open("rb") as source:
            return self.channel.submit(source)

    banner = b"Connection timed out during banner exchange\r\n"

    def test_banner_timeout_rechecks_endpoint_and_sends_only_once(self):
        client = self.command(self.banner + b"Connection to 127.0.0.1 port 13333 timed out\r\n")
        client.wait.return_value = 255
        retry = self.command(self.ack + self.install + self.start)
        self.Popen.side_effect = [client, retry]
        self.assertEqual(self.submit(), "4567")
        self.assertTrue(client.stdout.closed)
        self.assertEqual(client.stdin.getvalue(), b"")
        self.assertEqual(retry.stdin.getvalue(), b"9\n" + self.payload + b"4567\n")
        self.assertEqual(self.dp.guest_endpoint_check.call_count, 3)
        self.assertEqual(self.Popen.call_count, 2)

    def test_second_banner_timeout_stops_before_upload(self):
        clients = [self.command(self.banner) for _ in range(2)]
        for client in clients:
            client.wait.return_value = 255
        self.Popen.side_effect = clients
        with self.assertRaisesRegex(RuntimeError, "握手超时"):
            self.submit()
        self.assertEqual(self.Popen.call_count, 2)
        self.assertTrue(all(c.stdout.closed and not c.stdin.getvalue() for c in clients))
        self.assertIsNone(self.channel.proc)

    def test_cannot_reconnect_after_listener_changes(self):
        self.dp.procutil.listeners.side_effect = [self.own, {13333: [SimpleNamespace(pid=235)]}]
        client = self.command(self.banner)
        client.wait.return_value = 255
        with self.assertRaisesRegex(RuntimeError, "端口不属于"):
            self.submit()
        self.Popen.assert_called_once()
        self.assertEqual(client.stdin.getvalue(), b"")
        self.assertIsNone(self.channel.proc)

    def test_unrecognized_ssh_exits_never_reconnect(self):
        for rc, error, message in [
            (255, self.banner + b"Permission denied (publickey)\n", "身份验证失败"),
            (255, b"banner exchange: Connection reset\n", "握手失败"),
            (255, b"", "prepare"),
            (255, self.banner + b"Connection to 127.0.0.1 port 3333 timed out\n", "握手超时"),
            (1, self.banner, "握手超时"),
        ]:
            with self.subTest(rc=rc, error=error):
                self.Popen.reset_mock()
                client = self.command(error)
                client.wait.return_value = rc
                with self.assertRaisesRegex(RuntimeError, message):
                    self.submit()
                self.Popen.assert_called_once()
                self.assertEqual(client.stdin.getvalue(), b"")
                self.assertIsNone(self.channel.proc)

    def test_banner_text_after_upload_cannot_repeat_install_or_start(self):
        for response in (b"", self.install):
            with self.subTest(response=response):
                self.Popen.reset_mock()
                client = self.command(self.ack + response + self.banner)
                client.wait.return_value = 255
                with self.assertRaises(RuntimeError):
                    self.submit()
                self.Popen.assert_called_once()
                data = b"9\n" + self.payload + (b"4567\n" if response else b"")
                self.assertEqual(client.stdin.getvalue(), data)
                self.assertIsNone(self.channel.proc)

    def test_two_updates_one_verified_channel(self):
        client = self.command(b"connected" + self.ack + (self.install + self.start) * 2)
        self.assertEqual(self.submit(), "4567")
        self.assertEqual(self.submit(), "4567")
        self.assertEqual(self.dp.guest_endpoint_check.call_count, 4)
        self.Popen.assert_called_once()
        argv = self.Popen.call_args.args[0]
        self.assertIn("IdentitiesOnly=yes", argv)
        self.assertIn("IdentityAgent=none", argv)
        self.assertIn("ConnectTimeout=25", argv)
        self.assertNotIn(self.path.name, " ".join(argv))
        self.assertEqual(client.stdin.getvalue(), (b"9\n" + self.payload + b"4567\n") * 2)

    def test_watched_launch_copies_only_the_last_build_and_closes_session(self):
        import contextlib
        import zipfile
        from amr_watch import BuildWatch

        def build(text):
            next_file = self.path.with_suffix(".new")
            with zipfile.ZipFile(next_file, "w") as archive:
                archive.writestr("app.js", text)
            next_file.replace(self.path)

        watcher = BuildWatch(self.path)
        build("boot complete")

        def submit(source):
            self.assertFalse(watcher.changed())
            self.assertFalse(watcher.changed())
            build("rebuild")
            with zipfile.ZipFile(source) as archive:
                self.assertEqual(archive.read("app.js"), b"boot complete")
            return "4567"

        proc = SimpleNamespace(pid=234, poll=lambda: 0)
        with mock.patch.object(fast_ssh, "Session") as cls, contextlib.redirect_stdout(io.StringIO()):
            session = cls.return_value
            session.submit.side_effect = submit
            fast_amr.launch(self.dp, proc, self.path, watcher)
            session.close.assert_called_once()
        self.assertFalse(watcher.changed())
        self.assertTrue(watcher.changed())

    def _builds_during_standby(self, stop):
        import contextlib
        import zipfile
        from amr_watch import BuildWatch

        def write(name):
            replacement = self.path.with_suffix(".new")
            with zipfile.ZipFile(replacement, "w") as ar:
                ar.writestr("app.js", name)
            replacement.replace(self.path)

        write("initial")
        watcher = BuildWatch(self.path)
        self.dp.PID_FILE = self.folder / "vm.pid"
        tick = 0
        sent = []

        def sleep(_):
            nonlocal tick
            tick += 1
            if tick == 1:
                write("superseded")
            if tick == 4:
                write("latest")

        def marked(pid_file, pid):
            self.assertEqual((pid_file, pid), (self.dp.PID_FILE, 234))
            return 1 <= tick < 7

        def submit(payload):
            with zipfile.ZipFile(payload) as ar:
                sent.append((marked(self.dp.PID_FILE, 234), ar.read("app.js")))
            return "4567"

        proc = SimpleNamespace(pid=234, poll=lambda: 0 if tick >= stop else None)
        with mock.patch.object(fast_ssh, "Session") as channel, \
                mock.patch("vm_standby.marked", side_effect=marked), \
                mock.patch.object(fast_amr.time, "sleep", side_effect=sleep), \
                contextlib.redirect_stdout(io.StringIO()):
            channel.return_value.submit.side_effect = submit
            fast_amr.launch(self.dp, proc, self.path, watcher)
            channel.return_value.close.assert_called_once()
        return sent

    def test_resume_only_submits_the_latest_complete_build(self):
        self.assertEqual(self._builds_during_standby(12),
                         [(False, b"initial"), (False, b"latest")])

    def test_exit_while_paused_discards_pending_builds(self):
        self.assertEqual(self._builds_during_standby(5), [(False, b"initial")])

    def test_one_off_launch_sends_once_and_closes_the_process(self):
        import contextlib
        client = self.command(self.ack + self.install + self.start)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            result = fast_amr.launch(self.dp, SimpleNamespace(pid=234), self.path)
        self.assertEqual(result, "4567")
        self.assertIn("已确认启动 appid=4567", output.getvalue())
        self.assertEqual(client.stdin.getvalue(), b"9\n" + self.payload + b"4567\n")
        self.Popen.assert_called_once()
        client.wait.assert_called_once()
        self.assertTrue(client.stdout.closed)

    def test_one_off_owner_failure_never_opens_ssh(self):
        self.dp.procutil.listeners.return_value = None
        with self.assertRaises(RuntimeError):
            fast_amr.launch(self.dp, SimpleNamespace(pid=234), self.path)
        self.Popen.assert_not_called()

    def test_cannot_start_on_changed_owner(self):
        self.dp.procutil.listeners.side_effect = [self.own, {13333: [SimpleNamespace(pid=235)]}]
        client = self.command(self.ack + self.install)
        with self.assertRaises(RuntimeError):
            self.submit()
        self.assertEqual(client.stdin.getvalue(), b"9\n" + self.payload)
        self.assertIsNone(self.channel.proc)

    def test_uncertain_install_cannot_be_replayed_or_used_as_a_command(self):
        for error in (b"", b"DPrecord 44\n", b"DPrecord x\n",
                      b'{"ret":2,"appid":"12"}' + self.ack,
                      b'{"ret":0,"appid":"1;exit"}' + self.ack, b"x" * 300000):
            with self.subTest(output=len(error)), mock.patch.object(fast_amr, "_launch_open") as fallback:
                client = self.command(self.ack + error)
                with self.assertRaises(RuntimeError):
                    self.submit()
                self.assertEqual(client.stdin.getvalue(), b"9\n" + self.payload)
                self.assertIsNone(self.channel.proc)
                fallback.assert_not_called()

    def test_start_must_succeed_and_disconnect_does_not_repeat_the_build(self):
        client = self.command(self.ack + self.install + b'{"ret":7}' + self.ack)
        with self.assertRaisesRegex(RuntimeError, "start"):
            self.submit()
        self.assertEqual(client.stdin.getvalue(), b"9\n" + self.payload + b"4567\n")
        self.assertIsNone(self.channel.proc)
        self.Popen.assert_called_once()

    def test_negotiation_can_fall_back_only_before_upload(self):
        client = self.command(b"DPrecord 44\n")
        with mock.patch.object(fast_amr, "_launch_open", return_value="99") as fallback:
            self.assertEqual(self.submit(), "99")
            self.assertEqual(self.submit(), "99")
            self.assertEqual(fallback.call_count, 2)
        self.Popen.assert_called_once()
        self.assertEqual(client.stdin.getvalue(), b"")
        self.assertIsNone(self.channel.proc)

    def test_expiry_closes_only_the_ssh_process(self):
        client = self.command(self.banner)
        client.wait.return_value = 255
        timer = mock.Mock()
        def expire(_delay, func):
            timer.start.side_effect = func
            return timer
        with mock.patch.object(fast_ssh.threading, "Timer", side_effect=expire):
            with self.assertRaisesRegex(RuntimeError, "超时"):
                self.submit()
        self.Popen.assert_called_once()
        client.kill.assert_called_once()
        timer.join.assert_called_once()
        self.assertIsNone(self.channel.proc)

    @unittest.skipUnless(SHELL, "needs POSIX sh or Git Bash")
    def test_real_shell_preserves_binary_boundaries_and_cleans_on_short_read(self):
        self.launch.stop()
        # Drive the exact byte protocol locally, with a disposable fake app and
        # no network, SSH identity, or running VM.
        stub = r"""
miniapp_cli() {
    case "$1" in
        install) cmp "$2" counter.amr || return 55; printf '{"ret":0,"appid":"4567"}\n';;
        start) test "$2" = 4567 || return 56; printf '{"ret":0}\n';;
    esac
}
"""
        script = (stub + fast_ssh._COMMAND.replace("@@", "DPrecord")
                  .replace("test -S /var/run/miniapp-dbg.socket", "true")
                  .replace("/tmp/dp-watch.", "./dp-watch."))
        result = subprocess.run([SHELL, "-c", script], cwd=self.folder, capture_output=True,
                                input=(b"9\n" + self.payload + b"4567\n") * 2 + b"4\nx", timeout=20)
        self.assertEqual(result.stdout.count(b"DPrecord 0"), 5)
        self.assertEqual(result.stdout.count(b"4567"), 2)
        self.assertIn(b"DPrecord 42", result.stdout)
        self.assertEqual(list(self.folder.glob("dp-watch.*")), [])
