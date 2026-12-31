"""In-memory standby must stay within one verified VM / monitor connection."""
from __future__ import annotations

import io
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr
from types import SimpleNamespace
from unittest.mock import patch

from vmgui.console import harness

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import procutil
import vm_standby as standby

DP = harness.DPCTL
PID = 5999
PORT = 7654


class Monitor:
    def __init__(self):
        self.inputs = []
        self.banner = b"QEMU 11.1.0 monitor - type 'help' for more information\r\n(qemu) "
        self.state = b"running"
        self.lose = False
        self.ignore = False

    def __enter__(self):
        self.pending = self.banner
        return self

    def __exit__(self, *_):
        pass

    def settimeout(self, timeout):
        assert timeout > 0

    def recv(self, n):
        response, self.pending = self.pending[:7], self.pending[7:]
        return response

    def sendall(self, data):
        self.inputs.append(data)
        if data == b"info status\n":
            self.pending = b"\x1b[Kinfo status\r\nVM status: " + self.state + b"\r\n(qemu) "
        else:
            assert data in (b"stop\n", b"cont\n")
            if not self.ignore:
                self.state = b"paused (paused)" if data == b"stop\n" else b"running"
            self.pending = b"" if self.lose else data + b"\r\n(qemu) "


class Standby(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.path = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "qemu.pid"
        self.monitor = Monitor()
        self.connect = stack.enter_context(patch.object(standby.socket, "create_connection",
                                                        return_value=self.monitor))
        self.name = "qemu-system-aarch64.exe"
        procutil.write_pid_record(self.path, PID, ctime="session", image=self.name)
        self.ctime = stack.enter_context(patch.object(procutil, "process_ctime", return_value="session"))
        self.image = stack.enter_context(patch.object(procutil, "process_image", return_value=(self.name, None)))
        self.listeners = stack.enter_context(patch.object(procutil, "listeners",
                                                          return_value={PORT: [SimpleNamespace(pid=PID)]}))

    def control(self, resume=False):
        return standby.control(self.path, PORT, resume=resume)

    def test_roundtrip_is_idempotent_and_verifies_both_changes(self):
        self.assertEqual(self.control(), PID)
        self.assertTrue(standby.marked(self.path, PID))
        self.assertEqual(self.control(), PID)
        self.assertEqual(self.control(True), PID)
        self.assertFalse(standby.marked(self.path, PID))
        self.assertEqual(self.control(True), PID)
        self.assertEqual(self.monitor.inputs.count(b"stop\n"), 1)
        self.assertEqual(self.monitor.inputs.count(b"cont\n"), 1)
        self.assertEqual(self.monitor.inputs.count(b"info status\n"), 6)

    def test_absent_or_unverifiable_record_is_rejected(self):
        for now in (None, "another"):
            self.ctime.return_value = now
            with self.assertRaises(OSError):
                self.control()
        self.ctime.return_value = "session"
        self.image.return_value = ("qemu-system-x86_64", None)
        with self.assertRaises(OSError):
            self.control()
        procutil.remove_pid_record(self.path)
        with self.assertRaises(OSError):
            self.control()
        self.connect.assert_not_called()

    def test_unknown_foreign_or_shared_monitor_rejected_before_connection(self):
        for snap in (None, {}, {PORT: []}, {PORT: [SimpleNamespace(pid=55)]},
                     {PORT: [SimpleNamespace(pid=PID), SimpleNamespace(pid=55)]}):
            self.listeners.return_value = snap
            with self.assertRaises(OSError):
                self.control()
        self.connect.assert_not_called()

    def test_switched_monitor_is_rejected_before_first_query(self):
        self.listeners.side_effect = [self.listeners.return_value, {PORT: [SimpleNamespace(pid=55)]}]
        with self.assertRaises(OSError):
            self.control()
        self.assertEqual(self.monitor.inputs, [])

    def test_resume_does_not_continue_other_pause_reasons(self):
        for state in (b"paused (io-error)", b"paused (prelaunch)", b"paused (save-vm)",
                      b"paused (paused)", b"paused", b"shutdown", b"running\r\nVM status: paused"):
            self.monitor.state = state
            with self.assertRaises(OSError):
                self.control(True)
        self.assertNotIn(b"cont\n", self.monitor.inputs)

    def test_no_marker_needs_no_process_lookup(self):
        with patch.object(standby.procutil, "read_pid_record") as read:
            self.assertIsNone(standby.requested_pid(self.path))
            read.assert_not_called()

    def test_failed_stop_or_resume_never_reports_success(self):
        self.monitor.ignore = True
        with self.assertRaises(OSError):
            self.control()
        self.assertIsNone(standby.requested_pid(self.path))
        self.monitor.ignore = False
        self.monitor.lose = True
        with self.assertRaises(OSError):
            self.control()
        self.assertTrue(standby.marked(self.path, PID))
        self.monitor.lose = False
        self.monitor.ignore = True
        with self.assertRaises(OSError):
            self.control(True)
        self.assertTrue(standby.marked(self.path, PID))
        self.monitor.ignore = False
        self.assertEqual(self.control(True), PID)

    def test_reused_pid_is_not_marked(self):
        self.control()
        self.ctime.return_value = "reused"
        self.assertFalse(standby.marked(self.path, PID))
        with self.assertRaises(OSError):
            self.control(True)
        self.assertNotIn(b"cont\n", self.monitor.inputs)

    def test_no_snapshot_interference(self):
        work = self.path.parent / "fast-save-123"
        work.mkdir()
        procutil.write_pid_record(work / "qemu.pid", PID, ctime="session", image=self.name)
        with self.assertRaises(OSError):
            self.control()
        self.connect.assert_not_called()

    def test_incomplete_banner_no_commands(self):
        self.monitor.banner = b"QEMU"
        with self.assertRaises(OSError):
            self.control()
        self.assertEqual(self.monitor.inputs, [])

    def test_shutdown_aborts_on_wake_failure_without_force_kill(self):
        self.control()
        with (patch.object(DP, "PID_FILE", str(self.path)), patch.object(DP, "own_qemu_pid", return_value=PID),
              patch.object(DP, "MONITOR_PORT", PORT), patch.object(DP, "_graceful_poweroff") as power,
              patch.object(DP, "_kill_verified") as kill, redirect_stderr(io.StringIO())):
            self.monitor.ignore = True
            self.assertEqual(DP.cmd_down(SimpleNamespace(force=False)), 1)
            power.assert_not_called()
            kill.assert_not_called()


class StandbyCommand(unittest.TestCase):
    def invoke(self, *args, fail=False, bare=False, imported=False):
        from contextlib import redirect_stdout
        import runpy

        entry = str(SCRIPTS / "dpctl.py")
        output, errors = io.StringIO(), io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(patch.object(sys, "argv", [entry, *args]))
            stack.enter_context(patch.object(sys, "path", sys.path.copy()))
            stack.enter_context(redirect_stdout(output))
            stack.enter_context(redirect_stderr(errors))
            stack.enter_context(patch("os.chmod"))  # No changes to project keys on POSIX.
            if bare:
                stack.enter_context(patch.dict(sys.modules, {"packlib": None, "runtimes": None}))
            control = stack.enter_context(patch.object(standby, "control", return_value=PID))
            if fail:
                control.side_effect = OSError("not our VM")
            if imported:
                runpy.run_path(entry, run_name="dpctl_probe")
                rc = None
            else:
                with self.assertRaises(SystemExit) as stopped:
                    runpy.run_path(entry, run_name="__main__")
                rc = stopped.exception.code
        return rc, output.getvalue(), errors.getvalue(), control

    def test_bare_commands_need_only_monitor_dependencies(self):
        for command in ("standby", "resume"):
            with self.subTest(command=command):
                rc, output, errors, control = self.invoke(command, bare=True)
                self.assertEqual((rc, errors), (0, ""))
                self.assertIn(f"pid {PID}", output)
                control.assert_called_once_with(DP.PID_FILE, DP.MONITOR_PORT,
                                                resume=command == "resume")

    def test_bare_command_preserves_failure(self):
        rc, output, errors, control = self.invoke("resume", fail=True, bare=True)
        self.assertEqual((rc, output), (1, ""))
        self.assertIn("not our VM", errors)
        control.assert_called_once_with(DP.PID_FILE, DP.MONITOR_PORT, resume=True)

    def test_help_and_extra_arguments_never_control_vm(self):
        for args, expected in [(("resume", "--help"), 0), (("standby", "resume"), 2),
                               (("resume", "--unexpected"), 2)]:
            with self.subTest(args=args):
                rc, output, errors, control = self.invoke(*args)
                self.assertEqual(rc, expected)
                self.assertTrue(output if expected == 0 else errors)
                control.assert_not_called()

    def test_import_does_not_act_on_argv(self):
        rc, output, errors, control = self.invoke("standby", imported=True)
        self.assertEqual((rc, output, errors), (None, "", ""))
        control.assert_not_called()
