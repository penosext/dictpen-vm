"""M2/U5：配置页与客机应用清单（自 window.py 拆出；基线 f6c3448）。"""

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


class MachineMixin:
    """配置页与客机应用清单。"""

    def _build_machine(self) -> QWidget:
        """抽屉第 5 页「配置」：这台虚拟机给多少内存 / 几个 vCPU / 多大一块盘。

        整页的措辞只服务一个事实：**`-m` 与 `-smp` 是 QEMU 命令行参数，跑着的机器改不了**。
        所以每个旋钮都摆**两个读数**（下次起机会用什么 ／ 客机现在看到什么），谁也不许被写成
        "已生效"。状态盘还有**第三个**口径：宿主文件大小 ≠ 客机文件系统大小 ——
        `qemu-img resize` 只动前者，`resize2fs` 才动后者，中间那一格必须说实话。

        值不住在这儿：默认在 runtime，覆盖在 `vm/machine.toml`，两边都问 `dpctl`
        （控制台不复算一遍，否则就是第二个真相 —— Q49/Q62 那一族）。
        """
        box = QWidget()
        self._machine_body = box
        v = QVBoxLayout(box)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(4)
        self._m_next: dict = {}
        self._m_live: dict = {}
        self._machine_busy = False

        v.addWidget(self._file_label(T.MACHINE_PARAMS_LABEL))
        self.lbl_host = QLabel(T.MACHINE_HOST_LABEL)
        self.lbl_host.setObjectName("spaceNote")
        self.lbl_host.setWordWrap(True)
        self.lbl_host.setToolTip(T.TIP_HOST_MEMORY_TIP)
        v.addWidget(self.lbl_host)

        self.lbl_mem = QLabel("—")
        self.lbl_mem.setObjectName("spaceNote")
        self.lbl_mem.setWordWrap(True)
        self.lbl_mem.setToolTip(T.TIP_GUEST_MEMORY_TIP)
        self.f_mem = QLineEdit()
        self.f_mem.setFixedWidth(64)
        self.f_mem.setToolTip(T.TIP_MEMORY_FIELD_TIP)
        self.lbl_smp = QLabel("—")
        self.lbl_smp.setObjectName("spaceNote")
        self.lbl_smp.setWordWrap(True)
        self.f_smp = QLineEdit()
        self.f_smp.setFixedWidth(64)
        self.f_smp.setToolTip(T.TIP_SMP_FIELD_TIP)
        for lab, val, field, name in ((T.MACHINE_MEMORY_LABEL, self.lbl_mem, self.f_mem, "memory"),
                                      ("vCPU", self.lbl_smp, self.f_smp, "smp")):
            row = QHBoxLayout()
            row.setSpacing(4)
            row.addWidget(QLabel(lab))
            row.addWidget(val, 1)
            row.addWidget(field)
            btn = QPushButton(T.MACHINE_EDIT_BTN)
            btn.setToolTip(T.tip_machine_field(lab))
            btn.clicked.connect(lambda _=False, k=name, f=field, n=lab:
                                self._machine_write(k, f, n))
            row.addWidget(btn)
            v.addLayout(row)
        self.btn_apply = QPushButton(T.MACHINE_APPLY_BTN)
        self.btn_apply.setToolTip(T.TIP_APPLY_TIP)
        self.btn_apply.clicked.connect(self._restart_clicked)
        v.addWidget(self.btn_apply)

        v.addWidget(self._file_label(T.MACHINE_DISK_GROUP_LABEL))
        self.lbl_disk = QLabel("—")
        self.lbl_disk.setObjectName("spaceNote")
        self.lbl_disk.setWordWrap(True)
        self.lbl_disk.setToolTip(T.TIP_DISK_TIP)
        v.addWidget(self.lbl_disk)
        self.lbl_disk_note = QLabel(
            T.MACHINE_DISK_NOTE_LABEL)
        self.lbl_disk_note.setWordWrap(True)
        v.addWidget(self.lbl_disk_note)
        row2 = QHBoxLayout()
        row2.setSpacing(4)
        self.f_disk = QLineEdit()
        self.f_disk.setFixedWidth(64)
        self.f_disk.setPlaceholderText("MiB")
        self.f_disk.setToolTip(T.TIP_DISK_FIELD_TIP)
        row2.addWidget(self.f_disk)
        self.btn_grow = QPushButton(T.MACHINE_GROW_BTN)
        self.btn_grow.setToolTip(T.TIP_GROW_TIP)
        self.btn_grow.clicked.connect(self._grow_clicked)
        row2.addWidget(self.btn_grow)
        row2.addStretch(1)
        v.addLayout(row2)
        self.btn_fs = QPushButton(T.MACHINE_GROW_GUEST_BTN)
        self.btn_fs.setToolTip(T.TIP_GROW_GUEST_TIP)
        self.btn_fs.clicked.connect(self._growfs_clicked)
        v.addWidget(self.btn_fs)

        self.machlog = self._log_pane(
            T.MACHINE_LOG_PLACEHOLDER)
        v.addWidget(self.machlog, 1)

        # U4a 1.4：「重建状态盘…」搬到配置页底部的危险操作卡片，启用规则不变。
        v.addWidget(self._file_label(T.MACHINE_DANGER_LABEL))
        danger_note = QLabel(T.MACHINE_DANGER_BODY)
        danger_note.setObjectName("spaceNote")
        danger_note.setWordWrap(True)
        v.addWidget(danger_note)
        self.btn_fresh = QPushButton(T.TB_FRESH_BTN)
        self.btn_fresh.setToolTip(T.TIP_FRESH_TIP)
        set_kind(self.btn_fresh, "danger")
        self.btn_fresh.clicked.connect(self._fresh_clicked)
        v.addWidget(self.btn_fresh)
        return box

    def _machine_note(self, what: str, rc: int, out) -> None:
        line = f"$ {what}\n    rc={rc}"
        if out:
            line += "  " + "\n    ".join(str(out).strip().splitlines())
        self.machlog.appendPlainText(line)

    def _on_machine_note(self, what: str, rc: int, out: str) -> None:
        self.btn_fs.setEnabled(True)
        self._machine_note(what, rc, out)
        self._refresh_machine()

    def _refresh_machine(self, ask_guest: bool = True) -> None:
        """宿主侧那几格在 UI 线程读（一份小 toml + 一次 `getsize`，毫秒级）；
        要问客机的（`MemTotal` / `df` / `resize2fs`）丢线程 —— 那条路上有 SSH，
        正是 Q60 那一族的雷（每帧问一次"机器还在跑吗"就能把界面钉死）。

        `ask_guest=False` 用在**换目标**的时候：人不一定在这页，而那一趟 SSH 在新目标
        还没起机时注定拿不到数（VM 是停的）。页面自己进去时会再刷（`_on_tab_changed`）。
        """
        mem, smp, src, err, name = harness.machine_next(self.pack)
        disk = harness.state_mib(self.pack)
        self._m_next = {"memory": mem, "smp": str(smp), "memory_src": src["memory"],
                        "smp_src": src["smp"], "disk_mib": disk, "pack": name}
        self.f_mem.setText(mem)
        self.f_smp.setText(str(smp))
        self.f_disk.setText(str(disk) if disk else "")
        host = harness.DPCTL.host_memory_mb()
        self.lbl_host.setText(
            (T.machine_host_line(harness.format_size(host * 1024 * 1024)) if host else T.MACHINE_HOST_UNREADABLE_LABEL)
            + T.machine_cpu_line(os.cpu_count())
            + (f"　⚠ {err}" if err else ""))
        self._render_machine()
        if ask_guest and not self._machine_busy:
            self._machine_busy = True
            threading.Thread(target=self._machine_worker, daemon=True).start()

    def _machine_worker(self) -> None:
        live = harness.guest_machine() or {}
        fs = harness.guest_fs_mib() if live else None
        self.bridge.machine.emit({"live": live, "fs_mib": fs})

    def _on_machine(self, payload: dict) -> None:
        self._machine_busy = False
        live = payload.get("live") or {}
        self._m_live = {"mem_mib": live.get("mem_mib"), "cpu": live.get("cpu"),
                        "fs_mib": payload.get("fs_mib")}
        self._render_machine()

    def _render_machine(self) -> None:
        """两个读数并排写，**缺哪半句就少写哪半句**（没在跑不写 0，读不到不写"无"）。"""
        nxt, live = self._m_next, self._m_live
        self.lbl_mem.setText(T.machine_next_reading(nxt.get('memory', '—'), nxt.get('memory_src', '?'))
                             + (T.machine_guest_memory_line(live['mem_mib'] / 1024)
                                if live.get("mem_mib") else ""))
        self.lbl_smp.setText(T.machine_next_reading(nxt.get('smp', '—'), nxt.get('smp_src', '?'))
                             + (T.machine_guest_cpu_line(live['cpu']) if live.get("cpu") else ""))
        disk = nxt.get("disk_mib") or 0
        fs = live.get("fs_mib") or 0
        txt = T.machine_disk_file_line(disk or '—')
        if fs:
            txt += T.machine_guest_fs_line(fs)
            if disk and disk - fs > disk // 10:
                txt += T.MACHINE_DISK_MISMATCH_LABEL
        elif not live:
            txt += T.MACHINE_DISK_VM_STOPPED_LABEL
        self.lbl_disk.setText(txt)

    def _machine_write(self, key: str, field: QLineEdit, name: str) -> None:
        raw = field.text().strip()
        if key == "memory":
            eff, err = harness.set_machine(self.pack, memory=raw)
        else:
            eff, err = harness.set_machine(self.pack, smp=raw)
        if err:
            self._machine_note(T.machine_write_failed(name), 1, err)
            return
        self._machine_note(
            T.machine_write_done(name, eff.get(key) or T.MACHINE_DEFAULT_LABEL), 0,
            T.MACHINE_WRITE_LOG)
        self._refresh_machine()

    def _grow_clicked(self) -> None:
        """扩状态盘：`qemu-img resize`（宿主文件，毫秒级）—— 拒绝的理由由 `dpctl` 那侧给，
        这一页照原样端出来，不在界面里重讲一遍（两处说法迟早分家）。"""
        digits = "".join(c for c in self.f_disk.text() if c.isdigit())
        if not digits:
            self._machine_note(T.STATUS_GROW_NOT_SENT_STATE, 1, T.STATUS_GROW_MIB_INVALID_STATE)
            return
        img = os.path.basename(harness.state_image(self.pack)[0])
        rc, note = harness.grow_state(self.pack, int(digits))
        self._machine_note(f"qemu-img resize {img} → {digits} MiB", rc, note)
        self._refresh_machine()

    def _growfs_clicked(self) -> None:
        """`resize2fs` 走 SSH，最坏 60 s —— 必须离 UI 线程（Q60）。"""
        self.btn_fs.setEnabled(False)
        threading.Thread(target=self._growfs_worker, daemon=True).start()

    def _growfs_worker(self) -> None:
        rc, out = harness.guest_grow_fs()
        self.bridge.machine_note.emit(f"resize2fs {harness.GUEST_STATE_DEV}", rc, out)

    def _look_corefile(self) -> None:
        """Q49 警告的出口：把列目录的命令**填好**，回车由人按。

        不替用户 `_shell_submit()`：警告是探针每 5 s 刷出来的，可能正落在人家敲到一半的
        命令上 —— 出口不许自己发起一次 SSH。覆盖前若那格有内容，先把旧命令**回显**到日志，
        免得吃掉正在写的东西还一声不响。
        """
        cur = self.shell_in.text().strip()
        if cur:
            self._log_append(T.file_look_kept(cur))
        self.shell_in.setText(COREFILE_LS_CMD)
        self.shell_in.setFocus()

    def _look_apps(self) -> None:
        """Q70 警告的出口：把那几个应用的**落点**列成一条 `ls -ld` 填好，回车由人按。

        与 `_look_corefile` 同一套纪律：不 `_shell_submit()`（警告每 5 s 刷一轮，可能正落在
        人家敲到一半的命令上），覆盖前先把旧内容回显。
        """
        f = self._decision.flag(R.FLAG_APP_MISSING) if self._decision else None
        cmd = app_missing_ls_cmd(f.vars.get("apps_at") if f else [])
        if not cmd:
            self._log_append(T.STATUS_APPS_PATH_MISSING_LOG)
            return
        cur = self.shell_in.text().strip()
        if cur:
            self._log_append(T.file_look_kept(cur))
        self.shell_in.setText(cmd)
        self.shell_in.setFocus()

    def _refresh_identity(self, pr) -> None:
        """把这一轮的身份/热点与应用体检摆进抽屉首两行（#75 / Q70）。**没采到就说没采到**，不编。"""
        note = identity_note(pr.values if pr else {})
        self.lbl_identity.setText(note or T.MACHINE_IDENTITY_CHANNEL_LABEL)
        adapt = app_adapt_note(pr.values if pr else {})
        self.lbl_adapt.setText(adapt or T.MACHINE_ADAPT_CHANNEL_LABEL)
