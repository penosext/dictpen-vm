"""T3：控制台底部终端面板（只含终端，不含串口页）。

结构：信息条（固件包 / 状态点 / 重新连接 / 在外部终端打开 / 在新窗口打开 / ⋯）
      + 断开横幅（QFrame，带父）
      + TerminalView。

状态机：no_vm → connecting → connected → closed(reason) / failed(kind)。
建连一律走后台线程；回调经排队信号回 GUI 线程。面板销毁/窗口关闭时 shutdown()。
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLabel,
                               QMenu, QPushButton, QToolButton, QVBoxLayout,
                               QWidget)

from vmgui.term.errors import SessionError
from vmgui.term.session import SshPtySession

from . import harness
from . import texts as T
from .term_defaults import default_ssh_params
from .term_view import TerminalView
from .window_const import RESERVED_TERMINAL_SHORTCUTS

# 退避：先 1、2、3、5 秒，之后每次翻倍，封顶 120 秒。
RETRY_DELAYS = (1.0, 2.0, 3.0, 5.0)
RETRY_MAX_S = 120.0
REACH_TIMEOUT = 2.0
TRANSIENT_KINDS = ("not_running", "timeout")
OVERFLOW_WIDTH = 560
BOOT_GRACE_S = 120.0


class TerminalWindow(QDialog):
    """2.5：把 TerminalView 临时移到非模态对话框；关闭时视图回到面板，会话不断。"""

    def __init__(self, panel: "TerminalPanel") -> None:
        super().__init__(panel.window())
        self.panel = panel
        self.setObjectName("terminalWindow")
        self.setModal(False)
        self.setWindowTitle(T.dlg_term_window_title(panel.pack_name()))
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.addWidget(panel.view)

    def closeEvent(self, event) -> None:                 # noqa: N802
        self.panel._return_view_from_window(self)
        super().closeEvent(event)


class TerminalPanel(QWidget):
    state_changed = Signal(str)

    _connected = Signal(int)
    _failed = Signal(int, str, str)
    _closed_sig = Signal(int, str)
    _probe_done = Signal(int, bool, str, str)
    _probe_note = Signal(int, str)

    def __init__(self, parent=None, *, cfg=None, pack_getter=None,
                 session_factory=None, clock=None) -> None:
        super().__init__(parent)
        self.setObjectName("terminalPanel")
        self.setMinimumHeight(120)
        self._cfg = cfg
        self._pack_getter = pack_getter or (lambda: harness.current_pack() or "")
        self._session_factory = session_factory or self._default_session
        self._clock = clock or time.monotonic
        self._connect_started_at = None
        self._boot_waiting = False
        self.state = "no_vm"
        self.failure_kind = ""
        self.failure_detail = ""
        self.failure_body = ""
        self.close_reason = ""
        self._vm_running = False
        self._ever_connected = False
        self._gen = 0
        self._session = None
        self._window = None
        self._retry_index = 0
        self._shutting_down = False

        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self._on_retry_timer)
        self._vm_timer = QTimer(self)
        self._vm_timer.setInterval(1000)
        self._vm_timer.timeout.connect(self._on_vm_tick)

        self._connected.connect(self._on_connected_gui, Qt.QueuedConnection)
        self._failed.connect(self._on_failed_gui, Qt.QueuedConnection)
        self._closed_sig.connect(self._on_closed_gui, Qt.QueuedConnection)
        self._probe_done.connect(self._on_probe_done_gui, Qt.QueuedConnection)
        self._probe_note.connect(self._on_probe_note_gui, Qt.QueuedConnection)

        self._build_ui()
        self._apply_state()

    # ---- UI ---------------------------------------------------------- #
    def _build_ui(self) -> None:
        self.info_bar = QWidget(self)
        self.info_bar.setObjectName("termInfoBar")
        bar = QHBoxLayout(self.info_bar)
        bar.setContentsMargins(8, 4, 8, 4)
        bar.setSpacing(8)

        self.pack_label = QLabel(self.pack_name(), self.info_bar)
        self.pack_label.setObjectName("termPack")
        self.dot = QLabel(self.info_bar)
        self.dot.setObjectName("termStatusDot")
        self.status_label = QLabel(T.STATUS_TERM_NO_VM_STATE, self.info_bar)
        self.status_label.setObjectName("termStatus")
        self.hint_label = QLabel("", self.info_bar)
        self.hint_label.setObjectName("termHint")
        self.hint_label.setVisible(False)

        self.reconnect_btn = QPushButton(T.TB_TERM_RECONNECT_BTN, self.info_bar)
        self.reconnect_btn.setObjectName("termReconnect")
        self.reconnect_btn.clicked.connect(self.reconnect)
        self.external_btn = QPushButton(T.TB_TERM_EXTERNAL_BTN, self.info_bar)
        self.external_btn.setObjectName("termExternal")
        self.external_btn.clicked.connect(self.open_external_terminal)
        self.newwin_btn = QPushButton(T.TB_TERM_NEWWIN_BTN, self.info_bar)
        self.newwin_btn.setObjectName("termNewWindow")
        self.newwin_btn.clicked.connect(self.open_new_window)

        self.more_btn = QToolButton(self.info_bar)
        self.more_btn.setObjectName("termMore")
        self.more_btn.setText("⋯")
        self.more_btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.more_btn.setPopupMode(QToolButton.InstantPopup)
        self.more_menu = QMenu(self.more_btn)
        self.more_external = self.more_menu.addAction(T.TB_TERM_EXTERNAL_BTN)
        self.more_external.triggered.connect(self.open_external_terminal)
        self.more_newwin = self.more_menu.addAction(T.TB_TERM_NEWWIN_BTN)
        self.more_newwin.triggered.connect(self.open_new_window)
        self.more_btn.setMenu(self.more_menu)
        self.more_btn.setVisible(False)

        bar.addWidget(self.pack_label)
        bar.addWidget(self.dot)
        bar.addWidget(self.status_label)
        bar.addWidget(self.hint_label)
        bar.addStretch(1)
        bar.addWidget(self.reconnect_btn)
        bar.addWidget(self.external_btn)
        bar.addWidget(self.newwin_btn)
        bar.addWidget(self.more_btn)

        self.banner = QFrame(self)
        self.banner.setObjectName("termBanner")
        banner_lay = QHBoxLayout(self.banner)
        banner_lay.setContentsMargins(8, 4, 8, 4)
        banner_lay.setSpacing(8)
        self.banner_label = QLabel("", self.banner)
        self.banner_label.setObjectName("termBannerText")
        self.banner_label.setWordWrap(True)
        self.banner_btn = QPushButton(T.TB_TERM_RECONNECT_BTN, self.banner)
        self.banner_btn.setObjectName("termBannerReconnect")
        self.banner_btn.clicked.connect(self.reconnect)
        banner_lay.addWidget(self.banner_label, 1)
        banner_lay.addWidget(self.banner_btn)
        self.banner.setVisible(False)

        self.view = TerminalView(self)
        self.view.setObjectName("termView")
        self.view.set_passthrough_shortcuts(RESERVED_TERMINAL_SHORTCUTS)
        self.view.closed.connect(self._on_view_closed)
        self.view.installEventFilter(self)

        self._view_layout = QVBoxLayout(self)
        self._view_layout.setContentsMargins(0, 0, 0, 0)
        self._view_layout.setSpacing(0)
        self._view_layout.addWidget(self.info_bar, 0)
        self._view_layout.addWidget(self.banner, 0)
        self._view_layout.addWidget(self.view, 1)

    # ---- 配置 / 文案 -------------------------------------------------- #
    def pack_name(self) -> str:
        return self._pack_getter() or ""

    def refresh_pack(self) -> None:
        self.pack_label.setText(self.pack_name())

    def _auto_connect_enabled(self) -> bool:
        if self._cfg is None:
            return True
        try:
            return bool(self._cfg.get("terminal.auto_connect", True))
        except Exception:
            return True

    def _set_state(self, state: str) -> None:
        if state not in ("no_vm", "connecting", "connected", "closed", "failed"):
            raise ValueError(state)
        self.state = state
        self._apply_state()
        self.state_changed.emit(state)

    def _apply_state(self) -> None:
        texts = {
            "no_vm": T.STATUS_TERM_NO_VM_STATE,
            "connecting": T.STATUS_TERM_CONNECTING_STATE,
            "connected": T.STATUS_TERM_CONNECTED_STATE,
            "closed": T.STATUS_TERM_CLOSED_STATE,
            "failed": T.STATUS_TERM_FAILED_STATE,
        }
        status_text = texts.get(self.state, "")
        if self.state == "connecting" and self._boot_waiting:
            started = self._connect_started_at
            elapsed = int(max(0.0, self._clock() - started)) if started is not None else 0
            status_text = T.status_term_boot_waiting(elapsed)
        self.status_label.setText(status_text)
        self.dot.setProperty("state", self.state)
        style = self.dot.style()
        if style is not None:
            style.unpolish(self.dot)
            style.polish(self.dot)
        disconnected = self.state in ("closed", "failed")
        self.banner.setVisible(disconnected)
        if self.state == "closed":
            self.banner_label.setText(T.STATUS_TERM_BANNER_CLOSED_LOG)
            self.banner_label.setToolTip(self.close_reason or "")
        elif self.state == "failed":
            self.banner_label.setText(
                self.failure_body or T.status_term_failed_body(self.failure_kind))
            self.banner_label.setToolTip(self.failure_detail or "")
        else:
            self.banner_label.setText("")
            self.banner_label.setToolTip("")
        self.reconnect_btn.setEnabled(self.state in ("no_vm", "closed", "failed"))
        self.banner_btn.setEnabled(self.state in ("closed", "failed"))
        self._update_overflow()

    def _hint(self, text: str) -> None:
        self.hint_label.setText(text)
        self.hint_label.setVisible(bool(text))

    # ---- 会话工厂 / 可达性 -------------------------------------------- #
    @staticmethod
    def _default_session():
        params = default_ssh_params()
        return SshPtySession(params["port"], params["keys"])

    def _reachable(self) -> bool:
        """探测 SSH 是否真的就绪（只连 127.0.0.1:2222，不碰 QMP 端口）。

        只做 TCP connect 不够：QEMU 的 hostfwd 在客机 sshd 起来之前就会接受连接，
        所以这里再读 SSH 协议 banner（REACH_TIMEOUT 秒超时）；调用方保证在后台线程执行。
        """
        try:
            port = int(default_ssh_params()["port"])
            with socket.create_connection(("127.0.0.1", port),
                                          timeout=REACH_TIMEOUT) as sock:
                sock.settimeout(REACH_TIMEOUT)
                banner = sock.recv(64)
            return banner.startswith(b"SSH-")
        except OSError:
            return False

    # ---- 状态机 / 连接 ------------------------------------------------ #
    def set_vm_running(self, running: bool) -> None:
        running = bool(running)
        was = self._vm_running
        self._vm_running = running
        self.refresh_pack()
        if not running:
            self._retry_timer.stop()
            self._connect_started_at = None
            self._boot_waiting = False
            if self.state == "connected":
                self._gen += 1
                self._teardown_session()
                self.close_reason = "vm-stopped"
                self._set_state("closed")
            elif self.state == "connecting":
                self._gen += 1
                self._teardown_session()
                self._set_state("no_vm")
            elif self.state == "no_vm":
                self._apply_state()
            return
        if running and not was and self._auto_connect_enabled():
            self._start_auto_connect()

    def _on_vm_tick(self) -> None:
        if self._shutting_down:
            return
        self.set_vm_running(harness.vm_running())
        if self.state == "connecting" and self._boot_waiting:
            self._apply_state()

    def _start_auto_connect(self) -> None:
        if self._shutting_down or self.state in ("connected", "connecting"):
            return
        if not self.isVisible():
            return
        self._retry_index = 0
        self._schedule_retry()

    def _next_retry_delay(self) -> float:
        index = self._retry_index
        if index < len(RETRY_DELAYS):
            delay = RETRY_DELAYS[index]
        else:
            delay = RETRY_DELAYS[-1] * (2 ** (index - len(RETRY_DELAYS) + 1))
        # 到上限后停止增大指数，避免长时间离线时浮点溢出。
        if delay < RETRY_MAX_S:
            self._retry_index += 1
        return min(RETRY_MAX_S, delay)

    def _schedule_retry(self) -> None:
        delay = self._next_retry_delay()
        self._retry_timer.start(int(delay * 1000))

    def _on_retry_timer(self) -> None:
        if self._shutting_down:
            return
        if not self._vm_running:
            self._set_state("no_vm")
            return
        self._begin_connect()

    def _begin_connect(self) -> None:
        if self._shutting_down:
            return
        if not harness.vm_running():
            self._set_state("no_vm")
            return
        self._gen += 1
        gen = self._gen
        self.failure_kind = ""
        self.failure_detail = ""
        self.failure_body = ""
        if self._connect_started_at is None:
            self._connect_started_at = self._clock()
        self._boot_waiting = False
        self._set_state("connecting")
        # T3.1/T3.2：端口属主与 SSH 可达性探测都可能阻塞，一律放后台线程；
        # 结果经排队信号回 GUI 线程。会话只在探测通过后才创建（端口冲突时不建会话）。
        threading.Thread(target=self._probe_worker, args=(gen,),
                         name="term-panel-probe", daemon=True).start()

    @staticmethod
    def _safe_emit(signal, *args) -> None:
        """后台线程迟到回调时面板可能已随窗口销毁：吞掉 RuntimeError，别让
        异常逃进 threading.excepthook。"""
        try:
            signal.emit(*args)
        except RuntimeError:
            pass

    @staticmethod
    def _owner_is_qemu(owner) -> bool:
        path = getattr(owner, "path", None) or ""
        image = os.path.basename(path.replace("\\", "/")).lower()
        if image.startswith("qemu-system-aarch64"):
            return True
        if not path:
            try:
                proc_img, _ = harness.process_image(owner.pid)
            except Exception:
                proc_img = None
            return bool(proc_img and os.path.basename(
                proc_img.replace("\\", "/")).lower().startswith(
                    "qemu-system-aarch64"))
        return False

    def _probe_worker(self, gen: int) -> None:
        try:
            if not harness.vm_running():
                raise SessionError("not_running", "虚拟机未运行")
            port = int(default_ssh_params()["port"])
            owners = harness.port_owner(port)
            if owners is None:
                self._safe_emit(self._probe_note, gen, "unknown")
            else:
                self._safe_emit(self._probe_note, gen, "known")
                own = harness.own_qemu_pid()
                others = [o for o in owners if own is None or o.pid != own]
                if others:
                    owner = others[0]
                    text = (T.status_term_port_conflict_foreign_qemu(
                        port, owner.pid) if self._owner_is_qemu(owner)
                        else T.status_term_port_conflict(
                            port, owner.pid, owner.program))
                    raise SessionError("port_conflict", text)
                if not owners:
                    raise SessionError("not_running", "SSH 端口未就绪")
            if not self._reachable():
                raise SessionError("not_running", "SSH 端口未就绪")
        except SessionError as exc:
            self._safe_emit(self._probe_done, gen, False, exc.kind, str(exc))
            return
        except Exception as exc:
            self._safe_emit(self._probe_done, gen, False, "other", str(exc))
            return
        self._safe_emit(self._probe_done, gen, True, "", "")

    def _on_probe_note_gui(self, gen: int, note: str) -> None:
        if gen != self._gen or self._shutting_down:
            return
        if note == "unknown":
            self.info_bar.setToolTip(T.TIP_TERM_PORT_OWNER_UNKNOWN_TIP)
        else:
            self.info_bar.setToolTip("")

    def _on_probe_done_gui(self, gen: int, ok: bool, kind: str,
                           message: str) -> None:
        if gen != self._gen or self._shutting_down:
            return
        if not ok:
            self._on_failed_gui(gen, kind, message)
            return
        try:
            session = self._session_factory()
        except Exception as exc:
            self._handle_failure(gen, "other", str(exc))
            return
        self._session = session
        self.view.attach_session(session)

        def on_ready() -> None:
            try:
                if self._shutting_down or gen != self._gen:
                    return
                self._connected.emit(gen)
            except RuntimeError:
                return

        def on_error(exc: BaseException) -> None:
            try:
                if self._shutting_down or gen != self._gen:
                    return
                error_kind = exc.kind if isinstance(exc, SessionError) else "other"
                error_msg = exc.message if isinstance(exc, SessionError) else str(exc)
                self._failed.emit(gen, error_kind, error_msg)
            except RuntimeError:
                return

        try:
            if hasattr(session, "start_async"):
                session.start_async(*self.view.cells, on_ready, on_error)
            else:
                session.start(*self.view.cells)
                on_ready()
        except BaseException as exc:
            on_error(exc)

    def _handle_failure(self, gen: int, kind: str, message: str) -> None:
        if gen == self._gen:
            self._on_failed_gui(gen, kind, message)

    def _on_connected_gui(self, gen: int) -> None:
        if gen != self._gen or self._shutting_down:
            return
        self._retry_index = 0
        self._connect_started_at = None
        self._boot_waiting = False
        self._set_state("connected")
        if self._ever_connected:
            self._feed_local(T.STATUS_TERM_RECONNECTED_LOG)
        self._ever_connected = True

    def _on_failed_gui(self, gen: int, kind: str, message: str) -> None:
        if gen != self._gen or self._shutting_down:
            return
        self.failure_kind = kind
        self.failure_detail = message
        self.failure_body = message if kind == "port_conflict" else ""
        self._teardown_session()
        elapsed = (self._clock() - self._connect_started_at
                   if self._connect_started_at is not None else 0.0)
        # 手动模式没有下一次定时探测，失败时必须允许用户再点重连。
        if (kind == "not_running" and self._vm_running and self._auto_connect_enabled()
                and self._connect_started_at is not None
                and elapsed < BOOT_GRACE_S):
            self._boot_waiting = True
            self._set_state("connecting")
            if self.isVisible():
                self._schedule_retry()
            return
        self._boot_waiting = False
        self._set_state("failed")
        if (kind in TRANSIENT_KINDS and self._vm_running
                and self._auto_connect_enabled() and self.isVisible()):
            self._schedule_retry()

    def _on_closed_gui(self, gen: int, reason: str) -> None:
        if gen != self._gen or self._shutting_down:
            return
        self.close_reason = reason
        self._teardown_session()
        self._set_state("closed")

    def _on_view_closed(self, reason: str) -> None:
        self._on_closed_gui(self._gen, reason)

    def _feed_local(self, line: str) -> None:
        """只写本地模型，不发给远端。"""
        try:
            self.view.model.feed(("\r\n" + line + "\r\n").encode("utf-8"))
            self.view._request_update()
        except Exception:
            pass

    def reconnect(self) -> None:
        self._retry_timer.stop()
        self._retry_index = 0
        self._connect_started_at = None
        self._boot_waiting = False
        self._gen += 1
        self._teardown_session()
        if not harness.vm_running():
            self._vm_running = False
            self._set_state("no_vm")
            return
        self._vm_running = True
        self._begin_connect()

    def _teardown_session(self) -> None:
        session = self._session
        self._session = None
        try:
            self.view.shutdown()
        except Exception:
            pass
        if session is not None and not getattr(session, "closed", False) \
                and not getattr(session, "_closed", False):
            try:
                session.close()
            except Exception:
                pass

    def shutdown(self) -> None:
        """幂等收摊：停定时器、关对话框、关会话（join 线程）。"""
        if self._shutting_down:
            return
        self._shutting_down = True
        self._gen += 1
        self._retry_timer.stop()
        self._vm_timer.stop()
        self._close_window()
        self._teardown_session()

    # ---- 事件 --------------------------------------------------------- #
    def showEvent(self, event) -> None:                  # noqa: N802
        super().showEvent(event)
        if self._shutting_down:
            return
        self.refresh_pack()
        self._update_overflow()
        if not self._vm_timer.isActive():
            self._vm_timer.start()
        if self._vm_running and self._auto_connect_enabled():
            if self._boot_waiting and self.state == "connecting":
                # 收起面板会停掉重试计时器。恢复时保留本次开机等待的起点。
                if not self._retry_timer.isActive():
                    self._schedule_retry()
            elif self.state in ("no_vm", "closed", "failed"):
                self._start_auto_connect()

    def hideEvent(self, event) -> None:                  # noqa: N802
        self._retry_timer.stop()
        self._vm_timer.stop()
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:                # noqa: N802
        super().resizeEvent(event)
        self._update_overflow()

    def _update_overflow(self) -> None:
        cramped = self.width() < OVERFLOW_WIDTH
        if hasattr(self, "external_btn"):
            self.external_btn.setVisible(not cramped)
            self.newwin_btn.setVisible(not cramped)
            self.more_btn.setVisible(cramped)

    def eventFilter(self, obj, event) -> bool:           # noqa: N802
        if (obj is self.view and event.type() == QEvent.KeyPress
                and self.state in ("closed", "failed", "no_vm")
                and event.key() in (Qt.Key_Return, Qt.Key_Enter)):
            self.reconnect()
            return True
        return super().eventFilter(obj, event)

    def focus_view(self) -> None:
        self.view.setFocus(Qt.OtherFocusReason)

    # ---- 在外部终端打开 ------------------------------------------------ #
    @staticmethod
    def _external_argv() -> list:
        return [sys.executable, os.path.join(harness.ROOT, "scripts", "dpctl.py"),
                "shell"]

    def open_external_terminal(self) -> bool:
        argv = self._external_argv()
        self._hint(T.STATUS_TERM_OPENING_LOG)
        if sys.platform.startswith("win"):
            flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            self._external_proc = subprocess.Popen(argv, creationflags=flags)
            return True
        for name, prefix in (("x-terminal-emulator", ["-e"]),
                             ("gnome-terminal", ["--"]),
                             ("konsole", ["-e"]),
                             ("xterm", ["-e"])):
            if shutil.which(name):
                self._external_proc = subprocess.Popen([name] + prefix + argv)
                return True
        try:
            QApplication.clipboard().setText(" ".join(argv))
        except Exception:
            pass
        self._hint(T.STATUS_TERM_EXTERNAL_FAILED_LOG)
        return False

    # ---- 在新窗口打开 -------------------------------------------------- #
    def open_new_window(self) -> TerminalWindow:
        if self._window is not None:
            self._window.raise_()
            self._window.activateWindow()
            return self._window
        self._window = TerminalWindow(self)
        self._window.show()
        return self._window

    def _return_view_from_window(self, window: TerminalWindow) -> None:
        if self._window is not window:
            return
        self._window = None
        window._layout.removeWidget(self.view)
        self._view_layout.addWidget(self.view, 1)
        self.view.show()
        window.deleteLater()

    def _close_window(self) -> None:
        window = self._window
        if window is not None:
            self._window = None
            window._layout.removeWidget(self.view)
            self._view_layout.addWidget(self.view, 1)
            self.view.show()
            window.close()
            window.deleteLater()
