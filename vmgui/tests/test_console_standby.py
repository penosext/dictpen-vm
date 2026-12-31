"""整机待机与暂停画面是独立状态。窗口测试不访问本机 VM。"""
from unittest.mock import Mock, patch

from vmgui.console import harness
from vmgui.core import probe as P, rules as R
from vmgui.tests.window_base import FRAME, WindowTestBase


class StandbyWindow(WindowTestBase):
    def setUp(self):
        super().setUp()
        self.win = self.make_window(running=True)
        self.win._decision = R.Decision(R.VIEW_NONE)

    def enter(self, pid=42):
        sig = R.Signals(vm_running=True, frames_ok=True, standby_pid=pid)
        with patch.object(harness, "standby_pid", return_value=pid):
            self.win._on_decision((sig, P.Probe()))

    def test_standby_does_not_probe_ssh_and_suppresses_stale_frames(self):
        win = self.win
        with patch.object(harness, "standby_pid", return_value=42), \
                patch.object(harness, "probe_transport") as ssh, \
                patch.object(harness, "packs", return_value=win._packs):
            win._probe_worker()
            ssh.assert_not_called()
        self.assertTrue(win._standby)
        self.assertIn("待机", win.lbl_status.text())
        win._on_frame(FRAME)
        self.assertIs(win.stack.currentWidget(), win.empty)
        self.assertEqual(win.act_standby.text(), "唤醒整机")
        self.assertIn(win.act_standby, win.stop_menu.actions())
        self.assertTrue(win.act_standby.isEnabled())
        self.assertTrue(win.act_stop.isEnabled())
        for action in (win.act_start, win.act_develop, win.act_fast_save, win.act_fast,
                       win.btn_fresh, win.chk_pause, win.act_escape, win.act_terminal):
            self.assertFalse(action.isEnabled(), action.text())
        self.assertTrue(all(not a.isEnabled() for a in win._key_actions.values()))

    def test_manual_pause_is_preserved_after_resume(self):
        win = self.win
        win.chk_pause.setChecked(True)
        self.enter()
        with patch.object(win.session, "set_paused") as pause, \
                patch.object(win.session, "force_frame") as force:
            win._apply_decision(R.Decision(R.VIEW_NONE))
            pause.assert_called_once_with(True)
            force.assert_not_called()
        self.assertTrue(win.chk_pause.isChecked() and win.chk_pause.isEnabled())
        self.assertTrue(win.drawer.isEnabled() and win.act_terminal.isEnabled())
        self.assertFalse(win._standby)
        self.assertIs(win.stack.currentWidget(), win.canvas)

    def test_standby_page_button_wakes_from_a_reopened_console(self):
        win = self.make_window(running=False)
        with patch.object(harness, "standby_pid", return_value=592):
            win._on_decision((R.Signals(vm_running=True, standby_pid=592), P.Probe()))
        self.assertIs(win.stack.currentWidget(), win.empty)
        wake = win.empty.row_lay.itemAt(0).widget()
        self.assertEqual(wake.text(), "唤醒整机")
        self.assertTrue(wake.isEnabled())
        self.assertFalse(win.drawer.isEnabled())
        with patch.object(harness, "change_standby", return_value=(0, "ok")) as change, \
                patch.object(harness, "standby_pid", return_value=None), \
                patch("vmgui.console.window_actions.threading.Thread") as worker:
            wake.click()
            worker.call_args.kwargs["target"]()
            change.assert_called_once_with(592, resume=True)
        self.assertFalse(win._standby or win._busy)
        self.assertTrue(win.drawer.isEnabled())

    def test_wake_targets_the_displayed_pid_and_rejects_late_reply(self):
        win = self.win
        self.enter(456)
        with patch.object(harness, "change_standby", return_value=(0, "ok")) as change, \
                patch.object(harness, "standby_pid", return_value=None), \
                patch("vmgui.console.window_actions.threading.Thread") as worker:
            win.act_standby.trigger()
            self.assertTrue(win._busy)
            self.assertFalse(win.act_standby.isEnabled())
            worker.call_args.kwargs["target"]()
            change.assert_called_once_with(456, resume=True)
            self.assertFalse(win._standby or win._busy)
            win._on_decision((R.Signals(vm_running=True, standby_pid=456), P.Probe()))
            self.assertFalse(win._standby)

    def test_block_suspend_during_reload_but_allow_recovering_lost_reply(self):
        win = self.win
        win._dev_job = Mock(watching=True, stopped=False)
        win._apply_decision(win._decision)
        self.assertFalse(win.act_standby.isEnabled())
        win._dev_job = None
        win._apply_decision(win._decision)
        with patch.object(harness, "own_qemu_pid", return_value=89), \
                patch.object(harness, "change_standby", side_effect=OSError("超时")) as change, \
                patch.object(harness, "standby_pid", return_value=89), \
                patch("vmgui.console.window_actions.threading.Thread") as worker:
            win.act_standby.trigger()
            worker.call_args.kwargs["target"]()
            change.assert_called_once_with(89, resume=False)
        self.assertTrue(win._standby)
        self.assertFalse(win._busy)
        self.assertTrue(win.act_standby.isEnabled())

    def test_stale_marker_does_not_block_boot(self):
        decision = R.decide(R.Signals(vm_running=False, standby_pid=42, packs=self.win._packs))
        self.assertEqual(decision.view, R.VIEW_VM_DOWN)
