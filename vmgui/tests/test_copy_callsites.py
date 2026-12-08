"""U2.2 A：规范示例的调用处验证 —— 读真正到达 Qt 的字符串。"""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from vmgui.config import Config  # noqa: E402
from vmgui.console import harness as H  # noqa: E402
from vmgui.console import texts as T  # noqa: E402
from vmgui.console import window as W  # noqa: E402
from vmgui.core import probe as P  # noqa: E402
from vmgui.core import rules as R  # noqa: E402
from vmgui.core.session import Session  # noqa: E402
from vmgui.tests.test_units import _make_box  # noqa: E402


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._saved = {name: getattr(H, name) for name in
                       ("packs_state", "panel", "vm_running", "current_pack")}
        H.packs_state = lambda: "fresh"
        H.panel = lambda pack: (960, 480)
        H.vm_running = lambda: True
        H.current_pack = lambda: "p5"

    def tearDown(self):
        for name, fn in self._saved.items():
            setattr(H, name, fn)

    def _window(self, pack="p5"):
        cfg = Config.load(cli_overrides={
            "connection": {"uri": "tcp:127.0.0.1:9", "timeout_ms": 200,
                           "reconnect": {"enabled": False}},
            "display": {"frame_poll_ms": 200, "initial_zoom": 0.9}},
            profiles=[], user_path=os.devnull)
        win = W.ConsoleWindow(cfg, Session(cfg), pack, autostart=False)
        win._probe_timer.stop()
        win._serial_timer.stop()
        win._rate_timer.stop()
        self.addCleanup(win.deleteLater)
        return win

    def _empty(self, win, dec):
        """把空态真正送进 QLabel，再从 Qt 读回来。"""
        win.empty.set_content(win._empty_content(dec))
        return win.empty.title.text(), win.empty.body.text()

    def _status(self, win, dec=None):
        win.lbl_status.setText(win._status_text(dec or R.Decision()))
        return win.lbl_status.text()


class TestQmpOwner(Base):
    def test_owner_mapping(self):
        win = self._window()
        cases = [
            ("console pid 27592", "控制台（pid 27592）"),
            ("vmgui pid 41", "图形前端 vmgui（pid 41）"),
            ("some-other-client", "some-other-client"),
            (None, "未知"),
        ]
        for raw, want in cases:
            dec = R.Decision(R.VIEW_QMP_BUSY, (), {"owner": raw})
            title, body = self._empty(win, dec)
            self.assertEqual(title, T.EMPTY_TAKEOVER_TITLE)
            self.assertIn(f"当前持有者：{want}。", body)


class TestSwitchDialog(Base):
    def test_title_and_body_use_target_pack(self):
        win = self._window()
        Box = _make_box("cancel")
        with mock.patch.object(W, "QMessageBox", Box):
            win._confirm_switch_while_running("a6pro")
        box = Box.instances[-1]
        self.assertEqual(box.title, "切换到 a6pro？")
        first = box.informative.splitlines()[0]
        self.assertEqual(first, "将先关闭 p5，再把控制台切换至 a6pro；不会自动启动。")
        self.assertLess(first.index("p5"), first.index("a6pro"))


class TestFreshDialogs(Base):
    def test_confirm_and_abort_texts(self):
        win = self._window()
        td = tempfile.mkdtemp(prefix="u22-callsite-")
        self.addCleanup(__import__("shutil").rmtree, td, True)
        path = os.path.join(td, "state-p5.img")
        with open(path, "wb") as f:
            f.write(b"x")
        size = 2 * 1024 ** 3
        Box = _make_box("cancel")
        with mock.patch.object(H, "state_image", lambda pack: (path, size)), \
                mock.patch.object(W, "QMessageBox", Box):
            win._fresh_clicked()
        box = Box.instances[-1]
        self.assertEqual(box.title, T.DLG_FRESH_TITLE)
        self.assertEqual(box.text, "重建 p5 的状态盘？")
        self.assertIn("vm\\state-p5.img（2.0\u00a0GiB）",
                      box.informative.splitlines()[0])

        reason = "可用空间不足（需要 2.1\u00a0GiB，可用 1.0\u00a0GiB）"
        Box = _make_box("cancel")
        with mock.patch.object(W, "QMessageBox", Box):
            win._fresh_backup_failed(reason)
        box = Box.instances[-1]
        self.assertEqual(box.title, T.DLG_FRESH_ABORT_TITLE)
        self.assertIn(reason, box.text)
        self.assertIn("原状态盘未改动", box.text)
        self.assertEqual([b.text for b in box.buttons],
                         list(W.FRESH_ABORT_CHOICES))


class TestDialogUnits(Base):
    """U4a 0.3：对话框里的数 + 单位用不换行空格，且对话框有 480 逻辑像素最小宽度。"""

    def _path(self):
        td = tempfile.mkdtemp(prefix="u4a-dialog-")
        self.addCleanup(__import__("shutil").rmtree, td, True)
        path = os.path.join(td, "state-p5.img")
        with open(path, "wb") as f:
            f.write(b"x")
        return path

    def test_fresh_confirm_box_nbsp_and_min_width(self):
        win = self._window()
        path = self._path()
        Box = _make_box("cancel")
        with mock.patch.object(H, "state_image",
                               lambda pack: (path, 2 * 1024 ** 3)), \
                mock.patch.object(W, "QMessageBox", Box):
            win._fresh_clicked()
        box = Box.instances[-1]
        self.assertEqual(box.minimum_width, W.DIALOG_MIN_WIDTH)
        self.assertIn("（2.0\u00a0GiB）", box.informative)
        self.assertNotIn("（2.0 GiB）", box.informative)

    def test_backup_abort_box_nbsp_and_min_width(self):
        win = self._window()
        reason = "可用空间不足（需要 2.1\u00a0GiB，可用 1.0\u00a0GiB）"
        Box = _make_box("cancel")
        with mock.patch.object(W, "QMessageBox", Box):
            win._fresh_backup_failed(reason)
        box = Box.instances[-1]
        self.assertEqual(box.minimum_width, W.DIALOG_MIN_WIDTH)
        self.assertIn("2.1\u00a0GiB", box.text)
        self.assertIn("1.0\u00a0GiB", box.text)

    def test_real_message_box_keeps_nbsp(self):
        """真正塞进 Qt 的 QMessageBox 读回来仍是 NBSP（不是我们自己的变量）。"""
        from PySide6.QtWidgets import QMessageBox
        body = W.fresh_warning_text("p5", r"vm\state-p5.img", 2 * 1024 ** 3)
        box = QMessageBox()
        box.setMinimumWidth(W.DIALOG_MIN_WIDTH)
        box.setText(body)
        self.assertIn("2.0\u00a0GiB", box.text())
        self.assertEqual(box.minimumWidth(), 480)
        box.deleteLater()


class TestWaitText(Base):
    def test_seconds_to_minutes(self):
        win = self._window()
        cases = [(59, "界面启动中 · 已等 59\u00a0秒"),
                 (60, "界面启动中 · 已等 1\u00a0分 0\u00a0秒"),
                 (3601, "界面启动中 · 已等 60\u00a0分 1\u00a0秒")]
        for secs, want in cases:
            win._probe = P.Probe(values={"uptime": str(secs)}, channel="ssh")
            title, _body = self._empty(win, R.Decision(R.VIEW_BOOTING))
            self.assertEqual(title, want)


class TestTouchBadge(Base):
    def test_three_touch_states(self):
        win = self._window()
        p5 = P.Probe(values={
            "holder": "1068:ld-linux-aarch6",
            "readers": "ld-linux-aarch6 touchbridge.bin",
            "bridge": "down",
            "uptime": "100",
            "state": "20%",
        }, channel="ssh")
        win._probe = p5
        self.assertIn("触摸输入 已打开", self._status(win))

        win._probe = P.Probe(values={
            "holder": "",
            "readers": "ld-linux-aarch6 touchbridge.bin",
            "uptime": "100",
        }, channel="ssh")
        self.assertIn("触摸输入 未打开", self._status(win))

        win._probe = P.Probe(values={}, channel="ssh")
        self.assertIn("触摸输入 暂无数据", self._status(win))


class TestFrameLine(Base):
    def test_frame_and_declared_lines(self):
        win = self._window()
        win.canvas._guest_size = (960, 480)
        win.canvas._image = QImage(2, 2, QImage.Format_ARGB32)
        win.canvas._transform = None
        self.assertIn("画面 960×480 · 0.9×", self._status(win))

        win.canvas._image = None
        self.assertIn("画面 —（声明 960×480）", self._status(win))


if __name__ == "__main__":
    unittest.main()
