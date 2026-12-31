"""M2/U5：控制台主窗口：装配、信号、生命周期与 re-export（自 window.py 拆出；基线 f6c3448）。"""

from __future__ import annotations

from __future__ import annotations
import os
import re
import posixpath
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional
from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QImage, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QFileDialog, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget,
                               QSlider,
                               QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QSizePolicy, QSplitter, QStackedWidget, QStatusBar,
                               QToolBar, QToolButton, QVBoxLayout, QWidget,
                               QWidgetAction, QFrame, QScrollArea, QGridLayout)
from ..backends.base import BUTTON_LEFT, BUTTON_RIGHT, crop_rect
from ..core import events as ev
from ..core import logging as vlog
from ..core import probe as P
from ..core import rules as R
from ..input import mapper
from ..input.grab import PointerGrab
from ..input.keymap import KeyMapper
from ..view import scaling
from ..view.canvas import Canvas
from ..view.frame_relay import FrameRelay
from . import harness
from . import texts as T
from . import theme
from .bwrap_view import BwrapView
from .split_button import SplitToolButton
from .tabs import ScrollableTabs
from .terminal_panel import TerminalPanel
from bwrap_launch import DIRECT_INIT_PACKS

from .window_bwrap import BwrapMixin
from .window_developer import DeveloperMixin
from .window_status import StatusMixin
from .window_toolbar import ToolbarMixin
from .window_actions import ActionsMixin
from .window_view import ViewMixin
from .pages.common import PagesCommonMixin
from .pages.serial import SerialMixin
from .pages.command import CommandMixin
from .pages.files import FilesMixin
from .pages.machine import MachineMixin
from .pages.bluetooth import BluetoothMixin
from .pages.sound import SoundMixin
from .window_const import *          # noqa: F401,F403  (re-export)
from .window_pure import (          # noqa: F401  (re-export)
    _EmptyPane, _age_text, _crop_image_file, _size_text, _wrap_hard, _zoom_text, amr_target, app_adapt_note, app_missing_ls_cmd, disk_full_note, escape_tap_point, fresh_warning_text, identity_note, open_path, owner_display, parse_bt_report, parse_snd_report, set_kind, snd_report_cmd, space_note)
from .window_status import (        # noqa: F401  (re-export)
    Item, StatusBadge, StatusInput, _crop_tooltip, _diag_entries, status_items)


class UiBridge(QObject):
    """后端/工作线程 → UI 线程的转接。emit 在别的线程，Qt 自动排队到此对象所在线程。"""
    frame = Signal(object)
    resolution = Signal(int, int)
    state = Signal(str, str)
    shot = Signal(str, bool, str)
    decision = Signal(object)
    dpctl = Signal(str, int, str)
    miniapp_started = Signal(int, str)
    dev_line = Signal(object, str)
    dev_exit = Signal(object, int, str)
    shell = Signal(str, int, str)
    file_op = Signal(str, int, str)
    space = Signal(int, str)
    machine = Signal(object)             # 「配置」页的客机侧读数（内存 / CPU / 文件系统）
    machine_note = Signal(str, int, str)  # 「配置」页动作的回执（改参数 / 扩容 / resize2fs）
    bt = Signal(str, int, str)           # 「蓝牙」页的回执（刷新 / 开关 / 扫描 / 连断）
    snd = Signal(int, str, int, str)     # 「声音」页的回执（代次 / 刷新 / 测一下 / 音量）
    backup_failed = Signal(str)           # 重建前备份失败（原因）


class ConsoleWindow(BwrapMixin, DeveloperMixin, StatusMixin, ToolbarMixin, ActionsMixin, ViewMixin, PagesCommonMixin, SerialMixin, CommandMixin, FilesMixin, MachineMixin, BluetoothMixin, SoundMixin, QMainWindow):
    """控制台主窗口：装配 + 生命周期（其余方法在各自的 mixin 里）。"""

    def __init__(self, cfg, session, pack: Optional[str] = None,
                 *, autostart: bool = True, width_source=None) -> None:
        super().__init__()
        self.setMinimumWidth(WINDOW_MIN_WIDTH)
        # U4b 0.1：再矮就成一条缝了；420 仍够滚动区里的内容用。
        self.setMinimumHeight(WINDOW_MIN_HEIGHT)
        # U4d A1：宽度来源的注入点。生产为 None（走 QFontMetrics）；
        # 测试传 FixedWidths —— 宽度表不依赖机器上的字体度量。
        self._width_source = width_source
        self.cfg = cfg
        self.session = session
        self.pack = pack or harness.current_pack()
        # 开局就把颜色通道对齐到这台（`__main__` 也设了一次，但窗口可以带着
        # 与 args 不同的 pack 构造 —— 两个值不许各说各话）。
        session.set_swap_rb(harness.swap_rb(self.pack))
        self.keymap = KeyMapper(cfg.get("input.keymap"))
        self._pointer_mode = "absolute"
        self._decision: Optional[R.Decision] = None
        self._probe: Optional[P.Probe] = None
        self._packs: list = []
        self._pending_pack = ""                         # 「关机并切到 X」里那个 X（回执来了才生效）
        self._prev_bridge_pids: Optional[tuple] = None   # F4：记集合，不记一个 int
        self._prev_holder_pid: Optional[int] = None
        self._probe_busy = False                          # 上一轮探针没回来就不起新的
        self._shell_busy = False                          # 窗口内 shell 同时只跑一条
        self._shell_job = None                            # T3：当前命令句柄（可取消）
        self._file_busy_flag = False                      # 「文件」页同时只跑一个取/放/装
        self._bt_busy = False                             # 「蓝牙」页同时只跑一条命令
        self._snd_job = None                              # 「声音」页当前命令（可中断）
        self._snd_gen = 0                                 # 声音页代次：旧命令的回执不认
        self._last_flags_key = ""
        # 后端报上来的连接状态（`""` = 还没收到过任何一次 STATE 事件，**不等于**"没连上"）。
        # `_on_state` 以前只拿它改指针模式、把 state/detail 整个丢掉，于是"从没连上 QMP"和
        # "连上了但没画面"在界面里是同一句话 —— 见 `_note_flags` 的 `no-frame` 分支。
        self._sess_state = ""
        self._busy = False
        self._init_developer()
        self._standby = False
        self._switching_standby = False
        self._readonly = False
        self._bwrap_view = None
        self._close_after_bwrap = False
        self._closing = False
        self._terminal_open = False
        self._terminal_height = 240
        self._terminal_prev_focus = None
        # 画面是"字盒居中"的（x7 的 960×266 塞进 960×541 的画布，上下各一大条黑边）。
        # 画布上任何一点都会被 `screen_to_guest` **钳到画面边缘**再发出去 —— 于是点黑边等于
        # 在画面最上/最下一行上点了一下，人看到的就是"点在画面外，客机却动了，还动错地方"。
        # 所以要在"画面外"这一层挡住，而不是让钳位替人决定（`mapper.inside()` 本来就有）。
        self._touch_active = False    # 这一按是从画面内开始的（后续滑到画面外也要把抬起发出去）
        self._back_swipe_active = False   # 右键返回手势正在发（期间的鼠标事件一律不转发）
        self._self_size = (0, 0)      # 我们最后一次"打算"的尺寸
        self._full_frame = False      # G1 D5：缩放菜单里的「显示整帧」
        self._shot_rect = None        # G1 D5：本次存图要裁的帧坐标矩形
        self._expect_resize = False   # 刚请求过 resize：下一个事件是我们的，不是用户的
        self._user_sized = False      # 用户拖过窗口，之后只改画布不改窗口
        # U4a.1 B3：用户改过高度之后，换包/缩放/帧/侧栏都不许再改高度（宽度仍可跟包走）。
        self._height_locked = False
        self._initial_clamped = False     # 首次 show 夹到屏幕可用高度，之后不再替用户决定
        self._refit_next_frame = False  # 换过设备：下一帧按新面板重新套窗口（见 `_on_frame`）
        self._started_at = time.time()
        self._paused = False                              # 「暂停画面」开关
        self._auto_paused = False                         # 窗口最小化时自动停取帧
        self._minimized = False                           # 最小化期间探针也停
        self._zoom = None                                 # None = 适合窗口（`39` §4.2 的缩放档位）
        self._frame_gaps = deque(maxlen=24)               # 取帧节奏（我们自己量的 ms）
        self._last_frame_t = 0.0
        self._frame_check_at = 0.0
        self._gap_discard = False     # True = 下一帧的间隔**不当节奏样本**（跨暂停边界用）
        self._rate_text = ""          # 最后一次写进工具条的那串字（1 s 心跳靠它省重排）

        self._set_title()
        # U4b 0.4：溢出重算的两个延迟槽。用窗口自己的 QTimer（而不是
        # QTimer.singleShot）——窗口销毁时定时器随之取消，不会在被 deleteLater 之后
        # 再回调到已删除的 QToolBar 上。
        self._overflow_timer = QTimer(self)
        self._overflow_timer.setSingleShot(True)
        self._overflow_timer.timeout.connect(self._on_layout_tick)
        self._overflow_late_timer = QTimer(self)
        self._overflow_late_timer.setSingleShot(True)
        self._overflow_late_timer.timeout.connect(self._on_layout_tick)

        self._build_chrome()
        self._build_toolbar()
        self._build_status()
        self._build_drawer()

        self.bridge = UiBridge()
        self._frame_relay = FrameRelay(self.bridge)
        session.bus.on(ev.FRAME, self._frame_relay.submit)
        session.bus.on(ev.RESOLUTION, self.bridge.resolution.emit)
        session.bus.on(ev.STATE, self.bridge.state.emit)
        session.bus.on(ev.SHOT, self.bridge.shot.emit)
        self.bridge.frame.connect(self._on_frame)
        self.bridge.resolution.connect(self._on_resolution)
        self.bridge.state.connect(self._on_state)
        self.bridge.shot.connect(self._on_shot)
        self.bridge.decision.connect(self._on_decision)
        self.bridge.dpctl.connect(self._on_dpctl)
        self.bridge.dev_line.connect(self._on_dev_line)
        self.bridge.dev_exit.connect(self._on_dev_exit)
        self.bridge.miniapp_started.connect(self._on_miniapp_started)
        self.bridge.shell.connect(self._on_shell)
        self.bridge.file_op.connect(self._on_file_op)
        self.bridge.space.connect(self._on_space)
        self.bridge.machine.connect(self._on_machine)
        self.bridge.machine_note.connect(self._on_machine_note)
        self.bridge.bt.connect(self._on_bt)
        self.bridge.snd.connect(self._on_snd)
        self.bridge.backup_failed.connect(self._fresh_backup_failed)

        self.canvas.mouse_moved.connect(self._on_mouse_move)
        self.canvas.mouse_pressed.connect(self._on_mouse_press)
        self.canvas.mouse_released.connect(self._on_mouse_release)
        self.grab = PointerGrab(self.canvas)

        self._probe_timer = QTimer(self)
        self._probe_timer.timeout.connect(self._kick_probe)
        self._serial_timer = QTimer(self)
        self._serial_timer.timeout.connect(self._refresh_serial)
        # 「取帧」一格**必须**有东西在断流之后来敲它一次。旧写法只在帧到达和按暂停时刷，
        # 于是流一断，那一格就停在最后量到的数上、永远用现在时报一个已经结束的节奏
        # （Q64 第一条）。这一跳不读文件、不探活、不开进程，只做一次减法 + 条件 setText。
        self._rate_timer = QTimer(self)
        self._rate_timer.timeout.connect(self._refresh_rate_label)
        # U4b 0.4：测试传 autostart=False，不启定时器、不排首轮探针 ——
        # 测试不再依赖真实定时器，也不需要 monkeypatch 方法名。
        if autostart:
            self._probe_timer.start(PROBE_INTERVAL_MS)
            self._serial_timer.start(SERIAL_INTERVAL_MS)
            self._refresh_serial()
            self._rate_timer.start(RATE_TICK_MS)
            QTimer.singleShot(0, self._kick_probe)
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._on_focus_changed)

    def _build_chrome(self) -> None:
        self.canvas = Canvas(self.cfg)
        self.canvas.setMinimumHeight(160)     # U4a.1 B2：画布可缩，但不许缩到看不见
        self.empty = _EmptyPane()
        self.stack = QStackedWidget()
        self.stack.setMinimumHeight(160)
        self.stack.addWidget(self.canvas)
        self.stack.addWidget(self.empty)

        self.drawer = QWidget()
        self.drawer.setObjectName("drawer")       # QSS 只在这里给抽屉上底色 + 左侧 hairline
        self.drawer.setMinimumWidth(300)
        self.drawer.setMaximumWidth(420)
        self._drawer_open = True

        # T3 3.1：左列改成垂直 QSplitter（上画布、下终端面板）；右列侧栏保持整高。
        self.left_split = QSplitter(Qt.Vertical, self)
        self.left_split.setObjectName("leftSplit")
        self.left_split.setChildrenCollapsible(False)
        self.terminal_panel = TerminalPanel(
            self.left_split, cfg=self.cfg, pack_getter=lambda: self.pack)
        self.terminal_panel.setVisible(False)
        self.left_split.addWidget(self.stack)
        self.left_split.addWidget(self.terminal_panel)
        self.left_split.setStretchFactor(0, 1)
        self.left_split.setStretchFactor(1, 0)
        self.left_split.splitterMoved.connect(self._on_splitter_moved)

        central = QWidget()
        lay = QHBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.left_split, 1)
        lay.addWidget(self.drawer, 0)
        self.pages = QStackedWidget()
        self.pages.addWidget(central)
        self.setCentralWidget(self.pages)

    def _set_title(self) -> None:
        """`39` §2 #4：标题里不出现内部词（"设备视图"是 `view` 的名字），只写包名。"""
        self.setWindowTitle(T.dlg_main_title(self.pack) if self.pack else T.DLG_MAIN_TITLE)

    def _build_drawer(self) -> None:
        """U4a 1.5：顶部杂物区整块删除，右侧栏顶部直接是标签页。

        U4a.1 B2：每页再包一层 QScrollArea —— 页面内容再长也不许撑高窗口最小高度。
        """
        lay = QVBoxLayout(self.drawer)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tabs = ScrollableTabs(self.drawer)
        self.tabs.strip.reduce_motion = bool(
            self.cfg.get("display.reduce_motion", False))
        self.serial = self._log_pane()
        self.serial.setMaximumBlockCount(4000)
        self.serial_page = self._scroll_page(self.serial)
        self.tabs.addTab(self.serial_page, T.TB_TAB_SERIAL_LABEL)
        self.applog = self._build_applog()
        self.applog_page = self._scroll_page(self.applog)
        self.tabs.addTab(self.applog_page, T.TB_TAB_APP_LABEL)
        self.shell_page = self._scroll_page(self._build_shell())
        self.tabs.addTab(self.shell_page, T.TB_TAB_CMD_LABEL)
        self.files_page = self._scroll_page(self._build_files())
        self.tabs.addTab(self.files_page, T.TB_TAB_FILE_LABEL)
        self.machine_page = self._scroll_page(self._build_machine())
        self.tabs.addTab(self.machine_page, T.TB_TAB_MACHINE_LABEL)
        self.bt_page = self._scroll_page(self._build_bt())
        self.tabs.addTab(self.bt_page, T.TB_TAB_BT_LABEL)
        self.snd_page = self._scroll_page(self._build_snd())
        self.tabs.addTab(self.snd_page, T.TB_TAB_SOUND_LABEL)
        self.tabs.setTabToolTip(0, T.TIP_TAB_SERIAL_TIP)
        self.tabs.setTabToolTip(2, T.TIP_TAB_CMD_TIP)
        self.tabs.setTabToolTip(3, T.TIP_TAB_FILE_TIP)
        self.tabs.setTabToolTip(4, T.TIP_TAB_MACHINE_TIP)
        self.tabs.setTabToolTip(5, T.TIP_TAB_BT_TIP)
        self.tabs.setTabToolTip(6, T.TIP_TAB_SOUND_TIP)
        # `39` §2 #2：三页全空时别把人扔在一个空画布上 —— 默认停在唯一的**可交互**那页。
        self.tabs.setCurrentIndex(2)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        lay.addWidget(self.tabs)

    def _focus_order(self) -> list:
        """Tab 链：工具条 → 画面 → 标签页 → 当前页控件 → 其余可聚焦控件。"""
        chain = [b for b in self.toolbar.findChildren(QToolButton)
                 if b.isVisible() and b.isEnabled()
                 and b.focusPolicy() != Qt.NoFocus]
        chain += [self.canvas, self.tabs.tabBar()]
        page = self.tabs.currentWidget()
        if page is not None:
            for widget in page.findChildren(QWidget):
                if (widget.isVisible() and widget.isEnabled()
                        and widget.focusPolicy() != Qt.NoFocus):
                    chain.append(widget)
        for widget in self.findChildren(QWidget):
            if (widget not in chain and widget.isVisible() and widget.isEnabled()
                    and widget.focusPolicy() != Qt.NoFocus):
                chain.append(widget)
        return chain

    def focusNextPrevChild(self, next: bool) -> bool:       # noqa: N802
        order = self._focus_order()
        if not order:
            return False
        current = QApplication.focusWidget()
        try:
            index = order.index(current)
        except ValueError:
            index = -1
        step = 1 if next else -1
        for i in range(1, len(order) + 1):
            widget = order[(index + step * i) % len(order)]
            if widget.isVisible() and widget.isEnabled():
                widget.setFocus(Qt.TabFocusReason)
                return True
        return False

    def _on_tab_changed(self, index: int) -> None:
        """进「配置」页刷一次读数：这一页的数**全是别人的动作改的**（起机、关机、扩容），
        停在原地的话"改了没生效"就只能靠猜。"""
        if self.tabs.widget(index) is getattr(self, "machine_page", None):
            self._refresh_machine()

    def _toggle_drawer(self, on: bool) -> None:
        # bwrap 页在前时右侧栏属于控制台页（已被 QStackedWidget 藏起来）：Ctrl+B 的
        # QAction 快捷键仍会触发，这里让它彻底无动作，避免回到控制台页时侧栏莫名关掉。
        if self._bwrap_view:
            self.act_drawer.setChecked(self._drawer_open)
            return
        self._drawer_open = bool(on)
        self.drawer.setVisible(self._drawer_open)
        self.act_drawer.setText(T.TB_SIDEBAR_BTN if self._drawer_open else T.TB_SIDEBAR_CLOSED_LABEL)

    # ---- T3：底部终端面板 --------------------------------------------- #
    def _toggle_terminal(self, on: bool) -> None:
        """工具条「终端」与 Ctrl+`。bwrap 页在前时不生效、也不报错。"""
        if self._bwrap_view:
            self.act_terminal.setChecked(self._terminal_open)
            return
        self._set_terminal_open(bool(on))

    def _set_terminal_open(self, open_: bool) -> None:
        if open_ == self._terminal_open:
            self.act_terminal.setChecked(self._terminal_open)
            return
        if open_:
            self._terminal_prev_focus = QApplication.focusWidget()
            self.terminal_panel.refresh_pack()
            self.terminal_panel.setVisible(True)
            self._terminal_open = True
            self.act_terminal.setChecked(True)
            self._apply_terminal_height()
            self.terminal_panel.set_vm_running(self._current_vm_running())
            self.terminal_panel.focus_view()
        else:
            self._remember_terminal_height()
            self.terminal_panel.setVisible(False)
            self._terminal_open = False
            self.act_terminal.setChecked(False)
            prev = self._terminal_prev_focus
            self._terminal_prev_focus = None
            if prev is not None and prev.isVisible() and prev.isEnabled():
                prev.setFocus(Qt.OtherFocusReason)

    def _current_vm_running(self) -> bool:
        dec = self._decision
        if dec is None:
            return False
        return dec.view not in (R.VIEW_VM_DOWN, R.VIEW_NO_PACK)

    def _apply_terminal_height(self) -> None:
        total = self.left_split.height()
        if total <= 0:
            total = max(1, self.height())
        max_panel = max(120, total - 160)
        cap = max(120, int(self.height() * 0.7))
        height = max(120, min(self._terminal_height, max_panel, cap))
        self.left_split.setSizes([max(160, total - height), height])

    def _remember_terminal_height(self) -> None:
        if self.terminal_panel.height() >= 120:
            self._terminal_height = self.terminal_panel.height()

    def _on_splitter_moved(self, *_args) -> None:
        if self._terminal_open:
            self._remember_terminal_height()

    def _kick_probe(self) -> None:
        """起一轮探针。**上一轮没回来就不起新的**。

        5 s 到点时上一轮可能还在跑（宿主 SSH 握手 ~0.45 s + guest 脚本），重叠起来会在
        后台线程读、在 UI 线程写同一份"上次的桥/持有者 pid" —— 那是数据竞争。
        宁可少采一轮，也不要两轮同时改状态。
        """
        if self._closing or self._probe_busy or self._minimized or self._saving_snapshot:
            return
        self._probe_busy = True
        threading.Thread(target=self._probe_worker, name="probe", daemon=True).start()

    def _probe_worker(self) -> None:
        try:
            # 待机时客机不会处理 SSH 或串口请求。只读宿主侧的进程和待机标记。
            standby_pid = harness.standby_pid()
            pr = P.Probe() if standby_pid else P.collect(harness.probe_transport)
            if self._closing or self._saving_snapshot:
                return
            other = harness.qmp_owner(exclude_pid=os.getpid())
            sig = R.Signals(
                # 首次只检查文件是否存在，在探针线程内等这次扫描完成。
                # 否则首轮总会拿到空表，启动按钮要再等一轮定时器。
                packs=harness.packs(refresh=not harness.packs_known()),
                packs_known=harness.packs_known(),
                pack=self.pack or "",
                vm_running=harness.vm_running(),
                standby_pid=standby_pid,
                frames_ok=self.canvas.has_frame,
                other_owner=other or "",
                serial_state_error=harness.serial_state_unavailable(),
                ui_started_hint=harness.ui_started_hint(),
                probe=pr.values,
                probe_ok=pr.ok,
                prev_bridge_pids=self._prev_bridge_pids,
                prev_holder_pid=self._prev_holder_pid,
            )
            if not self._closing:
                self.bridge.decision.emit((sig, pr))
        finally:
            self._probe_busy = False

    def _on_decision(self, payload) -> None:
        if self._closing or self._saving_snapshot or self._switching_standby:
            return
        sig, pr = payload
        if sig.standby_pid != harness.standby_pid():
            # 请求在传输途中完成，不能用旧的“运行中”画面盖掉待机提示，反之亦然。
            self._kick_probe()
            return
        dec = R.decide(sig)
        # 本轮的记忆写回（F4：桥记**集合**；#25 的 pid 事件只作信息位）
        if dec.next_bridge_pids:
            self._prev_bridge_pids = dec.next_bridge_pids
        if dec.next_holder_pid is not None:
            self._prev_holder_pid = dec.next_holder_pid
        self._probe = pr
        self._decision = dec
        self._packs = sig.packs
        self._refresh_pack_menu()         # 里面有 sig 闸门：没变就只是比一次元组
        self._refresh_identity(pr)
        self._apply_decision(dec)
        self._render_status(dec)

    def _apply_decision(self, dec: R.Decision) -> None:
        # F7：**接管视图的唯一资格是"没有帧可画"**。有帧就画帧，警告一律不擦画面。
        if dec.view == R.VIEW_BOOTING:
            if self.canvas.has_frame:
                self.stack.setCurrentWidget(self.canvas)   # 画面还在动就别拿 6~7 分钟的空态盖它
            else:
                self.empty.set_content(self._empty_content(dec))
                self.stack.setCurrentWidget(self.empty)
        elif dec.view == R.VIEW_NONE:
            self.stack.setCurrentWidget(self.canvas)       # 没帧时画布自己会说"等待虚拟机画面…"
        else:
            self.empty.set_content(self._empty_content(dec))
            self.stack.setCurrentWidget(self.empty)
        self._sync_standby(dec)
        self.act_start.setEnabled(self._can_start(dec))
        self._developer_button(self._can_start(dec))
        running = dec.view not in (R.VIEW_VM_DOWN, R.VIEW_NO_PACK)
        if hasattr(self, "terminal_panel"):
            self.terminal_panel.set_vm_running(running)
        if hasattr(self, "btn_start"):
            set_kind(self.btn_start, "secondary" if running else "primary")
        st_fast = harness.fast_status(self.pack)
        self.act_fast.setEnabled(bool(st_fast.get("ready")) and self._can_start(dec))
        self.act_fast.setToolTip(
            T.TIP_FAST_TIP if st_fast.get("ready")
            else T.TIP_FAST_MISSING_TIP)
        _, state_size = harness.state_image(self.pack or "")
        self.act_fast_save.setEnabled(not running and not self._busy and state_size > 0
                                      and bool(self.pack))
        self.act_fast_save.setToolTip(
            T.TIP_FAST_SAVE_RUNNING_TIP if running
            else T.TIP_FAST_SAVE_TIP)
        self.act_stop.setEnabled(running and not self._busy)
        self.act_restart.setEnabled(running and not self._busy)
        self.btn_cut.setEnabled(running and not self._busy)
        # 重建状态盘：必须**关机**才能做（盘正被 QEMU 用着），且盘得真的存在
        _, size = harness.state_image(self.pack or "")
        self.btn_fresh.setEnabled(not running and not self._busy and size > 0)
        self.act_shot.setEnabled(self.canvas.has_frame)
        # 应急键与存图同一条件：得有画面才点得着；只读视图不注入任何输入
        self.act_escape.setEnabled(self.canvas.has_frame and not self._readonly and not self._standby)
        self._note_flags(dec)

    def _can_start(self, dec: R.Decision) -> bool:
        if self._busy or self._dev_job is not None:
            return False
        if dec.view in (R.VIEW_NONE, R.VIEW_BOOTING, R.VIEW_QMP_BUSY, R.VIEW_STANDBY):
            return False                    # VM 已经在跑（哪怕画不出来 / 被别的实例占着）
        if not self._packs:                 # #28：缺镜像时不许出现「启动」
            return False
        if self.pack:
            return any(p.get("name") == self.pack and p.get("ready") for p in self._packs)
        return any(p.get("ready") for p in self._packs)

    def _note_flags(self, dec: R.Decision) -> None:
        """警告进抽屉（F7）：视图只画帧，警告不擦画面，正文与出口放抽屉。

        去重键**故意不含数字**：旧写法拿整句话当键，可 `corefile 626` 每轮都在涨
        （a6pro 的 Capframe 日志实测 0.86 个/秒）→ 键永远在变 → **每 5 s 追加一行一模一样的
        警告**（实测截图 `vm/_qwen_ui_after.png` 抽屉里连着 10 行）。键只记"哪几档在响"，
        数字归状态栏那一格（它是活的，日志不是）。
        """
        texts, keys = [], []
        for f in dec.flags:
            if f.code == R.FLAG_TOUCH:
                reason = self._touch_reason(f.vars.get("reason"), f.vars.get("tp"))
                texts.append(T.status_touch_note(reason))
                keys.append(f"touch:{reason}")
            elif f.code == R.FLAG_DISK_FULL:
                note, branch = disk_full_note(f.vars.get("state_pct"),
                                              f.vars.get("core_count"))
                texts.append(note)
                keys.append(KEY_DISK_FULL + branch)
            elif f.code == R.FLAG_APP_MISSING:
                ids = f.vars.get("apps_ids") or []
                texts.append(T.status_apps_note(f.vars.get('apps_bad'), f.vars.get('apps_total')))
                # 键里放**是哪几条**、不放条数（Q49 那条：会动的数字进键 = 每轮重播一句）。
                # ids 由探针截到 12 条，超出的算不进键也无妨：条数那一格是活的。
                keys.append("app-missing:" + ",".join(sorted(ids)))
            elif f.code == R.FLAG_STATE_RO:
                texts.append(T.STATUS_STATE_UNAVAILABLE_LOG)
                keys.append(f.code)
            elif f.code == R.FLAG_NO_FRAME:
                # **两件事不许混成一句**。旧文案一律说"QMP 通了但没有画面"，可判据 `frames_ok`
                # 就是 `canvas.has_frame`（`:703`），"**从没连上**"也走这一支 —— 实测：没起 VM 的
                # 控制台在后台重连了 22 次（`vm/_qwen_ui_am.out` 07:17 起每 7 s 一条），
                # 界面还在说"QMP 通了"。而 `_on_state` 本来收得到真状态，只是以前把它丢了。
                if self._sess_state == "connected":
                    texts.append(T.STATUS_FRAME_NO_QMP_LOG)
                elif not self._sess_state:
                    texts.append(T.STATUS_FRAME_NO_LINK_LOG)
                else:
                    retry = (T.STATUS_RECONNECTING_STATE
                             if self.cfg.get("connection.reconnect.enabled", True)
                             else T.STATUS_RECONNECT_DISABLED_LOG)
                    texts.append(T.status_frame_note(retry))
                coarse = ("connected" if self._sess_state == "connected"
                          else "unknown" if not self._sess_state else "down")
                # 键里只放**粗档**，不放 `_sess_state` 原值：实测没 VM 时后端在
                # `connecting` ↔ `disconnected` 之间每 ~3 s 抖一次（`vm/_qwen_state.py`），
                # 原值进键 = 每 3 s 重播一条警告 —— 正是 Q49 刚修掉的那个形状（那次是键里
                # 含一个每轮都在涨的数字）。三档文案与三档键**一一对应**，不会说了另一件事。
                # ⚠ "一一对应"查过依据：这项**在 SCHEMA 里**（`config.py:75`，标签「断线自动重连」），
                # 老客户端 `view/window.py:407` 的设置面板能改它 —— 但控制台不挂那个面板
                # （grep `SettingsDialog` 在 `vmgui/console/` 零命中），且后端只在建会话时读一次
                # （`qmp.py:196`）。哪天给控制台加设置入口，这一档必须并进键，否则关掉重连后
                # 抽屉还挂着"会自己重连"那句旧话。
                keys.append(f"no-frame:{coarse}")
            elif f.code == R.FLAG_UI_STARTING:
                texts.append(T.STATUS_TOUCH_UI_STARTING_LOG)
                keys.append(f.code)
            elif f.code == R.FLAG_BRIDGE_RESTARTED:
                texts.append(T.STATUS_TOUCH_PID_CHANGED_LOG)
                keys.append(f.code)
        # 现象 A：通道在、却一个键都没回来 —— 既不出平安也不出故障，说出来就够
        probe = self._probe
        if probe is not None and probe.ok != "no-shell" and not probe.values:
            texts.append(T.STATUS_PROBE_EMPTY_LOG)
            keys.append("probe-empty")
        if harness.packs_state() == "failed":
            texts.append(T.status_pack_list_failed_note(harness.packs_error()))
            keys.append("packs-failed")
        # 放在去重早退**之前**。⚠ 今天这两种放法**行为一致**（千问拿错位版实测过）：键里含
        # `disk-full:<branch>`，所以"可见性要变"必然伴随"键要变"，早退那条路永远走不到不一致。
        # 还是放前面，是因为它让可见性**只依赖 `dec.flags`**，不必再借"日志没被去重"这条运气 ——
        # 哪天键的组成一改（比如把 branch 摘出去），错位版会悄悄坏而测试照样绿。
        self.btn_corefile.setVisible(any(f.code == R.FLAG_DISK_FULL for f in dec.flags))
        self.btn_apps.setVisible(any(f.code == R.FLAG_APP_MISSING for f in dec.flags))
        key = " | ".join(keys)
        if key == self._last_flags_key:
            return
        self._last_flags_key = key
        if texts:
            self._log_append(T.STATUS_WARNING_PREFIX_LOG + " | ".join(texts))

    def _empty_content(self, dec: R.Decision):
        v = dec.vars
        if dec.view == R.VIEW_STANDBY:
            return ("整机待机", "待机时保留内存和端口。唤醒可继续当前会话。\n退出 QEMU 会结束会话。",
                    [("唤醒整机", self._standby_clicked)])
        if dec.view == R.VIEW_NO_PACK:
            if not self._packs:
                return (T.EMPTY_NO_IMAGE_TITLE,
                        T.EMPTY_NO_PACKS_BODY,
                        [(T.EMPTY_OPEN_PACKS_BTN, self._open_packs),
                         (T.EMPTY_RESCAN_BTN, self._rescan)])
            missing = "、".join(v.get("missing") or [T.EMPTY_MISSING_LABEL])
            return (T.EMPTY_NO_IMAGE_TITLE,
                    T.empty_pack_missing_body(v.get('pack', '?'), missing),
                    [(T.EMPTY_OPEN_PACKS_BTN, self._open_packs),
                     (T.EMPTY_RESCAN_BTN, self._rescan)])
        if dec.view == R.VIEW_VM_DOWN:
            tail = _wrap_hard(harness.serial_tail(40).strip()[-600:])
            # "现在管的是哪台"必须写进正文：标题只说"没在跑"，而下面那格串口尾是**上一次开机**
            # 的日志（可能是别的包）—— 刚换完设备时，不写明目标就会让人以为画面/日志都是新机器的。
            pw, ph = harness.panel(self.pack)
            target = T.empty_target_line(self.pack, pw, ph) if self.pack else ""
            return (T.EMPTY_VM_STOPPED_TITLE,
                    target + T.empty_serial_body(tail),
                    [(T.TB_START_BTN, self._start_clicked), (T.EMPTY_SHOW_SERIAL_BTN, self._focus_serial)])
        if dec.view == R.VIEW_BOOTING:
            up = P.uptime_s(self._probe.values) if self._probe else None
            waited = (T.empty_waited_text(int(up), int(up) >= 60) if up
                      else T.empty_waited_text(
                          int(time.time() - self._started_at), False))
            if dec.has(R.FLAG_UI_STARTING):
                # 有 shell，但笔的界面还没接上触摸 —— 实测起机 ~38 s 空、~185 s 接上
                return (T.empty_boot_waited_text(waited),
                        T.EMPTY_TOUCH_BODY,
                        [])
            return (T.empty_boot_waited_text(waited),
                    T.EMPTY_BOOTING_BODY,
                    [])
        if dec.view == R.VIEW_QMP_BUSY:
            return (T.EMPTY_TAKEOVER_TITLE,
                    T.empty_owner_body(owner_display(v.get('owner'))),
                    [(T.EMPTY_TAKEOVER_BTN, self._take_over), (T.EMPTY_READONLY_BTN, self._readonly_note)])
        # #3/#4/#5 都只是**警告**（F7）：它们不该接管视图 —— 盘 95% 不等于没得看，
        # 触摸坏了更不等于没得看。正文与出口在抽屉里（`_note_flags`），这里不出空态。
        return ("", "", [])

    def _touch_reason(self, reason, tp) -> str:
        """触摸三环的措辞（#46：第四条已从判据里删除，不再有 `bridge-restarted` 这一支）。

        坐标恒 `(0,0)` 只是**排查提示**，不进判据 —— #42 实测"读者会自己关掉已销毁的节点、
        桥回来后同名 pid 重开新节点"，所以"读者还握着旧节点"是推不出来的。
        """
        return {R.RING_NO_BRIDGE: T.STATUS_TOUCH_NO_BRIDGE_STATE,
                R.RING_NO_UINPUT: T.STATUS_TOUCH_NO_UINPUT_STATE,
                R.RING_NO_READER: T.status_touch_reason(tp or T.STATUS_TOUCH_NODE_LABEL)}.get(reason, T.STATUS_TOUCH_UNKNOWN_REASON_LABEL)

    def _note(self, text: str) -> None:
        self._log_append("· " + text)

    def _on_focus_changed(self, _old, new) -> None:
        """Tab 到滚动区里的控件时，把它滚到可见（B2/B4）。"""
        if new is None:
            return
        parent = new.parentWidget()
        while parent is not None and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        if isinstance(parent, QScrollArea):
            parent.ensureWidgetVisible(new, 8, 8)

    def changeEvent(self, event) -> None:
        """最小化时停掉取帧，恢复时回到用户自己的暂停状态。

        取帧每帧要 QEMU 写一份 ~800 KB 的 PPM；窗口不在前台时这份开销白花。
        `session.set_paused` 与「暂停画面」共用同一条通道，所以用 `_auto_paused`
        区分"我替你停的"和"你自己停的"，恢复时不要把人手动勾的暂停也解开。
        """
        if event.type() == QEvent.ActivationChange:
            # U4e C3：窗口失活时暂停标签栏的脉冲/缓动（看不见的呼吸只是白烧 CPU）。
            if hasattr(self, "tabs"):
                self.tabs.strip.set_active(self.isActiveWindow())
        if event.type() == QEvent.WindowStateChange:
            minimized = self.isMinimized()
            if minimized and not self._minimized:
                self._minimized = True
                # 探针每 5 秒扫描一次客机的 /proc/*/fd。窗口最小化时暂停，恢复时补一轮。
                self._probe_timer.stop()
                if not self._paused:
                    self._auto_paused = True
                    self._gap_discard = True
                    self.session.set_paused(True)
            elif not minimized and self._minimized:
                self._minimized = False
                self._probe_timer.start(PROBE_INTERVAL_MS)
                self._kick_probe()
                if self._auto_paused:
                    self._auto_paused = False
                    self._gap_discard = True
                    self.session.set_paused(self._paused or self._standby)
                    self._refresh_rate_label()
        super().changeEvent(event)

    def resizeEvent(self, event) -> None:                       # noqa: N802
        """判"用户拖过窗口"靠**事件序列**，不靠尺寸数值比对。

        三条踩过的坑：

        * 设"self-resize 标志然后在末尾复位"不行：Qt 的 resize 事件可能**延后投递**，
          事件到达时标志早复位了 → 程序自己的 resize 被当成用户拖拽。
        * 拿实际尺寸和请求尺寸**精确**比对也不行：Qt 会因为布局最小尺寸 / 屏幕钳制把请求改掉，
          实测被改掉过 **24 px**（请求 `800x127`，实际 `800x151`）→ 同样误判。
        * `show()` 时 Qt 会先按默认几何摆一次窗口，那时我们还没请求过任何尺寸 —— 不算用户接管。

        所以：**我们一请求 resize，就预期紧接着来一个事件**（不管 Qt 把它钳成多少），
        在那个事件里把基线校正成实际值；此后尺寸再变才算用户拖的。
        """
        super().resizeEvent(event)
        if hasattr(self, "toolbar"):
            # 1.7：放到事件循环末尾做，避免在 resize 里再触发一次 resize（重入）。
            self._defer_overflow()
        w, h = self.width(), self.height()
        if self._expect_resize:
            self._expect_resize = False
            self._self_size = (w, h)        # 校正基线：接受 Qt 的钳制
            return
        if self._self_size == (0, 0):
            return                          # show() 的初始几何，还没请求过任何尺寸
        sw, sh = self._self_size
        if abs(w - sw) <= RESIZE_TOLERANCE_PX and abs(h - sh) <= RESIZE_TOLERANCE_PX:
            self._self_size = (w, h)        # 几像素的布局微调：吸收掉，别累积漂移
            return
        log.debug(LOG_FRAME_SIZE_MISMATCH,
                  w, h, sw, sh, RESIZE_TOLERANCE_PX)
        self._user_sized = True
        if abs(h - sh) > RESIZE_TOLERANCE_PX:
            self._height_locked = True      # 用户自己定了高度，之后任何自动逻辑都不许改

    def showEvent(self, event) -> None:                            # noqa: N802
        """首次显示后工具条才有真实宽度，溢出「⋯」要在那一刻再算一次。"""
        super().showEvent(event)
        if hasattr(self, "tabs"):
            self.tabs.strip.set_active(True)
        if hasattr(self, "toolbar"):
            self._defer_overflow()
            self._defer_overflow()
            # 第一趟可能量到还没套上皮肤的宽度；布局稳定后再算一次（1.7 重入保护不变）。
            self._defer_overflow(150)
        if not self._initial_clamped:
            self._initial_clamped = True
            self._clamp_to_screen()

    def closeEvent(self, event) -> None:                 # noqa: N802
        if self._bwrap_view:
            self._close_after_bwrap = True
            self._bwrap_view.stop()
            event.ignore()
            return
        # 关窗时可能仍在等 SSH。丢弃迟到的探针回执，避免 Qt 退出后发信号。
        self._closing = True
        for timer in (self._probe_timer, self._serial_timer, self._rate_timer):
            timer.stop()
        job = getattr(self, "_shell_job", None)
        if job is not None:
            job.cancel()
        if hasattr(self, "terminal_panel"):
            self.terminal_panel.shutdown()
        self._stop_developer()
        self._resume_display = False
        self.session.stop()
        harness.release_console_pid()
        super().closeEvent(event)

    def keyPressEvent(self, event) -> None:              # noqa: N802
        # F11 全屏必须在窗口这一层消化掉，**不能**落到 keymap：那里 F11 映射成客机键码 87，
        # 按下去只是把 F11 塞给笔（笔不认），人看到的就是"按了 F11 没反应"。
        if event.key() == Qt.Key_F11:
            self._toggle_fullscreen()
            return
        if self.isFullScreen() and event.key() == Qt.Key_Escape:
            self._toggle_fullscreen()                     # 全屏下 Esc 退出（不然只能再按 F11）
            return
        if self._bwrap_view or self._standby:
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key_Tab:
            self.act_drawer.toggle()
            return
        code = self.keymap.code_for(event.key(), event.text())
        if code:
            self.session.key(code, True)
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:            # noqa: N802
        if self._bwrap_view or self._standby:
            super().keyReleaseEvent(event)
            return
        if event.key() == Qt.Key_F11:
            return                       # 按下被我们拿去切全屏了，抬起也不能发给笔（否则笔收到孤立的 key-up）
        code = self.keymap.code_for(event.key(), event.text())
        if code:
            self.session.key(code, False)
        else:
            super().keyReleaseEvent(event)
