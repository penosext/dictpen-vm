"""Windows scheduling tests with synthetic topology. No changes to the running host."""
import ctypes as ct
import struct
import subprocess
import unittest
from unittest.mock import MagicMock, Mock, patch

from scripts import qemu_cpu as cpu


def record(index, speed=1, *, group=0, flags=0, core=None):
    return struct.pack("<IIIH6B12x", 32, 0, index + 100, group, index,
                       index if core is None else core, 0, 0, speed, flags)


TOPOLOGY = b"".join(record(i, int(i < 4)) for i in range(6))


class TestInteractiveQemu(unittest.TestCase):
    def kernel(self, *, ac=1, saver=0, control=0, state=0):
        api = Mock()

        def power(info):
            pointer = ct.cast(info, ct.POINTER(cpu._PowerStatus))
            pointer.contents.ac, pointer.contents.saver = ac, saver
            return True

        def read(child, kind, info, size):
            self.assertEqual((child.value, kind, size), (456, 4, 12))
            pointer = ct.cast(info, ct.POINTER(cpu._Throttling))
            pointer.contents.control, pointer.contents.state = control, state
            return True

        api.GetSystemPowerStatus.side_effect = power
        api.GetProcessInformation.side_effect = read
        api.SetProcessInformation.return_value = True
        return api

    def test_only_opts_child_out_of_speed_throttling(self):
        api = self.kernel(control=4, state=5)
        self.assertTrue(cpu._high_qos(api, 456))
        child, kind, data, size = api.SetProcessInformation.call_args.args
        self.assertEqual((child.value, kind, size), (456, 4, 12))
        value = ct.cast(data, ct.POINTER(cpu._Throttling)).contents
        self.assertEqual((value.version, value.control, value.state), (1, 5, 4))

    def test_leave_explicit_policy_battery_and_saver_untouched(self):
        for options in (dict(ac=0), dict(ac=255), dict(saver=1), dict(control=1), dict(control=1, state=1)):
            with self.subTest(options=options):
                api = self.kernel(**options)
                self.assertFalse(cpu._high_qos(api, 456))
                api.SetProcessInformation.assert_not_called()

    def test_unsupported_or_rejected_change(self):
        for name in ("GetSystemPowerStatus", "GetProcessInformation", "SetProcessInformation"):
            with self.subTest(name=name):
                api = self.kernel()
                setattr(api, name, Mock(return_value=False))
                self.assertFalse(cpu._high_qos(api, 456))

    def test_scope_and_overrides(self):
        proc = Mock(_handle=456)
        proc.poll.return_value = None
        with patch.object(cpu.os, "name", "nt"), patch.dict(cpu.os.environ, {}, clear=True), \
                patch.object(cpu.ct, "WinDLL", create=True) as kernel:
            kernel.return_value = self.kernel()
            self.assertFalse(cpu.prefer_interactive(proc, developer=False))
            kernel.assert_not_called()
            self.assertTrue(cpu.prefer_interactive(proc, developer=True))
            cpu.os.environ["DICTPEN_QEMU_HIGH_QOS"] = "0"
            self.assertFalse(cpu.prefer_interactive(proc, developer=True))
            cpu.os.environ["DICTPEN_QEMU_HIGH_QOS"] = "1"
            self.assertTrue(cpu.prefer_interactive(proc, developer=False))
            proc.poll.return_value = 0
            self.assertFalse(cpu.prefer_interactive(proc, developer=True))
            proc.poll.return_value = None
            kernel.side_effect = OSError("unsupported")
            self.assertFalse(cpu.prefer_interactive(proc, developer=True))
        with patch.object(cpu.os, "name", "posix"):
            self.assertFalse(cpu.prefer_interactive(None, developer=True))


class TestBootWork(unittest.TestCase):
    def configure(self, **settings):
        self.enterContext(patch.object(cpu, "os"))
        cpu.os.name = "nt"
        cpu.os.environ = {}
        self.load = self.enterContext(patch.object(cpu.ct, "WinDLL", create=True))
        api = TestInteractiveQemu().kernel(**settings)
        self.load.return_value = api
        api.GetCurrentProcess.return_value = 456
        self.states = []

        def record(handle, kind, data, size):
            self.assertEqual((handle.value, kind, size), (456, 4, 12))
            ptr = ct.cast(data, ct.POINTER(cpu._Throttling)).contents
            self.states.append((ptr.version, ptr.control, ptr.state))
            return True

        api.SetProcessInformation.side_effect = record
        return api

    def test_preserves_preexisting_flags_even_when_verification_fails(self):
        api = self.configure(control=4, state=5)
        with self.assertRaisesRegex(ValueError, "bad image"):
            with cpu.interactive_boot_work():
                self.assertEqual(self.states, [(1, 5, 4)])
                raise ValueError("bad image")
        self.assertEqual(self.states, [(1, 5, 4), (1, 4, 5)])
        api.GetCurrentProcess.assert_called_once_with()

    def test_does_not_restore_when_request_was_declined(self):
        for options in (dict(control=1), dict(ac=0), dict(saver=1)):
            with self.subTest(**options):
                self.configure(**options)
                with cpu.interactive_boot_work():
                    pass
                self.assertEqual(self.states, [])
        api = self.configure()
        api.SetProcessInformation.side_effect = [False]
        with cpu.interactive_boot_work():
            pass
        api.SetProcessInformation.assert_called_once()

    def test_no_host_api_when_disabled_or_not_windows(self):
        self.configure()
        for system, value in (("posix", "1"), ("nt", "0"), ("nt", "invalid")):
            cpu.os.name = system
            cpu.os.environ = {"DICTPEN_QEMU_HIGH_QOS": value}
            with cpu.interactive_boot_work():
                pass
        self.load.assert_not_called()

    def test_unavailable_api_never_skips_or_repeats_work(self):
        api = self.configure()
        api.GetCurrentProcess.side_effect = OSError("unsupported")
        func = Mock()
        with cpu.interactive_boot_work():
            func()
        func.assert_called_once()
        api.SetProcessInformation.assert_not_called()

    def test_failed_restore_preserves_the_original_error(self):
        api = self.configure()
        api.SetProcessInformation.side_effect = [True, OSError("unsupported")]
        with self.assertRaisesRegex(OSError, "image not found"):
            with cpu.interactive_boot_work():
                raise OSError("image not found")
        self.assertEqual(api.SetProcessInformation.call_count, 2)


class TestSnapshotHelper(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(cpu, "os", name="os"))
        cpu.os.name = "nt"
        cpu.os.environ = {}
        self.request = self.enterContext(patch.object(cpu, "prefer_interactive"))
        self.popen = self.enterContext(patch.object(subprocess, "Popen"))
        self.run = self.enterContext(patch.object(subprocess, "run"))
        self.child = MagicMock(returncode=7)
        self.popen.return_value.__enter__.return_value = self.child

    def launch(self, developer=True):
        return cpu.run_snapshot_helper(["tool"], developer=developer, timeout=90,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_skip_normal_saves_other_platforms_and_opt_out(self):
        for system, developer, value in (("nt", False, "1"), ("posix", True, "1"),
                                         ("nt", True, "0"), ("nt", True, "invalid")):
            cpu.os.name = system
            cpu.os.environ = {"DICTPEN_QEMU_HIGH_QOS": value}
            self.assertIs(self.launch(developer), self.run.return_value)
        self.assertEqual(self.run.call_count, 4)
        self.run.assert_called_with(["tool"], timeout=90, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.popen.assert_not_called()
        self.request.assert_not_called()

    def test_request_is_best_effort_and_preserves_diagnostics(self):
        self.request.return_value = False
        self.child.communicate.return_value = b"out", b"error"
        r = self.launch()
        self.assertEqual((r.args, r.returncode, r.stdout, r.stderr), (["tool"], 7, b"out", b"error"))
        self.request.assert_called_once_with(self.child, developer=True)
        self.popen.assert_called_once_with(["tool"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.child.communicate.assert_called_once_with(timeout=90)
        self.child.kill.assert_not_called()
        self.run.assert_not_called()

    def test_boot_keeps_output_redirection_and_private_environment(self):
        options = dict(cwd="project", env={"DICTPEN_SNAPSHOT": "1"}, stdout=Mock(), stderr=subprocess.STDOUT)
        self.child.communicate.return_value = None, None
        result = cpu.run_snapshot_helper(["helper"], developer=True, timeout=180, **options)
        self.popen.assert_called_once_with(["helper"], **options)
        self.assertEqual(result.returncode, 7)
        self.child.communicate.assert_called_once_with(timeout=180)
        self.request.assert_called_once_with(self.child, developer=True)

    def test_timeout_drains_child_before_propagating(self):
        self.child.communicate.side_effect = [subprocess.TimeoutExpired("tool", 90), (b"partial", b"err")]
        with self.assertRaises(subprocess.TimeoutExpired) as caught:
            self.launch()
        self.assertEqual((caught.exception.output, caught.exception.stderr), (b"partial", b"err"))
        self.child.kill.assert_called_once_with()
        self.child.communicate.assert_called_with()
        self.popen.return_value.__exit__.assert_called_once()
        self.run.assert_not_called()

    def test_cancel_does_not_leave_child_running(self):
        self.request.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.launch()
        self.child.kill.assert_called_once_with()
        self.popen.return_value.__exit__.assert_called_once()
        self.run.assert_not_called()


class TestPerformanceCores(unittest.TestCase):
    def test_only_restricts_the_inherited_mask(self):
        self.assertEqual(cpu._performance_mask(TOPOLOGY, 0b111111, 2), 0b1111)
        self.assertEqual(cpu._performance_mask(TOPOLOGY, 0b111101, 2), 0b1101)
        self.assertEqual(cpu._performance_mask(TOPOLOGY, 0b001111, 2), 0)

    def test_counts_physical_cores_and_reserves_one(self):
        hyper = b"".join(record(i, int(i < 4), core=i // 2) for i in range(6))
        self.assertEqual(cpu._performance_mask(hyper, 63, 2), 0)
        self.assertEqual(cpu._performance_mask(hyper, 63, 1), 15)
        self.assertEqual(cpu._performance_mask(TOPOLOGY, 63, 4), 0)
        self.assertEqual(cpu._performance_mask(TOPOLOGY, 63, 0), 0)

    def test_skips_ambiguous_topology_or_reservations(self):
        for data in (b"", TOPOLOGY[:-1], TOPOLOGY + b"x", TOPOLOGY + record(0),
                     TOPOLOGY + record(0, group=1), TOPOLOGY + record(64),
                     TOPOLOGY[:-32] + record(5, 0, flags=2),
                     TOPOLOGY[:-32] + record(5, 0, flags=8), bytes(32) + TOPOLOGY):
            with self.subTest(length=len(data)):
                self.assertEqual(cpu._performance_mask(data, 63, 2), 0)
        self.assertEqual(cpu._performance_mask(TOPOLOGY, 127, 2), 0)

    @staticmethod
    def kernel():
        api = Mock()

        def masks(child, allowed, system):
            allowed._obj.value = system._obj.value = 63
            return True

        def info(dest, capacity, length, child, flags):
            length._obj.value = len(TOPOLOGY)
            if dest is None:
                return False
            ct.memmove(dest, TOPOLOGY, len(TOPOLOGY))
            return True

        api.GetProcessAffinityMask.side_effect = masks
        api.GetProcessDefaultCpuSets.return_value = True
        api.GetSystemCpuSetInformation.side_effect = info
        return api

    def test_changes_only_the_child_handle(self):
        api = self.kernel()
        self.assertEqual(cpu._apply(api, 456, 2), 4)
        args = api.SetProcessAffinityMask.call_args.args
        self.assertEqual([a.value for a in args], [456, 15])
        api.SetProcessAffinityMask.assert_called_once()

    def test_rejected_or_preconfigured_process_is_left_alone(self):
        api = self.kernel()
        api.GetProcessDefaultCpuSets.return_value = False
        self.assertEqual(cpu._apply(api, 456, 2), 0)
        api.SetProcessAffinityMask.assert_not_called()
        api.GetProcessDefaultCpuSets.return_value = True
        api.SetProcessAffinityMask.return_value = False
        self.assertEqual(cpu._apply(api, 456, 2), 0)

    def test_missing_api_and_exited_child(self):
        proc = Mock(_handle=456)
        proc.poll.return_value = 0
        with patch.object(cpu.os, "name", "nt"), patch.object(cpu.ct, "WinDLL", create=True) as kernel:
            self.assertEqual(cpu.prefer_performance_cores(proc, 2), 0)
            kernel.assert_not_called()
            proc.poll.return_value = None
            kernel.side_effect = OSError("unavailable")
            self.assertEqual(cpu.prefer_performance_cores(proc, 2), 0)

    def test_unsupported_platform(self):
        with patch.object(cpu.os, "name", "posix"):
            self.assertEqual(cpu.prefer_performance_cores(None, 2), 0)
