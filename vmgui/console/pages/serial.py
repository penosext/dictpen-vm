"""M2/U5：串口页与客机应用页（日志流）（自 window.py 拆出；基线 f6c3448）。"""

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


class SerialMixin:
    """串口页与客机应用页（日志流）。"""

    def _build_applog(self) -> QWidget:
        """「guest 应用」页：**首行是身份/热点**（#75），下面留给应用日志（第二片）。

        首行只摆现象 + 两把钥匙，不给结论 —— 拦路页的三种成因同形（#78）。
        """
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.lbl_identity = QLabel(T.MACHINE_IDENTITY_MISSING_LABEL)
        self.lbl_identity.setObjectName("identityNote")
        self.lbl_identity.setWordWrap(True)
        v.addWidget(self.lbl_identity)
        self.lbl_adapt = QLabel(T.MACHINE_ADAPT_PENDING_LABEL)
        self.lbl_adapt.setObjectName("identityNote")
        self.lbl_adapt.setWordWrap(True)
        v.addWidget(self.lbl_adapt)
        self.applog_pane = self._log_pane(
            T.EMPTY_APPLOG_PLACEHOLDER)
        v.addWidget(self.applog_pane, 1)
        return box

    def _refresh_serial(self) -> None:
        tail = harness.serial_tail(300)
        if tail == self.serial.toPlainText():
            return
        sb = self.serial.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 4
        self.serial.setPlainText(tail)
        if at_bottom:
            sb.setValue(sb.maximum())

    def _focus_serial(self) -> None:
        if not self._drawer_open:
            self._toggle_drawer(True)
            self.act_drawer.setChecked(True)
        self.tabs.setCurrentWidget(self.serial_page)
