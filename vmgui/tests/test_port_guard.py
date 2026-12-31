"""T3.2：端口属主解析、进程路径、启动前预检、外部终端标题。"""
from __future__ import annotations

import ctypes
import io
import os
import subprocess
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from vmgui.console import harness  # noqa: E402
from vmgui.console import texts as T  # noqa: E402


NETSTAT_EN = """\
Active Connections

  Proto  Local Address          Foreign Address        State           PID
  TCP    127.0.0.1:2222         0.0.0.0:0              LISTENING       21060
  TCP    0.0.0.0:2222           0.0.0.0:0              LISTENING       21061
  TCP    127.0.0.1:2222         127.0.0.1:50000        ESTABLISHED     999
  TCP    192.168.1.5:2222       0.0.0.0:0              LISTENING       1234
  TCP    127.0.0.1:2223         0.0.0.0:0              LISTENING       5555
"""

NETSTAT_ZH = """\
活动连接

  协议  本地地址          外部地址        状态           PID
  TCP    127.0.0.1:2222         0.0.0.0:0              侦听            21060
  TCP    0.0.0.0:2222           0.0.0.0:0              正在侦听        21061
"""

NETSTAT_V6 = """\
Active Connections

  Proto  Local Address          Foreign Address        State           PID
  TCP    [::]:2222              [::]:0                 LISTENING       1840
  TCP    [::1]:2222             [::]:0                 LISTENING       1841
  TCP    127.0.0.1:2222         [::]:0                 LISTENING       1842
"""

SS_OUT = """\
State  Recv-Q Send-Q Local Address:Port Peer Address:Port Process
LISTEN 0      128    127.0.0.1:2222    0.0.0.0:*         users:(("python3",pid=9999,fd=3))
LISTEN 0      128    0.0.0.0:2222      0.0.0.0:*         users:(("sshd",pid=1234,fd=4))
LISTEN 0      128    [::]:2222         [::]:*            users:(("sshd",pid=1234,fd=5))
LISTEN 0      128    [::1]:2222        [::]:*            users:(("other",pid=7777,fd=6))
LISTEN 0      128    127.0.0.1:2223    0.0.0.0:*         users:(("x",pid=1,fd=1))
"""

SS_NO_PROC = """\
State  Recv-Q Send-Q Local Address:Port Peer Address:Port
LISTEN 0      128    127.0.0.1:2222    0.0.0.0:*
"""

PROC_TCP = """\
  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 0100007F:08AE 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 12345 1 0000000000000000 100 0 0 10 0
   1: 00000000:08AE 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 67890 1 0000000000000000 100 0 0 10 0
   2: 0100007F:08AE 00000000:0000 01 00000000:00000000 00:00000000 00000000     0        0 22222 1 0000000000000000 100 0 0 10 0
"""

PROC_TCP6 = """\
  sl  local_address                         remote_address                        st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 00000000000000000000000000000000:08AE 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 11111 1 0000000000000000 100 0 0 10 0
"""


class TestParseNetstat(unittest.TestCase):
    def test_windows_english_sample(self):
        self.assertEqual(harness.parse_netstat(NETSTAT_EN, 2222), [21060, 21061])

    def test_windows_chinese_localized_state(self):
        self.assertEqual(harness.parse_netstat(NETSTAT_ZH, 2222), [21060, 21061])

    def test_windows_ipv6_lines(self):
        self.assertEqual(harness.parse_netstat(NETSTAT_V6, 2222), [1840, 1842])

    def test_empty_output_means_no_listener(self):
        self.assertEqual(harness.parse_netstat("", 2222), [])
        self.assertEqual(harness.parse_netstat("  \n\n", 2222), [])

    def test_header_only_means_no_listener(self):
        text = "Active Connections\n\n  Proto  Local Address  Foreign Address  State  PID\n"
        self.assertEqual(harness.parse_netstat(text, 2222), [])

    def test_garbage_means_unknown(self):
        self.assertIsNone(harness.parse_netstat("乱码乱码\nnot netstat", 2222))
        self.assertIsNone(harness.parse_netstat("  TCP    onlytwo", 2222))
        self.assertIsNone(harness.parse_netstat("  TCP 127.0.0.1:2222 0.0.0.0:0 X notpid", 2222))


class TestParseSs(unittest.TestCase):
    def test_ss_output_with_pids(self):
        self.assertEqual(harness.parse_ss(SS_OUT, 2222), [1234, 9999])

    def test_ss_without_process_info_is_unknown(self):
        self.assertIsNone(harness.parse_ss(SS_NO_PROC, 2222))

    def test_ss_empty_and_garbage(self):
        self.assertEqual(harness.parse_ss("", 2222), [])
        self.assertIsNone(harness.parse_ss("not ss output at all", 2222))


class TestParseProcNetTcp(unittest.TestCase):
    def test_proc_net_tcp(self):
        self.assertEqual(harness.parse_proc_net_tcp(PROC_TCP, 2222),
                         ["12345", "67890"])

    def test_proc_net_tcp6(self):
        self.assertEqual(harness.parse_proc_net_tcp(PROC_TCP6, 2222), ["11111"])

    def test_proc_empty_and_garbage(self):
        self.assertEqual(harness.parse_proc_net_tcp("", 2222), [])
        self.assertIsNone(harness.parse_proc_net_tcp("garbage", 2222))


class TestPortOwner(unittest.TestCase):
    def setUp(self):
        # Exercise the command-line fallback independently of local Windows APIs.
        native = mock.patch.object(harness.procutil, "_win_listener_pids", return_value=None)
        native.start()
        self.addCleanup(native.stop)

    def test_windows_port_owner_parses_netstat_and_tasklist(self):
        def fake_run(argv, **kw):
            if argv[0] == "netstat":
                return subprocess.CompletedProcess(argv, 0, NETSTAT_EN.encode(),
                                                   b"")
            if argv[0] == "tasklist":
                return subprocess.CompletedProcess(
                    argv, 0, b'"python.exe","21060","Console","1","1 K"\r\n', b"")
            raise AssertionError(argv)

        with mock.patch.object(harness.os, "name", "nt"), \
                mock.patch.object(harness.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(harness, "_win_full_image_path", return_value=None):
            owners = harness.port_owner(2222)
        self.assertEqual([(o.pid, o.path) for o in owners],
                         [(21060, "python.exe"), (21061, "python.exe")])
        self.assertEqual(owners[0].program, "python.exe")

    def test_windows_port_owner_failure_is_unknown(self):
        with mock.patch.object(harness.os, "name", "nt"), \
                mock.patch.object(harness.subprocess, "run",
                                  side_effect=OSError("boom")):
            self.assertIsNone(harness.port_owner(2222))

    def test_windows_port_owner_netstat_nonzero_is_unknown(self):
        with mock.patch.object(harness.os, "name", "nt"), \
                mock.patch.object(harness.subprocess, "run",
                                  return_value=subprocess.CompletedProcess([], 1, b"", b"")):
            self.assertIsNone(harness.port_owner(2222))

    def test_tasklist_image_parse(self):
        with mock.patch.object(
                harness.subprocess, "run",
                return_value=subprocess.CompletedProcess(
                    [], 0, b'"qemu-system-aarch64.exe","4242","Console","1","10 K"\r\n', b"")):
            self.assertEqual(harness._win_tasklist_image(4242),
                             "qemu-system-aarch64.exe")

    def test_tasklist_not_found_returns_none(self):
        with mock.patch.object(
                harness.subprocess, "run",
                return_value=subprocess.CompletedProcess(
                    [], 0, b"INFO: No tasks are running which match the specified criteria.\r\n", b"")):
            self.assertIsNone(harness._win_tasklist_image(4242))

    def test_win_process_path_prefers_full_path(self):
        with mock.patch.object(harness, "_win_tasklist_image",
                               return_value="python.exe"), \
                mock.patch.object(harness, "_win_full_image_path",
                                  return_value=r"C:\Tools\python.exe"):
            self.assertEqual(harness._win_process_path(999),
                             r"C:\Tools\python.exe")

    def test_win_process_path_falls_back_to_tasklist_image(self):
        with mock.patch.object(harness, "_win_tasklist_image",
                               return_value="python.exe"), \
                mock.patch.object(harness, "_win_full_image_path",
                                  return_value=None):
            self.assertEqual(harness._win_process_path(999), "python.exe")


class TestPreflightStart(unittest.TestCase):
    def _ports(self, mapping):
        return mock.patch.object(
            harness, "listeners",
            side_effect=lambda ports: {p: mapping.get(p, []) for p in ports})

    def test_conflict_blocks_start_without_calling_dpctl_up(self):
        mapping = {harness.DPCTL.SSH_PORT: [
            harness.PortOwner(9999, r"C:\tools\python.exe")]}
        with self._ports(mapping), \
                mock.patch.object(harness, "own_qemu_pid", return_value=4242), \
                mock.patch.object(harness, "run_dpctl",
                                  return_value=(0, "")) as run:
            rc, out = harness.start_vm("p5")
        self.assertEqual(rc, 1)
        self.assertEqual(out, T.status_start_port_conflict(
            "SSH", harness.DPCTL.SSH_PORT, 9999, "python.exe"))
        self.assertIn("pid 9999", out)
        self.assertIn("python.exe", out)
        run.assert_not_called()

    def test_own_running_qemu_blocks_with_poweroff_hint(self):
        own = harness.PortOwner(4242, "qemu-system-aarch64.exe")
        mapping = {port: [own] for port in (
            harness.DPCTL.SSH_PORT, harness.DPCTL.QMP_PORT,
            harness.DPCTL.SERIAL_PORT)}
        with self._ports(mapping), \
                mock.patch.object(harness, "own_qemu_pid", return_value=4242), \
                mock.patch.object(harness, "run_dpctl") as run:
            rc, out = harness.start_vm("p5")
        self.assertEqual(rc, 1)
        self.assertEqual(out, T.status_start_own_vm_running(
            "SSH", harness.DPCTL.SSH_PORT, 4242))
        self.assertIn("关机", out)
        self.assertIn("立即断电", out)
        run.assert_not_called()

    def test_no_owner_calls_dpctl_up(self):
        with self._ports({}), \
                mock.patch.object(harness, "own_qemu_pid", return_value=None), \
                mock.patch.object(harness, "run_dpctl",
                                  return_value=(0, "VM started")) as run:
            rc, out = harness.start_vm("p5", scan=False)
        self.assertEqual((rc, out), (0, "VM started"))
        run.assert_called_once_with(
            ["up", "--display", "none", "--pack", "p5", "--no-scan"],
            timeout=600)

    def test_unknown_owner_allows_and_logs_warning(self):
        with mock.patch.object(harness, "listeners", return_value=None), \
                mock.patch.object(harness, "own_qemu_pid", return_value=None), \
                mock.patch.object(harness.log, "warning") as warn, \
                mock.patch.object(harness, "run_dpctl",
                                  return_value=(0, "VM started")) as run:
            rc, out = harness.start_vm("p5")
        self.assertEqual(rc, 0)
        run.assert_called_once()
        self.assertEqual(warn.call_count, len(harness.preflight_ports()))
        self.assertIn("无法判断", warn.call_args.args[0])

    def test_fast_start_also_preflighted(self):
        mapping = {harness.DPCTL.SSH_PORT: [
            harness.PortOwner(9999, "other.exe")]}
        with self._ports(mapping), \
                mock.patch.object(harness, "own_qemu_pid", return_value=None), \
                mock.patch.object(harness, "run_dpctl",
                                  return_value=(0, "")) as run:
            rc, out = harness.start_vm_fast("p5")
        self.assertEqual(rc, 1)
        run.assert_not_called()

    def test_preflight_ports_exclude_vnc_by_default(self):
        """T3.4 B：控制台默认 --display none，不该因为 10348 被占而拦启动。"""
        self.assertNotIn(harness.DPCTL.VNC_PORT,
                         [p for _label, p in harness.preflight_ports()])
        mapping = {harness.DPCTL.VNC_PORT: [
            harness.PortOwner(9999, "other.exe")]}
        with self._ports(mapping), \
                mock.patch.object(harness, "own_qemu_pid", return_value=None), \
                mock.patch.object(harness, "run_dpctl",
                                  return_value=(0, "VM started")) as run:
            rc, out = harness.start_vm("p5", scan=False)
        self.assertEqual(rc, 0)
        run.assert_called_once()

    def test_vnc_preflight_and_launch_use_the_same_port(self):
        port = harness.DPCTL.VNC_PORT
        self.assertEqual(port, 5900 + harness.DPCTL.VNC_DISPLAY)
        self.assertIn(("VNC", port), harness.preflight_ports(vnc=True))
        with self._ports({port: [harness.PortOwner(9999, "other.exe")]}), \
                mock.patch.object(harness, "own_qemu_pid", return_value=None), \
                mock.patch.object(harness, "run_dpctl") as run:
            rc, note = harness.start_vm("p5", vnc=True)
            self.assertNotEqual(rc, 0)
            self.assertIn(str(port), note)
            run.assert_not_called()

    def test_console_vnc_mode_is_preserved_when_relaunching(self):
        with self._ports({}), mock.patch.object(harness, "own_qemu_pid", return_value=None), \
                mock.patch.object(harness, "scan_enabled", return_value=True), \
                mock.patch.object(harness, "run_dpctl", return_value=(0, "OK")) as run:
            harness.start_vm("p5", vnc=True)
            harness.start_vm_fast("p5", vnc=True)
            harness.restart_vm("p5", vnc=True)
            harness.start_vm_fresh("p5", skip_backup=True, vnc=True)
            harness.start_vm("p5", vnc=True, rescue=True)
            harness.start_vm("p5")
        up = [call.args[0] for call in run.call_args_list if call.args[0][0] == "up"]
        self.assertEqual([args[args.index("--display") + 1] for args in up],
                         ["vnc"] * 4 + ["none", "none"])

    def test_restart_preflights_before_up_step(self):
        calls = []
        phase = {"own": True}

        def owner(ports):
            if phase["own"]:
                return {p: [harness.PortOwner(4242, "qemu-system-aarch64.exe")]
                        for p in ports}
            return {p: [harness.PortOwner(9999, "other.exe")] for p in ports}

        def fake_run(args, timeout=600):
            calls.append(list(args))
            if args and args[0] == "down":
                phase["own"] = False
            return 0, ""

        with mock.patch.object(harness, "listeners", side_effect=owner), \
                mock.patch.object(harness, "own_qemu_pid", return_value=4242), \
                mock.patch.object(harness, "run_dpctl", side_effect=fake_run):
            done = harness.restart_vm("p5")
        self.assertEqual(calls, [["down"]], "预检拦截后不得调用 dpctl up")
        self.assertEqual(len(done), 2)
        self.assertEqual(done[1][1], 1)
        self.assertIn("other.exe", done[1][2])


class TestConsoleTitle(unittest.TestCase):
    def setUp(self):
        self.d = harness.DPCTL

    def test_windows_branch_calls_setconsoletitlew(self):
        fake = mock.MagicMock()
        with mock.patch.object(self.d, "is_windows", return_value=True), \
                mock.patch.object(ctypes, "windll", fake, create=True):
            self.d.set_console_title("终端 · p5")
        fake.kernel32.SetConsoleTitleW.assert_called_once_with("终端 · p5")

    def test_linux_branch_emits_ansi_title(self):
        buf = io.StringIO()
        buf.isatty = lambda: True
        with mock.patch.object(self.d, "is_windows", return_value=False), \
                mock.patch.object(self.d.sys, "stdout", buf):
            self.d.set_console_title("终端 · p5")
        self.assertEqual(buf.getvalue(), "\x1b]0;终端 · p5\x07")

    def test_posix_non_tty_writes_nothing(self):
        buf = io.StringIO()
        with mock.patch.object(self.d, "is_windows", return_value=False), \
                mock.patch.object(self.d.sys, "stdout", buf):
            self.d.set_console_title("终端 · p5")
        self.assertEqual(buf.getvalue(), "")

    def test_shell_title_uses_current_pack(self):
        with mock.patch.object(self.d, "current_pack_name", return_value="p5"):
            self.assertEqual(self.d.shell_title(), "终端 · p5")
        with mock.patch.object(self.d, "current_pack_name", return_value=None):
            self.assertEqual(self.d.shell_title(), "终端")

    def test_cmd_shell_sets_title_before_ssh(self):
        with mock.patch.object(self.d, "shell_title", return_value="终端 · p5"), \
                mock.patch.object(self.d, "set_console_title") as set_title, \
                mock.patch.object(self.d, "port_open", return_value=True), \
                mock.patch.object(self.d, "ssh_base", return_value=["ssh"]), \
                mock.patch.object(self.d.subprocess, "call", return_value=0):
            rc = self.d.cmd_shell(None)
        self.assertEqual(rc, 0)
        set_title.assert_called_once_with("终端 · p5")


if __name__ == "__main__":
    unittest.main()
