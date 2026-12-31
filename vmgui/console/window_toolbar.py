"""M2/U5：工具条：分组、溢出、分隔线、分裂按钮装配（自 window.py 拆出；基线 f6c3448）。"""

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
                               QPushButton, QSizePolicy, QStackedWidget, QStatusBar,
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
from . import harness
from . import texts as T
from . import theme
from .bwrap_view import BwrapView
from .split_button import SplitToolButton
from .tabs import ScrollableTabs
from bwrap_launch import DIRECT_INIT_PACKS

from .window_const import (log, STATUS_BAR_PX, PROBE_INTERVAL_MS, SERIAL_INTERVAL_MS, RATE_STALE_FLOOR_S, RATE_STALE_FACTOR, RATE_TICK_MS, RESIZE_TOLERANCE_PX, KEY_DISK_FULL, BRANCH_DISK_PCT_CORE, BRANCH_DISK_PCT, BRANCH_DISK_CORE, LOG_FRAME_SIZE_MISMATCH, FRESH_CONFIRM_CHOICES, FRESH_ABORT_CHOICES, RESERVED_TERMINAL_SHORTCUTS, TOGGLE_SIDEBAR_SHORTCUT, TERMINAL_SHORTCUT, TOOLTIPS, WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT, DEFAULT_HEIGHT_RATIO, DIALOG_MIN_WIDTH, OVERFLOW_GROUPS, ALWAYS_VISIBLE, SHELL_PLACEHOLDER, SHELL_INPUT_PLACEHOLDER, FILE_DEFAULT_DIR, AMR_FILTER, AMR_SUFFIX, COREFILE_DIR, COREFILE_LS_CMD, TAIL_LINE_MAX, ESCAPE_TAP_RATIO, TAP_HOLD_MS, BACK_SWIPE_STEPS, BACK_SWIPE_STEP_DELAY_S, BACK_SWIPE_DISTANCE_RATIO, BT_REPORT_CMD, BT_UP_CMD, BT_SCAN_CMD, SND_CTL, SND_TONE)
from .window_pure import (set_kind, _wrap_hard, owner_display, fresh_warning_text, disk_full_note, identity_note, app_adapt_note, app_missing_ls_cmd, escape_tap_point, open_path, _size_text, space_note, amr_target, _zoom_text, _age_text, snd_report_cmd, parse_snd_report, parse_bt_report, _EmptyPane, _crop_image_file)
from .window_status import (Item, StatusBadge, StatusInput, _crop_tooltip, _diag_entries, status_items)


class ToolbarMixin:
    """工具条：分组、溢出、分隔线、分裂按钮装配。"""

    def _build_toolbar(self) -> None:
        """U4a 1.1：按视觉规范 v1.1 的第 1、3 条分组，右侧只留「⋯」溢出。

        分组：固件包 ｜ 电源/快照 ｜ 应急与实体键 ｜ 画面（截图/暂停/缩放/右侧栏） ｜ ⋯
        U4b 1.2：「画面间隔」已移到状态栏右侧。
        """
        tb = QToolBar(T.TB_CONSOLE_LABEL, self)
        tb.setMovable(False)
        tb.setFloatable(False)
        self.addToolBar(tb)
        self.toolbar = tb
        self._tb_actions = {}
        self._tb_order = []
        self._tb_separators = []
        self._overflow_collapsed = set()
        self._overflow_sig = None
        self._overflow_busy = False

        def sep():
            a = tb.addSeparator()
            self._tb_separators.append(a)
            self._tb_order.append(f"sep{len(self._tb_separators)}")
            return a

        def put(name, action):
            self._tb_actions[name] = action
            self._tb_order.append(name)
            tb.addAction(action)
            return action

        def put_widget(name, widget):
            action = tb.addWidget(widget)
            self._tb_actions[name] = action
            self._tb_order.append(name)
            return action

        # 1) 固件包
        self._build_pack_menu()
        put_widget("btn_pack", self.btn_pack)
        sep()

        # 2) 启动（分裂）→ 快速启动 → 保存快照 → 关机（分裂）→ 重启
        self._build_start_button()
        put_widget("btn_start", self.btn_start)
        self.act_develop = self._tb_action("小程序开发", self._developer_clicked)
        self._developer_button(False)
        put("act_develop", self.act_develop)
        self.act_fast = self._tb_action(T.TB_FAST_BTN, self._fast_start_clicked)
        self.act_fast.setToolTip(T.TIP_FAST_TIP)
        put("act_fast", self.act_fast)
        self.act_fast_save = self._tb_action(T.TB_FAST_SAVE_BTN, self._fast_save_clicked)
        self.act_fast_save.setToolTip(T.TIP_FAST_SAVE_TIP)
        put("act_fast_save", self.act_fast_save)
        self._build_stop_button()
        put_widget("btn_stop", self.btn_stop)
        self.act_restart = self._tb_action(T.TB_RESTART_BTN, self._restart_clicked)
        put("act_restart", self.act_restart)
        sep()

        # 3) 返回 / 实体键
        self.act_escape = self._tb_action(T.TB_BACK_BTN, self._escape_clicked)
        put("act_escape", self.act_escape)
        self._key_actions = {}
        for _name, _t, _tip in (("home", "Home", T.TB_HOME_TIP),
                                ("vol_down", T.TB_VOLUME_DOWN_LABEL, T.TB_VOLUME_DOWN_TIP),
                                ("vol_up", T.TB_VOLUME_UP_LABEL, T.TB_VOLUME_UP_TIP)):
            _act = self._tb_action(_t, lambda _=False, n=_name: self._send_key(n))
            _act.setToolTip(_tip)
            _act.setProperty("tip_ok", _tip)
            self._key_actions[_name] = _act
            put(_name, _act)
        self._sync_key_actions()
        sep()

        # 4) 画面：截图 / 暂停 / 缩放 / 右侧栏
        self.act_shot = self._tb_action(T.TB_SHOT_BTN, self._shot_clicked)
        put("act_shot", self.act_shot)
        self.chk_pause = QAction(T.TB_PAUSE_LABEL, self, checkable=True)
        self.chk_pause.setToolTip(T.TIP_PAUSE_TIP)
        self.chk_pause.toggled.connect(self._pause_toggled)
        put("chk_pause", self.chk_pause)
        self._build_zoom_menu()
        put_widget("btn_zoom", self.btn_zoom)
        self.act_terminal = self._tb_action(T.TB_TERMINAL_BTN, self._toggle_terminal,
                                            checkable=True)
        self.act_terminal.setToolTip(T.TIP_TERMINAL_TIP)
        self.act_terminal.setShortcuts([QKeySequence(TERMINAL_SHORTCUT),
                                        QKeySequence("F12")])
        self.act_terminal.setChecked(False)
        put("act_terminal", self.act_terminal)
        self.act_drawer = self._tb_action(T.TB_SIDEBAR_BTN, self._toggle_drawer,
                                          checkable=True)
        self.act_drawer.setShortcut(QKeySequence(TOGGLE_SIDEBAR_SHORTCUT))
        self.act_drawer.setChecked(True)
        put("act_drawer", self.act_drawer)
        sep()

        # 右侧：「⋯」溢出（「画面间隔」已移到状态栏，见 U4b 1.2）
        spacer = QWidget(self.toolbar)
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        put_widget("spacer", spacer)
        self._sep_overflow = sep()

        self.overflow_menu = QMenu(self)
        self.btn_overflow = QToolButton(self.toolbar)
        self.btn_overflow.setObjectName("overflowBtn")
        self.btn_overflow.setText("⋯")
        self.btn_overflow.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_overflow.setPopupMode(QToolButton.InstantPopup)
        self.btn_overflow.setMenu(self.overflow_menu)
        self.btn_overflow.setToolTip("更多操作")
        put_widget("btn_overflow", self.btn_overflow)

        # 工具条按钮只在键盘导航时出现焦点环（鼠标点击不抢焦点）。
        for button in tb.findChildren(QToolButton):
            button.setFocusPolicy(Qt.TabFocus)
        self._defer_overflow()

    def _build_start_button(self) -> None:
        """1.2 分裂按钮：主键 = 启动，箭头菜单 = 启动选项。

        M1：bwrap 三个入口是**菜单项**，放在「启动时预加载扫描翻译」之后，
        用一条分隔线隔开；工具条上不出现（宽度表与溢出集合保持合并前不变）。
        """
        self.act_start = self._tb_action(T.TB_START_BTN, self._start_clicked)
        self.start_menu = QMenu(self)
        self.chk_scan = QAction(T.TB_SCAN_LABEL, self, checkable=True)
        self.chk_scan.setToolTip(T.TIP_SCAN_TIP)
        self.chk_scan.setChecked(harness.scan_enabled())
        self.chk_scan.toggled.connect(self._scan_toggled)
        self.start_menu.addAction(self.chk_scan)
        self.start_menu.addSeparator()
        # 槽函数与文案选择都来自 origin/main，只改承载位置（菜单项，不是工具条）。
        self.act_bwrap = self._tb_action(T.TB_BWRAP_BTN, self._start_bwrap)
        self.act_miniapp = self._tb_action(T.TB_MINIAPP_BTN, self._start_miniapp_clicked)
        self.act_miniapp_reuse = self._tb_action(
            T.TB_MINIAPP_REUSE_BTN,
            lambda: self._start_bwrap(choose_amr=True, reuse=True))
        for action in (self.act_bwrap, self.act_miniapp, self.act_miniapp_reuse):
            self.start_menu.addAction(action)
        self.btn_start = SplitToolButton(self.toolbar)
        self.btn_start.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_start.setPopupMode(QToolButton.MenuButtonPopup)
        self.btn_start.setDefaultAction(self.act_start)
        self.btn_start.setMenu(self.start_menu)

    def _build_stop_button(self) -> None:
        """1.2 分裂按钮：主键 = 关机，箭头菜单提供待机、唤醒和立即断电。"""
        self.act_stop = self._tb_action(T.TB_STOP_BTN, self._stop_clicked)
        self.stop_menu = QMenu(self)
        self.act_standby = self._tb_action("整机待机", self._standby_clicked)
        self.act_standby.setEnabled(False)
        self.stop_menu.addAction(self.act_standby)
        self.stop_menu.addSeparator()
        cut_box = QPushButton(T.TB_CUT_BTN, self.stop_menu)
        cut_box.setProperty("kind", "danger")
        self.btn_cut = QWidgetAction(self)
        self.btn_cut.setText(T.TB_CUT_BTN)
        self.btn_cut.setProperty("kind", "danger")
        self.btn_cut.setDefaultWidget(cut_box)
        cut_box.clicked.connect(self.btn_cut.trigger)
        self.btn_cut.setEnabled(False)
        self.btn_cut.triggered.connect(self._cut_clicked)
        self.stop_menu.addAction(self.btn_cut)
        self.btn_stop = SplitToolButton(self.toolbar)
        self.btn_stop.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_stop.setPopupMode(QToolButton.MenuButtonPopup)
        self.btn_stop.setDefaultAction(self.act_stop)
        self.btn_stop.setMenu(self.stop_menu)

    def _on_layout_tick(self) -> None:
        """延迟槽：工具条溢出与状态栏收起一起重算。"""
        self._update_overflow()
        self._update_status_collapse()

    def _defer_overflow(self, ms: int = 0) -> None:
        """在事件循环末尾重算溢出（窗口销毁时定时器一起没，不会回调到死对象）。"""
        timer = self._overflow_late_timer if ms else self._overflow_timer
        timer.start(ms)

    def _update_overflow(self) -> None:
        """1.7：宽度不够时按优先级整组收进「⋯」；有重入保护。"""
        if getattr(self, "_overflow_busy", False) or not hasattr(self, "toolbar"):
            return
        self._overflow_busy = True
        try:
            # 两趟：第一趟把项放回去并触发一次真实布局，第二趟量到的才是带皮肤的宽度。
            for _ in range(2):
                widths = self._item_widths()
                candidates = [set()]
                acc = set()
                for group in OVERFLOW_GROUPS:
                    acc |= set(group)
                    candidates.append(set(acc))
                chosen = candidates[-1]
                for collapsed in candidates:
                    if self._need_width(widths, collapsed) <= self.toolbar.width():
                        chosen = collapsed
                        break
                self._apply_collapse(chosen)
                self.toolbar.layout().activate()
            self._set_overflow_menu(chosen)
            self._sync_separators(chosen)
            self._overflow_collapsed = set(chosen)
            # 「在不在工具条」由 _apply_collapse 的 removeAction/insertAction 决定（QAction 层面）；
            # 控件是否可见是 Qt 布局的结果。随机游走 900..2000 证明 _need_width 的余量足够，
            # Qt 不会再把已放回的项藏起来，所以不再逐个 setVisible(True)（0.3 变异证明其冗余）。
            widget = self.toolbar.widgetForAction(
                self._tb_actions["btn_overflow"])
            if widget is not None:
                widget.setVisible(bool(chosen))
        finally:
            self._overflow_busy = False
        self._hide_ext_button()

    def _item_widths(self) -> dict:
        """先把所有项放回工具条量一次自然宽度 —— 不依赖 QToolBarLayout 的缓存。"""
        self._apply_collapse(())
        tb = self.toolbar
        tb.ensurePolished()
        out = {}
        for name in self._tb_order:
            action = self._tb_actions.get(name)
            widget = tb.widgetForAction(action) if action is not None else None
            if self._width_source is not None:
                out[name] = max(0, int(self._width_source.toolbar_item(name, widget)))
                continue
            if widget is not None:
                widget.ensurePolished()
            out[name] = max(0, widget.sizeHint().width()) if widget is not None else 0
        return out

    def _need_width(self, widths, collapsed) -> int:
        """4 px 栅格 + 工具条左右各 8 px padding 的算术模型（与真窗几何对得上）。"""
        names = []
        for name in self._tb_order:
            if name not in self._tb_actions:
                continue
            if name == "btn_overflow":
                if collapsed:
                    names.append(name)
                continue
            if name in ALWAYS_VISIBLE or name not in collapsed:
                names.append(name)
        total = sum(widths.get(name, 0) for name in names)
        # +38：Qt 的 QToolBarLayout 还额外算左右 padding 与扩展位（实测差 36~40 px）。
        # +56：没有收起项时「⋯」按钮本身也隐形，但 Qt 仍为它预留一个扩展位。
        reserve = 56 if not collapsed else 0
        return total + 8 + 38 + reserve

    def _apply_collapse(self, collapsed) -> None:
        tb = self.toolbar
        present = set(tb.actions())
        for name in self._tb_order:
            if name not in self._tb_actions or name in ALWAYS_VISIBLE:
                continue
            action = self._tb_actions[name]
            want = name not in collapsed
            if want and action not in present:
                self._insert_toolbar_action(name, action)
            elif not want and action in present:
                tb.removeAction(action)

    def _tb_action_for(self, name):
        """`_tb_order` 里的名字 → QAction（分隔线也在 `_tb_order` 里）。"""
        action = self._tb_actions.get(name)
        if action is not None:
            return action
        if name.startswith("sep"):
            try:
                return self._tb_separators[int(name[3:]) - 1]
            except (ValueError, IndexError):
                return None
        return None

    def _insert_toolbar_action(self, name, action) -> None:
        """按 `_tb_order` 的原位插回去，保持分组顺序（含分隔线边界）。"""
        tb = self.toolbar
        try:
            pos = self._tb_order.index(name)
        except ValueError:
            tb.addAction(action)
            return
        present = set(tb.actions())
        for later in self._tb_order[pos + 1:]:
            # 分隔线也要当锚点：否则收起后再放回来，动作会插到分组分隔线的另一边，
            # 视觉上变成「两条相邻分隔线」。
            nxt = self._tb_action_for(later)
            if nxt is not None and nxt in present:
                tb.insertAction(nxt, action)
                return
        tb.addAction(action)

    def _set_overflow_menu(self, collapsed) -> None:
        """收起集合变化时才重建菜单；菜单里放**同一个 QAction**，不复制处理逻辑。"""
        sig = tuple(n for n in self._tb_order if n in collapsed)
        if sig == self._overflow_sig:
            return
        self._overflow_sig = sig
        self.overflow_menu.clear()
        for name in sig:
            if name == "btn_zoom":
                sub = self.overflow_menu.addMenu(T.TB_ZOOM_BTN.strip())
                for action in self.zoom_actions.values():
                    sub.addAction(action)
                sub.addSeparator()
                sub.addAction(self.act_full_frame)
            else:
                self.overflow_menu.addAction(self._tb_actions[name])
        self._tb_actions["btn_overflow"].setVisible(bool(sig))

    def _sync_separators(self, collapsed) -> None:
        """U4c H2.2：只在两侧都有可见项时画分隔线。

        sep4 在「右侧栏」之后只剩弹性空白（尾部线），sep5 在 ⋯ 之前 ——
        两条都不许出现；sep2/sep3 跟着相邻分组一起收。
        """
        nav = not set(OVERFLOW_GROUPS[0]) <= collapsed
        screen = not set(OVERFLOW_GROUPS[1]) <= collapsed
        vis = (True, nav, screen, False, False)
        for action, on in zip(self._tb_separators, vis):
            action.setVisible(on)
        self._sep_overflow.setVisible(False)

    def _hide_ext_button(self) -> None:
        """Qt 自带的扩展按钮任何宽度都不许出现（1.7）。

        Qt 在每次布局里都会把它 `show()` 回来，所以只隐藏一次不成立 —— 装事件过滤器，
        Show 事件直接吞掉。
        """
        ext = self.toolbar.findChild(QToolButton, "qt_toolbar_ext_button")
        if ext is None:
            return
        if getattr(self, "_ext_button", None) is not ext:
            self._ext_button = ext
            ext.installEventFilter(self)
        ext.setVisible(False)
        ext.setEnabled(False)

    def eventFilter(self, obj, event) -> bool:                     # noqa: N802
        if (obj is getattr(self, "_ext_button", None)
                and event.type() == QEvent.Show):
            obj.setVisible(False)
            return True
        return super().eventFilter(obj, event)

    def _build_zoom_menu(self) -> None:
        """缩放档位（`39` §4.2）：扁屏在 `fit` 下由**高度**定倍率（1020×240 只能 1×），
        画面在宽屏上偏小 —— 人想要的是"**我能自己拧**"，不是我们替他算好。

        「适合窗口」= 现在那套自动算法（跟着分辨率走、拖过窗口就停）。
        选了具体倍率就**锁住**（分辨率变了也按这个倍率重排），点回「适合窗口」才解锁。
        """
        self.btn_zoom = QToolButton(self.toolbar)
        self.btn_zoom.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_zoom.setPopupMode(QToolButton.InstantPopup)
        self.btn_zoom.setToolTip(T.TIP_ZOOM_TIP)
        menu = QMenu(self.btn_zoom)
        self.zoom_actions = {}
        for label, z in ((T.TB_ZOOM_FIT_LABEL, None), ("1×", 1.0), ("1.5×", 1.5),
                         ("2×", 2.0), ("3×", 3.0)):
            a = QAction(label, self, checkable=True)
            a.triggered.connect(lambda _=False, zz=z: self._set_zoom(zz))
            menu.addAction(a)
            self.zoom_actions[label] = a
        # G1 D5：「显示整帧」不持久化，只影响本次显示的裁剪。
        menu.addSeparator()
        self.act_full_frame = QAction(T.TB_FULL_FRAME_LABEL, self, checkable=True)
        self.act_full_frame.setToolTip(T.TIP_FULL_FRAME_TIP)
        self.act_full_frame.toggled.connect(self._toggle_full_frame)
        menu.addAction(self.act_full_frame)
        self.btn_zoom.setMenu(menu)
        self._refresh_zoom_button()

    def _refresh_zoom_button(self) -> None:
        z = self._zoom
        self.btn_zoom.setText(T.TB_ZOOM_BTN + (T.TB_ZOOM_FIT_BTN if z is None else _zoom_text(z)))
        for label, act in self.zoom_actions.items():
            act.setChecked((z is None and label == T.TB_ZOOM_FIT_LABEL)
                           or (z is not None and label == _zoom_text(z)))

    def _set_zoom(self, z) -> None:
        """切档：始终改画布倍率；只有没被用户拖过窗口时才顺手把窗口套上去（#57/#60）。"""
        self._zoom = z
        self._refresh_zoom_button()
        if z is None:
            self._user_sized = False          # 「适合窗口」= 回到"跟着分辨率走"
        self._fit_window()
        if self._decision is not None:
            # 状态栏那个 `· 1×` 是**实际**倍率（画布变换算出来的），切档后必须重画，
            # 否则菜单写着 2×、读数还停在 1×。
            self._render_status(self._decision)

    def _build_pack_menu(self) -> None:
        """「固件包」那颗下拉（人点名：「控制台没有切换设备选项」）。

        形状抄「缩放」：InstantPopup 的 QToolButton，一台一行、正在管的那台打勾。
        为什么**不做**成每台一颗「起这台」（另一条候选）：那颗键把"选目标"和"动手"合成一步，
        而这一族最贵的错就是对着错的机器动手 —— 七台各有一套状态盘、面板、rootfs。
        选择留在这里，执行还是「启动」那颗（它是灰的时候自己会说为什么）。
        """
        self.btn_pack = QToolButton(self.toolbar)
        self.btn_pack.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_pack.setPopupMode(QToolButton.InstantPopup)
        self.btn_pack.setToolTip(TOOLTIPS[T.TB_PACK_BTN])
        self.pack_menu = QMenu(self.btn_pack)
        self.btn_pack.setMenu(self.pack_menu)
        self._pack_menu_sig: Optional[tuple] = None
        self._refresh_pack_menu()

    def _refresh_pack_menu(self) -> None:
        """重建菜单，**只在清单或选中项真的变了之后**才重建。

        每 5 s 一轮探针都会敲这里；不设闸门就是每轮 new 七个 QAction —— 这条 UI 线程
        已经为"每帧重排"付过两次账（#69 / Q64 那一族）。签名里把 `ready` 与面板一起带上：
        补完镜像、或「重扫 packs」之后，灰着的那行要能自己亮起来。
        """
        sig = tuple((str(p.get("name", "?")), bool(p.get("ready")),
                     str(p.get("panel") or "")) for p in self._packs) + (self.pack or "",)
        if sig == self._pack_menu_sig:
            return
        self._pack_menu_sig = sig
        self.pack_menu.clear()
        if not self._packs:
            self.pack_menu.addAction(T.MACHINE_PACK_EMPTY_LABEL).setEnabled(False)
        for p in self._packs:
            name = str(p.get("name", "?"))
            ready = bool(p.get("ready"))
            panel = str(p.get("panel") or "")
            a = self.pack_menu.addAction(
                f"{name}  {panel}" if ready and panel else
                (name if ready else T.machine_pack_line(name)))
            a.setCheckable(True)
            a.setChecked(name == self.pack)
            a.setEnabled(ready)                 # #28：缺镜像的那台不许被选中
            if ready:
                a.triggered.connect(lambda _=False, n=name: self._pack_chosen(n))
                a.setToolTip(T.tip_pack_line(p.get('soc') or '?', p.get('runtime') or '?'))
            else:
                # 错误串用 packlib 的**原文**（`31-console-copy.md` §8：控制台别自己造文案）
                bad = list(p.get("missing") or []) + list(p.get("md5_bad") or [])
                a.setToolTip("；".join(str(x) for x in bad)
                             if bad else str(p.get("reason") or T.TIP_PACK_UNAVAILABLE_LABEL))
        # 标签里**别自己写 ▾**：`InstantPopup` 的 QToolButton 已经画了一颗箭头，手动再加
        # 就是截图上那种「设备 x5pro ▾ ⌄」双箭头（真窗复核时抓到的）。参照系是「缩放」。
        self.btn_pack.setText(T.machine_pack_selected(self.pack or '—'))

    def _pack_chosen(self, name: str) -> None:
        if not name or name == self.pack:
            return            # 点的就是正在管的这台：不重画、不写日志、不动 VM
        if harness.vm_running():
            self._confirm_switch_while_running(name)
            return
        self._apply_pack(name)

    def _confirm_switch_while_running(self, name: str) -> None:
        """跑着的时候不许直接换目标：这一屏**整个是照着一台在跑的机器算的**（画面、探针、
        命令页、状态盘那一格）。改了目标不等于那些跟着改 —— 只会让人以为看到的就是新那台。
        所以先把那台停下来，再改目标。

        默认键是「取消」（#15/#71 那一族：回车不该落在"停掉你正在看的这台"上）；
        同意之后**只做关机这一步，不自动起机** —— 起机要 3~6 分钟，那是人的决定（#71）。
        """
        cur = harness.current_pack() or self.pack or "?"
        box = self._dialog_box(QMessageBox.Question)
        box.setWindowTitle(T.dlg_switch_title(name))
        box.setText(T.dlg_switch_question(cur, name))
        box.setInformativeText(
            T.dlg_switch_body(cur, name))
        ok = box.addButton(T.dlg_switch_confirm_label(name), QMessageBox.AcceptRole)
        cancel = box.addButton(T.DLG_CANCEL_BTN, QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is not ok:
            self._note(T.status_switch_cancelled(cur))
            return
        self._stop_developer()
        self._pending_pack = name
        self._busy = True
        self.act_start.setEnabled(False)
        threading.Thread(target=lambda: self.bridge.dpctl.emit(T.STATUS_ACTION_STOP_LOG, *harness.stop_vm()),
                         daemon=True).start()

    def _apply_pack(self, name: str, announce: bool = True) -> None:
        """改目标，并把所有**按包算**的读数一起换掉。

        必须一起清掉的是旧那台的**客机**读数（`_m_live`）：留着它，「配置」页会写成
        「下次 2G（新包）｜客机看到 1.93 GiB（旧那台）」—— 两个数不是同一台机器的，
        这正是 #30 那一族（不许拿别人的实测值给这台作证）。

        `announce=False` 给"顺手替他选上、但同一刻就要起机"那条路用（`_start_clicked`）：
        这时候写「按「启动」起这台」是在指一个他已经按过的键。
        """
        self.pack = name
        self._pending_pack = ""
        if hasattr(self, "terminal_panel"):
            self.terminal_panel.refresh_pack()
        # 颜色通道是按包算的，而帧是逐帧取的：`Session.start()` 里只问一次，
        # 从 a6pro/a7pro 切走（或切进来）就会整屏 R/B 反着显示（2026-10-22 实测）。
        self.session.set_swap_rb(harness.swap_rb(name))
        self._set_title()
        # 画面上的一切都**属于旧那台**：最后一帧、缩放档、被拖过的窗口形状。换目标还留着它们，
        # 人看到的就是"新设备名字下挂着旧机器的画面"（再叠上旧面板的裁切线，像是被裁/错位）。
        # 清帧不是"看不见了"——空态会写「等待虚拟机画面…」，新机第一帧到了自己套窗口。
        self._frame_relay.clear()
        self.canvas.clear()
        self._zoom = None
        self._user_sized = False
        self._refit_next_frame = True
        self._refresh_zoom_button()
        self._m_live = {}
        on_page = (self.tabs.widget(self.tabs.currentIndex())
                   is getattr(self, "machine_page", None))
        self._refresh_machine(ask_guest=on_page)
        if self._decision is not None:
            self._render_status(self._decision)
        self._refresh_pack_menu()      # 打勾与按钮上的包名立刻跟上，不等下一轮探针
        self._sync_key_actions()       # 实体键是**按包**的（只有 x6pro 有 fake-keys.pl）
        if announce:
            self._note(T.machine_apply_note(name))
        self._kick_probe()

    def _tb_action(self, text, slot, checkable=False) -> QAction:
        a = QAction(text, self, checkable=checkable)
        a.setToolTip(TOOLTIPS.get(text.split()[0], ""))
        a.triggered.connect(slot)
        return a

    def _sync_key_actions(self) -> None:
        """按包刷新三颗实体键：亮不亮、发什么码都来自 patches/vm-keys.env。"""
        codes = harness.keys_for(self.pack)
        for name, a in self._key_actions.items():
            code = codes.get(name)
            a.setEnabled(bool(code))
            a.setToolTip(a.property("tip_ok") if code else
                         T.TIP_SYNC_KEY_TIP)
