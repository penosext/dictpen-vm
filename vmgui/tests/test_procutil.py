"""T3.3 C1：scripts/procutil.py 的 listeners 快照、单次调用与 harness 同名导出。"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from vmgui.console import harness  # noqa: E402

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import procutil  # noqa: E402


NETSTAT_MULTI = """\
Active Connections

  Proto  Local Address          Foreign Address        State           PID
  TCP    127.0.0.1:2222         0.0.0.0:0              LISTENING       21060
  TCP    127.0.0.1:4446         0.0.0.0:0              LISTENING       21061
  TCP    127.0.0.1:4444         0.0.0.0:0              LISTENING       21062
"""

SS_MULTI = """\
State  Recv-Q Send-Q Local Address:Port Peer Address:Port Process
LISTEN 0      128    127.0.0.1:2222    0.0.0.0:*         users:(("python3",pid=9999,fd=3))
LISTEN 0      128    127.0.0.1:4446    0.0.0.0:*         users:(("qemu",pid=8888,fd=4))
"""


class TestListenersSnapshot(unittest.TestCase):
    def setUp(self):
        # Exercise the command-line fallback independently of local Windows APIs.
        native = mock.patch.object(procutil, "_win_listener_pids", return_value=None)
        native.start()
        self.addCleanup(native.stop)

    def test_listeners_single_netstat_call_for_multiple_ports(self):
        calls = []

        def fake_run(argv, **kw):
            calls.append(list(argv))
            return subprocess.CompletedProcess(
                argv, 0, NETSTAT_MULTI.encode(), b"")

        with mock.patch.object(procutil.os, "name", "nt"), \
                mock.patch.object(procutil.subprocess, "run",
                                  side_effect=fake_run), \
                mock.patch.object(procutil, "_win_process_path",
                                  side_effect=lambda pid: f"p{pid}.exe"):
            got = procutil.listeners([2222, 4446, 4444])
        self.assertEqual(len(calls), 1, "多个端口只能跑一次 netstat")
        self.assertEqual(calls[0][:2], ["netstat", "-ano"])
        self.assertEqual(
            {port: [(o.pid, o.path) for o in owners]
             for port, owners in got.items()},
            {2222: [(21060, "p21060.exe")],
             4446: [(21061, "p21061.exe")],
             4444: [(21062, "p21062.exe")]})

    def test_port_owner_uses_single_netstat_call(self):
        calls = []

        def fake_run(argv, **kw):
            calls.append(list(argv))
            return subprocess.CompletedProcess(
                argv, 0, NETSTAT_MULTI.encode(), b"")

        with mock.patch.object(procutil.os, "name", "nt"), \
                mock.patch.object(procutil.subprocess, "run",
                                  side_effect=fake_run), \
                mock.patch.object(procutil, "_win_process_path",
                                  return_value="qemu-system-aarch64.exe"):
            owners = procutil.port_owner(2222)
        self.assertEqual(len(calls), 1)
        self.assertEqual([(o.pid, o.path) for o in owners],
                         [(21060, "qemu-system-aarch64.exe")])

    def test_listeners_empty_ports_no_subprocess(self):
        with mock.patch.object(procutil.subprocess, "run") as run:
            self.assertEqual(procutil.listeners([]), {})
        run.assert_not_called()

    def test_listeners_unknown_on_failure_or_garbage(self):
        with mock.patch.object(procutil.os, "name", "nt"), \
                mock.patch.object(procutil.subprocess, "run",
                                  side_effect=OSError("boom")):
            self.assertIsNone(procutil.listeners([2222]))
        with mock.patch.object(procutil.os, "name", "nt"), \
                mock.patch.object(
                    procutil.subprocess, "run",
                    return_value=subprocess.CompletedProcess(
                        [], 0, b"garbage\n", b"")):
            self.assertIsNone(procutil.listeners([2222]))
        with mock.patch.object(procutil.os, "name", "nt"), \
                mock.patch.object(
                    procutil.subprocess, "run",
                    return_value=subprocess.CompletedProcess([], 1, b"", b"")):
            self.assertIsNone(procutil.listeners([2222]))

    def test_linux_listeners_single_ss_call_for_multiple_ports(self):
        calls = []

        def fake_run(argv, **kw):
            calls.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, SS_MULTI.encode(), b"")

        with mock.patch.object(procutil.os, "name", "posix"), \
                mock.patch.object(procutil.shutil, "which",
                                  return_value="/usr/bin/ss"), \
                mock.patch.object(procutil.subprocess, "run",
                                  side_effect=fake_run), \
                mock.patch.object(procutil, "_linux_process_path",
                                  side_effect=lambda pid: f"/p{pid}"):
            got = procutil.listeners([2222, 4446])
        self.assertEqual(len(calls), 1, "多个端口只能跑一次 ss")
        self.assertEqual(calls[0][:2], ["/usr/bin/ss", "-ltnp"])
        self.assertEqual(
            {port: [(o.pid, o.path) for o in owners]
             for port, owners in got.items()},
            {2222: [(9999, "/p9999")], 4446: [(8888, "/p8888")]})


class TestProcutilExports(unittest.TestCase):
    def test_harness_reexports_same_objects(self):
        for name in ("PortOwner", "parse_netstat", "parse_ss",
                     "parse_proc_net_tcp", "port_owner", "listeners",
                     "_win_endpoint_is_listen", "_split_ep",
                     "_decode_text", "_is_netstat_header",
                     "_win_tasklist_image", "_win_full_image_path",
                     "_linux_process_path", "_linux_pids_for_inodes",
                     "_linux_port_owner"):
            self.assertIs(getattr(harness, name), getattr(procutil, name), name)

    def test_procutil_imports_without_vmgui_in_fresh_interpreter(self):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(SCRIPTS)
        code = (
            "import sys, procutil; "
            "assert callable(procutil.port_owner); "
            "assert callable(procutil.listeners); "
            "assert 'vmgui' not in sys.modules; "
            "print('OK', procutil.PortOwner(1, 'x').program)"
        )
        p = subprocess.run([sys.executable, "-c", code], cwd=str(SCRIPTS),
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("OK x", p.stdout)


if __name__ == "__main__":
    unittest.main()
