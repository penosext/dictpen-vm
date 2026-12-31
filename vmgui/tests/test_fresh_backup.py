"""U2 C3：重建状态盘备份失败即中止（临时目录假盘，不碰真实状态盘）。"""
from __future__ import annotations

import collections
import os
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from vmgui.config import Config  # noqa: E402
from vmgui.console import harness  # noqa: E402
from vmgui.console import texts as T  # noqa: E402
from vmgui.console import window as W  # noqa: E402
from vmgui.core.session import Session  # noqa: E402
from vmgui.tests.window_base import RuntimeStubs  # noqa: E402

Usage = collections.namedtuple("Usage", "total used free")


class TestFreshBackup(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="u2-fresh-")
        self.src = os.path.join(self.td, "state-x6pro.img")
        self.data = b"original-state-" + b"x" * 4096
        with open(self.src, "wb") as f:
            f.write(self.data)
        self.calls = []
        self._saved_state = harness.state_image
        self._saved_start = harness.start_vm
        harness.state_image = lambda pack: (self.src, len(self.data))
        harness.start_vm = lambda pack, fresh=False, **kw: (
            self.calls.append((pack, fresh)) or (0, "up"))

        def restore():
            harness.state_image = self._saved_state
            harness.start_vm = self._saved_start
            shutil.rmtree(self.td, True)
        self.addCleanup(restore)

    def _read(self, path):
        with open(path, "rb") as f:
            return f.read()

    def test_no_space_aborts_without_touching_disk(self):
        free = len(self.data) + harness.BACKUP_MARGIN - 1
        with mock.patch.object(harness.shutil, "disk_usage",
                               return_value=Usage(1, 1, free)):
            ok, note, reason = harness.backup_state_image("x6pro")
        self.assertFalse(ok)
        self.assertIn("可用空间不足", reason)
        self.assertIn("需要", reason)
        self.assertIn("可用", reason)
        self.assertEqual(self._read(self.src), self.data)
        self.assertFalse(os.path.exists(self.src + ".bak"))
        self.assertFalse(os.path.exists(self.src + ".bak.tmp"))
        self.assertEqual(self.calls, [])

    def test_copy_failure_aborts_and_cleans_tmp(self):
        def bad_copy(src, dst):
            with open(dst, "wb") as f:
                f.write(b"partial")
            raise OSError("disk full")

        with mock.patch.object(harness.shutil, "disk_usage",
                               return_value=Usage(1, 1, 1 << 30)), \
                mock.patch.object(harness.shutil, "copyfile", bad_copy):
            ok, note, reason = harness.backup_state_image("x6pro")
        self.assertFalse(ok)
        self.assertIn("复制失败", reason)
        self.assertEqual(self._read(self.src), self.data)
        self.assertFalse(os.path.exists(self.src + ".bak.tmp"))
        self.assertFalse(os.path.exists(self.src + ".bak"))

    def test_success_atomically_overwrites_old_bak(self):
        bak = self.src + ".bak"
        with open(bak, "wb") as f:
            f.write(b"old")
        with mock.patch.object(harness.shutil, "disk_usage",
                               return_value=Usage(1, 1, 1 << 30)):
            ok, note, _reason = harness.backup_state_image("x6pro")
        self.assertTrue(ok)
        self.assertEqual(self._read(bak), self.data)
        self.assertFalse(os.path.exists(bak + ".tmp"))
        self.assertIn("已留档", note)

    def test_start_vm_fresh_aborts_on_backup_failure(self):
        with mock.patch.object(harness, "backup_state_image",
                               return_value=(False, "", "可用空间不足")):
            rc, note = harness.start_vm_fresh("x6pro")
        self.assertEqual(rc, 1)
        self.assertIn("可用空间不足", note)
        self.assertEqual(self.calls, [], "备份失败后不得执行 up --fresh")

    def test_start_vm_fresh_skip_backup_continues(self):
        with mock.patch.object(harness, "backup_state_image",
                               side_effect=AssertionError("不该备份")):
            rc, _note = harness.start_vm_fresh("x6pro", skip_backup=True)
        self.assertEqual(rc, 0)
        self.assertEqual(self.calls, [("x6pro", True)])

    def test_start_vm_fresh_without_state_disk_continues(self):
        with mock.patch.object(harness, "backup_state_image",
                               return_value=(True, "没有状态盘可留档", "")):
            rc, _note = harness.start_vm_fresh("x6pro")
        self.assertEqual(rc, 0)
        self.assertEqual(self.calls, [("x6pro", True)])

    def test_dialog_choices_and_keywords(self):
        self.assertEqual(W.FRESH_CONFIRM_CHOICES,
                         (T.DLG_FRESH_CONFIRM_BTN, T.DLG_CANCEL_BTN))
        self.assertEqual(T.DLG_FRESH_CONFIRM_BTN, "删除并重建")
        self.assertEqual(W.FRESH_ABORT_CHOICES,
                         (T.DLG_FRESH_SKIP_BACKUP_BTN, T.DLG_CANCEL_BTN))
        self.assertEqual(T.DLG_FRESH_ABORT_TITLE, "无法备份状态盘")
        body = T.dlg_fresh_abort_body("可用空间不足（需要 2.0 GiB，可用 1.0 GiB）")
        self.assertIn("原状态盘未改动", body)
        self.assertIn("可用空间不足", body)
        self.assertIn("不备份，继续", T.DLG_FRESH_SKIP_BACKUP_BTN)


class ImmediateThread:
    """把窗口里的后台线程改成同步执行，测试才能在调用返回后断言。"""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None,
                 name=None, **extra):
        self._target = target
        self._args = args
        self._kwargs = kwargs or {}

    def start(self):
        self._target(*self._args, **self._kwargs)


class TestFreshUiFlow(unittest.TestCase):
    """U2.1 E：确认框/中止框的可注入流程，不碰真实弹窗。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="u21-fresh-ui-")
        self.src = os.path.join(self.td, "state-x6pro.img")
        self.data = b"original-state-" + b"y" * 4096
        with open(self.src, "wb") as f:
            f.write(self.data)
        self.calls = []
        self.asks = []
        self.answer = T.DLG_FRESH_SKIP_BACKUP_BTN
        self._saved_state = harness.state_image
        self._saved_start = harness.start_vm_fresh
        harness.state_image = lambda pack: (self.src, len(self.data))
        harness.start_vm_fresh = lambda pack, skip_backup=False, *, vnc=False: (
            self.calls.append((pack, skip_backup, vnc)) or (0, "up"))

        cfg = Config.load(cli_overrides={
            "connection": {"uri": "tcp:127.0.0.1:9", "timeout_ms": 200,
                           "reconnect": {"enabled": False}},
            "display": {"frame_poll_ms": 200}}, profiles=[], user_path=os.devnull)
        self.win = W.ConsoleWindow(cfg, Session(cfg), "x6pro", autostart=False)
        self.win._probe_timer.stop()
        self.win._serial_timer.stop()
        self.win._rate_timer.stop()
        self.win._confirm_fresh = lambda *a: True
        self.win._ask_choice = self._ask
        self.win._kick_probe = lambda: None      # 不跑真实探针

        def restore():
            harness.state_image = self._saved_state
            harness.start_vm_fresh = self._saved_start
            self.win.close()
            self.win.deleteLater()
            shutil.rmtree(self.td, True)
        self.addCleanup(restore)

    def _ask(self, title, body, choices, default=1):
        self.asks.append((title, body, choices))
        return self.answer

    def _read(self):
        with open(self.src, "rb") as f:
            return f.read()

    def _run(self, free):
        with mock.patch.object(harness.shutil, "disk_usage",
                               return_value=Usage(1, 1, free)), \
                RuntimeStubs(thread=ImmediateThread):
            self.win._fresh_work("x6pro")

    def test_failure_skip_continues_once(self):
        self.answer = T.DLG_FRESH_SKIP_BACKUP_BTN
        self._run(0)
        self.assertEqual(len(self.asks), 1, "中止框只许弹一次")
        self.assertEqual(self.asks[0][0], T.DLG_FRESH_ABORT_TITLE)
        self.assertEqual(self.asks[0][2], W.FRESH_ABORT_CHOICES)
        self.assertEqual(self.calls, [("x6pro", True, False)])
        self.assertEqual(self._read(), self.data)
        self.assertFalse(os.path.exists(self.src + ".bak"))

    def test_failure_cancel_touches_nothing(self):
        self.answer = T.DLG_CANCEL_BTN
        self._run(0)
        self.assertEqual(len(self.asks), 1)
        self.assertEqual(self.calls, [])
        self.assertEqual(self._read(), self.data)
        self.assertFalse(os.path.exists(self.src + ".bak"))

    def test_success_does_not_open_abort_box(self):
        self._run(1 << 30)
        self.assertEqual(self.asks, [])
        self.assertEqual(self.calls, [("x6pro", True, False)])

    def test_vnc_selection_survives_backup(self):
        self.win.cfg.set_runtime("connection.kind", "vnc")
        self._run(1 << 30)
        self.assertEqual(self.calls, [("x6pro", True, True)])
        self.assertTrue(os.path.exists(self.src + ".bak"))

    def test_danger_card_lives_on_machine_page_and_keeps_enable_rule(self):
        """U4a 1.4：入口搬到配置页底部的「危险操作」卡片，启用规则不变。"""
        from vmgui.core import rules as R
        self.assertTrue(self.win.machine_page.isAncestorOf(self.win.btn_fresh),
                        "重建按钮必须挂在配置页上")
        self.assertEqual(T.MACHINE_DANGER_LABEL, "危险操作")
        self.assertIn("状态盘", T.MACHINE_DANGER_BODY)
        with mock.patch.object(harness, "fast_status",
                               lambda pack: {"ready": False, "pack": pack}):
            self.win._apply_decision(R.Decision(R.VIEW_VM_DOWN))
            self.assertTrue(self.win.btn_fresh.isEnabled(), "停机且有状态盘时应可用")
            self.win._apply_decision(R.Decision(R.VIEW_NONE))
            self.assertFalse(self.win.btn_fresh.isEnabled(), "运行时必须禁用")


if __name__ == "__main__":
    unittest.main()
