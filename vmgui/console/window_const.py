"""M2/U5：模块级常量（窗口尺寸、节奏、命令模板、分组表）（自 window.py 拆出；基线 f6c3448）。"""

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

log = vlog.get("console")
STATUS_BAR_PX = 26            # #4：一行 token 串 + hairline 的高度
PROBE_INTERVAL_MS = 5000      # #12：探针 5 s 一轮（帧那条另算）
SERIAL_INTERVAL_MS = 1000     # 串口尾巴不依赖 VM 通道，读宿主文件很便宜
RATE_STALE_FLOOR_S = 2.0
RATE_STALE_FACTOR = 6.0
RATE_TICK_MS = 1000           # 只为重估「取帧」一格：断流后没有别的定时器会去碰它
RESIZE_TOLERANCE_PX = 16
KEY_DISK_FULL = "disk-full:"
BRANCH_DISK_PCT_CORE = "pct+core"
BRANCH_DISK_PCT = "pct"
BRANCH_DISK_CORE = "core"
LOG_FRAME_SIZE_MISMATCH = "尺寸 %dx%d 与我们的 %dx%d 差得超过 %d px → 视为用户接管"
FRESH_CONFIRM_CHOICES = (T.DLG_FRESH_CONFIRM_BTN, T.DLG_CANCEL_BTN)
FRESH_ABORT_CHOICES = (T.DLG_FRESH_SKIP_BACKUP_BTN, T.DLG_CANCEL_BTN)
RESERVED_TERMINAL_SHORTCUTS = ("Ctrl+B", "Ctrl+`", "F11", "F12")
TOGGLE_SIDEBAR_SHORTCUT = "Ctrl+B"
TERMINAL_SHORTCUT = "Ctrl+`"
TOOLTIPS = {T.TB_START_BTN: T.TIP_START_TIP,
            T.TB_STOP_BTN: T.TIP_STOP_TIP,
            T.TB_RESTART_BTN: T.TIP_RESTART_TIP,
            T.TB_SHOT_BTN: T.TIP_SHOT_TIP,
            T.TB_PACK_BTN: T.TIP_DEVICE_TIP,
            T.TB_BACK_BTN: T.TIP_BACK_TIP,
            T.TB_PAUSE_LABEL: T.TIP_PAUSE_TIP,
            T.TB_SCAN_BTN: T.TIP_SCAN_TIP,
            T.TB_TERMINAL_BTN: T.TIP_TERMINAL_TIP,
            T.TB_SIDEBAR_KEY_BTN: T.TIP_SIDEBAR_TIP}
WINDOW_MIN_WIDTH = 900
WINDOW_MIN_HEIGHT = 420
DEFAULT_HEIGHT_RATIO = 0.85   # 默认窗口最多占可用高 85%，给标题栏/任务栏留余量
DIALOG_MIN_WIDTH = 480
OVERFLOW_GROUPS = (("act_escape", "home", "vol_down", "vol_up"),
                   ("btn_zoom", "act_shot", "chk_pause"),
                   ("act_fast", "act_fast_save", "act_restart"))
ALWAYS_VISIBLE = ("btn_pack", "btn_start", "act_develop", "btn_stop", "act_terminal", "act_drawer")
SHELL_PLACEHOLDER = T.CMD_SHELL_PLACEHOLDER
SHELL_INPUT_PLACEHOLDER = T.CMD_SHELL_INPUT_PLACEHOLDER
FILE_DEFAULT_DIR = "/userdata"
AMR_FILTER = T.FILE_AMR_FILTER_STATE
AMR_SUFFIX = ".amr"
COREFILE_DIR = "/userdisk/corefile"
COREFILE_LS_CMD = f"ls -l {COREFILE_DIR} | head -40"
TAIL_LINE_MAX = 100
ESCAPE_TAP_RATIO = {"default": (0.042, 0.16)}
TAP_HOLD_MS = 220
BACK_SWIPE_STEPS = 10
BACK_SWIPE_STEP_DELAY_S = 0.02
BACK_SWIPE_DISTANCE_RATIO = 0.45
BT_REPORT_CMD = ("echo @@status; btmgmt info 2>&1 | head -12; "
                 "echo @@devices; for f in /var/lib/bluetooth/*/*/info; do "
                 "[ -f \"$f\" ] || continue; "
                 "a=$(basename $(dirname $f)); "
                 "n=$(sed -n 's/^Name=//p' \"$f\" | head -1); "
                 "echo \"Device $a ${n:-?}\"; done")
BT_UP_CMD = "btmgmt power on 2>&1; btmgmt le on 2>&1"
BT_SCAN_CMD = "btmgmt --timeout 8 find 2>&1 | tail -20"
SND_CTL = "Audio Output Volume Control"
SND_TONE = "/tmp/vm-tone.wav"
