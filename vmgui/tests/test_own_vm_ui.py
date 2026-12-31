"""T3.3 阶段二 UI：外来 QEMU 状态栏 tooltip / 关机按钮不可用 / harness 委托。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from vmgui.config import Config  # noqa: E402
from vmgui.console import harness  # noqa: E402
from vmgui.console import texts as T  # noqa: E402
from vmgui.console import window_status as WS  # noqa: E402
from vmgui.core import rules as R  # noqa: E402
from vmgui.core.session import Session  # noqa: E402

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import procutil  # noqa: E402


def _si(**kw):
    base = dict(
        pack="p5", runtime="", pstate="fresh", vm_running=False,
        view=R.VIEW_VM_DOWN, has_frame=False, frame_w=0, frame_h=0,
        panel_w=0, panel_h=0, zoom="2×", uptime_token="未知",
        probe_ok="no-shell", probe_values={}, ui_starting=False,
        waited_text="", rate_text="", full_w=0, full_h=0, crop={},
        crop_valid=True, crop_reason="")
    base.update(kw)
    return WS.StatusInput(**base)


class TestForeignStatus(unittest.TestCase):
    def test_status_items_foreign_tooltip(self):
        items = WS.status_items(_si(
            foreign_qemu=((555, r"C:\q\qemu-system-aarch64.exe"),)))
        vm = next(i for i in items if i.kind == "vm")
        self.assertEqual(vm.text, T.STATUS_VM_STOPPED_STATE)
        self.assertEqual(vm.tooltip, T.status_foreign_qemu_tip(1, "555"))
        self.assertIn("关机不会影响它们", vm.tooltip)

    def test_status_items_no_foreign_keeps_empty_tooltip(self):
        items = WS.status_items(_si())
        vm = next(i for i in items if i.kind == "vm")
        self.assertEqual(vm.tooltip, "")


class TestHarnessDelegates(unittest.TestCase):
    def test_vm_running_own_and_foreign_delegate(self):
        with mock.patch.object(harness.DPCTL, "vm_running",
                               return_value=True):
            self.assertTrue(harness.vm_running())
        with mock.patch.object(harness.DPCTL, "vm_running",
                               return_value=False):
            self.assertFalse(harness.vm_running())
        info = [procutil.ProcInfo(555, "qemu-system-aarch64.exe", "q.exe")]
        with mock.patch.object(harness.procutil, "foreign_qemus",
                               return_value=info) as fq:
            self.assertEqual(harness.foreign_qemus(), info)
        fq.assert_called_once_with(harness.DPCTL.PID_FILE)
        with mock.patch.object(harness.procutil, "own_qemu_pid",
                               return_value=4242) as oq:
            self.assertEqual(harness.own_qemu_pid(), 4242)
        oq.assert_called_once_with(harness.DPCTL.PID_FILE)

    def test_preflight_uses_one_listeners_snapshot_for_all_ports(self):
        # T3.4 B：控制台默认 --display none，10348 不在「将要绑定」的清单里。
        snap = {p: [] for p in (2222, 4444, 4445, 4446, 4447, 15037)}
        with mock.patch.object(harness, "listeners", return_value=snap) as ls, \
                mock.patch.object(harness, "own_qemu_pid", return_value=None):
            ok, msg = harness.preflight_start()
        self.assertTrue(ok)
        self.assertEqual(msg, "")
        ls.assert_called_once()
        self.assertEqual(sorted(ls.call_args.args[0]),
                         sorted(snap.keys()))


class TestWindowForeignQemu(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_only_foreign_qemu_disables_power_buttons_and_adds_tooltip(self):
        from vmgui.console.window import ConsoleWindow
        from vmgui.console import window as W
        cfg = Config.load(cli_overrides={
            "connection": {"uri": "tcp:127.0.0.1:9", "timeout_ms": 200,
                           "reconnect": {"enabled": False}},
            "display": {"frame_poll_ms": 200}},
            profiles=[], user_path=os.devnull)
        win = ConsoleWindow(cfg, Session(cfg), "x6pro", autostart=False)
        win._probe_timer.stop()
        win._serial_timer.stop()
        win._rate_timer.stop()
        self.addCleanup(win.deleteLater)
        info = [procutil.ProcInfo(555, "qemu-system-aarch64.exe",
                                  r"C:\q\qemu-system-aarch64.exe")]
        dec = R.Decision(R.VIEW_VM_DOWN, (), {})
        with mock.patch.object(W.harness, "vm_running", return_value=False), \
                mock.patch.object(W.harness, "foreign_qemus",
                                  return_value=info):
            win._apply_decision(dec)
            win._render_status(dec)
        self.assertFalse(win.act_stop.isEnabled(), "只有外来 QEMU 时关机必须禁用")
        self.assertFalse(win.btn_cut.isEnabled(), "只有外来 QEMU 时断电必须禁用")
        self.assertFalse(win.act_restart.isEnabled())
        tip = win.lbl_status.toolTip()
        self.assertIn("不属于本项目的 QEMU", tip)
        self.assertIn("555", tip)
        self.assertIn("关机不会影响它们", tip)


if __name__ == "__main__":
    unittest.main()
