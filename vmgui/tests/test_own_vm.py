"""T3.3 阶段二：procutil 新 API、dpctl 只管本项目 QEMU、统一闸口、down/up/status。"""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from vmgui.console import harness  # noqa: E402

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import procutil  # noqa: E402

D = harness.DPCTL
ProcInfo = getattr(procutil, "ProcInfo", None)


def _ns(**kw):
    base = dict(force=False, pid=None, yes=False)
    base.update(kw)
    return argparse.Namespace(**base)


def _up_args(**kw):
    base = dict(mode="system", direct_init=None, reuse=False, amr=None,
                runtime_dir=None, fresh=False, fast=False, dev=False,
                rescue=False, pointer=None, license=None, scan=True,
                audio=True, display="none", sn=None, uuid=None, model=None,
                sku=None, headless=False, pack="p5")
    base.update(kw)
    return argparse.Namespace(**base)


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.pid_file = self.dir / "qemu.pid"
        self.console_file = self.dir / "console.pid"
        self.vmgui_file = self.dir / "vmgui.pid"
        self.bt_file = self.dir / "bt-emu.pid"
        self.pointer_file = self.dir / "pointer.pid"
        self.patches = [
            mock.patch.object(D, "PID_FILE", str(self.pid_file)),
            mock.patch.object(D, "CONSOLE_PID_FILE", str(self.console_file)),
            mock.patch.object(D, "VMGUI_PID_FILE", str(self.vmgui_file)),
            mock.patch.object(D, "BT_PID_FILE", str(self.bt_file)),
            mock.patch.object(D, "POINTER_PID_FILE", str(self.pointer_file)),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.alive = set()
        self.ctimes = {}
        self.real_process_ctime = procutil.process_ctime
        self.addCleanup(lambda: procutil.set_process_table(None))
        self.addCleanup(lambda: procutil._WARNED_META.clear()
                        if hasattr(procutil, "_WARNED_META") else None)
        self.addCleanup(lambda: procutil._WARNED_PID_MATCH.clear()
                        if hasattr(procutil, "_WARNED_PID_MATCH") else None)
        self.addCleanup(lambda: D._ENDPOINT_CACHE.clear()
                        if hasattr(D, "_ENDPOINT_CACHE") else None)
        for target in (procutil, D):
            for name, side in (
                    ("pid_alive", lambda pid: int(pid) in self.alive),
                    ("process_ctime",
                     lambda pid: self.ctimes.get(int(pid)))):
                if hasattr(target, name):
                    p = mock.patch.object(target, name, side_effect=side)
                    p.start()
                    self.addCleanup(p.stop)

    def record(self, path, pid, ctime="win:1", image="qemu-system-aarch64.exe"):
        procutil.write_pid_record(str(path), int(pid), ctime=ctime,
                                  image=image, started_at=1.0)
        self.alive.add(int(pid))
        self.ctimes[int(pid)] = ctime

    def call(self, fn, *a, **k):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = fn(*a, **k)
        return rc, buf.getvalue()


class TestProcutilNew(_Base):
    def test_linux_stat_starttime_parse(self):
        rest = ["S"] + [str(i) for i in range(1, 19)] + ["424242"]
        text = "1234 (qemu-system-aar) " + " ".join(rest) + " 0 0\n"
        self.assertEqual(procutil._parse_proc_stat_starttime(text), "424242")
        self.assertIsNone(procutil._parse_proc_stat_starttime("garbage"))

    def test_write_read_pid_record_keeps_pid_file_one_line(self):
        procutil.write_pid_record(str(self.pid_file), 123, ctime="win:99",
                                  image="qemu-system-aarch64.exe",
                                  started_at=12.5)
        self.assertEqual(self.pid_file.read_text(), "123")
        rec = procutil.read_pid_record(str(self.pid_file))
        self.assertEqual(rec.pid, 123)
        self.assertEqual(rec.ctime, "win:99")
        self.assertEqual(rec.image, "qemu-system-aarch64.exe")
        self.assertEqual(rec.started_at, 12.5)
        self.assertTrue(rec.meta_ok)
        meta = json.loads((self.dir / "qemu.pid.meta").read_text(encoding="utf-8"))
        self.assertEqual(meta["pid"], 123)
        self.assertEqual(meta["ctime"], "win:99")
        self.assertIn("image", meta)
        self.assertIn("started_at", meta)

    def test_missing_or_corrupt_meta_falls_back_to_pid_and_logs(self):
        self.pid_file.write_text("123")
        self.alive.add(123)
        with mock.patch.object(procutil.log, "warning") as warn:
            self.assertEqual(procutil.own_qemu_pid(str(self.pid_file)), 123)
        self.assertTrue(warn.called)
        (self.dir / "qemu.pid.meta").write_text("{broken", encoding="utf-8")
        # T3.4 C：退化警告每个 (pid, 原因) 只记一次 —— 这里清掉去重表，
        # 相当于「下一次进程启动」，坏掉的 meta 仍要出一条。
        procutil._WARNED_META.clear()
        procutil._WARNED_PID_MATCH.clear()
        with mock.patch.object(procutil.log, "warning") as warn:
            self.assertEqual(procutil.own_qemu_pid(str(self.pid_file)), 123)
        self.assertTrue(warn.called)
        meta_msgs = [str(c.args[1]) for c in warn.call_args_list
                     if len(c.args) > 1]
        self.assertTrue(any("qemu.pid.meta" in m for m in meta_msgs), meta_msgs)

    def test_pid_matches_creation_time(self):
        rec = procutil.PidRecord(123, "win:1")
        self.alive.add(123)
        self.ctimes[123] = "win:1"
        self.assertTrue(procutil.pid_matches(rec))
        self.ctimes[123] = "win:2"
        self.assertFalse(procutil.pid_matches(rec))

    def test_c1_missing_ctime_warning_once_per_pid(self):
        """T3.4 C：同 (pid, 原因) 只记一条；pid 变了再记。"""
        rec = procutil.PidRecord(321, None)
        self.alive.add(321)
        with mock.patch.object(procutil.log, "warning") as warn:
            for _ in range(100):
                self.assertTrue(procutil.pid_matches(rec))
        self.assertEqual(warn.call_count, 1)
        other = procutil.PidRecord(322, None)
        self.alive.add(322)
        with mock.patch.object(procutil.log, "warning") as warn:
            self.assertTrue(procutil.pid_matches(other))
        self.assertEqual(warn.call_count, 1)
        self.assertIn(322, warn.call_args.args)

    def test_c2_unreadable_ctime_warning_once_per_pid(self):
        rec = procutil.PidRecord(333, "win:9")
        self.alive.add(333)                      # 但 self.ctimes 里没有 → 取不到
        with mock.patch.object(procutil.log, "warning") as warn:
            for _ in range(100):
                self.assertTrue(procutil.pid_matches(rec))
        self.assertEqual(warn.call_count, 1)

    def test_own_qemu_pid_does_not_use_ports(self):
        self.addCleanup(procutil.set_process_table,
                        lambda: [(555, "qemu-system-aarch64.exe")])
        with mock.patch.object(procutil, "listeners",
                               side_effect=AssertionError("must not use ports")):
            self.assertIsNone(procutil.own_qemu_pid(str(self.pid_file)))

    def test_list_processes_and_foreign_qemus(self):
        table = lambda: [(100, "qemu-system-aarch64.exe"),
                         (200, "python.exe"),
                         (300, "qemu-system-aarch64")]
        procutil.set_process_table(table)
        self.record(self.pid_file, 100, "win:1")
        with mock.patch.object(procutil, "process_image",
                               side_effect=lambda pid: (
                                   "qemu-system-aarch64.exe",
                                   f"C:/q/{pid}.exe")):
            foreign = procutil.foreign_qemus(str(self.pid_file))
        self.assertEqual([f.pid for f in foreign], [300])
        self.assertEqual(foreign[0].path, "C:/q/300.exe")
        self.assertEqual([p.pid for p in procutil.list_processes(
            "qemu-system-aarch64")], [100, 300])

    def test_process_image_returns_name_and_path(self):
        with mock.patch.object(procutil.os, "name", "nt"), \
                mock.patch.object(procutil, "_win_process_path",
                                  return_value=r"C:\Q\qemu-system-aarch64.exe"):
            image, path = procutil.process_image(999)
        self.assertEqual(image, "qemu-system-aarch64.exe")
        self.assertEqual(path, r"C:\Q\qemu-system-aarch64.exe")


class TestVmRunningAndStatus(_Base):
    def test_vm_running_only_verified_pid_no_netstat(self):
        self.record(self.pid_file, 100, "win:1")
        with mock.patch.object(D.subprocess, "run",
                               side_effect=AssertionError("no subprocess")), \
                mock.patch.object(procutil.subprocess, "run",
                                  side_effect=AssertionError("no subprocess")), \
                mock.patch.object(procutil, "listeners",
                                  side_effect=AssertionError("no ports")):
            self.assertTrue(D.vm_running())
        self.ctimes[100] = "win:2"
        with mock.patch.object(D, "qemu_pids",
                               side_effect=AssertionError("不得按进程名枚举")):
            self.assertFalse(D.vm_running())

    def test_vm_running_is_fast(self):
        ctime = self.real_process_ctime(os.getpid())
        if ctime is None:
            self.skipTest("no process ctime on this host")
        procutil.write_pid_record(str(self.pid_file), os.getpid(),
                                  ctime=ctime, image="python.exe",
                                  started_at=1.0)
        samples = []
        for _ in range(30):
            t0 = time.perf_counter()
            D.vm_running()
            samples.append((time.perf_counter() - t0) * 1000)
        samples.sort()
        median = samples[len(samples) // 2]
        self.assertLess(median, 5.0, f"vm_running median {median:.3f} ms")

    def test_status_lists_foreign_and_unrecorded(self):
        procutil.set_process_table(
            lambda: [(555, "qemu-system-aarch64.exe")])
        with mock.patch.object(D, "port_open", return_value=False), \
                mock.patch.object(D, "find_adb", return_value=None), \
                mock.patch.object(procutil, "process_image",
                                  return_value=("qemu-system-aarch64.exe",
                                                r"C:\d\qemu-system-aarch64.exe")), \
                mock.patch.object(procutil, "listeners",
                                  return_value={2222: [procutil.PortOwner(
                                      555, r"C:\d\qemu-system-aarch64.exe")],
                                      4444: [], 4445: [], 4446: [], 4447: [],
                                      10348: [], 15037: []}):
            rc, out = self.call(D.cmd_status, _ns())
        self.assertEqual(rc, 0)
        self.assertIn("VM:      stopped", out)
        self.assertIn("foreign: pid 555", out)
        self.assertIn("qemu-system-aarch64.exe", out)
        self.assertIn("占用本项目端口但未被记录", out)

    def test_read_pid_unchanged_old_format(self):
        self.pid_file.write_text("123")
        self.assertEqual(D.read_pid(), 123)
        self.pid_file.write_text("123\nctime win:1\n")
        self.assertIsNone(D.read_pid(), "read_pid 保持旧行为：整文件 int()")


class TestDown(_Base):
    def _foreign(self):
        procutil.set_process_table(
            lambda: [(555, "qemu-system-aarch64.exe")])
        return [procutil.ProcInfo(555, "qemu-system-aarch64.exe",
                                  r"C:\d\qemu-system-aarch64.exe")]

    def test_d1_only_foreign_down_does_nothing(self):
        self._foreign()
        with mock.patch.object(D, "kill_pid") as kill, \
                mock.patch.object(D, "_stop_helpers") as helpers, \
                mock.patch.object(D, "guest_run") as grun, \
                mock.patch.object(procutil, "listeners") as listen:
            rc, out = self.call(D.cmd_down, _ns())
        self.assertEqual(rc, 0)
        self.assertIn("VM is not running", out)
        self.assertIn("555", out)
        kill.assert_not_called()
        helpers.assert_not_called()
        grun.assert_not_called()
        listen.assert_not_called()

    def test_d2_own_plus_foreign_kills_only_own(self):
        self._foreign()
        self.record(self.pid_file, 100, "win:1")
        snap = {2222: [procutil.PortOwner(100, "qemu-system-aarch64.exe")]}
        with mock.patch.object(procutil, "listeners",
                               side_effect=lambda ports: {p: snap.get(p, []) for p in ports}), \
                mock.patch.object(D.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, b"", b"")), \
                mock.patch.object(D.time, "sleep", return_value=None), \
                mock.patch.object(D, "kill_pid") as kill:
            rc, out = self.call(D.cmd_down, _ns())
        self.assertEqual(rc, 0)
        kill.assert_called_once_with(100, force=True)
        self.assertIn("VM stopped", out)

    def test_d3_foreign_owns_ssh_skips_ssh_poweroff(self):
        self.record(self.pid_file, 100, "win:1")
        snap = {2222: [procutil.PortOwner(555, "other-qemu.exe")],
                4444: [procutil.PortOwner(100, "qemu-system-aarch64.exe")],
                4445: [procutil.PortOwner(100, "qemu-system-aarch64.exe")]}
        with mock.patch.object(procutil, "listeners",
                               side_effect=lambda ports: {
                                   p: snap.get(p, []) for p in ports}), \
                mock.patch.object(D.subprocess, "run") as run, \
                mock.patch.object(D, "guest_run", return_value=(0, "")) as grun, \
                mock.patch.object(D.time, "sleep", return_value=None), \
                mock.patch.object(D, "kill_pid") as kill:
            rc, out = self.call(D.cmd_down, _ns())
        self.assertEqual(rc, 0)
        run.assert_not_called()
        self.assertTrue(any("SSH" in str(c) for c in
                            [out]), out)
        self.assertIn("555", out)
        grun.assert_called_once_with("poweroff", timeout=8, force_serial=True)
        kill.assert_called_once_with(100, force=True)

    def test_d4_missing_pid_file_not_own_down_no_kill_and_pid_yes(self):
        self._foreign()
        with mock.patch.object(procutil, "listeners",
                               return_value={2222: [procutil.PortOwner(555, "q.exe")]}), \
                mock.patch.object(D, "kill_pid") as kill, \
                mock.patch.object(D, "_stop_helpers") as helpers, \
                mock.patch.object(D, "guest_run") as grun:
            rc, out = self.call(D.cmd_down, _ns())
        self.assertEqual(rc, 0)
        self.assertIn("VM is not running", out)
        kill.assert_not_called()
        helpers.assert_not_called()
        grun.assert_not_called()
        with mock.patch.object(procutil, "process_image",
                               return_value=("qemu-system-aarch64.exe",
                                             r"C:\d\qemu-system-aarch64.exe")), \
                mock.patch.object(D, "kill_pid") as kill:
            rc, out = self.call(D.cmd_down, _ns(pid=555, yes=False))
        self.assertNotEqual(rc, 0)
        self.assertIn("qemu-system-aarch64.exe", out)
        kill.assert_not_called()
        with mock.patch.object(procutil, "process_image",
                               return_value=("qemu-system-aarch64.exe",
                                             r"C:\d\qemu-system-aarch64.exe")), \
                mock.patch.object(D, "kill_pid") as kill:
            rc, out = self.call(D.cmd_down, _ns(pid=555, yes=True))
        self.assertEqual(rc, 0)
        kill.assert_called_once_with(555, force=True)

    def test_d5_pid_reuse_all_five_pid_files(self):
        files = [("qemu", self.pid_file, None),
                 ("console", self.console_file, D.stop_console),
                 ("vmgui", self.vmgui_file, D.stop_vmgui),
                 ("bt", self.bt_file, D.stop_bt_emu),
                 ("pointer", self.pointer_file, D.stop_pointer)]
        for label, path, stopper in files:
            with self.subTest(label=label):
                procutil.write_pid_record(str(path), 700, ctime="old",
                                          image="x", started_at=1.0)
                (Path(str(path) + ".meta")).write_text(
                    json.dumps({"pid": 700, "ctime": "old", "image": "x",
                                "started_at": 1.0}), encoding="utf-8")
                self.alive.add(700)
                self.ctimes[700] = "new"
                with mock.patch.object(D, "kill_pid") as kill, \
                        mock.patch.object(D, "_stop_helpers"):
                    if stopper is None:
                        rc, out = self.call(D.cmd_down, _ns())
                        self.assertEqual(rc, 0)
                    else:
                        rc, out = self.call(stopper)
                        self.assertIsNone(rc)
                kill.assert_not_called()
                self.assertFalse(path.exists(), f"{label} pid 未清理")
                self.assertFalse(Path(str(path) + ".meta").exists(),
                                 f"{label} meta 未清理")
                self.assertIn("创建时间不符", out)

    def test_d6_pid_option_image_check_and_no_yes(self):
        with mock.patch.object(procutil, "process_image",
                               return_value=("python.exe",
                                             r"C:\Python\python.exe")), \
                mock.patch.object(D, "kill_pid") as kill:
            rc, out = self.call(D.cmd_down, _ns(pid=321, yes=True))
        self.assertNotEqual(rc, 0)
        self.assertIn("拒绝", out)
        kill.assert_not_called()
        with mock.patch.object(procutil, "process_image",
                               return_value=("qemu-system-aarch64.exe",
                                             r"C:\q\qemu-system-aarch64.exe")), \
                mock.patch.object(D, "kill_pid") as kill:
            rc, out = self.call(D.cmd_down, _ns(pid=321, yes=False))
        self.assertNotEqual(rc, 0)
        self.assertIn(r"C:\q\qemu-system-aarch64.exe", out)
        kill.assert_not_called()

    def test_d11_single_project_regression_three_scenarios(self):
        # 1) 客机响应 poweroff
        self.record(self.pid_file, 100, "win:1")

        def ssh_ok(argv, **kw):
            self.alive.discard(100)
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        snap = {2222: [procutil.PortOwner(100, "qemu-system-aarch64.exe")],
                4444: [procutil.PortOwner(100, "qemu-system-aarch64.exe")]}
        with mock.patch.object(procutil, "listeners",
                               side_effect=lambda ports: {p: snap.get(p, []) for p in ports}), \
                mock.patch.object(D.subprocess, "run", side_effect=ssh_ok), \
                mock.patch.object(D, "_stop_helpers"), \
                mock.patch.object(D, "kill_pid") as kill:
            rc, out = self.call(D.cmd_down, _ns())
        self.assertEqual(rc, 0)
        self.assertEqual(out, "asking the guest to power off ...\nVM stopped\n")
        kill.assert_not_called()

        # 2) 客机不响应 → 强杀
        self.record(self.pid_file, 101, "win:2")

        def ssh_silent(argv, **kw):
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        snap2 = {2222: [procutil.PortOwner(101, "qemu-system-aarch64.exe")],
                 4444: [procutil.PortOwner(101, "qemu-system-aarch64.exe")]}
        with mock.patch.object(procutil, "listeners",
                               side_effect=lambda ports: {p: snap2.get(p, []) for p in ports}), \
                mock.patch.object(D.subprocess, "run", side_effect=ssh_silent), \
                mock.patch.object(D.time, "sleep", return_value=None), \
                mock.patch.object(D, "_stop_helpers"), \
                mock.patch.object(D, "kill_pid") as kill:
            rc, out = self.call(D.cmd_down, _ns())
        self.assertEqual(rc, 0)
        self.assertEqual(out, "asking the guest to power off ...\n"
                              "guest did not stop; killing qemu\nVM stopped\n")
        kill.assert_called_once_with(101, force=True)

        # 3) 本来就没运行
        self.pid_file.unlink(missing_ok=True)
        Path(str(self.pid_file) + ".meta").unlink(missing_ok=True)
        self.alive.clear()
        procutil.set_process_table(lambda: [])
        with mock.patch.object(D, "_stop_helpers") as helpers:
            rc, out = self.call(D.cmd_down, _ns())
        self.assertEqual(rc, 0)
        self.assertEqual(out, "VM is not running\n")
        helpers.assert_called_once()


class TestEndpointGate(_Base):
    def test_d8_own_foreign_owner_raises_unknown_passes(self):
        self.record(self.pid_file, 100, "win:1")
        with mock.patch.object(procutil, "listeners",
                               return_value={2222: [procutil.PortOwner(
                                   555, "python.exe")]}):
            with self.assertRaises(D.ForeignEndpoint) as cm:
                D.guest_endpoint_check("ssh")
        msg = str(cm.exception)
        for token in ("2222", "555", "python.exe"):
            self.assertIn(token, msg)
        D._ENDPOINT_CACHE.clear()
        with mock.patch.object(procutil, "listeners",
                               return_value={2222: [procutil.PortOwner(
                                   100, "qemu-system-aarch64.exe")]}):
            D.guest_endpoint_check("ssh")
        D._ENDPOINT_CACHE.clear()
        with mock.patch.object(procutil, "listeners", return_value=None), \
                mock.patch.object(D.log, "warning") as warn:
            D.guest_endpoint_check("ssh")
        self.assertTrue(warn.called)

    def test_d8_no_record_no_listener_passes_and_is_checked(self):
        """T3.4 A：没有记录时也要看监听表（旧行为是不看，直接放行）。"""
        with mock.patch.object(procutil, "listeners",
                               return_value={2222: []}) as listen, \
                mock.patch.object(D.log, "warning") as warn:
            D.guest_endpoint_check("ssh")
        listen.assert_called_once()
        self.assertFalse(warn.called)

    def test_d8_cache_3_seconds(self):
        self.record(self.pid_file, 100, "win:1")
        snap = {2222: [procutil.PortOwner(100, "qemu-system-aarch64.exe")]}
        with mock.patch.object(procutil, "listeners",
                               return_value=snap) as listen, \
                mock.patch.object(D.time, "monotonic",
                                  side_effect=[0.0, 1.0, 4.0]):
            D.guest_endpoint_check("ssh")
            D.guest_endpoint_check("ssh")
            D.guest_endpoint_check("ssh")
        self.assertEqual(listen.call_count, 2)

    def test_d8_push_get_shell_raise_foreign(self):
        self.record(self.pid_file, 100, "win:1")
        snap = {2222: [procutil.PortOwner(555, "python.exe")]}
        local = self.dir / "a.txt"
        local.write_text("x", encoding="utf-8")
        with mock.patch.object(procutil, "listeners", return_value=snap):
            with self.assertRaises(D.ForeignEndpoint):
                D.push_file(str(local), "/tmp/a.txt")
            with self.assertRaises(D.ForeignEndpoint):
                D.get_file("/tmp/a.txt", str(self.dir / "b.txt"))
            with self.assertRaises(D.ForeignEndpoint):
                D.cmd_shell(None)

    def test_d8_bwrap_and_miniapp_do_not_trigger_gate(self):
        import ast
        src = (SCRIPTS / "bwrap_launch.py").read_text(encoding="utf-8")
        names = {n.func.id for n in ast.walk(ast.parse(src))
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        for bad in ("guest_run", "push_file", "get_file", "cmd_shell",
                    "guest_endpoint_check"):
            self.assertNotIn(bad, names)
        src_dp = (SCRIPTS / "dpctl.py").read_text(encoding="utf-8")
        tree = ast.parse(src_dp)
        fn = next(n for n in tree.body
                  if isinstance(n, ast.FunctionDef) and n.name == "cmd_up_miniapp")
        names2 = {n.func.id for n in ast.walk(fn)
                  if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        for bad in ("guest_run", "push_file", "get_file", "cmd_shell",
                    "guest_endpoint_check"):
            self.assertNotIn(bad, names2)
        with mock.patch.object(D, "guest_endpoint_check",
                               side_effect=AssertionError("gate called")) as gate, \
                mock.patch.object(D, "cmd_up_miniapp", return_value=0), \
                mock.patch.object(D.packlib, "pick_pack") as pick, \
                mock.patch("bwrap_launch.launch", return_value=0):
            pick.return_value = mock.MagicMock()
            self.assertEqual(D.cmd_up(_up_args(mode="miniapp")), 0)
            self.assertEqual(D.cmd_up(_up_args(mode="bwrap")), 0)
        gate.assert_not_called()


class TestEndpointGateNoRecord(_Base):
    """T3.4 A：本项目没有记录的 QEMU 时，端口上有监听者就拒绝（旧规则是放行）。"""

    def _listeners(self, port, pid=555, program="python.exe"):
        return mock.patch.object(
            procutil, "listeners",
            return_value={int(port): [procutil.PortOwner(int(pid), program)]})

    def test_a1_four_entrypoints_raise_and_never_connect(self):
        local = self.dir / "a.txt"
        local.write_text("x", encoding="utf-8")
        with self._listeners(D.SSH_PORT), \
                mock.patch.object(D.subprocess, "run",
                                  side_effect=AssertionError("不得发起任何连接")):
            for fn, argv in ((D.push_file, (str(local), "/tmp/a.txt")),
                             (D.get_file, ("/tmp/a.txt", str(self.dir / "b.txt"))),
                             (D.guest_run, ("echo hi",)),
                             (D.cmd_shell, (None,))):
                with self.subTest(fn=fn.__name__):
                    with self.assertRaises(D.ForeignEndpoint) as cm:
                        fn(*argv)
                    msg = str(cm.exception)
                    for token in ("2222", "555", "python.exe",
                                  "本项目没有记录的虚拟机"):
                        self.assertIn(token, msg)

    def test_a2_no_record_and_no_listener_passes(self):
        fake = subprocess.CompletedProcess([], 0, b"hi\n", b"")
        with mock.patch.object(procutil, "listeners",
                               return_value={D.SSH_PORT: []}), \
                mock.patch.object(D.subprocess, "run", return_value=fake) as run:
            rc, out = D.guest_run("echo hi")
        self.assertEqual((rc, out), (0, "hi\n"))
        self.assertEqual(run.call_count, 1)

    def test_a3_env_override_allows_and_warns_every_call(self):
        fake = subprocess.CompletedProcess([], 0, b"hi\n", b"")
        err = io.StringIO()
        with self._listeners(D.SSH_PORT), \
                mock.patch.object(D.subprocess, "run", return_value=fake) as run, \
                mock.patch.dict(os.environ, {D.ALLOW_FOREIGN_ENV: "1"}):
            with redirect_stderr(err):
                D.guest_run("echo hi")
            D._ENDPOINT_CACHE.clear()
            with redirect_stderr(err):
                D.guest_run("echo hi")
        self.assertEqual(run.call_count, 2)
        lines = [ln for ln in err.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 2, err.getvalue())
        for line in lines:
            self.assertIn("2222", line)
            self.assertIn("555", line)

    def test_a4_env_override_needs_value_1(self):
        with self._listeners(D.SSH_PORT), \
                mock.patch.dict(os.environ, {D.ALLOW_FOREIGN_ENV: "yes"}):
            with self.assertRaises(D.ForeignEndpoint):
                D.guest_run("echo hi")

    def test_a5_serial_endpoint_also_rejected(self):
        with self._listeners(D.SERIAL_PORT, pid=777), \
                mock.patch.object(D.subprocess, "run",
                                  side_effect=AssertionError("不得连接串口")):
            with self.assertRaises(D.ForeignEndpoint) as cm:
                D.guest_run("echo hi", force_serial=True)
        self.assertIn("4444", str(cm.exception))
        self.assertIn("777", str(cm.exception))

    def test_a6_unknown_owner_still_passes_and_logs(self):
        with mock.patch.object(procutil, "listeners", return_value=None), \
                mock.patch.object(D.log, "warning") as warn, \
                mock.patch.object(D.subprocess, "run",
                                  return_value=subprocess.CompletedProcess(
                                      [], 0, b"", b"")):
            D.guest_run("echo hi")
        self.assertTrue(warn.called)


class TestUpPreflight(_Base):
    def test_d9_conflict_blocks_and_own_prompts_down(self):
        with mock.patch.object(procutil, "listeners",
                               return_value={2222: [procutil.PortOwner(
                                   9999, "python.exe")]}), \
                mock.patch.object(D, "own_qemu_pid", return_value=None), \
                mock.patch.object(D.subprocess, "Popen") as popen:
            rc, out = self.call(D.cmd_up, _up_args())
        self.assertNotEqual(rc, 0)
        self.assertIn("2222", out)
        self.assertIn("9999", out)
        self.assertIn("python.exe", out)
        popen.assert_not_called()
        self.record(self.pid_file, 4242, "win:1")
        with mock.patch.object(procutil, "listeners",
                               return_value={2222: [procutil.PortOwner(
                                   4242, "qemu-system-aarch64.exe")]}), \
                mock.patch.object(D.subprocess, "Popen") as popen:
            rc, out = self.call(D.cmd_up, _up_args())
        self.assertNotEqual(rc, 0)
        self.assertIn("down", out)
        popen.assert_not_called()

    def test_d9_no_conflict_passes_preflight(self):
        with mock.patch.object(procutil, "listeners",
                               return_value={p: [] for p in (
                                   2222, 4444, 4445, 4446, 4447, 10348, 15037)}), \
                mock.patch.object(D, "own_qemu_pid", return_value=None), \
                mock.patch.object(D.packlib, "pick_pack",
                                  side_effect=D.PackError("stop-after-preflight")), \
                mock.patch.object(D.subprocess, "Popen") as popen:
            rc, out = self.call(D.cmd_up, _up_args())
        self.assertEqual(rc, 2)
        self.assertIn("stop-after-preflight", out)
        popen.assert_not_called()

    def test_d9_preflight_checks_all_seven_ports_once(self):
        with mock.patch.object(procutil, "listeners",
                               return_value={p: [] for p in (
                                   2222, 4444, 4445, 4446, 4447, 10348, 15037)}) as listen, \
                mock.patch.object(D, "own_qemu_pid", return_value=None):
            ok, msg = D._preflight_project_ports()
        self.assertTrue(ok)
        listen.assert_called_once()
        self.assertEqual(sorted(listen.call_args.args[0]),
                         sorted([2222, 4444, 4445, 4446, 4447, 10348, 15037]))

    # ---- T3.4 B：预检端口由「将要绑定的参数」决定 ------------------------- #

    def test_b1_ports_for_display_none_excludes_vnc(self):
        ports = sorted(p for _label, p in D.project_ports_for(_up_args(display="none")))
        self.assertEqual(ports, sorted([2222, 4444, 4445, 4446, 4447, 15037]))

    def test_b2_ports_table_by_mode(self):
        table = {
            "none": [2222, 4444, 4445, 4446, 4447, 15037],
            "vnc": [2222, 4444, 4445, 4446, 4447, 15037, 10348],
            "gtk": [2222, 4444, 4445, 4446, 4447, 15037],
            "vmgui": [2222, 4444, 4445, 4446, 4447, 15037],
        }
        for display, want in table.items():
            with self.subTest(display=display):
                got = sorted(p for _l, p in D.project_ports_for(_up_args(display=display)))
                self.assertEqual(got, sorted(want))
        # 影响端口与否的其它选项：--no-audio / --fast / --headless / --rescue
        for kw, want_vnc in (
                (dict(display="none", audio=False), False),
                (dict(display="none", fast=True), False),
                (dict(display="vnc", headless=True), False),
                (dict(display="vnc", rescue=True), False),
                (dict(display="vnc", audio=False), True),
        ):
            with self.subTest(**kw):
                got = sorted(p for _l, p in D.project_ports_for(_up_args(**kw)))
                self.assertEqual(10348 in got, want_vnc)

    def test_b3_occupied_vnc_does_not_block_display_none(self):
        with mock.patch.object(procutil, "listeners",
                               return_value={10348: [procutil.PortOwner(
                                   9999, "python.exe")]}) as listen, \
                mock.patch.object(D, "own_qemu_pid", return_value=None), \
                mock.patch.object(D.packlib, "pick_pack",
                                  side_effect=D.PackError("stop-after-preflight")), \
                mock.patch.object(D.subprocess, "Popen") as popen:
            rc, out = self.call(D.cmd_up, _up_args(display="none"))
        self.assertEqual(rc, 2, out)
        self.assertIn("stop-after-preflight", out)
        popen.assert_not_called()
        self.assertNotIn(10348, list(listen.call_args.args[0]))

    def test_b4_occupied_vnc_blocks_display_vnc(self):
        with mock.patch.object(procutil, "listeners",
                               return_value={10348: [procutil.PortOwner(
                                   9999, "python.exe")]}), \
                mock.patch.object(D, "own_qemu_pid", return_value=None), \
                mock.patch.object(D.subprocess, "Popen") as popen:
            rc, out = self.call(D.cmd_up, _up_args(display="vnc"))
        self.assertNotEqual(rc, 0)
        self.assertIn("10348", out)
        self.assertIn("9999", out)
        popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
