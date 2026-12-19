"""M2/U5：命令页（自 window.py 拆出；基线 f6c3448）。"""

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


class CommandMixin:
    """命令页。"""

    def _build_shell(self) -> QWidget:
        """窗口内的 guest shell —— Hyper-V 没有，这是我们**独有**的一条（`38` §3 P0）。

        复用既有的 `dpctl sh -c`（`harness.run_dpctl`，**不经 shell**，与决策 #23 同源），
        输出与警告共用一个格：这里本来就是这个控制台的时间线。
        """
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.cmdlog = self._log_pane(SHELL_PLACEHOLDER)
        self.cmdlog.setMaximumBlockCount(4000)
        self.shell_in = QLineEdit()
        # `39` §5 #9：placeholder 会被裁切，长的说明进 tooltip —— 被截断的省略号
        # 会让人以为是自己打错了。
        self.shell_in.setPlaceholderText(SHELL_INPUT_PLACEHOLDER)
        self.shell_in.setToolTip(T.TIP_SHELL_INPUT_TIP)
        self.shell_in.setClearButtonEnabled(True)
        self.shell_in.returnPressed.connect(self._shell_submit)
        self.shell_btn = QPushButton(T.CMD_SHELL_RUN_BTN)
        self.shell_btn.setObjectName("shellRunBtn")
        self.shell_btn.clicked.connect(self._shell_btn_clicked)
        shell_row = QHBoxLayout()
        shell_row.setContentsMargins(0, 0, 0, 0)
        shell_row.setSpacing(4)
        shell_row.addWidget(self.shell_in, 1)
        shell_row.addWidget(self.shell_btn, 0)

        # 警告的出口（Q49）：**只在 `disk-full` 在响时出现**，平时整行不占位。
        # 它不删东西、也不自己跑 —— 只把命令填进下面那格，回车由人按（只读、可逆）。
        self.btn_corefile = QPushButton(T.CMD_COREFILE_BTN)
        self.btn_corefile.setToolTip(
            T.TIP_COREFILE_TIP)
        self.btn_corefile.clicked.connect(self._look_corefile)
        self.btn_corefile.setVisible(False)
        # Q70 那条警告的出口，同一套纪律：**只填格、不自己跑**（回车由人按）。
        self.btn_apps = QPushButton(T.CMD_APPS_BTN)
        self.btn_apps.setToolTip(
            T.TIP_APPS_TIP)
        self.btn_apps.clicked.connect(self._look_apps)
        self.btn_apps.setVisible(False)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.setContentsMargins(8, 4, 8, 2)
        row.addWidget(self.btn_corefile)
        row.addWidget(self.btn_apps)
        row.addStretch(1)

        v.addWidget(self.cmdlog, 1)
        v.addLayout(row)
        v.addLayout(shell_row, 0)
        return box

    def _shell_submit(self) -> None:
        cmd = self.shell_in.text().strip()
        if not cmd:
            return
        if self._shell_busy:
            self._log_append(T.CMD_BUSY_LOG)
            return
        self.shell_in.clear()
        self._shell_busy = True
        self.shell_in.setEnabled(False)
        self.shell_btn.setText(T.CMD_SHELL_CANCEL_BTN)
        self.shell_btn.setEnabled(True)
        self._log_append(f"$ {cmd}")
        timeout = int(self.cfg.get("terminal.command_timeout_s", 60) or 60)
        job = harness.start_dpctl(["sh", "-c", cmd], timeout=timeout)
        self._shell_job = job
        threading.Thread(target=self._shell_worker, args=(cmd, job),
                         daemon=True).start()

    def _shell_btn_clicked(self) -> None:
        if self._shell_busy:
            job = getattr(self, "_shell_job", None)
            if job is not None:
                job.cancel()
            return
        self._shell_submit()

    def _shell_worker(self, cmd: str, job=None) -> None:
        if job is None:
            rc, out = harness.run_dpctl(["sh", "-c", cmd], timeout=60)
        else:
            rc, out = job.wait()
        self.bridge.shell.emit(cmd, rc, out)

    def _on_shell(self, cmd: str, rc: int, out: str) -> None:
        self._shell_busy = False
        self._shell_job = None
        self.shell_in.setEnabled(True)
        self.shell_in.setFocus()
        if hasattr(self, "shell_btn"):
            self.shell_btn.setText(T.CMD_SHELL_RUN_BTN)
            self.shell_btn.setEnabled(True)
        self._log_append((out.rstrip() or T.CMD_NO_OUTPUT_LOG) + f"\n[rc={rc}]")
        self._kick_probe()                    # 命令会改机器状态 → 立刻重采一轮

    def _log_append(self, text: str) -> None:
        """往「命令」格追加 —— 构造时那句占位说明先擦掉（它只是空态引导，不该留成历史）。"""
        if self.cmdlog.toPlainText().startswith(SHELL_PLACEHOLDER):
            self.cmdlog.clear()
        self.cmdlog.appendPlainText(text)
