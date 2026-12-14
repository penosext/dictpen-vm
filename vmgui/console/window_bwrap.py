"""M2/U5：bwrap 会话与小程序入口（M1/M2 合并新增）（自 window.py 拆出；基线 f6c3448）。"""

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
from .window_status import (Item, StatusBadge, StatusInput, _crop_tooltip, _diag_entries, status_items)


class BwrapMixin:
    """bwrap 会话与小程序入口（M1/M2 合并新增）。"""

    def _start_bwrap(self, *, choose_amr=False, reuse=False, direct=False) -> None:
        packs = harness.bwrap_pack_names()
        if direct:
            packs = [pack for pack in packs if pack in DIRECT_INIT_PACKS]
        if not packs:
            self._note(T.STATUS_BWRAP_EMPTY_LOG)
            return
        current = packs.index(self.pack) if self.pack in packs else 0
        title = T.TB_MINIAPP_BTN if choose_amr else T.TB_BWRAP_BTN
        label = T.DLG_BWRAP_AMR_PACK_LABEL if choose_amr else T.DLG_MINIAPP_PACK_LABEL
        pack, accepted = QInputDialog.getItem(self, title, label, packs, current, False)
        if not accepted:
            return
        amr = self._choose_amr() if choose_amr else None
        if choose_amr and not amr:
            return
        direct_init = None
        if direct:
            direct_init = QFileDialog.getExistingDirectory(
                self, T.DLG_BWRAP_DIRECT_TITLE, os.path.join(harness.VM, "bwrap"))
            if not direct_init:
                return
        self._bwrap_view = BwrapView(pack, amr, reuse=reuse, direct_init=direct_init)
        self._bwrap_view.finished.connect(self._on_bwrap_finished)
        self.pages.addWidget(self._bwrap_view)
        self.pages.setCurrentWidget(self._bwrap_view)
        self.toolbar.hide()
        self.statusBar().hide()
        self.setWindowTitle(self._bwrap_view.caption.text())
        self._bwrap_view.start()

    def _on_bwrap_finished(self, rc: int, out: str) -> None:
        view = self._bwrap_view
        self._bwrap_view = None
        self.pages.setCurrentIndex(0)
        self.pages.removeWidget(view)
        view.deleteLater()
        self.toolbar.show()
        self.statusBar().show()
        self._set_title()
        self._log_append(out.strip()[-2000:])
        self._note(T.STATUS_BWRAP_FAILED_LOG if rc else T.STATUS_BWRAP_CLOSED_LOG)
        if self._close_after_bwrap:
            self.close()
        elif rc:
            QMessageBox.warning(self, T.TB_BWRAP_BTN, out.strip()[-2000:])

    def _choose_amr(self):
        return QFileDialog.getOpenFileName(
            self, T.DLG_MINIAPP_FILE_TITLE, "", T.DLG_MINIAPP_FILE_FILTER_LABEL)[0]

    def _start_miniapp_clicked(self) -> None:
        modes = [T.DLG_MINIAPP_BUILTIN_LABEL, T.DLG_MINIAPP_EXTERNAL_LABEL, T.DLG_MINIAPP_REUSE_LABEL,
                 T.DLG_MINIAPP_DIRECT_LABEL]
        mode, accepted = QInputDialog.getItem(self, T.TB_MINIAPP_BTN, T.DLG_MINIAPP_MODE_LABEL,
                                              modes, int(sys.platform.startswith("linux")), False)
        if not accepted:
            return
        if mode == T.DLG_MINIAPP_DIRECT_LABEL:
            self._start_bwrap(choose_amr=True, direct=True)
            return
        if mode in (T.DLG_MINIAPP_BUILTIN_LABEL, T.DLG_MINIAPP_REUSE_LABEL):
            self._start_bwrap(choose_amr=True, reuse=mode == T.DLG_MINIAPP_REUSE_LABEL)
            return
        if not sys.platform.startswith("linux"):
            QMessageBox.information(self, T.TB_MINIAPP_BTN, T.DLG_MINIAPP_LINUX_BODY)
            return
        packs = harness.miniapp_pack_names()
        if not packs:
            self._note(T.STATUS_NO_PACKS_LOG)
            return
        current = packs.index(self.pack) if self.pack in packs else 0
        pack, accepted = QInputDialog.getItem(
            self, T.TB_MINIAPP_BTN, T.DLG_MINIAPP_PACK_LABEL, packs, current, False)
        if not accepted:
            return
        runtime = harness.miniapp_runtime_dir(pack)
        if not runtime:
            runtime = QFileDialog.getExistingDirectory(self, T.DLG_MINIAPP_RUNTIME_TITLE)
        if not runtime:
            return
        amr = self._choose_amr()
        if not amr:
            return
        self.act_miniapp.setEnabled(False)
        self._note(T.STATUS_MINIAPP_STARTING_LOG)
        args = ["up", "--mode", "miniapp", "--pack", pack,
                "--runtime-dir", runtime, "--amr", amr]
        threading.Thread(target=self._start_miniapp_worker, args=(args,), daemon=True).start()

    def _start_miniapp_worker(self, args: list[str]) -> None:
        self.bridge.miniapp_started.emit(*harness.run_dpctl(args, timeout=450))

    def _on_miniapp_started(self, rc: int, out: str) -> None:
        self.act_miniapp.setEnabled(True)
        self._log_append(f"$ {T.TB_MINIAPP_BTN}  (rc={rc})\n{out.strip()[-2000:]}")
        if rc != 0:
            self._note(T.STATUS_MINIAPP_FAILED_LOG)
            QMessageBox.warning(self, T.TB_MINIAPP_BTN, out.strip()[-2000:] or T.STATUS_MINIAPP_FAILED_LOG)
            return
        self._note(T.STATUS_MINIAPP_STARTED_LOG)
