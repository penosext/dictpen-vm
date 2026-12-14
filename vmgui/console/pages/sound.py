"""M2/U5：声音页（自 window.py 拆出；基线 f6c3448）。"""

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


class SoundMixin:
    """声音页。"""

    def _build_snd(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)
        self.lbl_snd = QLabel(T.SND_EMPTY_STATE)
        self.lbl_snd.setWordWrap(True)
        lay.addWidget(self.lbl_snd)
        self.lbl_snd_host = QLabel(
            T.SND_HOST_NOTE_LABEL)
        self.lbl_snd_host.setWordWrap(True)
        lay.addWidget(self.lbl_snd_host)
        row = QHBoxLayout()
        row.setSpacing(6)
        self._snd_buttons = []
        for text, tip, slot in (
                (T.SND_REFRESH_BTN, T.SND_REFRESH_TIP,
                 lambda: self._snd_run("refresh", snd_report_cmd(self._snd_card()), 30)),
                (T.SND_TEST_BTN, T.SND_TEST_TIP, self._snd_test),
                (T.SND_MUTE_BTN, "amixer sset ... mute",
                 lambda: self._snd_run("mute", "amixer -c %d sset '" % self._snd_card() + SND_CTL + "' mute 2>&1")),
                (T.SND_UNMUTE_BTN, "amixer sset ... unmute",
                 lambda: self._snd_run("unmute", "amixer -c %d sset '" % self._snd_card() + SND_CTL + "' unmute 2>&1"))):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            row.addWidget(b)
            self._snd_buttons.append(b)
        row.addStretch(1)
        lay.addLayout(row)
        # 音量滑杆：**松手才发**一次 amixer（拖动过程不刷命令）。
        vrow = QHBoxLayout()
        vrow.setSpacing(6)
        vrow.addWidget(QLabel(T.SND_VOLUME_LABEL))
        self.sld_vol = QSlider(Qt.Horizontal)
        self.sld_vol.setRange(0, 100)
        self.sld_vol.setEnabled(False)
        self.sld_vol.setToolTip(T.SND_VOLUME_SLIDER_TIP)
        self.sld_vol.sliderReleased.connect(lambda: self._snd_volume(self.sld_vol.value()))
        vrow.addWidget(self.sld_vol, 1)
        lay.addLayout(vrow)
        self.snd_out = self._log_pane()
        self.snd_out.setMaximumBlockCount(300)
        self.snd_out.setMaximumHeight(120)
        lay.addWidget(self.snd_out)
        lay.addStretch(1)
        return page

    def _snd_cancel(self) -> None:
        job, self._snd_job = self._snd_job, None
        if job is not None:
            job.cancel()
            self.snd_out.appendPlainText(T.SND_INTERRUPTED_LOG)

    def _snd_run(self, what: str, cmd: str, timeout: int = 30) -> None:
        self._snd_cancel()
        if not harness.vm_running():
            self.lbl_snd.setText(T.SND_VM_STOPPED_LABEL)
            return
        self._snd_gen += 1
        gen = self._snd_gen
        job = harness.GuestJob(["sh", "-c", cmd], timeout=timeout)
        self._snd_job = job
        self.lbl_snd.setText(T.SND_READING_LABEL)
        threading.Thread(target=self._snd_worker, args=(gen, what, job),
                         daemon=True).start()

    def _snd_worker(self, gen: int, what: str, job) -> None:
        rc, out = job.run()
        self.bridge.snd.emit(gen, what, rc, out)

    def _on_snd(self, gen: int, what: str, rc: int, out: str) -> None:
        if gen != self._snd_gen:            # 被后来的操作顶掉了，回执作废
            return
        self._snd_job = None
        self.snd_out.appendPlainText(("$ %s  (rc=%s)\n%s"
                                      % (what, rc, (out or "").strip()[-1200:])))
        if what == "refresh":
            self._snd_render(parse_snd_report(out))
            return
        if rc != 0:
            self.lbl_snd.setText(T.status_snd_action_failed(what, rc))
            return
        self._snd_run("refresh", snd_report_cmd(self._snd_card()), 30)   # 改完自动再读一遍

    def _snd_render(self, rep: dict) -> None:
        if rep["absent"]:
            self.lbl_snd.setText(
                T.SND_NO_CARD_LABEL)
            for b in self._snd_buttons[1:]:
                b.setEnabled(False)
            self.sld_vol.setEnabled(False)
            return
        for b in self._snd_buttons[1:]:
            b.setEnabled(True)
        self.sld_vol.setEnabled(True)
        bits = [T.snd_card_line(rep['card'] or '?')]
        if rep["desc"]:
            bits.append(rep["desc"])
        if rep["vol"] is not None:
            bits.append(T.snd_volume_line(rep['vol']) + (T.SND_MUTED_LOG if rep["muted"] else ""))
            self.sld_vol.blockSignals(True)     # 回填别触发"用户松手"
            self.sld_vol.setValue(rep["vol"])
            self.sld_vol.blockSignals(False)
        self.lbl_snd.setText(" · ".join(bits))

    def _snd_test(self) -> None:
        self._snd_cancel()
        if not harness.vm_running():
            self.lbl_snd.setText(T.SND_VM_STOPPED_LABEL)
            return
        self._snd_gen += 1
        gen = self._snd_gen
        self.lbl_snd.setText(T.SND_PLAYING_LABEL)

        def work() -> None:
            tone = harness.ensure_tone()
            job = harness.GuestJob(["put", tone, SND_TONE], timeout=30)
            self._snd_job = job
            if gen != self._snd_gen:        # 上传还没开始就被新操作顶掉
                job.cancel()
                return
            rc1, out1 = job.run()
            if gen != self._snd_gen:
                return
            job = harness.GuestJob(
                ["sh", "-c", "aplay -D plughw:0,0 " + SND_TONE + " 2>&1"], timeout=30)
            self._snd_job = job
            if gen != self._snd_gen:
                job.cancel()
                return
            rc2, out2 = job.run()
            if gen != self._snd_gen:
                return
            self.bridge.snd.emit(gen, T.SND_TEST_TONE_STATE, rc2 if rc1 == 0 else rc1,
                                 (out1 or "") + (out2 or ""))

        threading.Thread(target=work, daemon=True).start()

    def _snd_show(self, text: str) -> None:
        self.lbl_snd.setText(text)

    def _snd_card(self) -> int:
        """音量控件在哪张卡：包说的算，没说就是 card0。"""
        return harness.volume_card(self.pack)

    def _snd_volume(self, pct: int) -> None:
        self._snd_run("vol", "amixer -c %d sset '" % self._snd_card() + SND_CTL + "' %d%% 2>&1" % pct)
