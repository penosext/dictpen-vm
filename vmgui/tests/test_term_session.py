import os
import queue
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

try:
    import paramiko
    HAVE_PARAMIKO = True
except Exception:  # pragma: no cover
    HAVE_PARAMIKO = False

from vmgui.term.session import FakeSession, SshPtySession
from vmgui.term import session as session_mod

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class FakeTransport:
    def __init__(self):
        self.keepalive = None

    def set_keepalive(self, seconds):
        self.keepalive = seconds


class FakeChannel:
    def __init__(self):
        self.q = queue.Queue()
        self.sent = []
        self.resized = []
        self.closed = False
        self.recv_chunk = 4096

    def recv(self, n):
        item = self.q.get(timeout=2)
        if item is None:
            return b""
        return item

    def sendall(self, data):
        self.sent.append(bytes(data))

    def resize_pty(self, width, height):
        self.resized.append((width, height))

    def close(self):
        self.closed = True
        self.q.put(None)

    def push(self, data):
        self.q.put(bytes(data))


class SlowChannel(FakeChannel):
    def sendall(self, data):
        time.sleep(1.0)
        self.sent.append(bytes(data))


class FakeClient:
    def __init__(self):
        self.transport = FakeTransport()
        self.closed = False
        self.loaded_host_keys = None
        self.connect_exc = None

    def set_missing_host_key_policy(self, policy):
        pass

    def load_host_keys(self, path):
        self.loaded_host_keys = path

    def connect(self, *args, **kwargs):
        if self.connect_exc is not None:
            raise self.connect_exc

    def invoke_shell(self, **kwargs):
        return FakeChannel()

    def get_transport(self):
        return self.transport

    def close(self):
        self.closed = True


def wait_until(fn, timeout=2.0):
    event = threading.Event()
    end = timeout
    while end > 0:
        if fn():
            return True
        event.wait(0.01)
        end -= 0.01
    return bool(fn())


class TestSshPtySessionFake(unittest.TestCase):
    def make(self, on_data=None, on_close=None):
        client, channel = FakeClient(), FakeChannel()
        s = SshPtySession(port=2222, keys=["a", "b"],
                          connect=lambda c, r: (client, channel),
                          on_data=on_data, on_close=on_close)
        return s, client, channel

    def test_read_thread_and_eof(self):
        got, closed = [], []
        s, client, channel = self.make(got.append, closed.append)
        s.start(80, 24)
        channel.push(b"abc")
        self.assertTrue(wait_until(lambda: b"".join(got) == b"abc"))
        channel.close()
        self.assertTrue(wait_until(lambda: closed == ["eof"]))
        s.close()
        self.assertFalse(s._reader.is_alive())
        self.assertTrue(client.closed)
        self.assertFalse(s._reader.is_alive())

    def test_close_idempotent_and_callback_once(self):
        closed = []
        s, client, channel = self.make(on_close=closed.append)
        s.start(80, 24)
        s.close()
        s.close()
        self.assertEqual(closed, ["closed"])
        self.assertFalse(s._reader.is_alive())

    def test_resize_dedup(self):
        s, client, channel = self.make()
        s.start(80, 24)
        s.resize(80, 24)
        self.assertEqual(channel.resized, [])
        s.resize(120, 40)
        self.assertEqual(channel.resized, [(120, 40)])
        s.close()

    def test_write_and_keepalive(self):
        s, client, channel = self.make()
        s.start(80, 24)
        self.assertTrue(s.write(b"hi"))
        self.assertTrue(wait_until(lambda: channel.sent == [b"hi"]))
        self.assertEqual(client.transport.keepalive, 30)
        s.close()

    def test_rejects_non_loopback(self):
        with self.assertRaises(ValueError):
            SshPtySession(host="192.168.1.1", port=2222, keys=[])

    @unittest.skipUnless(HAVE_PARAMIKO, "paramiko 未安装")
    def test_key_fallback(self):
        calls = []

        def attempt(path):
            calls.append(path)
            if path == "a":
                raise paramiko.AuthenticationException("denied")
            return path

        self.assertEqual(SshPtySession.try_keys(["a", "b"], attempt), "b")
        self.assertEqual(calls, ["a", "b"])

    @unittest.skipUnless(HAVE_PARAMIKO, "paramiko 未安装")
    def test_key_fallback_all_failed_names_files(self):
        def attempt(path):
            raise paramiko.AuthenticationException("denied")

        with self.assertRaises(RuntimeError) as ctx:
            SshPtySession.try_keys(["id_a", "id_b"], attempt)
        self.assertIn("id_a", str(ctx.exception))
        self.assertIn("id_b", str(ctx.exception))
        self.assertIn("已尝试", str(ctx.exception))

    @unittest.skipUnless(HAVE_PARAMIKO, "paramiko 未安装")
    def test_no_known_hosts_loading(self):
        from vmgui.term.errors import SessionError
        fake = FakeClient()
        s = SshPtySession(port=2222, keys=["k"])
        s._load_key = lambda path: object()
        with mock.patch.object(session_mod.paramiko, "SSHClient", return_value=fake):
            try:
                s._connect_paramiko(80, 24)
            except SessionError:
                pass
        self.assertIsNone(fake.loaded_host_keys)

    @unittest.skipUnless(HAVE_PARAMIKO, "paramiko 未安装")
    def test_non_auth_error_stops_immediately(self):
        from vmgui.term.errors import SessionError
        calls = []

        def attempt(path):
            calls.append(path)
            raise ConnectionRefusedError("refused")

        with self.assertRaises(SessionError) as ctx:
            SshPtySession.try_keys(["a", "b"], attempt)
        self.assertEqual(ctx.exception.kind, "not_running")
        self.assertEqual(calls, ["a"])

    @unittest.skipUnless(HAVE_PARAMIKO, "paramiko 未安装")
    def test_auth_exhausted_kind_auth(self):
        from vmgui.term.errors import SessionError

        def attempt(path):
            raise paramiko.AuthenticationException("denied")

        with self.assertRaises(SessionError) as ctx:
            SshPtySession.try_keys(["a", "b"], attempt)
        self.assertEqual(ctx.exception.kind, "auth")

    @unittest.skipUnless(HAVE_PARAMIKO, "paramiko 未安装")
    def test_timeout_and_host_key_kinds(self):
        from vmgui.term.errors import SessionError
        for exc, kind in ((TimeoutError("slow"), "timeout"),
                          (paramiko.ssh_exception.IncompatiblePeer("no key"),
                           "host_key")):
            with self.assertRaises(SessionError) as ctx:
                SshPtySession.try_keys(["a"], lambda p, e=exc: (_ for _ in ()).throw(e))
            from vmgui.term.errors import SessionError as SE
            self.assertEqual(ctx.exception.kind, kind)

    @unittest.skipUnless(HAVE_PARAMIKO, "paramiko 未安装")
    def test_connect_failure_closes_client(self):
        from vmgui.term.errors import SessionError
        fake = FakeClient()
        fake.connect_exc = ConnectionRefusedError("refused")
        s = SshPtySession(port=2222, keys=["k"])
        s._load_key = lambda path: object()
        with mock.patch.object(session_mod.paramiko, "SSHClient", return_value=fake):
            with self.assertRaises(SessionError):
                s._connect_paramiko(80, 24)
        self.assertTrue(fake.closed)

    def test_write_does_not_block(self):
        client, ch = FakeClient(), SlowChannel()
        s = SshPtySession(port=2222, keys=["k"],
                          connect=lambda c, r: (client, ch))
        s.start(80, 24)
        t0 = time.perf_counter()
        ok = s.write(b"x")
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.01)
        self.assertIs(ok, True)
        s.close()

    def test_close_during_connect_releases_late_handles(self):
        ready, errors, closed = [], [], []
        entered, resume = threading.Event(), threading.Event()
        client, channel = FakeClient(), FakeChannel()

        def delayed(cols, rows):
            entered.set()
            self.assertTrue(resume.wait(3))
            return client, channel

        session = SshPtySession(port=2222, keys=["a"], connect=delayed,
                                on_close=closed.append)
        worker = session.start_async(80, 24, lambda: ready.append(True), errors.append)
        try:
            self.assertTrue(entered.wait(2))
            session.close()
        finally:
            resume.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertTrue(client.closed and channel.closed)
        self.assertEqual(ready, [])
        self.assertEqual(len(errors), 1)
        self.assertEqual(closed, ["closed"])
        self.assertIsNone(session._reader)
        self.assertIsNone(session._writer)

    def test_start_async(self):
        client, ch = FakeClient(), FakeChannel()

        def connect(cols, rows):
            time.sleep(0.2)
            return client, ch

        s = SshPtySession(port=2222, keys=["k"], connect=connect)
        got = []
        t0 = time.perf_counter()
        s.start_async(80, 24, lambda: got.append("ready"),
                      lambda exc: got.append(("err", str(exc))))
        self.assertLess(time.perf_counter() - t0, 0.05)
        self.assertTrue(wait_until(lambda: got == ["ready"], 2.0))
        s.close()

    def test_on_data_exception_does_not_end_session(self):
        got, closed = [], []

        def on_data(data):
            got.append(data)
            if len(got) == 2:
                raise RuntimeError("boom")

        s, client, channel = self.make(on_data=on_data,
                                       on_close=closed.append)
        s.start(80, 24)
        channel.push(b"a")
        channel.push(b"b")
        channel.push(b"c")
        self.assertTrue(wait_until(lambda: got == [b"a", b"b", b"c"]))
        self.assertEqual(closed, [])
        self.assertIsInstance(s.last_callback_error, RuntimeError)
        s.close()

    def test_on_data_error_threshold_closes(self):
        closed = []

        def on_data(data):
            raise RuntimeError("boom")

        s, client, channel = self.make(on_data=on_data,
                                       on_close=closed.append)
        s.start(80, 24)
        for _ in range(51):
            channel.push(b"x")
        self.assertTrue(wait_until(lambda: closed == ["callback error"], 3.0))
        s.close()

    def test_constructor_port_and_keys_positional(self):
        s = SshPtySession(2222, ["a"])
        self.assertEqual(s.key_paths, ["a"])

    def test_defaults_module(self):
        from vmgui.console.term_defaults import default_ssh_params
        p = default_ssh_params()
        self.assertEqual(p["port"], 2222)
        self.assertEqual(len(p["keys"]), 2)

    def test_import_does_not_pull_qt_or_console(self):
        code = ("import sys, vmgui.term; "
                "print('PySide6' in sys.modules, "
                "any(m.startswith('vmgui.console') for m in sys.modules))")
        out = subprocess.check_output([sys.executable, "-c", code],
                                      cwd=ROOT, text=True).strip()
        self.assertEqual(out, "False False")

    def test_missing_deps_subprocesses(self):
        pyte_code = (
            "import sys; sys.modules['pyte']=None; import vmgui.term as t\n"
            "try:\n t.TerminalModel()\n"
            "except t.TerminalUnavailable as e:\n"
            " print('OK', 'requirements.txt' in str(e))\n")
        p = subprocess.run([sys.executable, "-c", pyte_code], cwd=ROOT,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("OK True", p.stdout)
        p_code = (
            "import sys; sys.modules['paramiko']=None; import vmgui.term as t\n"
            "s=t.SshPtySession(port=2222, keys=[])\n"
            "try:\n s.start(80,24)\n"
            "except t.TerminalUnavailable as e:\n"
            " print('OK', 'requirements.txt' in str(e))\n")
        p = subprocess.run([sys.executable, "-c", p_code], cwd=ROOT,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("OK True", p.stdout)


class TestFakeSession(unittest.TestCase):
    def test_push_write_resize_close(self):
        got, closed = [], []
        s = FakeSession(got.append, closed.append)
        s.start(80, 24)
        s.push(b"x")
        s.write(b"y")
        s.resize(120, 40)
        s.close()
        s.close()
        self.assertEqual(got, [b"x"])
        self.assertEqual(s.writes, [b"y"])
        self.assertIn((120, 40), s.resizes)
        self.assertEqual(closed, ["closed"])
        self.assertEqual(s.close_calls, 2)


if __name__ == "__main__":
    unittest.main()
