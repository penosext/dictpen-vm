"""整机开发入口只用临时目录和模拟的命令行，不连接 QEMU。"""
import json
from pathlib import Path
import tempfile
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QDialog, QMessageBox

from vmgui.console import harness
from vmgui.console.miniapp_dialog import DevInputs, MiniAppDialog, snapshot_ready
from vmgui.core import rules as R
from vmgui.tests.window_base import FRAME, WindowTestBase

READY = {"ready": True, "amr_ready": True}


class DevDialogTests(WindowTestBase):
    def setUp(self):
        super().setUp()
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.path = Path(td.name)
        self.win = self.make_window(running=False)
        self.addCleanup(self.win.close)

    def form(self, status=None, inputs=DevInputs()):
        with patch.object(harness, "fast_status", return_value=status or READY):
            dialog = MiniAppDialog(self.win, "p5", inputs)
        self.addCleanup(dialog.close)
        self.guard.allow(dialog)
        return dialog

    def test_modes_and_paths(self):
        data = DevInputs(source=True, project="src space", sdk="sdk space", watch=False)
        self.assertEqual(data.options(), ["--project", "src space", "--sdk", "sdk space", "--until-eof"])
        self.assertEqual(DevInputs(amr="a", watch=False).options(), ["--amr", "a"])
        self.assertEqual(DevInputs(amr="b").options(), ["--amr", "b", "--watch-amr", "--until-eof"])

    def test_old_snapshot_needs_confirmation_and_touch(self):
        self.assertTrue(snapshot_ready("a7pro", READY))
        self.assertFalse(snapshot_ready("a7pro", {"ready": True}))
        for pack in ("s6pro", "x7"):
            self.assertFalse(snapshot_ready(pack, READY))
            self.assertTrue(snapshot_ready(pack, dict(READY, amr_touch=True)))
        dialog = self.form({"ready": True})
        dialog.amr.setText("x.amr")
        self.assertFalse(dialog.run.isEnabled())
        record = Mock()
        dialog.prepare.connect(record)
        saved = self.path / "fast.qcow2"
        saved.write_bytes(b"old")
        with patch.object(harness.DPCTL, "fast_state_for", return_value=str(saved)), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel) as ask:
            dialog.prepare_btn.click()
            self.assertEqual(ask.call_args.args[-1], QMessageBox.Cancel)
            record.assert_not_called()
            ask.return_value = QMessageBox.Yes
            dialog.prepare_btn.click()
            record.assert_called_once_with(True)
        self.assertEqual(saved.read_bytes(), b"old")

    def test_first_save_no_replace_and_guest_display_is_suspended(self):
        dialog = self.form({"ready": False})
        self.win._dev_dialog = dialog
        dialog.prepare.connect(self.win._prepare_developer)
        self.win.session.backend = Mock()
        with patch.object(harness.DPCTL, "fast_state_for", return_value=self.path / "missing"), \
                patch.object(self.win.session, "stop") as stop, \
                patch.object(self.win.session, "start") as start, \
                patch("vmgui.console.window_developer.threading.Thread") as thread:
            dialog.prepare_btn.click()
            self.assertTrue(dialog.saving)
            self.assertTrue(self.win._busy)
            self.assertFalse(self.win.act_start.isEnabled())
            self.assertFalse(self.win.btn_pack.isEnabled())
            self.assertEqual(thread.call_args.kwargs["kwargs"], {"for_miniapp": True, "force": False})
            stop.assert_called_once()
            self.win._end_snapshot(1, "准备失败")
            start.assert_called_once()
            self.assertEqual(dialog.feedback.text(), "准备失败")
            self.assertFalse(dialog.saving)
        self.win.session.backend = None

    def test_missing_state_and_bad_amr(self):
        with patch.object(harness, "state_image", return_value=("", 0)):
            dialog = self.form({"ready": False})
            self.assertFalse(dialog.prepare_btn.isEnabled())
            self.assertIn("普通启动", dialog.hint.text())
        amr = self.path / "demo.amr"
        dialog = self.form(inputs=DevInputs(amr=str(amr)))
        dialog.run.click()
        self.assertNotEqual(dialog.result(), QDialog.Accepted)
        self.assertIn("非空", dialog.feedback.text())
        amr.write_bytes(b"archive")
        dialog.run.click()
        self.assertEqual(dialog.result(), QDialog.Accepted)

    def test_example_and_sdk(self):
        dialog = self.form()
        self.assertFalse(dialog.run.isEnabled())
        dialog.tabs.setCurrentIndex(1)
        dialog.example.click()
        self.assertTrue((Path(dialog.project.text()) / "src/app.js").is_file())
        dialog.sdk.setText(str(self.path))
        with patch("watch_source.shutil.which", return_value="node"):
            dialog.run.click()
            self.assertIn("aiot-vue-cli", dialog.feedback.text())
            data = {"name": "aiot-vue-cli", "version": "1.0.32"}
            (self.path / "package.json").write_text(json.dumps(data))
            dialog.run.click()
            self.assertEqual(dialog.result(), QDialog.Accepted)

    def test_toolbar_and_initial_frame_do_not_wait_for_next_probe(self):
        win = self.win
        self.assertTrue(win.act_develop.isEnabled())
        job = Mock(stopped=False, watching=True)
        win._dev_job = job
        win._dev_starting = True
        win._lock_start()
        win._decision = R.Decision(R.VIEW_VM_DOWN)
        with patch.object(win.session, "force_frame") as force:
            win._on_dev_line(job, "VM started (pid 42)")
            self.assertEqual(win._decision.view, R.VIEW_BOOTING)
            force.assert_called_once()
        win._on_frame(FRAME)
        self.assertIs(win.stack.currentWidget(), win.canvas)
        self.assertTrue(win._busy)
        win._on_dev_line(job, "miniapp_cli 已确认启动 appid=123")
        self.assertFalse(win._busy)
        self.assertEqual(win.act_develop.text(), "停止重载")
        self.assertFalse(win.act_start.isEnabled())
        win.act_develop.trigger()
        job.stop.assert_called_once()
        win._on_dev_exit(job, 0, "")
        self.assertIsNone(win._dev_job)

    def test_exit_does_not_unlock_unrelated_power_job(self):
        win = self.win
        job = Mock()
        win._dev_job = job
        win._busy = True
        win._on_dev_exit(Mock(), 0, "")
        self.assertIs(win._dev_job, job)
        win._on_dev_exit(job, 0, "")
        self.assertTrue(win._busy)

    def test_launch_failure_unlocks_and_reports(self):
        job = Mock()
        self.win._dev_job = job
        self.win._dev_starting = True
        self.win._lock_start()
        self.win._on_dev_exit(job, 1, "无开发快照")
        self.assertFalse(self.win._busy)
        self.assertTrue(self.win.btn_pack.isEnabled())
        self.assertIn("无开发快照", self.win.statusBar().currentMessage())

    def test_late_probe_after_close_does_not_emit_or_restart(self):
        win = self.win
        received = Mock()
        win.bridge.decision.connect(received)
        win._probe_busy = False
        with patch("vmgui.console.window.P.collect", side_effect=lambda _: win.close()):
            win._probe_worker()
        received.assert_not_called()
        self.assertFalse(win._probe_busy)
        with patch("vmgui.console.window.threading.Thread") as thread:
            win._kick_probe()
            thread.assert_not_called()
        win._on_decision(None)  # queued before closing
        self.assertFalse(win._probe_timer.isActive())

    def test_close_signals_monitor(self):
        job = Mock()
        self.win._dev_job = job
        self.win.close()
        job.stop.assert_called_once()
        self.win._dev_job = None
