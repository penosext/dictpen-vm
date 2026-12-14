"""M2/U5：文件页（自 window.py 拆出；基线 f6c3448）。"""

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


class FilesMixin:
    """文件页。"""

    def _build_files(self) -> QWidget:
        """抽屉第 4 页「文件」（`42-file-transfer-features.md` §2，人点名的需求）。

        **只回答两个问题**：把这个放进去 / 把那个拿出来。不做文件管理器 —— 不列树、不改名、
        不删除、不多选拖拽批量（那些是 `dpctl sh` 的活，做了就要维护第二套"什么能跑"的语义）。

        三件护栏：**落点旁显示还剩多少**（§2.2：`/userdata` 就是状态盘）、
        **覆盖前自动留档**（§2.4）、**结果看得见**（成功失败都写进这一页的日志）。
        通道是 sftp（§2.8）：文件名带空格/中文都照原样，二进制安全。
        """
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(4)

        v.addWidget(self._file_label(T.FILE_GET_GROUP_LABEL))
        self.f_get_remote = QLineEdit("/userdata/")
        self.f_get_remote.setPlaceholderText(T.FILE_GET_REMOTE_PLACEHOLDER)
        v.addWidget(self.f_get_remote)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.f_get_local = QLineEdit()
        self.f_get_local.setPlaceholderText(T.FILE_GET_LOCAL_PLACEHOLDER)
        row.addWidget(self.f_get_local, 1)
        b = QPushButton(T.FILE_CHOOSE_DEST_BTN)
        b.setToolTip(T.TIP_FILES_DEST_TIP)
        b.clicked.connect(self._pick_save_to)
        row.addWidget(b, 0)
        v.addLayout(row)
        self.btn_get = QPushButton(T.FILE_GET_BTN)
        self.btn_get.clicked.connect(self._get_clicked)
        v.addWidget(self.btn_get)

        v.addWidget(self._file_label(T.FILE_PUT_GROUP_LABEL))
        self.f_put_remote = QLineEdit("/userdata/")
        self.f_put_remote.setPlaceholderText(T.FILE_PUT_REMOTE_PLACEHOLDER)
        v.addWidget(self.f_put_remote)
        row2 = QHBoxLayout()
        row2.setSpacing(4)
        self.f_put_local = QLineEdit()
        self.f_put_local.setPlaceholderText(T.FILE_PUT_LOCAL_PLACEHOLDER)
        row2.addWidget(self.f_put_local, 1)
        b2 = QPushButton(T.FILE_CHOOSE_SOURCE_BTN)
        b2.setToolTip(T.TIP_FILES_SOURCE_TIP)
        b2.clicked.connect(self._pick_open_from)
        row2.addWidget(b2, 0)
        v.addLayout(row2)
        row3 = QHBoxLayout()
        row3.setSpacing(6)
        self.btn_put = QPushButton(T.FILE_PUT_BTN)
        self.btn_put.clicked.connect(self._put_clicked)
        row3.addWidget(self.btn_put)
        b3 = QPushButton(T.FILE_SPACE_BTN)
        b3.setToolTip(T.TIP_FILES_SPACE_TIP)
        b3.clicked.connect(self._refresh_space)
        row3.addWidget(b3)
        row3.addStretch(1)
        v.addLayout(row3)
        self.lbl_space = QLabel(space_note(FILE_DEFAULT_DIR, None))
        self.lbl_space.setObjectName("spaceNote")
        self.lbl_space.setWordWrap(True)
        v.addWidget(self.lbl_space)

        # 装 miniapp（人点名）：**三行文案不如一个顺序** —— 选文件 → 落地 → 装 → 回执。
        # 安装命令**只在落地 rc=0 之后**才发（否则 `miniapp_cli` 拿到的是一个不存在或半截的
        # 文件，回执里那个错误会把人的排查方向带偏到"安装失败"上）。
        # 标题只写"装什么、收哪种文件"：整条链由下面三行自己演（那一格 → 落点 → 按钮），
        # 写成 `A → B → C` 的标题实测 588 px，抽屉窄一点（416 px）就折成两行压住内容。
        v.addWidget(self._file_label(T.FILE_AMR_GROUP_LABEL))
        row_amr = QHBoxLayout()
        row_amr.setSpacing(4)
        self.f_amr_local = QLineEdit()
        self.f_amr_local.setPlaceholderText(T.FILE_AMR_LOCAL_PLACEHOLDER)
        self.f_amr_local.setToolTip(T.TIP_AMR_PATH_TIP)
        self.f_amr_local.textChanged.connect(self._sync_amr_target)
        row_amr.addWidget(self.f_amr_local, 1)
        b_amr = QPushButton(T.FILE_AMR_PICK_BTN)
        b_amr.setToolTip(T.TIP_AMR_PICK_TIP)
        b_amr.clicked.connect(self._pick_amr)
        row_amr.addWidget(b_amr, 0)
        v.addLayout(row_amr)
        self.lbl_amr_target = QLabel(T.FILE_AMR_TARGET_LABEL)
        self.lbl_amr_target.setObjectName("spaceNote")
        self.lbl_amr_target.setWordWrap(True)
        v.addWidget(self.lbl_amr_target)
        row5 = QHBoxLayout()
        row5.setSpacing(6)
        self.btn_install = QPushButton(T.FILE_INSTALL_BTN)
        self.btn_install.setToolTip(
            T.TIP_INSTALL_TIP)
        self.btn_install.clicked.connect(self._install_clicked)
        row5.addWidget(self.btn_install)
        row5.addStretch(1)
        v.addLayout(row5)

        # 取证包（`42` §1 ③）：纯读，把"出问题时要交给对方"的四件收成一个目录。
        # 它放在这一页是因为产出的是一个目录/文件 —— 与本页"取/放"同一个心智模型。
        row4 = QHBoxLayout()
        row4.setSpacing(6)
        self.btn_bundle = QPushButton(T.FILE_BUNDLE_BTN)
        self.btn_bundle.setToolTip(T.TIP_BUNDLE_TIP)
        self.btn_bundle.clicked.connect(self._bundle_clicked)
        row4.addWidget(self.btn_bundle)
        row4.addStretch(1)
        v.addLayout(row4)

        self.filelog = QPlainTextEdit()
        self.filelog.setReadOnly(True)
        self.filelog.setMaximumBlockCount(2000)
        self.filelog.setPlaceholderText(
            T.FILE_LOG_PLACEHOLDER)
        v.addWidget(self.filelog, 1)
        return box

    @staticmethod
    def _file_label(text: str) -> QLabel:
        w = QLabel(text)
        w.setObjectName("fileSection")
        return w

    def _pick_save_to(self) -> None:
        remote = self.f_get_remote.text().strip()
        start = os.path.join(harness.VM, os.path.basename(remote) or T.FILE_GET_DEFAULT_LABEL)
        path, _ = QFileDialog.getSaveFileName(self, T.FILE_GET_DIALOG_TITLE, start)
        if path:
            self.f_get_local.setText(path)

    def _pick_open_from(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, T.FILE_PUT_DIALOG_TITLE)
        if not path:
            return
        self.f_put_local.setText(path)
        cur = self.f_put_remote.text().strip()
        if cur in ("", "/userdata/", "/userdata"):
            # 顺手的默认落点 = 文档里那条 canonical 例子（`dpctl put a.txt /userdata/a.txt`）
            self.f_put_remote.setText(f"{FILE_DEFAULT_DIR}/{os.path.basename(path)}")

    def _pick_amr(self) -> None:
        """只列 `.amr` —— 这一行不是通用文件行，误选一个 `.so` 装下去是要改设备的。"""
        path, _ = QFileDialog.getOpenFileName(self, T.FILE_AMR_DIALOG_TITLE, "", AMR_FILTER)
        if path:
            self.f_amr_local.setText(path)

    def _sync_amr_target(self, _ignored=None) -> None:
        """落点那一行**跟着那一格走**：粘进去的路径和选出来的要走同一句显示。"""
        local = self.f_amr_local.text().strip()
        self.lbl_amr_target.setText(T.status_sync_amr_target(amr_target(local)) if local
                                    else T.FILE_AMR_TARGET_LABEL)

    def _file_busy(self, busy: bool) -> None:
        self._file_busy_flag = busy
        for w in (self.btn_get, self.btn_put, self.btn_install):
            w.setEnabled(not busy)

    def _file_log(self, text: str) -> None:
        self.filelog.appendPlainText("· " + text)

    def _get_clicked(self) -> None:
        remote, local = self.f_get_remote.text().strip(), self.f_get_local.text().strip()
        if not remote or not local:
            self._file_log(T.FILE_GET_EMPTY_LOG)
            return
        self._file_busy(True)
        threading.Thread(target=self._get_worker, args=(remote, local), daemon=True).start()

    def _get_worker(self, remote: str, local: str) -> None:
        rc = harness.get(remote, local)
        note = f"{os.path.getsize(local)} B" if (rc == 0 and os.path.exists(local)) else ""
        self.bridge.file_op.emit(T.status_get_started(remote, local), rc, note)

    def _put_clicked(self) -> None:
        local, remote = self.f_put_local.text().strip(), self.f_put_remote.text().strip()
        if not local or not remote:
            self._file_log(T.FILE_PUT_EMPTY_LOG)
            return
        if not os.path.exists(local):
            self._file_log(T.status_put_missing(local))
            return
        self._file_busy(True)
        threading.Thread(target=self._put_worker, args=(local, remote), daemon=True).start()

    def _land(self, local: str, remote: str) -> tuple[int, str]:
        """把宿主文件放进笔里：**覆盖前先留档**（§2.4），再 `put`。返回 `(rc, 说明)`。

        「放进去」和「装 miniapp」共用这一条 —— 被盖掉的可能是设备身份
        （`system_info.bin`）或桩库（`.so`），现场丢了就回不去。
        """
        note = harness.backup_remote(remote)
        return harness.put(local, remote), note

    def _put_worker(self, local: str, remote: str) -> None:
        rc, note = self._land(local, remote)
        self.bridge.file_op.emit(T.status_put_started(local, remote), rc, note)

    def _install_clicked(self) -> None:
        local = self.f_amr_local.text().strip()
        if not local:
            self._file_log(T.FILE_INSTALL_EMPTY_LOG)
            return
        if not local.lower().endswith(AMR_SUFFIX):
            # 拒绝 + 出口（§7 禁第 2 条：不许只说不行）。这一格旁边就是通用那行。
            self._file_log(T.status_install_rejected(AMR_SUFFIX, os.path.basename(local)))
            return
        if not os.path.exists(local):
            self._file_log(T.status_install_missing(local))
            return
        self._file_busy(True)
        threading.Thread(target=self._install_worker,
                         args=(local, amr_target(local)), daemon=True).start()

    def _install_worker(self, local: str, remote: str) -> None:
        """落地 → **成功了才**发安装命令 → 回执印在本页那格（命令、rc、guest 的输出）。

        为什么安装要等落地 rc=0：文件没进去（或只进去半截）时 `miniapp_cli` 也会回一个
        错，那个错长得像"包有问题"，会把人从"传输没成"带到"安装失败"上去。
        """
        rc, note = self._land(local, remote)
        if rc != 0:
            self.bridge.file_op.emit(
                T.status_install_started(local, remote), rc,
                note + T.FILE_TRANSFER_RETRY_LOG)
            return
        irc, cmd, out = harness.install_miniapp(remote)
        size = os.path.getsize(local)
        tail = out.strip()[-1200:] or T.STATUS_GUEST_NO_OUTPUT_STATE
        self.bridge.file_op.emit(cmd, irc,
                                 T.status_install_done(size, note or T.FILE_KEEP_ORIGINAL_LOG, tail))

    def _bundle_clicked(self) -> None:
        """导出取证包：**纯读**，只在宿主上写一个新目录（不碰 QMP、不改任何状态）。"""
        pack = self.pack or ""
        values = self._probe.values if self._probe else None
        ok = self._probe.ok if self._probe else ""
        self.btn_bundle.setEnabled(False)

        def work():
            try:
                dest, written, missing = harness.make_bundle(
                    pack, probe_values=values, probe_ok=ok)
                self.bridge.file_op.emit(
                    T.status_bundle_exported(os.path.relpath(dest, harness.ROOT)), 0,
                    T.status_bundle_count(len(written), len(missing))
                    + ("：" + "、".join(missing) if missing else ""))
                open_path(dest)                         # 顺手打开，别让人去找
            except OSError as e:
                self.bridge.file_op.emit(T.FILE_BUNDLE_FAIL_LOG, 1, str(e))
            finally:
                self.btn_bundle.setEnabled(True)

        threading.Thread(target=work, daemon=True).start()

    def _on_file_op(self, what: str, rc: int, note: str) -> None:
        self._file_busy(False)
        line = f"$ {what}\n    rc={rc}"
        if note:
            # 说明可以是**多行** —— 安装回执要把 guest 的输出带回来。每行都缩进对齐，
            # 否则整段顶到最左，跟下一条 `$` 读不出边界（单行的旧调用者形状不变）。
            line += "  " + "\n    ".join(note.strip().splitlines())
        self.filelog.appendPlainText(line)
        self._refresh_space()
        self._kick_probe()              # 盘用量变了 → 立刻重采一轮（别等 5 s）

    def _refresh_space(self) -> None:
        remote = self.f_put_remote.text().strip() or FILE_DEFAULT_DIR
        path = posixpath.dirname(remote) or "/"

        def work():
            self.bridge.space.emit(harness.free_space(path) or -1, path)

        threading.Thread(target=work, daemon=True).start()

    def _on_space(self, nbytes: int, path: str) -> None:
        self.lbl_space.setText(space_note(path, None if nbytes < 0 else nbytes))
