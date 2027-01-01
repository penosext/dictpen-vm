"""T3：终端面板、窗口集成、命令页取消/超时、快捷键与布局。"""
from __future__ import annotations

import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QVBoxLayout, QWidget  # noqa: E402

from vmgui.config import Config, SCHEMA  # noqa: E402
from vmgui.console import harness  # noqa: E402
from vmgui.console import texts as T  # noqa: E402
from vmgui.console import terminal_panel as TP  # noqa: E402
from vmgui.console import window as W  # noqa: E402
from vmgui.console.terminal_panel import TerminalPanel  # noqa: E402
from vmgui.tests.test_toolbar_overflow import CASES_REAL, ITEM_NAMES  # noqa: E402
from vmgui.tests.tiers import slow  # noqa: E402
from vmgui.tests.window_base import FixedWidths, WindowTestBase  # noqa: E402
from vmgui.term.errors import SessionError  # noqa: E402
from vmgui.term.session import FakeSession  # noqa: E402


class _Cfg:
    def __init__(self, auto_connect=True, timeout=60):
        self._values = {"terminal.auto_connect": auto_connect,
                        "terminal.command_timeout_s": timeout}

    def get(self, path, default=None):
        return self._values.get(path, default)


class FailingSession(FakeSession):
    def __init__(self, kind="not_running", message="raw detail"):
        super().__init__()
        self.kind = kind
        self.message = message

    def start(self, cols, rows):
        raise SessionError(self.kind, self.message)


class SlowAsyncSession(FakeSession):
    """3.6：start_async 的回调在后台线程延迟到达（用来撞窗口销毁）。"""

    def __init__(self, delay=0.15, on_ready=None, on_error=None):
        super().__init__()
        self.delay = delay
        self.threads = []
        self._on_ready = on_ready
        self._on_error = on_error

    def start_async(self, cols, rows, on_ready=None, on_error=None):
        def run():
            time.sleep(self.delay)
            if on_ready is not None:
                on_ready()
            time.sleep(0.05)
            if on_error is not None:
                on_error(SessionError("timeout", "late error"))

        thread = threading.Thread(target=run, name="slow-async-session", daemon=True)
        self.threads.append(thread)
        thread.start()
        return thread


def _pump(app, ms=60):
    deadline = time.time() + ms / 1000.0
    while time.time() < deadline:
        app.processEvents()
        QTest.qWait(5)


def _wait_until(app, predicate, ms=3000):
    """等后台探测线程 + 排队信号把状态推到期望值。"""
    deadline = time.time() + ms / 1000.0
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        QTest.qWait(2)
    app.processEvents()
    return predicate()


def _pid_alive(pid: int) -> bool:
    if pid is None:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259            # STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class PanelBase(WindowTestBase):
    """复用 WindowTestBase 的 StrayWindowGuard 与 QApplication。"""

    def setUp(self):
        super().setUp()
        self.sessions = []
        self._own_pid = 4242
        self._owners = [harness.PortOwner(
            4242, r"C:\qemu\qemu-system-aarch64.exe")]
        self._po = mock.patch.object(
            harness, "port_owner", side_effect=lambda port: self._owners)
        self._op = mock.patch.object(
            harness, "own_qemu_pid", side_effect=lambda: self._own_pid)
        self._po.start()
        self.addCleanup(self._po.stop)
        self._op.start()
        self.addCleanup(self._op.stop)

        def factory():
            session = FakeSession()
            self.sessions.append(session)
            return session

        self.factory = factory

    def make_panel(self, *, cfg=None, pack="p5", show=True, factory=None,
                   reachable=True, clock=None):
        panel = TerminalPanel(cfg=cfg or _Cfg(), pack_getter=lambda: pack,
                              session_factory=factory or self.factory,
                              clock=clock)
        if reachable:
            panel._reachable = lambda: True
        host = QWidget()
        host.setObjectName("panelHost")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(panel)
        host.resize(700, 300)
        self._host = host
        self.guard.allow(host)
        self.addCleanup(host.close)
        if show:
            host.show()
            QTest.qWait(20)
        self.addCleanup(panel.shutdown)
        self.addCleanup(panel.close)
        return panel


class TestPanelStateMachine(PanelBase):
    def test_no_vm_does_not_connect(self):
        panel = self.make_panel()
        self.assertEqual(panel.state, "no_vm")
        self.assertEqual(panel.status_label.text(), T.STATUS_TERM_NO_VM_STATE)
        self.assertFalse(panel.banner.isVisible())
        self.assertTrue(panel.reconnect_btn.isEnabled())
        with mock.patch.object(harness, "vm_running", return_value=False):
            panel._begin_connect()
        self.assertEqual(panel.state, "no_vm")
        self.assertEqual(self.sessions, [], "虚拟机未运行不得建连")

    def test_auto_connect_on_vm_start_with_backoff(self):
        panel = self.make_panel()
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.set_vm_running(True)
            self.assertTrue(panel._retry_timer.isActive())
            self.assertEqual(panel.state, "no_vm", "第一次探测要等退避，不立即连")
            panel._retry_timer.stop()
            panel._on_retry_timer()
            self.assertTrue(_wait_until(self.app,
                                        lambda: panel.state == "connected"))
        self.assertEqual(panel.state, "connected")
        self.assertEqual(len(self.sessions), 1)
        self.assertTrue(self.sessions[0].started)
        self.assertEqual(panel.status_label.text(), T.STATUS_TERM_CONNECTED_STATE)
        self.assertEqual(panel.dot.property("state"), "connected")
        self.assertFalse(panel.banner.isVisible())
        self.assertFalse(panel.reconnect_btn.isEnabled())

    def test_state_table_texts_and_buttons(self):
        panel = self.make_panel()
        expected = {
            "no_vm": (T.STATUS_TERM_NO_VM_STATE, False, True),
            "connecting": (T.STATUS_TERM_CONNECTING_STATE, False, False),
            "connected": (T.STATUS_TERM_CONNECTED_STATE, False, False),
            "closed": (T.STATUS_TERM_CLOSED_STATE, True, True),
            "failed": (T.STATUS_TERM_FAILED_STATE, True, True),
        }
        for state, (text, banner, reconnect) in expected.items():
            with self.subTest(state=state):
                panel._set_state(state)
                self.assertEqual(panel.status_label.text(), text)
                self.assertEqual(panel.dot.property("state"), state)
                self.assertEqual(panel.banner.isVisible(), banner)
                self.assertEqual(panel.reconnect_btn.isEnabled(), reconnect)

    def test_backoff_sequence(self):
        panel = self.make_panel()
        panel._retry_index = 0
        got = [panel._next_retry_delay() for _ in range(10)]
        self.assertEqual(got, [1.0, 2.0, 3.0, 5.0, 10.0, 20.0, 40.0, 80.0,
                               120.0, 120.0])

    def test_backoff_stays_capped_during_extended_downtime(self):
        panel = self.make_panel()
        for _ in range(1100):
            delay = panel._next_retry_delay()
        self.assertEqual(delay, TP.RETRY_MAX_S)

    def test_manual_connect_can_retry_when_ssh_is_not_ready(self):
        panel = self.make_panel(cfg=_Cfg(auto_connect=False))
        self._owners = []
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.reconnect()
            self.assertTrue(_wait_until(self.app, lambda: bool(panel.failure_kind)))
            self.assertEqual(panel.state, "failed")
            self.assertTrue(panel.reconnect_btn.isEnabled())
            self.assertFalse(panel._retry_timer.isActive())
            self._owners = [harness.PortOwner(4242, "qemu-system-aarch64")]
            panel.reconnect()
            self.assertTrue(_wait_until(self.app, lambda: panel.state == "connected"))

    def test_reopening_waiting_panel_resumes_retry(self):
        panel = self.make_panel()
        self._owners = []
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.reconnect()
            self.assertTrue(_wait_until(self.app, lambda: panel._boot_waiting))
            panel.hide()
            self.assertFalse(panel._retry_timer.isActive())
            panel.show()
            self.assertTrue(panel._retry_timer.isActive())
            self._owners = [harness.PortOwner(4242, "qemu-system-aarch64")]
            panel._retry_timer.stop()
            panel._on_retry_timer()
            self.assertTrue(_wait_until(self.app, lambda: panel.state == "connected"))
        self.assertEqual(len(self.sessions), 1)

    def test_late_close_does_not_disconnect_new_session(self):
        panel = self.make_panel()
        first, second = FakeSession(), FakeSession()
        panel.view.attach_session(first)
        late = first.on_close
        first.simulate_close()
        panel.view.attach_session(second)
        panel._session = second
        panel._set_state("connected")
        late("old")
        self.app.processEvents()
        self.assertEqual(panel.state, "connected")
        self.assertFalse(second.closed)
        self.assertFalse(panel.view._closed)

    def test_auto_connect_disabled(self):
        panel = self.make_panel(cfg=_Cfg(auto_connect=False))
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.set_vm_running(True)
        self.assertFalse(panel._retry_timer.isActive())
        self.assertEqual(self.sessions, [])

    def test_hidden_panel_does_not_auto_connect(self):
        panel = self.make_panel(show=False)
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.set_vm_running(True)
        self.assertFalse(panel._retry_timer.isActive())
        self._host.show()
        QTest.qWait(20)
        self.assertTrue(panel._retry_timer.isActive(), "面板可见后才开始自动连接")

    def test_failure_kinds_map_to_copy_and_transient_retry(self):
        # C5：not_running 在启动期 <120 秒转为等待（不显示失败横幅）；
        # 其余失败类别仍立即进入失败横幅。
        panel = self.make_panel(factory=lambda: FailingSession(
            "not_running", "raw not_running detail"))
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.set_vm_running(True)
            panel._retry_timer.stop()
            panel._on_retry_timer()
            self.assertTrue(_wait_until(self.app, lambda: panel._boot_waiting))
        self.assertEqual(panel.state, "connecting")
        self.assertEqual(panel.failure_kind, "not_running")
        self.assertFalse(panel.banner.isVisible())
        self.assertTrue(panel.status_label.text().startswith("客机启动中"))
        self.assertTrue(panel._retry_timer.isActive(), "瞬时失败按退避重试")
        for kind in ("timeout", "auth", "host_key", "other"):
            with self.subTest(kind=kind):
                def factory(kind=kind):
                    session = FailingSession(kind, f"raw {kind} detail")
                    self.sessions.append(session)
                    return session
                panel = self.make_panel(factory=factory)
                with mock.patch.object(harness, "vm_running", return_value=True):
                    panel.set_vm_running(True)
                    panel._retry_timer.stop()
                    panel._on_retry_timer()
                    self.assertTrue(_wait_until(
                        self.app, lambda: panel.state == "failed"))
                self.assertEqual(panel.state, "failed")
                self.assertEqual(panel.failure_kind, kind)
                self.assertEqual(panel.banner_label.text(),
                                 T.status_term_failed_body(kind))
                self.assertEqual(panel.banner_label.toolTip(), f"raw {kind} detail")
                self.assertTrue(panel.banner.isVisible())
                self.assertTrue(panel.reconnect_btn.isEnabled())
                if kind == "timeout":
                    self.assertTrue(panel._retry_timer.isActive(),
                                    "瞬时失败按退避重试")
                else:
                    self.assertFalse(panel._retry_timer.isActive(),
                                     "auth/host_key 等永久失败不刷屏重试")

    def _model_text(self, panel):
        snapshot = panel.view.model.snapshot()
        return "".join("".join(getattr(c, "text", "") for c in row)
                       for row in snapshot)

    def test_closed_banner_keeps_content_and_reconnect_feeds_separator(self):
        panel = self.make_panel()
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.set_vm_running(True)
            panel._retry_timer.stop()
            panel._on_retry_timer()
            self.assertTrue(_wait_until(self.app,
                                        lambda: panel.state == "connected"))
        session = self.sessions[0]
        session.push(b"hello-t3")
        QTest.qWait(60)
        self.assertIn("hello-t3", self._model_text(panel))
        session.simulate_close("eof")
        self.assertTrue(_wait_until(self.app, lambda: panel.state == "closed"))
        self.assertEqual(panel.state, "closed")
        self.assertEqual(panel.status_label.text(), T.STATUS_TERM_CLOSED_STATE)
        self.assertTrue(panel.banner.isVisible())
        self.assertIn("连接已断开", panel.banner_label.text())
        self.assertIn("hello-t3", self._model_text(panel),
                      "断开后终端内容必须保留可读")
        # 重新连接：旧会话要清理，成功后喂本地分隔行
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.reconnect()
            self.assertTrue(_wait_until(self.app,
                                        lambda: panel.state == "connected"))
        self.assertEqual(panel.state, "connected")
        self.assertEqual(len(self.sessions), 2)
        self.assertGreaterEqual(session.close_calls, 1, "重连必须清理旧会话")
        self.assertIn(T.STATUS_TERM_RECONNECTED_LOG, self._model_text(panel))

    def test_reconnect_while_connected_closes_old_session(self):
        panel = self.make_panel()
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.set_vm_running(True)
            panel._retry_timer.stop()
            panel._on_retry_timer()
            self.assertTrue(_wait_until(self.app,
                                        lambda: panel.state == "connected"))
            self.assertEqual(panel.state, "connected")
            old = self.sessions[0]
            panel.reconnect()
            self.assertTrue(_wait_until(self.app,
                                        lambda: panel.state == "connected"))
        self.assertEqual(panel.state, "connected")
        self.assertEqual(len(self.sessions), 2)
        self.assertGreaterEqual(old.close_calls, 1, "重连必须清理旧会话")
        self.assertTrue(old.closed)

    def test_enter_reconnects_when_closed(self):
        panel = self.make_panel()
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.set_vm_running(True)
            panel._retry_timer.stop()
            panel._on_retry_timer()
            self.assertTrue(_wait_until(self.app,
                                        lambda: panel.state == "connected"))
            self.sessions[0].simulate_close("eof")
            self.assertTrue(_wait_until(self.app,
                                        lambda: panel.state == "closed"))
            self.assertEqual(panel.state, "closed")
            QTest.keyClick(panel.view, Qt.Key_Return)
            self.assertTrue(_wait_until(self.app,
                                        lambda: panel.state == "connected"))
        self.assertEqual(panel.state, "connected")
        self.assertEqual(len(self.sessions), 2)

    def test_shutdown_is_idempotent_and_closes_session(self):
        panel = self.make_panel()
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.set_vm_running(True)
            panel._retry_timer.stop()
            panel._on_retry_timer()
            self.assertTrue(_wait_until(self.app,
                                        lambda: panel.state == "connected"))
        session = self.sessions[0]
        panel.shutdown()
        panel.shutdown()
        self.assertTrue(session.closed)
        self.assertGreaterEqual(session.close_calls, 1)


class TestReachabilityNonBlocking(PanelBase):
    """3.1：_reachable 阻塞探测必须离开 GUI 线程。"""

    def _silent_listener(self):
        """接受连接但什么都不发的本地监听 socket（模拟 hostfwd 已开、sshd 未起）。"""
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(8)
        srv.settimeout(0.2)
        port = srv.getsockname()[1]
        accepted = []
        stop = threading.Event()

        def accept_loop():
            while not stop.is_set():
                try:
                    conn, _ = srv.accept()
                except OSError:
                    continue
                accepted.append(conn)

        threading.Thread(target=accept_loop, name="silent-listener",
                         daemon=True).start()

        def cleanup():
            stop.set()
            try:
                srv.close()
            except OSError:
                pass
            for conn in accepted:
                try:
                    conn.close()
                except OSError:
                    pass

        self.addCleanup(cleanup)
        return port

    def _hung_listener(self):
        """backlog 占满且不 accept 的监听 socket：新 connect 会一直挂到超时。"""
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(0)
        port = srv.getsockname()[1]
        fillers = []
        for _ in range(8):
            conn = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            conn.settimeout(0.1)
            try:
                conn.connect(("127.0.0.1", port))
                fillers.append(conn)
            except OSError:
                conn.close()
                break

        def cleanup():
            for conn in fillers:
                try:
                    conn.close()
                except OSError:
                    pass
            try:
                srv.close()
            except OSError:
                pass

        self.addCleanup(cleanup)
        return port

    def test_begin_connect_does_not_block_gui_thread(self):
        port = self._hung_listener()
        panel = self.make_panel(reachable=False)
        with mock.patch.object(harness, "vm_running", return_value=True), \
                mock.patch.object(TP, "default_ssh_params",
                                  return_value={"port": port, "keys": []}):
            t0 = time.perf_counter()
            panel._begin_connect()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(elapsed_ms, 50.0,
                            f"GUI 线程被 _begin_connect 阻塞 {elapsed_ms:.1f} ms")
            self.assertEqual(panel.state, "connecting")
            self.assertTrue(_wait_until(self.app,
                                        lambda: panel._boot_waiting, 6000),
                            "不响应的 SSH 端口应判为未就绪并进入启动等待")
        self.assertEqual(panel.state, "connecting")
        self.assertFalse(panel.banner.isVisible(), "启动期 <120 秒不显示失败横幅")
        self.assertEqual(panel.failure_kind, "not_running")
        self.assertEqual(self.sessions, [], "banner 未就绪不得创建会话")

    def test_reachable_requires_ssh_banner(self):
        panel = self.make_panel(reachable=False)
        silent_port = self._silent_listener()
        with mock.patch.object(TP, "default_ssh_params",
                               return_value={"port": silent_port, "keys": []}):
            self.assertFalse(panel._reachable(),
                             "只 accept 不发 banner 不算就绪")

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def serve():
            try:
                conn, _ = srv.accept()
                conn.sendall(b"SSH-2.0-OpenSSH_9.0\r\n")
                time.sleep(0.2)
                conn.close()
            except OSError:
                pass

        threading.Thread(target=serve, daemon=True).start()
        self.addCleanup(srv.close)
        with mock.patch.object(TP, "default_ssh_params",
                               return_value={"port": port, "keys": []}):
            self.assertTrue(panel._reachable(), "读到 SSH- banner 才算就绪")

    def _delayed_banner_listener(self, delay=1.0):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        srv.settimeout(0.2)
        port = srv.getsockname()[1]
        stop = threading.Event()

        def serve():
            while not stop.is_set():
                try:
                    conn, _ = srv.accept()
                except OSError:
                    continue

                def reply(c=conn):
                    try:
                        time.sleep(delay)
                        c.sendall(b"SSH-2.0-delayed\r\n")
                    except OSError:
                        pass
                    finally:
                        try:
                            c.close()
                        except OSError:
                            pass

                threading.Thread(target=reply, daemon=True).start()

        threading.Thread(target=serve, daemon=True).start()

        def cleanup():
            stop.set()
            try:
                srv.close()
            except OSError:
                pass

        self.addCleanup(cleanup)
        return port

    def test_reachable_timeout_2s_passes_delayed_banner_0_5s_fails(self):
        self.assertEqual(TP.REACH_TIMEOUT, 2.0)
        port = self._delayed_banner_listener(delay=1.0)
        panel = self.make_panel(reachable=False)
        with mock.patch.object(TP, "default_ssh_params",
                               return_value={"port": port, "keys": []}):
            with mock.patch.object(TP, "REACH_TIMEOUT", 0.5):
                self.assertFalse(panel._reachable(),
                                 "0.5 秒超时读不到 1 秒后才发的 banner")
            with mock.patch.object(TP, "REACH_TIMEOUT", 2.0):
                self.assertTrue(panel._reachable(),
                                "2.0 秒超时应能读到 1 秒后才发的 banner")


class TestPortConflict(PanelBase):
    """T3.2 C：建连前检查 SSH 端口属主。"""

    def _connect(self, panel):
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.set_vm_running(True)
            panel._retry_timer.stop()
            panel._on_retry_timer()
            return _wait_until(self.app, lambda: panel.state != "connecting")

    def test_foreign_owner_fails_port_conflict_without_session(self):
        self._owners = [harness.PortOwner(9999, r"C:\tools\python.exe")]
        panel = self.make_panel()
        self.assertTrue(self._connect(panel))
        expected = T.status_term_port_conflict(2222, 9999, "python.exe")
        self.assertEqual(panel.state, "failed")
        self.assertEqual(panel.failure_kind, "port_conflict")
        self.assertEqual(panel.banner_label.text(), expected)
        self.assertEqual(panel.banner_label.toolTip(), expected)
        self.assertTrue(panel.banner.isVisible())
        self.assertEqual(self.sessions, [], "端口冲突不得创建会话")
        self.assertFalse(panel._retry_timer.isActive(), "port_conflict 不自动重试")
        self.assertTrue(panel.reconnect_btn.isEnabled())

    def test_mixed_owners_with_foreign_pid_is_conflict(self):
        self._owners = [harness.PortOwner(4242, "qemu-system-aarch64.exe"),
                        harness.PortOwner(8888, "/usr/bin/other")]
        panel = self.make_panel()
        self.assertTrue(self._connect(panel))
        self.assertEqual(panel.failure_kind, "port_conflict")
        self.assertIn("pid 8888", panel.banner_label.text())
        self.assertEqual(self.sessions, [])

    def test_all_owners_ours_connects(self):
        panel = self.make_panel()
        self.assertTrue(self._connect(panel))
        self.assertEqual(panel.state, "connected")
        self.assertEqual(len(self.sessions), 1)

    def test_no_owner_with_vm_running_treated_as_not_ready_and_retries(self):
        self._owners = []
        panel = self.make_panel()
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.set_vm_running(True)
            panel._retry_timer.stop()
            panel._on_retry_timer()
            self.assertTrue(_wait_until(self.app, lambda: panel._boot_waiting))
        self.assertEqual(panel.state, "connecting", "启动期 <120 秒不显示失败")
        self.assertEqual(panel.failure_kind, "not_running")
        self.assertFalse(panel.banner.isVisible())
        self.assertTrue(panel.status_label.text().startswith("客机启动中"))
        self.assertTrue(panel._retry_timer.isActive(), "无监听者按未就绪退避重试")
        self.assertEqual(self.sessions, [])

    def test_foreign_qemu_owner_uses_distinct_copy(self):
        self._owners = [harness.PortOwner(
            9999, r"C:\qemu\qemu-system-aarch64.exe")]
        panel = self.make_panel()
        self.assertTrue(self._connect(panel))
        self.assertEqual(panel.state, "failed")
        self.assertEqual(panel.failure_kind, "port_conflict")
        self.assertEqual(
            panel.banner_label.text(),
            T.status_term_port_conflict_foreign_qemu(2222, 9999))
        self.assertIn("不是由本项目启动的 QEMU", panel.banner_label.text())
        self.assertEqual(self.sessions, [])

    def test_unknown_owner_continues_and_sets_info_bar_tooltip(self):
        self._owners = None
        panel = self.make_panel()
        self.assertTrue(self._connect(panel))
        self.assertEqual(panel.state, "connected")
        self.assertEqual(len(self.sessions), 1)
        self.assertEqual(panel.info_bar.toolTip(), T.TIP_TERM_PORT_OWNER_UNKNOWN_TIP)

    def test_reconnect_rechecks_owner_and_blocks_conflict(self):
        panel = self.make_panel()
        self.assertTrue(self._connect(panel))
        self.assertEqual(panel.state, "connected")
        old = self.sessions[0]
        self._owners = [harness.PortOwner(7777, r"C:\Windows\System32\svchost.exe")]
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.reconnect()
            self.assertTrue(_wait_until(
                self.app, lambda: panel.state == "failed"))
        self.assertEqual(panel.failure_kind, "port_conflict")
        self.assertEqual(len(self.sessions), 1, "冲突时不得创建新会话")
        self.assertGreaterEqual(old.close_calls, 1, "重连前先清理旧会话")
        self.assertIn("svchost.exe", panel.banner_label.text())
        self.assertIn("pid 7777", panel.banner_label.text())

    def test_session_error_kinds_include_port_conflict(self):
        from vmgui.term.errors import SessionError as SE
        self.assertIn("port_conflict", SE.KINDS)
        err = SE("port_conflict", "x")
        self.assertEqual(err.kind, "port_conflict")
        with self.assertRaises(ValueError):
            SE("bogus", "x")


class TestBootWait(PanelBase):
    """C5：客机启动期（not_running 且距建连开始 <120 秒）不显示失败横幅。"""

    def test_waiting_text_and_120s_threshold_with_injected_clock(self):
        self._owners = []
        self.now = [0.0]
        panel = self.make_panel(clock=lambda: self.now[0])
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel._begin_connect()
            self.assertTrue(_wait_until(self.app, lambda: panel._boot_waiting))
            self.assertEqual(panel.state, "connecting")
            self.assertFalse(panel.banner.isVisible())
            self.assertEqual(panel.status_label.text(),
                             T.status_term_boot_waiting(0))
            self.now[0] = 37.0
            panel._apply_state()
            self.assertEqual(panel.status_label.text(),
                             T.status_term_boot_waiting(37))
            panel._retry_timer.stop()
            self.now[0] = 121.0
            panel._begin_connect()
            self.assertTrue(_wait_until(
                self.app, lambda: panel.state == "failed"))
        self.assertTrue(panel.banner.isVisible(), "到 120 秒仍未就绪才转失败横幅")
        self.assertEqual(panel.failure_kind, "not_running")
        self.assertEqual(panel.status_label.text(), T.STATUS_TERM_FAILED_STATE)
        self.assertEqual(self.sessions, [])

    def test_non_not_running_failure_is_immediate(self):
        panel = self.make_panel()
        panel._vm_running = True
        panel._connect_started_at = panel._clock()
        panel._set_state("connecting")
        panel._on_failed_gui(panel._gen, "other", "boom")
        self.assertEqual(panel.state, "failed")
        self.assertTrue(panel.banner.isVisible())


class TestDpctlJobCancel(unittest.TestCase):
    """3.2：cancel() 只在进程仍在运行时才 taskkill。"""

    def test_cancel_finished_job_does_not_call_kill_tree(self):
        job = harness.DpctlJob(
            argv=[sys.executable, "-c", "print('done')"]).start()
        rc, out = job.wait(timeout=15)
        self.assertEqual(rc, 0)
        self.assertIn("done", out)
        self.assertIsNotNone(job._proc.poll(), "进程应已退出")
        with mock.patch.object(harness, "_kill_tree") as kill:
            job.cancel()
        kill.assert_not_called()
        self.assertTrue(job.canceled.is_set())

    def test_cancel_not_started_job_does_not_call_kill_tree(self):
        job = harness.DpctlJob(argv=[sys.executable, "-c", "pass"])
        with mock.patch.object(harness, "_kill_tree") as kill:
            job.cancel()
        kill.assert_not_called()

    def test_cancel_running_job_kills_its_own_tree(self):
        job = harness.DpctlJob(
            argv=[sys.executable, "-c", "import time; time.sleep(30)"]).start()
        try:
            self.assertIsNone(job._proc.poll())
            with mock.patch.object(harness, "_kill_tree") as kill:
                job.cancel()
            kill.assert_called_once_with(job.pid)
        finally:
            job._proc.kill()
            job._proc.wait(timeout=10)


class TestTerminalConfig(unittest.TestCase):
    """3.3：terminal.auto_connect / terminal.command_timeout_s 的 schema 与回退。"""

    def _cfg(self):
        return Config.load(profiles=[], user_path=os.devnull)

    def test_defaults_and_schema(self):
        cfg = self._cfg()
        self.assertIs(cfg.get("terminal.auto_connect"), True)
        self.assertEqual(cfg.get("terminal.command_timeout_s"), 60)
        self.assertEqual(cfg.warnings, [])
        self.assertEqual(SCHEMA["terminal.auto_connect"]["type"], bool)
        self.assertEqual(SCHEMA["terminal.command_timeout_s"]["type"], int)
        self.assertEqual(SCHEMA["terminal.command_timeout_s"]["min"], 1)

    def test_invalid_auto_connect_falls_back_with_warning(self):
        for bad in (0, 1, "yes", "false", "", None, [], {}):
            with self.subTest(bad=bad):
                cfg = self._cfg()
                cfg.set("terminal.auto_connect", bad)
                self.assertIs(cfg.get("terminal.auto_connect"), True)
                hits = [w for w in cfg.warnings if "terminal.auto_connect" in w]
                self.assertEqual(len(hits), 1, cfg.warnings)
                self.assertIn("回退为默认", hits[0])

    def test_invalid_command_timeout_falls_back_with_warning(self):
        for bad in (-5, 0, True, False, "60", 1.5, None, []):
            with self.subTest(bad=bad):
                cfg = self._cfg()
                cfg.set("terminal.command_timeout_s", bad)
                self.assertEqual(cfg.get("terminal.command_timeout_s"), 60)
                hits = [w for w in cfg.warnings
                        if "terminal.command_timeout_s" in w]
                self.assertEqual(len(hits), 1, cfg.warnings)
                self.assertIn("回退为默认", hits[0])

    def test_valid_values_retained_without_warning(self):
        cfg = self._cfg()
        cfg.set("terminal.auto_connect", False)
        cfg.set("terminal.command_timeout_s", 5)
        self.assertIs(cfg.get("terminal.auto_connect"), False)
        self.assertEqual(cfg.get("terminal.command_timeout_s"), 5)
        self.assertEqual(cfg.warnings, [])

    def test_warning_not_duplicated_across_rebuilds(self):
        cfg = self._cfg()
        cfg.set("terminal.command_timeout_s", -1)
        cfg.set("display.rotation", 45)
        hits = [w for w in cfg.warnings if "terminal.command_timeout_s" in w]
        self.assertEqual(len(hits), 1, cfg.warnings)


class TestPanelUi(PanelBase):
    def test_overflow_collapses_buttons_into_more(self):
        panel = self.make_panel()
        self._host.resize(700, 300)
        self.app.processEvents()
        panel._update_overflow()
        self.assertTrue(panel.external_btn.isVisible())
        self.assertTrue(panel.newwin_btn.isVisible())
        self.assertFalse(panel.more_btn.isVisible())
        self._host.resize(400, 300)
        self.app.processEvents()
        panel._update_overflow()
        self.assertFalse(panel.external_btn.isVisible())
        self.assertFalse(panel.newwin_btn.isVisible())
        self.assertTrue(panel.more_btn.isVisible())
        self.assertEqual([a.text() for a in panel.more_menu.actions()],
                         [T.TB_TERM_EXTERNAL_BTN, T.TB_TERM_NEWWIN_BTN])
        self.assertIsInstance(panel.banner, QFrame)
        self.assertIs(panel.banner.parent(), panel)

    def test_new_window_roundtrip_keeps_session(self):
        panel = self.make_panel()
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.set_vm_running(True)
            panel._retry_timer.stop()
            panel._on_retry_timer()
            self.assertTrue(_wait_until(self.app,
                                        lambda: panel.state == "connected"))
        session = self.sessions[0]
        self.guard.reset()
        dialog = panel.open_new_window()
        _pump(self.app)
        self.assertIsInstance(dialog, QDialog)
        self.assertEqual(dialog.objectName(), "terminalWindow")
        self.assertEqual(dialog.windowTitle(), T.dlg_term_window_title("p5"))
        self.assertFalse(dialog.isModal())
        self.assertIs(panel.view.parent(), dialog)
        self.assertEqual(self.guard.violations, [], self.guard.report())
        dialog.close()
        _pump(self.app)
        self.assertIs(panel.view.parent(), panel)
        self.assertIsNone(panel._window)
        self.assertFalse(session.closed, "关闭新窗口不得断开会话")
        self.assertEqual(self.guard.violations, [], self.guard.report())

    def test_external_terminal_windows_argv(self):
        panel = self.make_panel()
        dpctl = os.path.join(harness.ROOT, "scripts", "dpctl.py")
        with mock.patch.object(TP.sys, "platform", "win32"), \
                mock.patch.object(TP.subprocess, "Popen") as popen:
            self.assertTrue(panel.open_external_terminal())
        argv = popen.call_args.args[0]
        self.assertEqual(argv, [sys.executable, dpctl, "shell"])
        self.assertEqual(popen.call_args.kwargs["creationflags"],
                         getattr(TP.subprocess, "CREATE_NEW_CONSOLE", 0))
        self.assertIsInstance(argv, list, "不得拼接 shell 字符串")

    def test_external_terminal_linux_branches(self):
        panel = self.make_panel()
        dpctl = os.path.join(harness.ROOT, "scripts", "dpctl.py")
        cases = (("x-terminal-emulator", ["-e"]), ("gnome-terminal", ["--"]),
                 ("konsole", ["-e"]), ("xterm", ["-e"]))
        for name, prefix in cases:
            with self.subTest(name=name):
                with mock.patch.object(TP.sys, "platform", "linux"), \
                        mock.patch.object(TP.shutil, "which",
                                          lambda candidate, n=name: "/usr/bin/" + n
                                          if candidate == n else None), \
                        mock.patch.object(TP.subprocess, "Popen") as popen:
                    self.assertTrue(panel.open_external_terminal())
                self.assertEqual(popen.call_args.args[0],
                                 [name] + prefix + [sys.executable, dpctl, "shell"])

    def test_external_terminal_fallback_copies_command(self):
        panel = self.make_panel()
        copied = []

        class FakeClipboard:
            def setText(self, text):
                copied.append(text)

        with mock.patch.object(TP.sys, "platform", "linux"), \
                mock.patch.object(TP.shutil, "which", return_value=None), \
                mock.patch.object(TP.QApplication, "clipboard",
                                  return_value=FakeClipboard()):
            self.assertFalse(panel.open_external_terminal())
        self.assertEqual(len(copied), 1)
        self.assertIn("dpctl.py", copied[0])
        self.assertIn("shell", copied[0])
        self.assertEqual(panel.hint_label.text(), T.STATUS_TERM_EXTERNAL_FAILED_LOG)
        self.assertTrue(panel.hint_label.isVisible())

    @slow("1000 次连接/断开循环 + 每次事件泵（约 11 s）")
    def test_1000_connect_disconnect_cycles_no_leak(self):
        panel = self.make_panel()
        panel.resize(700, 300)
        panel.show()
        _pump(self.app)
        before = {id(w) for w in QApplication.allWidgets()}
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.set_vm_running(True)
            panel._retry_timer.stop()
            for i in range(1000):
                panel.reconnect()
                self.assertTrue(
                    _wait_until(self.app, lambda: panel.state == "connected",
                                2000),
                    f"第 {i + 1} 次重连未连上")
                self.sessions[-1].simulate_close("eof")
                _wait_until(self.app, lambda: panel.state == "closed", 2000)
        _pump(self.app)
        new_widgets = [w for w in QApplication.allWidgets() if id(w) not in before]
        grown = len(new_widgets)
        self.assertLessEqual(grown, 20, f"1000 次连接/断开后控件增长 {grown}")
        orphans = [w for w in new_widgets
                   if w.isWindow() and w.parent() is None and not w.isVisible()]
        self.assertEqual(orphans, [],
                         f"残留无父窗口：{[type(w).__name__ for w in orphans]}")
        self.assertEqual(self.guard.violations, [], self.guard.report())


    def test_30_connect_disconnect_cycles_no_widget_growth(self):
        """T4.1：1000 次循环的快速等价版——30 次就够看出「每次连接都长控件」。

        只数**面板自己的**子控件：整进程的 `allWidgets()` 会被同模块前面那些用例遗留的
        窗口干扰（它们会在事件泵里懒建页面）。
        """
        panel = self.make_panel()
        panel.resize(700, 300)
        panel.show()
        _pump(self.app)
        before = {id(w) for w in panel.findChildren(QWidget)}
        with mock.patch.object(harness, "vm_running", return_value=True):
            panel.set_vm_running(True)
            panel._retry_timer.stop()
            for i in range(30):
                panel.reconnect()
                self.assertTrue(
                    _wait_until(self.app, lambda: panel.state == "connected",
                                2000),
                    f"第 {i + 1} 次重连未连上")
                self.sessions[-1].simulate_close("eof")
                _wait_until(self.app, lambda: panel.state == "closed", 2000)
        _pump(self.app)
        grown = len([w for w in panel.findChildren(QWidget)
                     if id(w) not in before])
        self.assertLessEqual(grown, 2, f"30 次连接/断开后面板子控件增长 {grown}")
        self.assertEqual(self.guard.violations, [], self.guard.report())


class TestWindowIntegration(WindowTestBase):
    def setUp(self):
        super().setUp()
        self._owners = [harness.PortOwner(4242, "qemu-system-aarch64.exe")]
        self._own_pid = 4242
        self._po = mock.patch.object(
            harness, "port_owner", side_effect=lambda port: self._owners)
        self._op = mock.patch.object(
            harness, "own_qemu_pid", side_effect=lambda: self._own_pid)
        self._po.start()
        self.addCleanup(self._po.stop)
        self._op.start()
        self.addCleanup(self._op.stop)

    def _window(self, width=1000, height=700, **kwargs):
        kwargs.setdefault("apply_decision", False)
        return self.make_window(width=width, height=height,
                                width_source=FixedWidths(), **kwargs)

    def test_toolbar_action_placement_and_always_visible(self):
        for width in CASES_REAL:
            win = self._window(width=width, height=700)
            self.assertEqual(win.act_terminal.text(), T.TB_TERMINAL_BTN)
            self.assertTrue(win.act_terminal.isCheckable())
            self.assertEqual(win.act_terminal.shortcut().toString(), "Ctrl+`")
            self.assertEqual(win.act_terminal.toolTip(), T.TIP_TERMINAL_TIP)
            order = [n for n in win._tb_order if n in ITEM_NAMES]
            self.assertLess(order.index("act_terminal"), order.index("act_drawer"))
            self.assertIn("act_terminal", W.ALWAYS_VISIBLE)
            win._update_overflow()
            present = set(win.toolbar.actions())
            self.assertIn(win.act_terminal, present,
                          f"{width} px 下终端动作必须始终可见")
            win.close()

    def test_toggle_panel_layout_and_focus(self):
        win = self._window(width=1000, height=700)
        self.assertFalse(win.terminal_panel.isVisible())
        size_before = win.size()
        win.shell_in.setFocus()
        self.app.processEvents()
        win.act_terminal.trigger()
        self.app.processEvents()
        self.assertTrue(win.terminal_panel.isVisible())
        self.assertEqual(win.terminal_panel.height(), 240)
        self.assertGreaterEqual(win.stack.height(), 160)
        self.assertEqual(win.size(), size_before, "展开面板不得改变窗口尺寸")
        self.assertIs(QApplication.focusWidget(), win.terminal_panel.view)
        win.act_terminal.trigger()
        self.app.processEvents()
        self.assertFalse(win.terminal_panel.isVisible())
        self.assertIs(QApplication.focusWidget(), win.shell_in,
                      "收起后焦点回到展开前的控件")
        self.assertEqual(win.size(), size_before)

    def test_minimum_window_height_still_usable(self):
        win = self._window(width=900, height=420)
        win.resize(900, 420)
        self.app.processEvents()
        win.act_terminal.trigger()
        self.app.processEvents()
        self.assertGreaterEqual(win.terminal_panel.height(), 120)
        self.assertGreaterEqual(win.stack.height(), 160)
        self.assertEqual(win.height(), 420)

    def test_panel_does_not_change_user_height_lock(self):
        win = self._window(width=1000, height=640)
        win._height_locked = True
        win._user_sized = True
        win.resize(1000, 640)
        self.app.processEvents()
        win.act_terminal.trigger()
        self.app.processEvents()
        self.assertEqual(win.height(), 640)
        win.act_terminal.trigger()
        self.app.processEvents()
        self.assertEqual(win.height(), 640)

    def test_bwrap_page_ignores_terminal_toggle(self):
        win = self._window()
        win.act_terminal.trigger()
        self.app.processEvents()
        self.assertTrue(win.terminal_panel.isVisible())
        win._bwrap_view = object()          # 只要有视图在前即可
        win.act_terminal.trigger()          # QAction 已被切到未勾选
        self.app.processEvents()
        self.assertTrue(win.terminal_panel.isVisible(), "bwrap 页不得收起/展开面板")
        self.assertTrue(win.act_terminal.isChecked(), "勾选状态要恢复")
        QTest.keyClick(win, Qt.Key_QuoteLeft, Qt.ControlModifier)
        self.app.processEvents()
        self.assertTrue(win.terminal_panel.isVisible())
        win._bwrap_view = None

    def test_ctrl_backtick_collapses_while_terminal_focused(self):
        win = self._window()
        win.act_terminal.trigger()
        self.app.processEvents()
        view = win.terminal_panel.view
        view.setFocus()
        self.app.processEvents()
        QTest.keyClick(view, Qt.Key_QuoteLeft, Qt.ControlModifier)
        self.app.processEvents()
        self.assertFalse(win.terminal_panel.isVisible(),
                         "Ctrl+` 在终端聚焦时必须仍能收起面板")

    def test_ctrl_c_still_goes_to_terminal(self):
        win = self._window()
        session = FakeSession()
        win.terminal_panel._session_factory = lambda: session
        with mock.patch.object(harness, "vm_running", return_value=True):
            win.terminal_panel._reachable = lambda: True
            win.act_terminal.trigger()
            self.app.processEvents()
            win.terminal_panel.set_vm_running(True)
            win.terminal_panel._retry_timer.stop()
            win.terminal_panel._on_retry_timer()
            self.assertTrue(_wait_until(
                self.app, lambda: win.terminal_panel.state == "connected"))
        self.assertEqual(win.terminal_panel.state, "connected")
        view = win.terminal_panel.view
        view.setFocus()
        self.app.processEvents()
        QTest.keyClick(view, Qt.Key_C, Qt.ControlModifier)
        self.assertIn(b"\x03", session.writes)

    def test_f11_passes_through_terminal_to_window(self):
        win = self._window()
        win.act_terminal.trigger()
        self.app.processEvents()
        view = win.terminal_panel.view
        view.setFocus()
        self.app.processEvents()
        QTest.keyClick(view, Qt.Key_F11)
        self.app.processEvents()
        self.assertTrue(win.isFullScreen(), "F11 必须从终端放行到窗口切全屏")

    def test_f12_collapses_while_terminal_focused(self):
        win = self._window()
        win.act_terminal.trigger()
        self.app.processEvents()
        view = win.terminal_panel.view
        view.setFocus()
        self.app.processEvents()
        QTest.keyClick(view, Qt.Key_F12)
        self.app.processEvents()
        self.assertFalse(win.terminal_panel.isVisible(),
                         "F12 在终端聚焦时必须仍能收起面板")

    def test_ctrl_backtick_when_vm_stopped_shows_no_vm_without_connecting(self):
        win = self._window(running=False)
        panel = win.terminal_panel
        calls = []

        def factory():
            calls.append("factory")
            return FakeSession()

        panel._session_factory = factory
        panel._reachable = lambda: calls.append("reachable") or True
        self.guard.reset()
        win.shell_in.setFocus()
        self.app.processEvents()
        with mock.patch.object(harness, "vm_running", return_value=False):
            QTest.keyClick(win.shell_in, Qt.Key_QuoteLeft, Qt.ControlModifier)
            self.app.processEvents()
            QTest.qWait(120)
            self.assertTrue(panel.isVisible(), "Ctrl+` 应展开面板")
            self.assertEqual(panel.state, "no_vm")
            self.assertEqual(panel.status_label.text(),
                             T.STATUS_TERM_NO_VM_STATE)
            self.assertEqual(calls, [], "虚拟机停止时不得尝试建连")
            self.assertFalse(panel._retry_timer.isActive())
            self.assertFalse(panel.banner.isVisible())
            self.assertIsNone(QApplication.activeModalWidget(), "不得弹窗")
            self.assertEqual(self.guard.violations, [], self.guard.report())

    @slow("建整窗 + 会话线程收尾与 qWait 等待（约 3.4 s）")
    def test_close_shuts_panel_before_session_and_no_thread_callbacks_after(self):
        errors = []
        old_hook = threading.excepthook
        threading.excepthook = lambda args: errors.append(args)
        try:
            win = self._window(running=True)
            panel = win.terminal_panel
            created = []

            def factory():
                session = SlowAsyncSession()
                created.append(session)
                return session

            panel._session_factory = factory
            panel._reachable = lambda: True
            with mock.patch.object(harness, "vm_running", return_value=True):
                win.act_terminal.trigger()
                self.app.processEvents()
                panel._retry_timer.stop()
                panel._on_retry_timer()
                self.assertTrue(_wait_until(
                    self.app, lambda: panel.state == "connected"))
            self.assertEqual(len(created), 1)

            events = []
            orig_shutdown = panel.shutdown
            orig_stop = win.session.stop

            def shutdown():
                events.append("panel.shutdown")
                orig_shutdown()

            def stop():
                events.append("session.stop")
                orig_stop()

            panel.shutdown = shutdown
            win.session.stop = stop
            win.close()
            self.app.processEvents()
            self.assertEqual(events, ["panel.shutdown", "session.stop"],
                             "closeEvent 必须先收摊面板再关会话")

            # 主动销毁窗口（make_window 注册的 close/deleteLater 清理会撞已删对象，
            # 这里先把它们摘掉）。
            self._cleanups = [c for c in self._cleanups
                              if getattr(c[0], "__self__", None) is not win]
            win.deleteLater()
            QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.app.processEvents()
            import shiboken6
            self.assertFalse(shiboken6.isValid(win), "窗口应已销毁")
            # 后台线程的迟到回调（on_ready/on_error）应全部被吞掉
            deadline = time.time() + 0.6
            while time.time() < deadline:
                self.app.processEvents()
                QTest.qWait(20)
            for session in created:
                for thread in session.threads:
                    thread.join(timeout=2.0)
            self.assertEqual(errors, [],
                             f"窗口销毁后出现线程异常：{errors}")
        finally:
            threading.excepthook = old_hook

    def test_main_window_close_closes_terminal_window(self):
        win = self._window()
        win.act_terminal.trigger()
        self.app.processEvents()
        dialog = win.terminal_panel.open_new_window()
        self.app.processEvents()
        win.close()
        self.app.processEvents()
        self.assertIsNone(win.terminal_panel._window)
        self.assertIs(win.terminal_panel.view.parent(), win.terminal_panel)


class TestCommandCancel(WindowTestBase):
    def _window(self, timeout=60):
        win = self.make_window(width=1000, height=700,
                               width_source=FixedWidths(), apply_decision=False)
        win.cfg.set("terminal.command_timeout_s", timeout)
        win.tabs.setCurrentIndex(2)
        self.app.processEvents()
        return win

    def _wait_until(self, predicate, seconds=5.0):
        deadline = time.time() + seconds
        while time.time() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            QTest.qWait(20)
        return False

    def test_cancel_kills_whole_process_tree_within_3s(self):
        win = self._window()
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix="t3-cancel-"))
        pid_file = os.path.join(folder, "child.pid")
        # 文件刚创建时可能还没落下 PID。写完并关闭后再发布，保留原有取消时限。
        code = (
            "from pathlib import Path; import subprocess, sys, time; "
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
            f"tmp = Path({pid_file!r} + '.tmp'); "
            f"tmp.write_text(str(p.pid), encoding='ascii'); tmp.replace({pid_file!r}); "
            "time.sleep(30)"
        )
        job_holder = []

        def fake_start(args, timeout=300, argv=None):
            job = harness.DpctlJob(argv=[sys.executable, "-c", code],
                                   timeout=timeout).start()
            job_holder.append(job)
            return job

        with mock.patch.object(harness, "start_dpctl", side_effect=fake_start):
            win.shell_in.setText("sleep 30")
            win.shell_btn.click()
            self.assertTrue(self._wait_until(lambda: os.path.exists(pid_file), 5))
            with open(pid_file, encoding="ascii") as fp:
                child_pid = int(fp.read().strip())
            job = job_holder[0]
            self.assertTrue(_pid_alive(job.pid))
            self.assertTrue(_pid_alive(child_pid))
            self.assertEqual(win.shell_btn.text(), T.CMD_SHELL_CANCEL_BTN)
            win.shell_btn.click()                    # 取消
            gone = self._wait_until(
                lambda: not _pid_alive(job.pid) and not _pid_alive(child_pid), 3)
            self.assertTrue(gone, "取消后 3 秒内父子进程都必须消失")
            self.assertTrue(self._wait_until(lambda: win.shell_in.isEnabled(), 3))
            self.assertEqual(win.shell_btn.text(), T.CMD_SHELL_RUN_BTN)
            self.assertIs(QApplication.focusWidget(), win.shell_in)

    def test_timeout_shows_text_and_restores_input(self):
        win = self._window(timeout=1)

        def fake_start(args, timeout=300, argv=None):
            return harness.DpctlJob(
                argv=[sys.executable, "-c", "import time; time.sleep(30)"],
                timeout=1).start()

        with mock.patch.object(harness, "start_dpctl", side_effect=fake_start):
            win.shell_in.setText("sleep 30")
            win.shell_btn.click()
            self.assertTrue(self._wait_until(lambda: win.shell_in.isEnabled(), 6))
        self.assertIn(T.cmd_shell_timeout_log(1), win.cmdlog.toPlainText())
        self.assertEqual(win.shell_btn.text(), T.CMD_SHELL_RUN_BTN)
        self.assertIs(QApplication.focusWidget(), win.shell_in)

    def test_cancel_then_run_again(self):
        win = self._window()
        calls = []

        def fake_start(args, timeout=300, argv=None):
            calls.append(args)
            if len(calls) == 1:
                code = "import time; time.sleep(30)"
            else:
                code = "print('ok-again')"
            return harness.DpctlJob(argv=[sys.executable, "-c", code],
                                    timeout=timeout).start()

        with mock.patch.object(harness, "start_dpctl", side_effect=fake_start):
            win.shell_in.setText("first")
            win.shell_btn.click()
            QTest.qWait(100)
            win.shell_btn.click()                    # 取消
            self.assertTrue(self._wait_until(lambda: win.shell_in.isEnabled(), 3))
            win.shell_in.setText("second")
            win.shell_btn.click()
            self.assertTrue(self._wait_until(lambda: win.shell_in.isEnabled(), 5))
        self.assertIn("ok-again", win.cmdlog.toPlainText())
        self.assertEqual(len(calls), 2)

    def test_window_close_cancels_running_command(self):
        win = self._window()
        job_holder = []

        def fake_start(args, timeout=300, argv=None):
            job = harness.DpctlJob(
                argv=[sys.executable, "-c", "import time; time.sleep(30)"],
                timeout=timeout).start()
            job_holder.append(job)
            return job

        with mock.patch.object(harness, "start_dpctl", side_effect=fake_start):
            win.shell_in.setText("sleep 30")
            win.shell_btn.click()
            self.assertTrue(self._wait_until(lambda: job_holder, 2))
            job = job_holder[0]
            self.assertTrue(_pid_alive(job.pid))
            win.close()
            gone = self._wait_until(lambda: not _pid_alive(job.pid), 3)
            self.assertTrue(gone, "关窗必须取消运行中的命令")
            self.assertTrue(job.canceled.is_set())


if __name__ == "__main__":
    unittest.main()
