"""M2/U5：蓝牙页（自 window.py 拆出；基线 f6c3448）。"""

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
from ...backends.base import BUTTON_LEFT, BUTTON_RIGHT, crop_rect
from ...core import events as ev
from ...core import logging as vlog
from ...core import probe as P
from ...core import rules as R
from ...input import mapper
from ...input.grab import PointerGrab
from ...input.keymap import KeyMapper
from ...view import scaling
from ...view.canvas import Canvas
from .. import harness
from .. import texts as T
from .. import theme
from ..bwrap_view import BwrapView
from ..split_button import SplitToolButton
from ..tabs import ScrollableTabs
from bwrap_launch import DIRECT_INIT_PACKS

from ..window_const import (log, STATUS_BAR_PX, PROBE_INTERVAL_MS, SERIAL_INTERVAL_MS, RATE_STALE_FLOOR_S, RATE_STALE_FACTOR, RATE_TICK_MS, RESIZE_TOLERANCE_PX, KEY_DISK_FULL, BRANCH_DISK_PCT_CORE, BRANCH_DISK_PCT, BRANCH_DISK_CORE, LOG_FRAME_SIZE_MISMATCH, FRESH_CONFIRM_CHOICES, FRESH_ABORT_CHOICES, RESERVED_TERMINAL_SHORTCUTS, TOGGLE_SIDEBAR_SHORTCUT, TOOLTIPS, WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT, DEFAULT_HEIGHT_RATIO, DIALOG_MIN_WIDTH, OVERFLOW_GROUPS, ALWAYS_VISIBLE, SHELL_PLACEHOLDER, SHELL_INPUT_PLACEHOLDER, FILE_DEFAULT_DIR, AMR_FILTER, AMR_SUFFIX, COREFILE_DIR, COREFILE_LS_CMD, TAIL_LINE_MAX, ESCAPE_TAP_RATIO, TAP_HOLD_MS, BACK_SWIPE_STEPS, BACK_SWIPE_STEP_DELAY_S, BACK_SWIPE_DISTANCE_RATIO, BT_REPORT_CMD, BT_UP_CMD, BT_SCAN_CMD, SND_CTL, SND_TONE)
from ..window_pure import (set_kind, _wrap_hard, owner_display, fresh_warning_text, disk_full_note, identity_note, app_adapt_note, app_missing_ls_cmd, escape_tap_point, open_path, _size_text, space_note, amr_target, _zoom_text, _age_text, snd_report_cmd, parse_snd_report, parse_bt_report, _EmptyPane, _crop_image_file)
from ..window_status import (Item, StatusBadge, StatusInput, _crop_tooltip, _diag_entries, status_items)


class BluetoothMixin:
    """蓝牙页。"""

    def _build_bt(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)
        self.lbl_bt = QLabel(T.BT_EMPTY_STATE)
        self.lbl_bt.setWordWrap(True)
        lay.addWidget(self.lbl_bt)
        self.lbl_bt_host = QLabel(
            T.BT_HOST_NOTE_LABEL)
        self.lbl_bt_host.setWordWrap(True)
        lay.addWidget(self.lbl_bt_host)
        self.lst_bt = QListWidget()
        self.lst_bt.setSelectionMode(QAbstractItemView.SingleSelection)
        self.lst_bt.setToolTip(T.TIP_BT_PAIRED_TIP)
        lay.addWidget(self.lst_bt, 1)
        # 两行三列：六颗按钮横排会把页面最小宽度顶出视口（1284 宽下横向溢出 16 px），
        # 默认窗口就会出现横向滚动；换行后最窄的 900 窗口也不会横向裁切。
        row = QGridLayout()
        row.setSpacing(6)
        self._bt_buttons = []
        for index, (text, tip, slot) in enumerate((
                (T.BT_REFRESH_BTN, T.BT_REFRESH_TIP,
                 lambda: self._bt_run("refresh", BT_REPORT_CMD, 40)),
                (T.BT_POWER_ON_BTN, T.BT_POWER_ON_TIP,
                 lambda: self._bt_run("up", BT_UP_CMD, 25)),
                (T.BT_POWER_OFF_BTN, "btmgmt power off",
                 lambda: self._bt_run("down", "btmgmt power off 2>&1", 25)),
                (T.BT_SCAN_BTN, T.BT_SCAN_TIP,
                 lambda: self._bt_run("scan", BT_SCAN_CMD, 30)),
                (T.BT_CONNECT_BTN, T.BT_CONNECT_TIP, self._bt_connect),
                (T.BT_DISCONNECT_BTN, T.BT_DISCONNECT_TIP, self._bt_disconnect))):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            row.addWidget(b, index // 3, index % 3)
            self._bt_buttons.append(b)
        self._bt_buttons[4].setEnabled(False)
        self._bt_buttons[5].setEnabled(False)
        row.setColumnStretch(3, 1)
        lay.addLayout(row)
        self.bt_out = self._log_pane()
        self.bt_out.setMaximumBlockCount(300)
        self.bt_out.setMaximumHeight(120)
        lay.addWidget(self.bt_out)
        return page

    def _bt_run(self, what: str, cmd: str, timeout: int = 30) -> None:
        if self._bt_busy:
            self._bt_show(T.BT_BUSY_LABEL)
            return
        if not harness.vm_running():
            self._bt_show(T.BT_VM_STOPPED_LABEL)
            return
        self._bt_busy = True
        self.lbl_bt.setText(T.BT_READING_LABEL)
        threading.Thread(target=self._bt_worker, args=(what, cmd, timeout), daemon=True).start()

    def _bt_worker(self, what: str, cmd: str, timeout: int) -> None:
        rc, out = harness.run_dpctl(["sh", "-c", cmd], timeout=timeout)
        self.bridge.bt.emit(what, rc, out)

    def _on_bt(self, what: str, rc: int, out: str) -> None:
        self._bt_busy = False
        self.bt_out.appendPlainText(("$ %s  (rc=%s)\n%s"
                                     % (what, rc, (out or "").strip()[-1500:])))
        if what == "refresh":
            self._bt_render(parse_bt_report(out))
            return
        if rc != 0:
            self.lbl_bt.setText(T.status_bt_action_failed(what, rc))
            return
        self._bt_run("refresh", BT_REPORT_CMD, 40)   # 改完自动再读一遍，省一次点击

    def _bt_render(self, rep: dict) -> None:
        self.lst_bt.clear()
        for addr, name in rep["devices"]:
            it = QListWidgetItem(f"{name}  ({addr})")
            it.setData(Qt.UserRole, addr)
            self.lst_bt.addItem(it)
        if rep["absent"]:
            self.lbl_bt.setText(T.BT_NO_CONTROLLER_LABEL)
            for b in self._bt_buttons[1:]:
                b.setEnabled(False)
            return
        for b in self._bt_buttons[1:4]:
            b.setEnabled(True)
        st = {"up": T.BT_POWERED_ON_LABEL, "down": T.BT_POWERED_OFF_LABEL}.get(rep["state"], T.BT_POWER_UNKNOWN_LABEL)
        name = f"（{rep['name']}）" if rep.get("name") else ""
        line = T.bt_controller_line(name, st) + (f" · {rep['addr']}" if rep["addr"] else "")
        line += T.bt_paired_line(len(rep['devices']))
        if rep["powered_off"]:
            line += T.BT_POWER_OFF_HINT_LABEL
        self.lbl_bt.setText(line)

    def _bt_selected(self) -> str:
        it = self.lst_bt.currentItem()
        if it is None:
            self._bt_show(T.BT_SELECT_DEVICE_LABEL)
            return ""
        return it.data(Qt.UserRole) or ""

    def _bt_connect(self) -> None:
        self._bt_show(T.BT_LINK_UNSUPPORTED_LABEL)

    def _bt_disconnect(self) -> None:
        self._bt_show(T.BT_LINK_UNSUPPORTED_LABEL)

    def _bt_show(self, text: str) -> None:
        self.lbl_bt.setText(text)
