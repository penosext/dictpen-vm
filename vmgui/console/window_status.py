"""M2/U5：状态栏：条目模型、徽标、收起与合并（自 window.py 拆出；基线 f6c3448）。"""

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

from .window_const import (log, STATUS_BAR_PX, PROBE_INTERVAL_MS, SERIAL_INTERVAL_MS, RATE_STALE_FLOOR_S, RATE_STALE_FACTOR, RATE_TICK_MS, RESIZE_TOLERANCE_PX, KEY_DISK_FULL, BRANCH_DISK_PCT_CORE, BRANCH_DISK_PCT, BRANCH_DISK_CORE, LOG_FRAME_SIZE_MISMATCH, FRESH_CONFIRM_CHOICES, FRESH_ABORT_CHOICES, RESERVED_TERMINAL_SHORTCUTS, TOGGLE_SIDEBAR_SHORTCUT, TOOLTIPS, WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT, DEFAULT_HEIGHT_RATIO, DIALOG_MIN_WIDTH, OVERFLOW_GROUPS, ALWAYS_VISIBLE, SHELL_PLACEHOLDER, SHELL_INPUT_PLACEHOLDER, FILE_DEFAULT_DIR, AMR_FILTER, AMR_SUFFIX, COREFILE_DIR, COREFILE_LS_CMD, TAIL_LINE_MAX, ESCAPE_TAP_RATIO, TAP_HOLD_MS, BACK_SWIPE_STEPS, BACK_SWIPE_STEP_DELAY_S, BACK_SWIPE_DISTANCE_RATIO, BT_REPORT_CMD, BT_UP_CMD, BT_SCAN_CMD, SND_CTL, SND_TONE)
from .window_pure import (set_kind, _wrap_hard, owner_display, fresh_warning_text, disk_full_note, identity_note, app_adapt_note, app_missing_ls_cmd, escape_tap_point, open_path, _size_text, space_note, amr_target, _zoom_text, _age_text, snd_report_cmd, parse_snd_report, parse_bt_report, _EmptyPane, _crop_image_file)


@dataclass(frozen=True)
class Item:
    """状态栏的一项：窗口只按 side/priority 摆放与收起，不再拼字符串。"""
    side: str                      # left | right
    kind: str                      # pack / vm / rate / frame_size / zoom / badge
    text: str
    state: str = "none"            # ok | warn | bad | unknown | none
    tooltip: str = ""
    priority: int = 100            # 右侧：数字越小越先被收起

@dataclass(frozen=True)
class StatusInput:
    """`status_items()` 的全部输入（纯数据，函数不碰窗口）。"""
    pack: str
    runtime: str
    pstate: str
    vm_running: bool
    view: str
    has_frame: bool
    frame_w: int
    frame_h: int
    panel_w: int
    panel_h: int
    zoom: str
    uptime_token: str
    probe_ok: str
    probe_values: dict
    ui_starting: bool
    waited_text: str
    rate_text: str
    # G1 D6：可见区域之外还要知道整帧与裁剪声明（tooltip 用）。
    full_w: int = 0
    full_h: int = 0
    crop: dict = field(default_factory=dict)
    crop_valid: bool = True
    crop_reason: str = ""
    foreign_qemu: tuple = ()

class StatusBadge(QWidget):
    """U4b 1.3：圆点 + 文字。颜色只做辅助，文字必须保留。"""

    COLORS = {"ok": "success", "warn": "warn", "bad": "danger_text",
              "unknown": "text_faint", "none": "text_faint"}

    def __init__(self, text: str = "", state: str = "none", parent=None):
        super().__init__(parent)
        self.setObjectName("statusBadge")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.dot = QLabel()
        self.dot.setObjectName("statusDot")
        self.dot.setFixedSize(8, 8)
        self.text = QLabel()
        self.text.setObjectName("statusBadgeText")
        lay.addWidget(self.dot)
        lay.addWidget(self.text)
        self.set_state(state)
        self.set_text(text)

    def set_state(self, state: str) -> None:
        self.state = state
        color = theme.TOKENS[self.COLORS.get(state, "text_faint")]
        self.dot.setStyleSheet(f"background: {color}; border-radius: 4px;")

    def set_text(self, text: str) -> None:
        self.text.setText(text)
        if self.parentWidget() is None:
            # U4e A1：无父的 QWidget 一 `setVisible(True)` 就成**顶层窗口**。
            # 复现到的无名小窗口（96×12 客户区 + 标题栏）就是这里：
            # `StatusBadge("诊断 暂无数据")` 在 `addWidget` 之前先把自己 show 了。
            # 创建时必须带父（A2）；这一条只是兜底，绝不让人再踩。
            self.setVisible(False)
        else:
            self.setVisible(bool(text))

def _diag_entries(inp: StatusInput):
    """诊断四项（触摸 / 状态盘 / corefile / 应用）：(state, text, tooltip)。"""
    vals = inp.probe_values or {}
    alive = inp.probe_ok in ("ok", "serial") and bool(vals)
    if not alive:
        return [("unknown", T.STATUS_DIAG_EMPTY_STATE, T.STATUS_PROBE_EMPTY_LOG)]
    entries = []
    if inp.ui_starting:
        entries.append(("unknown", T.STATUS_TOUCH_UI_STARTING_STATE,
                        T.STATUS_TOUCH_UI_STARTING_LOG))
    elif "holder" not in vals:
        entries.append(("unknown", T.STATUS_TOUCH_NO_DATA_STATE, ""))
    elif vals.get("holder"):
        entries.append(("ok", T.STATUS_TOUCH_OPEN_STATE, ""))
    else:
        entries.append(("warn", T.STATUS_TOUCH_CLOSED_STATE,
                        T.STATUS_DIAG_TOUCH_CLOSED_TIP))

    pct = P.state_pct(vals)
    if pct is None:
        entries.append(("unknown", T.STATUS_DISK_SAMPLE_MISSING_LOG, ""))
    elif pct >= R.DEGRADE_STATE_PCT:
        entries.append(("warn", T.status_disk_line(pct), T.STATUS_DISK_FULL_KEY_LABEL))
    else:
        entries.append(("ok", T.status_disk_line(pct), ""))

    core = P.core_count(vals)
    if core is None:
        entries.append(("unknown", T.STATUS_COREFILE_SAMPLE_MISSING_LOG, ""))
    elif core > R.DEGRADE_CORE:
        entries.append(("warn", T.status_corefile_line(core),
                        T.STATUS_DISK_FULL_KEY_LABEL))
    else:
        entries.append(("ok", T.status_corefile_line(core), ""))

    adapt = P.app_adapt(vals)
    if "apps" not in vals:
        entries.append(("unknown", T.STATUS_APPS_SAMPLE_MISSING_LOG, ""))
    elif adapt and adapt[1]:
        entries.append(("warn", T.status_apps_line(adapt[1]),
                        T.STATUS_APPS_PATH_MISSING_LOG))
    elif vals.get("apps") == "-":
        entries.append(("ok", T.STATUS_APPS_UNKNOWN_LOG, ""))
    else:
        entries.append(("ok", T.STATUS_APPS_OK_LOG, ""))
    return entries

def _crop_tooltip(inp: StatusInput) -> str:
    """G1 D6：可见尺寸之外的补充 —— 整帧多大、自哪裁；无效时说原因。"""
    if not inp.crop.get("enabled") or not inp.full_w or not inp.full_h:
        return ""
    if inp.crop_valid:
        return T.status_crop_tip(inp.full_w, inp.full_h,
                                 int(inp.crop.get("x") or 0),
                                 int(inp.crop.get("y") or 0))
    return {"size": T.STATUS_CROP_INVALID_SIZE_STATE,
            "out": T.STATUS_CROP_INVALID_OUT_STATE}.get(
                inp.crop_reason, T.STATUS_CROP_INVALID_TYPE_STATE)

def status_items(inp: StatusInput) -> list:
    """U4b 1.1：状态栏的纯函数模型（左右两段 + 诊断徽标折叠规则）。"""
    items = []
    pack_name = inp.pack or (
        T.STATUS_NO_PACK_STATE if inp.pstate == "fresh"
        else T.STATUS_PACK_UNKNOWN_STATE)
    items.append(Item("left", "pack", T.status_pack_item_line(pack_name),
                      "ok" if inp.pack else "unknown",
                      inp.runtime or "-", 0))

    if inp.view == R.VIEW_STANDBY:
        items.append(Item("left", "vm", "整机待机", "none", "保留内存和端口，唤醒后继续运行", 0))
        return items
    foreign_tip = ""
    if inp.foreign_qemu:
        pids = ", ".join(str(x[0] if isinstance(x, (tuple, list)) else x)
                         for x in inp.foreign_qemu)
        foreign_tip = T.status_foreign_qemu_tip(len(inp.foreign_qemu), pids)
    if inp.view == R.VIEW_VM_DOWN:
        items.append(Item("left", "vm", T.STATUS_VM_STOPPED_STATE, "none",
                          foreign_tip, 0))
    elif inp.view == R.VIEW_BOOTING:
        items.append(Item("left", "vm", T.status_vm_starting_line(inp.waited_text),
                          "none", "", 0))
    elif inp.vm_running:
        known = inp.uptime_token != T.STATUS_VM_UPTIME_UNKNOWN_LABEL
        items.append(Item("left", "vm",
                          T.status_vm_running_line(inp.uptime_token),
                          "ok" if known else "unknown", "", 0))
    else:
        items.append(Item("left", "vm", T.STATUS_VM_STOPPED_STATE, "none",
                          foreign_tip, 0))

    if inp.view == R.VIEW_QMP_BUSY:
        items.append(Item("right", "frame_occupied",
                          T.STATUS_FRAME_OCCUPIED_STATE, "warn",
                          T.STATUS_QMP_TAKEOVER_TIP, 30))
    elif inp.has_frame:
        stale = "" if inp.vm_running else T.STATUS_STALE_LABEL
        items.append(Item("right", "frame_size",
                          T.status_frame_size_line(inp.frame_w, inp.frame_h, stale),
                          "ok", _crop_tooltip(inp), 30))
    elif inp.panel_w and inp.panel_h:
        items.append(Item("right", "frame_size",
                          T.status_panel_line(inp.panel_w, inp.panel_h),
                          "unknown", "", 30))
    else:
        items.append(Item("right", "frame_size", T.STATUS_FRAME_UNKNOWN_LOG,
                          "unknown", "", 30))

    items.append(Item("right", "zoom", inp.zoom, "none", "", 20))
    items.append(Item("right", "rate", inp.rate_text, "none", "", 40))

    entries = _diag_entries(inp)
    warn = [e for e in entries if e[0] in ("warn", "bad")]
    ok = [e for e in entries if e[0] == "ok"]
    unknown = [e for e in entries if e[0] == "unknown"]
    for state, text, tip in warn:
        items.append(Item("right", "badge", text, state, tip, 10))
    if unknown:
        items.append(Item("right", "badge", T.STATUS_DIAG_EMPTY_STATE, "unknown",
                          "\n".join(e[1] for e in unknown), 10))
    elif ok:
        items.append(Item("right", "badge", T.STATUS_DIAG_BADGE_LABEL, "ok",
                          "\n".join(e[1] for e in ok), 10))
    return items


class StatusMixin:
    """状态栏：条目模型、徽标、收起与合并。"""

    def _refresh_rate_label(self) -> None:
        """把取帧节奏写成一行读数（`39` §2 #3 / #69）。四档，**每档都只说量到的事**：

        * `取帧 —`：本次会话一帧都没收到过 —— 没量过就没有数，不许编（#30）。
        * `取帧 233 ms（199~264）`：**当前还在流**时才有这一档。断流之后旧读数必须让位，
          否则这一格会用现在时报一个已经结束的节奏（Q64 第一条：同一行状态栏写
          `帧 …（上次）`，工具条却写"正在每 233 ms 出一帧"—— 两个读数两套真相）。
        * `取帧 停了 4 分`：收到过，然后断了，而**不是你按的暂停**。它说的只是
          "控制台这一侧没收到帧"，不等于"客机卡住了" —— 出口在 tooltip 里。
        * `取帧 暂停`：用户自己的动作，优先级最高（否则"暂停"会被"停了"覆盖成故障味）。
        """
        if self._paused or self._standby:
            self._set_rate(T.STATUS_FRAME_PAUSED_STATE)
            return
        if not self._last_frame_t:
            self._set_rate(T.STATUS_FRAME_INTERVAL_UNKNOWN_STATE)
            return
        age = time.monotonic() - self._last_frame_t
        poll = max(0.005, int(self.cfg.get("display.frame_poll_ms", 30)) / 1000.0)
        if age > max(RATE_STALE_FLOOR_S, RATE_STALE_FACTOR * poll):
            self._set_rate(T.STATUS_FRAME_INTERVAL_STOPPED_STATE + _age_text(age))
            return
        if not self._frame_gaps:
            self._set_rate(T.STATUS_FRAME_INTERVAL_UNKNOWN_STATE)
            return
        gaps = sorted(self._frame_gaps)
        self._set_rate(T.status_frame_interval_line(sum(gaps) / len(gaps), gaps[0], gaps[-1]))

    def _set_rate(self, text: str) -> None:
        """只在字**真的变了**时才写标签。心跳是 1 s 一跳，`停了 4 分` 会连着 60 次一模一样，
        而 `QLabel.setText` 不看内容是否相同、每次都重排版 —— 省掉它，别的都不省。"""
        if text == self._rate_text:
            return
        self._rate_text = text
        self.lbl_rate.setText(text)
        if hasattr(self, "status_right"):
            self._update_status_collapse()

    def _build_status(self) -> None:
        """U4b 1.2：左（固件包 · 虚拟机状态）＋ 右（画面间隔 · 尺寸 · 倍率 · 徽标）。"""
        bar = QStatusBar()
        bar.setFixedHeight(STATUS_BAR_PX)
        bar.setSizeGripEnabled(False)
        self.lbl_status = QLabel(T.TB_STATUS_LABEL)
        self.lbl_status.setObjectName("statusLeft")
        bar.addWidget(self.lbl_status, 1)

        self.status_right = QWidget()
        self.status_right.setObjectName("statusRight")
        right = QHBoxLayout(self.status_right)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(8)

        self.lbl_rate = QLabel(T.TB_FRAME_INTERVAL_LABEL)
        self.lbl_rate.setObjectName("rate")
        self.lbl_rate.setToolTip(T.TIP_FRAME_INTERVAL_TIP)

        self.lbl_frame_size = QLabel("")
        self.lbl_frame_size.setObjectName("statusFrame")
        self.frame_badge = StatusBadge(parent=self.status_right)
        self.frame_badge.setVisible(False)
        self.lbl_zoom = QLabel("")
        self.lbl_zoom.setObjectName("statusZoom")

        self.badges_box = QWidget(self.status_right)
        self.badges_box.setObjectName("statusBadges")
        self._badges_lay = QHBoxLayout(self.badges_box)
        self._badges_lay.setContentsMargins(0, 0, 0, 0)
        self._badges_lay.setSpacing(8)
        # U4c D1：warn/bad 单独一只盒子 —— 窄窗只收 dismissible 的诊断，
        # 这类警告任何宽度都留在状态栏上（放不下才合并）。
        self.warn_box = QWidget(self.status_right)
        self.warn_box.setObjectName("statusWarnings")
        self._warn_lay = QHBoxLayout(self.warn_box)
        self._warn_lay.setContentsMargins(0, 0, 0, 0)
        self._warn_lay.setSpacing(8)
        self.merged_warn = StatusBadge(parent=self.warn_box)
        self.merged_warn.setVisible(False)
        self._warn_lay.addWidget(self.merged_warn)
        self._status_badges = []
        self._warn_badges = []
        self._diag_badges = []
        self._warn_pool = []                 # U4e A2：warn/bad 与诊断各一个复用池
        self._diag_pool = []
        self._warn_texts = []
        self._diag_present = False
        self._status_widget_items = {}
        self._status_dec = None

        # 视觉顺序（左→右）：画面间隔 · 画面尺寸 · 倍率 · 警告 · 诊断。
        right.addWidget(self.lbl_rate)
        right.addWidget(self.lbl_frame_size)
        right.addWidget(self.frame_badge)
        right.addWidget(self.lbl_zoom)
        right.addWidget(self.warn_box)
        right.addWidget(self.badges_box)
        bar.addPermanentWidget(self.status_right, 0)
        self.setStatusBar(bar)

    def _status_input(self, dec: R.Decision) -> StatusInput:
        entry = self._pack_entry()
        cw, ch = self.canvas.oriented_size()
        probe = self._probe
        ok = probe.ok if probe else "no-shell"
        vals = probe.values if probe else {}
        alive = ok in ("ok", "serial") and bool(vals)
        pw, ph = harness.panel(self.pack) if self.pack else (0, 0)
        if dec.view == R.VIEW_BOOTING:
            up = P.uptime_s(vals) if alive else None
            waited = (T.empty_waited_text(int(up), int(up) >= 60) if up
                      else T.empty_waited_text(
                          int(time.time() - self._started_at), False))
        else:
            waited = ""
        gw, gh = self.canvas.guest_size
        crop = self.cfg.get("display.crop") or {}
        crect = crop_rect(crop, gw or 1, gh or 1)
        running = harness.vm_running()
        foreign = ()
        if not running:
            try:
                foreign = tuple((f.pid, f.path or f.image)
                                for f in harness.foreign_qemus())
            except Exception:
                foreign = ()
        return StatusInput(
            pack=self.pack or "",
            runtime=(entry or {}).get("runtime") or "",
            pstate=harness.packs_state(),
            vm_running=running,
            view=dec.view,
            has_frame=self.canvas.has_frame,
            frame_w=cw, frame_h=ch, panel_w=pw, panel_h=ph,
            zoom=self._zoom_token(),
            uptime_token=(self._uptime_token(vals, alive) if alive
                          else T.STATUS_VM_UPTIME_UNKNOWN_LABEL),
            probe_ok=ok, probe_values=vals,
            ui_starting=dec.has(R.FLAG_UI_STARTING),
            waited_text=waited,
            rate_text=self.lbl_rate.text(),
            full_w=gw, full_h=gh,
            crop=crop, crop_valid=crect.valid, crop_reason=crect.reason,
            foreign_qemu=foreign)

    def _reset_badges(self) -> None:
        """U4e A2：徽标**复用**，只改文本/状态/可见性，不再每次刷新 new 一批。

        旧写法是 removeWidget + deleteLater + new StatusBadge()，两个毛病：
        ① `deleteLater` 要等事件循环，1000 次刷新能积 5000+ 个控件（A1 探针实测 215→5469）；
        ② new 出来的徽标没有父，`set_text()` 又直接 `setVisible(True)` —— 那是一个顶层窗口，
           于是每次刷新都在工具条上闪一个 96×12 的无标题小窗口（A1 复现到的就是它）。
        """
        for badge in self._warn_pool + self._diag_pool:
            badge.setVisible(False)
        self._status_badges = []
        self._warn_badges = []
        self._warn_texts = []
        self._diag_present = False
        self.merged_warn.setVisible(False)
        self.warn_box.setVisible(False)

    def _fill_badges(self, pool: list, layout, items: list) -> list:
        """按 items 复用 pool 里的徽标；多出来的隐藏，不够的带父新建。"""
        parent = layout.parentWidget()
        while len(pool) < len(items):
            badge = StatusBadge(parent=parent)          # A2：创建必须带父
            layout.addWidget(badge)
            pool.append(badge)
        for badge, item in zip(pool, items):
            badge.set_state(item.state)
            badge.set_text(item.text)
            badge.setToolTip(item.tooltip)
            badge.setVisible(True)
        for badge in pool[len(items):]:
            badge.setVisible(False)
        return pool[:len(items)]

    def _render_status(self, dec: R.Decision) -> None:
        """U4b 1.1：窗口只渲染 `status_items()` 的结果。"""
        self._status_dec = dec
        items = status_items(self._status_input(dec))
        left = [item for item in items if item.side == "left"]
        right = [item for item in items if item.side == "right"]
        self.lbl_status.setText(" · ".join(item.text for item in left))
        self.lbl_status.setToolTip(
            "\n".join(item.tooltip for item in left if item.tooltip))

        self._status_widget_items = {}
        frame = next((i for i in right if i.kind == "frame_occupied"), None)
        size = next((i for i in right if i.kind == "frame_size"), None)
        if frame is not None:
            self.lbl_frame_size.setText("")
            self.lbl_frame_size.setVisible(False)
            self.frame_badge.set_state(frame.state)
            self.frame_badge.set_text(frame.text)
            self.frame_badge.setToolTip(frame.tooltip)
            self.frame_badge.setVisible(True)
            self._status_widget_items[self.frame_badge] = frame.text
        else:
            self.frame_badge.setVisible(False)
            self.lbl_frame_size.setText(size.text if size else "")
            self.lbl_frame_size.setToolTip(size.tooltip if size else "")
            self.lbl_frame_size.setVisible(bool(size and size.text))
            if size is not None:
                self._status_widget_items[self.lbl_frame_size] = size.text

        zoom = next((i for i in right if i.kind == "zoom"), None)
        self.lbl_zoom.setText(zoom.text if zoom else "")
        self.lbl_zoom.setVisible(bool(zoom and zoom.text))
        if zoom is not None:
            self._status_widget_items[self.lbl_zoom] = zoom.text

        rate = next((i for i in right if i.kind == "rate"), None)
        if rate is not None:
            self._set_rate(rate.text)
            self._status_widget_items[self.lbl_rate] = rate.text

        self._reset_badges()
        warn_items = [i for i in right
                      if i.kind == "badge" and i.state in ("warn", "bad")]
        diag_items = [i for i in right
                      if i.kind == "badge" and i.state not in ("warn", "bad")]
        self._warn_badges = self._fill_badges(self._warn_pool, self._warn_lay,
                                              warn_items)
        self._diag_badges = self._fill_badges(self._diag_pool, self._badges_lay,
                                              diag_items)
        self._status_badges = self._warn_badges + self._diag_badges
        warn_texts = [i.text for i in warn_items]
        diag = [i.text for i in diag_items]
        self._warn_texts = warn_texts
        self._diag_present = bool(diag)
        self.warn_box.setVisible(bool(self._warn_badges))
        self.badges_box.setVisible(bool(diag))
        if warn_texts:
            self._status_widget_items[self.warn_box] = " · ".join(warn_texts)
        if diag:
            self._status_widget_items[self.badges_box] = " · ".join(diag)
        self._update_status_collapse()

    def _status_groups(self):
        """按收起优先级（小 → 大）列出**当前有内容且可收**的右侧组。

        U4c D1：warn/bad 徽标不在可收清单里 —— 它们在任何宽度都留着。
        """
        groups = []
        if self._diag_present:
            groups.append((10, [self.badges_box]))
        if self.lbl_zoom.text():
            groups.append((20, [self.lbl_zoom]))
        frame = [w for w in (self.lbl_frame_size, self.frame_badge)
                 if (w.text() if w is self.lbl_frame_size
                     else w.text.text())]
        if frame:
            groups.append((30, frame))
        groups.append((40, [self.lbl_rate]))
        return groups

    def _status_width(self, widget) -> int:
        """U4d A1：状态栏单项宽度（生产走 QFontMetrics，测试可注入固定值）。"""
        if self._width_source is not None:
            return max(0, int(self._width_source.status_item(widget)))
        return max(0, widget.sizeHint().width())

    def _status_row_width(self) -> int:
        """状态栏右侧一行的总宽；固定宽度模式下按逐项求和，不走 sizeHint。"""
        if self._width_source is None:
            return self.status_right.sizeHint().width()
        widgets = [w for w in (self.lbl_rate, self.lbl_frame_size,
                               self.frame_badge, self.lbl_zoom,
                               self.warn_box, self.badges_box)
                   if w.isVisible()]
        spacing = self.status_right.layout().spacing()
        return (sum(self._status_width(w) for w in widgets)
                + spacing * max(0, len(widgets) - 1))

    def _update_status_collapse(self) -> None:
        """U4c D1：窄窗按优先级收起：诊断（ok/unknown）→ 倍率 → 画面尺寸。

        warn/bad 徽标不参与收起；实在放不下时合并成一枚「N 项警告」。
        先按宽度档位（与测试宽度表一致），仍放不下再按同一优先级继续收。
        """
        if not hasattr(self, "status_right"):
            return
        groups = self._status_groups()
        if not groups:
            return
        self.status_right.layout().activate()
        self.badges_box.layout().activate()
        self.warn_box.layout().activate()
        width = self.statusBar().width()
        limits = {10: 1280, 20: 1024, 30: 900}
        hidden = []
        visible = []
        for pri, widgets in groups:
            if pri == 30:
                hide = width <= limits[30]
            else:
                hide = width < limits.get(pri, 0)
            for widget in widgets:
                widget.setVisible(not hide)
                if hide:
                    text = self._status_widget_items.get(widget, "")
                    if text:
                        hidden.append(text)
                else:
                    visible.append(widget)
        avail = width - self._status_width(self.lbl_status) - 24
        for _pri, widgets in groups:
            total = sum(self._status_width(w) for w in visible)
            if total <= avail:
                break
            for widget in widgets:
                if widget in visible:
                    visible.remove(widget)
                    widget.setVisible(False)
                    text = self._status_widget_items.get(widget, "")
                    if text:
                        hidden.append(text)
        self._fit_warn_badges(avail)
        self.statusBar().setToolTip(" · ".join(hidden))

    def _fit_warn_badges(self, avail: int) -> None:
        """D1：warn/bad 徽标放不下时合并成一枚，tooltip 列明细。"""
        if not self._warn_badges:
            self.merged_warn.setVisible(False)
            return
        # 先恢复个体再量 —— 否则上一轮的合并会让 sizeHint 偏小，窗口变宽也不解开。
        self.merged_warn.setVisible(False)
        for badge in self._warn_badges:
            badge.setVisible(True)
        self.warn_box.layout().activate()
        if self._status_row_width() <= avail:
            return
        for badge in self._warn_badges:
            badge.setVisible(False)
        self.merged_warn.set_text(T.status_warnings_merged(len(self._warn_badges)))
        self.merged_warn.setToolTip("\n".join(self._warn_texts))
        self.merged_warn.setVisible(True)

    def _status_text(self, dec: R.Decision) -> str:
        entry = self._pack_entry()
        cw, ch = self.canvas.oriented_size()
        probe = self._probe
        ok = probe.ok if probe else "no-shell"
        vals = probe.values if probe else {}
        alive = ok in ("ok", "serial") and bool(vals)   # 采到了东西才算"活着"
        pct, core = P.state_pct(vals), P.core_count(vals)
        holder = P.holder_pid(vals)
        pstate = harness.packs_state()          # #52：fresh / scanning / failed

        parts = [self.pack or (T.STATUS_NO_PACK_STATE if pstate == "fresh" else T.STATUS_PACK_UNKNOWN_STATE),
                 (entry or {}).get("runtime") or "-"]
        # 三态（Q56 / `31-console-copy.md` §10）：**从没收到过帧，就无所谓"上次"**。
        # 旧写法只问"机器在不在跑"，于是"空控制台、VM 从没起过、一帧没收过"会印
        # `帧 560×170（上次）` —— 替没发生过的事背书。判据换成 `has_frame`（与"存图"那颗键同一个）。
        # ⚠ 没帧这一档的尺寸**不许**取 `oriented_size()`：它无帧时兜底的是 `display.crop`
        # （`canvas.py:53-56`），而裁剪线是**上一次会话**写进 config 的、可能是**别的包**的尺寸。
        # 所以这里直接读包声明 `harness.panel(self.pack)` —— 这一格的本意就是"这个包说自己是多大"。
        if self.canvas.has_frame:
            stale = "" if harness.vm_running() else T.STATUS_STALE_LABEL
            parts.append(T.status_pack_line(cw, ch, stale, self._zoom_token()))
        else:
            pw, ph = harness.panel(self.pack) if self.pack else (0, 0)
            parts.append(T.status_panel_line(pw, ph) if pw and ph else T.STATUS_FRAME_UNKNOWN_LOG)
        # `39` §2 #5/#6：**未达阈值就不占位**。常驻的 `状态盘 88%` 与 `corefile 5`
        # 让人以为在报警、也分不出哪个要紧（s7pro 29% 与 a7pro 88% 同串同权重）。
        # ⚠ 但"没读到"与"读到了、没事"**不能共用"不占位"**（#30）：旧写法在 `alive` 却
        # `pct is None` 时让整格蒸发，用户看到的就是"没有状态盘这回事"。所以分三档 ——
        # 整轮没结果 `—` ／ 这一轮没这个字段 `未知` ／ 有结果但未达阈值 不占位。
        # 用词跟「文件」页那条"剩余空间 未知"保持一致（`42` §2.2）。
        if not alive:
            parts.append(T.STATUS_DISK_UNKNOWN_LOG)
            parts.append(T.STATUS_COREFILE_UNKNOWN_LOG)
            parts.append(T.STATUS_APPS_UNKNOWN_LOG)
        else:
            if pct is None:
                parts.append(T.STATUS_DISK_SAMPLE_MISSING_LOG)
            elif pct >= R.DEGRADE_STATE_PCT:
                parts.append(T.status_disk_line(pct))
            # 这一格也要过阈值才占位（上面那条注释对两格都成立）。旧写法是 `if core:` ——
            # 于是"没事"的机器也常驻一个 `corefile 目录 5 项`，而抽屉里根本不报警：**两个面
            # 对"什么时候该提这件事"两套说法**（Q49 的同一族）。措辞见 `31` §9：这里数的是
            # **目录条目**，不是 core 转储（a6pro 实测 750 项、真 core 0 个）。
            if core is None:
                parts.append(T.STATUS_COREFILE_SAMPLE_MISSING_LOG)
            elif core > R.DEGRADE_CORE:
                parts.append(T.status_corefile_line(core))
            # Q70 那一格：与上面两格同一套三档（整轮没结果 `—` ／ 这一轮没这个字段 `未知` ／
            # 有结果但未达阈值 **不占位**）。`apps=-`（这台没有应用注册表）走的是"采到了、
            # 但没有可体检的对象"，与"没采到"不是一件事，所以**不占位**，解释留在抽屉那行。
            adapt = P.app_adapt(vals)
            if "apps" not in vals:
                parts.append(T.STATUS_APPS_SAMPLE_MISSING_LOG)
            elif adapt and adapt[1]:
                parts.append(T.status_apps_line(adapt[1]))
        if alive:
            if holder:
                parts.append(T.STATUS_TOUCH_OPEN_STATE)
            elif dec.has(R.FLAG_UI_STARTING):
                parts.append(T.STATUS_TOUCH_UI_STARTING_STATE)        # 起机 38~185 s 实测：还没接上，不算故障
            elif "holder" not in vals:
                # `holder_pid()` 对"字段没回来"和"字段是空的"回同一个 None（`probe.py:205-214`），
                # 而"这一轮没人打开触摸节点"是**结论**、"不知道"不是 —— 不许替前者说话。
                parts.append(T.STATUS_TOUCH_NO_DATA_STATE)
            else:
                parts.append(T.STATUS_TOUCH_CLOSED_STATE)
        else:
            parts.append(T.STATUS_TOUCH_NO_DATA_STATE)
        parts.append(T.status_uptime_line(self._uptime_token(vals, alive)))
        if ok == "serial":
            parts.append(T.STATUS_PROBE_SERIAL_LOG)            # 串口输出里混着历史控制台日志，字段可能是旧的
        elif ok == "no-shell":
            parts.append(T.STATUS_PROBE_NO_OUTPUT_LOG)
        if self._paused:
            # 画面停了必须说出来 —— 否则一行读数会替一个不再更新的画面背书
            parts.append(T.STATUS_FRAME_PAUSED_LOG)
        elif (self._sess_state and self._sess_state != "connected"
              and not self.canvas.has_frame and harness.vm_running()):
            # 同一条规则的另一半：机器在跑、一帧没收过，而原因住在控制台自己手里
            # （QMP 没连上）。抽屉平时是关着的，状态栏是**唯一**说得出这件事的地方。
            # ⚠ 三个条件缺一不可：`_sess_state == ""` 是"还没收到状态"不是"没连上"（#30）；
            #    已经有帧就不该再说没连上（那是上一轮的旧状态）；VM 没在跑时空态已经讲过了。
            parts.append(T.STATUS_FRAME_OFFLINE_LOG)
        text = " · ".join(parts)

        # #31：`z<1` 只是几何事实（宿主屏放不下），原因进提示行，不画虚线
        t = self.canvas.transform()
        z = t.sx if t is not None else float(self.cfg.get("display.initial_zoom", 1.0))
        tip = ""
        if pstate == "scanning":
            tip = T.STATUS_PACK_READING_STATE          # #52：不许承诺"几十秒"（第一趟不算 MD5）
        elif pstate == "failed":
            tip = T.status_pack_list_failed_state(harness.packs_error())
        if not tip and z < 1.0:
            tip = T.STATUS_ZOOM_HOST_STATE
        if not tip and alive and P.uptime_s(vals) is None:
            # 那一格写成"未知"就完事了，但**为什么未知**得有个出口（§7 禁第 2 条）。
            # 命令进提示行是允许的（§7 禁第 3 条只禁正文）。
            tip = (T.STATUS_UPTIME_MISSING_LOG)
        if not harness.vm_running():
            try:
                foreign = harness.foreign_qemus()
            except Exception:
                foreign = []
            if foreign:
                ftip = T.status_foreign_qemu_tip(
                    len(foreign), ", ".join(str(f.pid) for f in foreign))
                tip = (tip + "\n" + ftip) if tip else ftip
        self.lbl_status.setToolTip(tip)

        if dec.view == R.VIEW_QMP_BUSY:
            return T.STATUS_FRAME_OCCUPIED_STATE
        # U4b 1.4：状态栏不再用「▍ / (故障) / (降级)」这类括注 —— 严重程度交给
        # 徽标（StatusBadge）的圆点与 state 表达，文本只说实话。
        return text

    def _uptime_token(self, vals, alive: bool = True) -> str:
        """`运行` 那一格**只印客机的 uptime**，采不到就写"未知"。

        旧写法在 uptime 缺失时回落到 `time.time() - self._started_at`（控制台自己开机的时刻，
        点「启动」时还会重置），于是那一格改口说的是"这个界面开了多久"、标签却还是"运行"。
        两个方向都会坏：接管一台已经跑了 3 小时的机器 → 印 `运行 0 分`；机器中途自己重启
        （正是这一格的用途，`30-console-ui.md` §4 那行写的就是"判是不是刚自己重启过"）→
        数字继续单调往上涨，**把重启抹平了**。`31-console-copy.md` §5 早就禁过墙钟
        （"重启过会倒退"），只是这条路径没照做。
        ⚠ 附带好处：这一支不再问 `harness.vm_running()`（Q60 那条热路径上的又一省）。
        """
        if not alive:
            return "—"
        up = P.uptime_s(vals)
        return T.status_uptime_minutes(int(up // 60)) if up is not None else T.STATUS_UNKNOWN_LABEL

    def _pack_entry(self):
        return next((p for p in self._packs if p.get("name") == self.pack), None)
