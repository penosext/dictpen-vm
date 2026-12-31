"""M2/U5：电源/快照/重建/接管等动作与其对话框（自 window.py 拆出；基线 f6c3448）。"""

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


class ActionsMixin:
    """电源/快照/重建/接管等动作与其对话框。"""

    def _use_vnc(self) -> bool:
        return self.cfg.get("connection.kind") == "vnc"

    def _start_clicked(self) -> None:
        if self._busy or self._dev_job is not None:
            return
        if not self._packs:
            self._note(T.STATUS_NO_PACKS_LOG)
            return
        pack = self.pack
        if not pack:
            ready = [p["name"] for p in self._packs if p.get("ready")]
            if len(ready) != 1:
                # 旧文案让人回命令行 `--pack` —— 在这个界面里那等于"这条路没有"。
                # 现在直接把「设备」菜单展开，挑一台就是下一步（人点名：控制台没有切换设备选项）。
                self._note(T.status_pack_count(len(ready)))
                self.btn_pack.showMenu()
                return
            self._apply_pack(ready[0], announce=False)
            self._note(T.status_single_pack(ready[0]))
            pack = ready[0]
        self._busy = True
        self.act_start.setEnabled(False)
        self._started_at = time.time()
        scan = self.chk_scan.isChecked()
        threading.Thread(target=self._start_worker, args=(pack, scan), daemon=True).start()

    def _start_worker(self, pack: str, scan: bool) -> None:
        rc, out = harness.start_vm(pack, scan=scan, vnc=self._use_vnc())
        self.bridge.dpctl.emit(T.STATUS_ACTION_START_LOG, rc, out)

    def _fast_start_clicked(self) -> None:
        pack = self.pack
        if not pack:
            self._note(T.STATUS_SELECT_PACK_LOG)
            return
        if not harness.fast_status(pack).get("ready"):
            self._note(T.TIP_FAST_MISSING_TIP)
            return
        self._busy = True
        self.act_start.setEnabled(False)
        self.act_fast.setEnabled(False)
        self._started_at = time.time()
        if self.chk_scan.isChecked():
            self._note(T.STATUS_FAST_SCAN_LOG)
        threading.Thread(target=self._fast_start_worker, args=(pack,), daemon=True).start()

    def _fast_start_worker(self, pack: str) -> None:
        rc, out = harness.start_vm_fast(pack, vnc=self._use_vnc())
        self.bridge.dpctl.emit(T.STATUS_ACTION_FAST_START_LOG, rc, out)

    def _fast_save_clicked(self) -> None:
        if harness.vm_running():
            self._note(T.TIP_FAST_SAVE_RUNNING_TIP)
            return
        pack = self.pack
        if not pack:
            self._note(T.STATUS_SELECT_PACK_LOG)
            return
        box = self._dialog_box(QMessageBox.Question)
        box.setWindowTitle(T.DLG_SAVE_TITLE)
        box.setText(T.DLG_SAVE_PROMPT_LABEL)
        box.setInformativeText(
            T.DLG_SAVE_BODY)
        ok = box.addButton(T.DLG_SAVE_CONFIRM_BTN, QMessageBox.AcceptRole)
        cancel = box.addButton(T.DLG_CANCEL_BTN, QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is not ok:
            self._note(T.STATUS_SAVE_CANCELLED_STATE)
            return
        self._begin_snapshot()
        threading.Thread(target=self._fast_save_worker, args=(pack,), daemon=True).start()

    def _fast_save_worker(self, pack: str, *, for_miniapp=False, force=True) -> None:
        try:
            rc, out = harness.save_fast(pack, for_miniapp=for_miniapp, force=force)
        except Exception as exc:
            rc, out = 1, str(exc)
        if not self._closing:
            self.bridge.dpctl.emit(T.STATUS_ACTION_SAVE_SNAPSHOT_LOG, rc, out)

    def _sync_standby(self, dec: R.Decision) -> None:
        standby = dec.view == R.VIEW_STANDBY
        self.act_standby.setText("唤醒整机" if standby else "整机待机")
        available = standby or (dec.view == R.VIEW_NONE and not self._dev_job)
        self.act_standby.setEnabled(available and not self._busy)
        if self._dev_job and not standby:
            tip = "请先停止重载，再让整机待机"
        else:
            tip = "继续之前的会话" if standby else "暂停客机执行，保留内存和端口"
        self.act_standby.setToolTip(tip)
        if standby == self._standby:
            return
        self._standby = standby
        self._gap_discard = True
        self.session.set_paused(standby or self._paused or self._auto_paused)
        self._refresh_rate_label()
        self.chk_pause.setEnabled(not standby)
        # 唤醒入口和画布共用中间页，只锁定可向客机发命令的侧栏和终端。
        self.drawer.setEnabled(not standby)
        self.terminal_panel.setEnabled(not standby)
        self.act_terminal.setEnabled(not standby)
        if standby:
            for action in self._key_actions.values():
                action.setEnabled(False)
        else:
            self._sync_key_actions()
            if not self._paused and not self._auto_paused:
                self.session.force_frame()

    def _standby_clicked(self) -> None:
        if self._busy or self._closing or self._decision is None or not self.act_standby.isEnabled():
            return
        resume = self._standby
        pid = self._decision.vars.get("pid") if resume else harness.own_qemu_pid()
        if not pid or (self._dev_job and not resume):
            self._kick_probe()
            return
        self._busy = self._switching_standby = True
        self._apply_decision(self._decision)

        def work():
            try:
                rc, detail = harness.change_standby(pid, resume=resume)
            except Exception as exc:
                rc, detail = 1, str(exc)
            if not self._closing:
                self.bridge.dpctl.emit("唤醒整机" if resume else "整机待机", rc, detail)

        threading.Thread(target=work, name="console-standby", daemon=True).start()

    def _stop_clicked(self) -> None:
        self._stop_developer()
        self._busy = True
        threading.Thread(target=lambda: self.bridge.dpctl.emit(T.STATUS_ACTION_STOP_LOG, *harness.stop_vm()),
                         daemon=True).start()

    def _restart_clicked(self) -> None:
        """重启：**看得见两步**（决策 #71）—— 每一步都进「命令」格，不藏起来。"""
        pack = self.pack
        self._stop_developer()
        self._busy = True
        self.act_restart.setEnabled(False)

        def work():
            for label, rc, out in harness.restart_vm(pack, vnc=self._use_vnc()):
                self.bridge.dpctl.emit(label, rc, out)

        threading.Thread(target=work, daemon=True).start()

    def _cut_clicked(self) -> None:
        """立即断电（`dpctl down --force`）：不请 guest 关机，直接收进程。"""
        self._stop_developer()
        self._busy = True
        threading.Thread(target=lambda: self.bridge.dpctl.emit(
            T.STATUS_ACTION_CUT_POWER_LOG, *harness.stop_vm(force=True)), daemon=True).start()

    def _fresh_clicked(self) -> None:
        """「重建状态盘…」—— 二次确认（#15/#71），确认后才留档 + `up --fresh`。

        确认弹窗的按钮顺序刻意让**默认键是「取消」**（回车不该落在破坏性动作上）；
        文案由 `fresh_warning_text` 生成，带盘名 + 大小。
        """
        pack = self.pack or ""
        path, size = harness.state_image(pack)
        if size <= 0:
            self._note(T.STATUS_NO_STATE_IMAGE_LOG)
            return
        if not self._confirm_fresh(pack, path, size):
            self._note(T.STATUS_FRESH_CANCELLED_STATE)
            return
        self._busy = True
        self.act_start.setEnabled(False)
        self.btn_fresh.setEnabled(False)
        self._note(T.status_fresh_started(pack))
        threading.Thread(target=self._fresh_work, args=(pack,),
                         daemon=True).start()

    def _dialog_box(self, icon) -> QMessageBox:
        """统一的消息框外形：0.3 要求逻辑 480 px 最小宽度，避免「丢失」被折行拆开。"""
        box = QMessageBox(self)
        box.setIcon(icon)
        box.setMinimumWidth(DIALOG_MIN_WIDTH)
        return box

    def _confirm_fresh(self, pack: str, path: str, size: int) -> bool:
        """重建确认框；默认键是「取消」。测试可替换本方法。"""
        box = self._dialog_box(QMessageBox.Warning)
        box.setWindowTitle(T.DLG_FRESH_TITLE)
        box.setText(T.dlg_fresh_question(pack))
        box.setInformativeText(fresh_warning_text(pack, path, size))
        ok = box.addButton(FRESH_CONFIRM_CHOICES[0], QMessageBox.DestructiveRole)
        set_kind(ok, "danger")
        cancel = box.addButton(FRESH_CONFIRM_CHOICES[1], QMessageBox.RejectRole)
        box.setDefaultButton(cancel)          # 回车 = 取消
        box.exec()
        return box.clickedButton() is ok

    def _ask_choice(self, title: str, body: str, choices: tuple,
                    default: int = 1) -> str:
        """可注入的选择框：返回选中的按钮文本；默认键为 `choices[default]`。"""
        box = self._dialog_box(QMessageBox.Warning)
        box.setWindowTitle(title)
        box.setText(body)
        buttons = [box.addButton(choices[0], QMessageBox.DestructiveRole)]
        buttons += [box.addButton(c, QMessageBox.RejectRole)
                    for c in choices[1:]]
        box.setDefaultButton(buttons[default])
        box.exec()
        clicked = box.clickedButton()
        for i, button in enumerate(buttons):
            if clicked is button:
                return choices[i]
        return choices[default]

    def _fresh_work(self, pack: str) -> None:
        """先留档；失败走中止框，成功才 `up --fresh`。"""
        ok, _note, reason = harness.backup_state_image(pack)
        if not ok:
            self.bridge.backup_failed.emit(reason)
            return
        rc, out = harness.start_vm_fresh(pack, skip_backup=True, vnc=self._use_vnc())
        self.bridge.dpctl.emit(T.STATUS_ACTION_REBUILD_STATE_LOG, rc, out)

    def _fresh_skip_work(self, pack: str) -> None:
        rc, out = harness.start_vm_fresh(pack, skip_backup=True, vnc=self._use_vnc())
        self.bridge.dpctl.emit(T.STATUS_ACTION_REBUILD_STATE_LOG, rc, out)

    def _fresh_backup_failed(self, reason: str) -> None:
        """备份失败：原盘未动；只有显式选择「不备份，继续」才重建。"""
        self._busy = False
        self.act_start.setEnabled(True)
        self.btn_fresh.setEnabled(True)
        choice = self._ask_choice(T.DLG_FRESH_ABORT_TITLE,
                                  T.dlg_fresh_abort_body(reason),
                                  FRESH_ABORT_CHOICES)
        if choice != FRESH_ABORT_CHOICES[0]:
            self._note(T.STATUS_FRESH_CANCELLED_STATE)
            return
        pack = self.pack or ""
        self._busy = True
        self.act_start.setEnabled(False)
        self.btn_fresh.setEnabled(False)
        self._note(T.status_fresh_started(pack))
        threading.Thread(target=self._fresh_skip_work, args=(pack,),
                         daemon=True).start()

    def _on_dpctl(self, action: str, rc: int, out: str) -> None:
        if self._closing:
            return
        self._busy = False
        if self._switching_standby and action in ("整机待机", "唤醒整机"):
            self._switching_standby = False
            # 无论回执是否丢失，都允许按本次进程的待机标记恢复。
            pid = harness.standby_pid()
            if pid:
                self._decision = R.Decision(R.VIEW_STANDBY, vars={"pid": pid})
            elif self._standby:
                self._decision = R.Decision(R.VIEW_NONE if self.canvas.has_frame else R.VIEW_BOOTING)
            self._apply_decision(self._decision)
            self._render_status(self._decision)
            self.statusBar().showMessage(out, 7000)
        if self._saving_snapshot and action == T.STATUS_ACTION_SAVE_SNAPSHOT_LOG:
            self._end_snapshot(rc, out)
        self._log_append(f"$ {action}  (rc={rc})\n{out.strip()[-2000:]}")
        self._note(T.status_power_action_done(action, rc))
        pending, self._pending_pack = self._pending_pack, ""
        if pending and action == T.STATUS_ACTION_STOP_LOG:
            # 「关机并换到 X」的第二半。**只在真关成了**之后才改目标：关不成却把界面切成
            # 另一台，那一屏读数就成了假的（跑着的是 A，界面声称在管 B）。
            if rc == 0:
                self._apply_pack(pending)
                return
            self._note(T.status_stop_failed(rc, self.pack or T.STATUS_PACK_UNDECIDED_STATE, pending))
        self._kick_probe()

    def _take_over(self) -> None:
        """接管 = 关掉那个占着 QMP 的实例（QEMU 不受影响）。"""
        owner = harness.qmp_owner(exclude_pid=os.getpid())
        if not owner:
            self._note(T.STATUS_QMP_FREE_STATE)
            return
        label, _, pid = owner.partition(" pid ")
        fn = {"vmgui": harness.DPCTL.stop_vmgui,
              "console": harness.DPCTL.stop_console}.get(label)
        if fn is None or not pid.isdigit():
            self._note(T.status_takeover_unknown(owner))
            return
        fn()
        self._note(T.status_takeover_done(owner))
        self._kick_probe()

    def _readonly_note(self) -> None:
        self._readonly = True
        self._note(T.STATUS_READONLY_INPUT_STATE)

    def _pause_toggled(self, on: bool) -> None:
        """「暂停画面」开关：暂停 = 不再按节奏取帧；继续 = 立刻补一帧（`39` §2 #7）。"""
        self._paused = bool(on)
        # 跨过这条边界的**第一帧不算节奏样本**：暂停期间"存图"和"继续"都会强制抓一帧
        # （`qmp.py:287` 认 force），那一帧与上一帧的间隔里装着**整段暂停时长** ——
        # 旧写法照记 → 24 格里多进一个 180 000，读数成了
        # `取帧 7 711 ms（220~180 000）`（23 个 220 ms 样本 + 那一个，均值算过），
        # 把"你刚才没在取帧"讲成"机器取一帧要 7.7 秒"（Q64 第二条）。
        # 两个方向都要置位：置一次只挡得住一帧。
        self._gap_discard = True
        self.session.set_paused(self._paused or self._standby)
        self._refresh_rate_label()
        if self._decision is not None:
            self._render_status(self._decision)

    def _scan_toggled(self, on: bool) -> None:
        """「启动时启用扫描翻译」：只记到下次冷启动，不打扰正在跑的这台。"""
        harness.set_scan_enabled(bool(on))
        self._note(T.STATUS_SCAN_PRELOAD_STATE if on
                   else T.STATUS_SCAN_SKIP_STATE)

    def _open_packs(self) -> None:
        path = os.path.join(harness.ROOT, "packs")
        if not open_path(path):
            self._note(T.machine_open_packs_failed(path))

    def _rescan(self) -> None:
        harness.rescan()
        self._note(T.STATUS_PACKS_RESCANNED_STATE)
        self._kick_probe()
