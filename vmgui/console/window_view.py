"""M2/U5：画面：帧到达、缩放、裁剪、截图、指针（自 window.py 拆出；基线 f6c3448）。"""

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


class ViewMixin:
    """画面：帧到达、缩放、裁剪、截图、指针。"""

    def _on_frame(self, frame) -> None:
        refit = (self._refit_next_frame or not self.canvas.has_frame
                 or self.canvas.guest_size != (frame.width, frame.height))
        if self._refit_next_frame:
            # 刚换过设备：旧窗口的形状是给旧面板拖的，不作数。放在这里而不是 `_apply_pack`
            # 里，是因为清帧/换标题会带出一个"意料之外"的 resize 事件，把 `_user_sized` 又置回 True。
            self._refit_next_frame = False
            self._user_sized = False
        now = time.monotonic()
        if self._last_frame_t and not self._gap_discard:
            self._frame_gaps.append((now - self._last_frame_t) * 1000.0)
        self._last_frame_t = now
        self._gap_discard = False
        self.canvas.set_frame(frame)
        # 启动中的首帧不依赖 SSH 探针。拿到画面就可以操作。
        if (self._decision is not None and self._decision.view == R.VIEW_BOOTING
                and self.stack.currentWidget() is self.empty):
            self.stack.setCurrentWidget(self.canvas)
        # 机型文件、进程状态和窗口布局与每帧的像素无关。首帧、切包和
        # 分辨率变化立即处理，其余时间每秒复核，保留外部修改裁剪声明的能力。
        if refit or now >= self._frame_check_at:
            self._frame_check_at = now + 1.0
            old_crop = self.cfg.get("display.crop")
            self._apply_crop_from_frame()
            if refit or old_crop != self.cfg.get("display.crop"):
                self._fit_window()
            self._refresh_rate_label()
            if self._decision is not None:
                self._render_status(self._decision)
        elif len(self._frame_gaps) == 1:
            self._refresh_rate_label()

    def _apply_crop_from_frame(self) -> None:
        """G1 A2：首帧一到就按包声明复核裁剪线。

        优先级（D3）：命令行/用户显式 crop > 包声明 > 不裁剪。自动复核只写
        `pack_layer`，不写用户层；帧尺寸变化后 (`enabled,x,y,w,h`) 全部字段
        重新比较。声明与帧不符时保留声明，由 `content_rect` 本帧回退整帧。
        """
        gw, gh = self.canvas.guest_size
        if not gw or not gh:
            return
        cur = self.cfg.get("display.crop") or {}
        off = {"enabled": False, "x": 0, "y": 0, "w": 0, "h": 0}
        # 画面不一定属于"现在选中的那台"：换目标之后旧帧还在，或者正在关机。
        running = harness.current_pack()
        if running and self.pack and running != self.pack:
            if cur.get("enabled"):
                self.cfg.set_pack_default("display.crop", off)
                self.canvas.set_config(self.cfg)
                self.canvas.updateGeometry()
            return
        # 用户配置 / --crop 显式给了就不要再改；运行时覆盖（显示整帧）同理。
        if self.cfg.source_of("display.crop.enabled") in ("user", "cli", "runtime"):
            return
        new = harness.crop_for(self.pack)

        def signature(crop):
            return (bool(crop.get("enabled")), int(crop.get("x") or 0),
                    int(crop.get("y") or 0), int(crop.get("w") or 0),
                    int(crop.get("h") or 0))

        if signature(cur) == signature(new):
            return
        self.cfg.set_pack_default("display.crop", new)
        self.canvas.set_config(self.cfg)
        self.canvas.updateGeometry()

    def _on_resolution(self, w: int, h: int) -> None:
        self.canvas.updateGeometry()
        self._fit_window()          # 分辨率变了就重新套一次（除非用户已经拖过窗口）

    def _on_state(self, state: str, detail: str) -> None:
        self._sess_state = state              # connected / connecting / disconnected
        self._pointer_mode = "absolute"

    def _on_shot(self, dest: str, ok: bool, err: str) -> None:
        if ok:
            _crop_image_file(dest, self._shot_rect)
        self._shot_rect = None
        self._note(T.status_shot_result(T.STATUS_SHOT_SAVED_STATE if ok else T.STATUS_SHOT_FAILED_STATE, dest) + (f"  ({err})" if err else ""))

    def _canvas_avail(self) -> tuple[int, int]:
        """画布控件的**最大**可用区：宿主屏可用区扣掉工具条 + 状态栏 + 抽屉 + 边距。

        **不能用当前窗口尺寸算** —— 首帧可能比 `show()` 先到，那时窗口还是 Qt 给的默认
        尺寸。实测（离屏跑真 QEMU）就撞到了：窗口 640 宽 + 抽屉 300，画布只剩 340，
        算出 `0.2×`。按屏的可用区算，先开出来的窗口与首帧到达后**一致**，
        也不会在首帧那一刻跳一次（`32-first-frame-sizing.md` §2/§0.3）。
        """
        scr = self.screen()
        geo = scr.availableGeometry() if scr is not None else None
        base_w = geo.width() if geo is not None else self.width()
        base_h = geo.height() if geo is not None else self.height()
        drawer = self.drawer.width() if self._drawer_open else 0
        chrome_h = self.toolbar.sizeHint().height() + STATUS_BAR_PX + 8
        return max(200, base_w - drawer - 24), max(200, base_h - chrome_h - 48)

    def _pages_need_height(self) -> int:
        """U4b 0.2：默认窗口要让七页都不出纵向滚动条的高度。

        取七页里 `sizeHint` 最高的那页（`QScrollArea` 会把页面撑到它），
        再加上工具条 / 状态栏 / 标签栏这些固定部分。
        """
        need = 0
        for index in range(self.tabs.count()):
            area = self.tabs.widget(index)
            page = area.widget() if isinstance(area, QScrollArea) else area
            if page is not None:
                need = max(need, page.sizeHint().height())
        chrome = (self.toolbar.sizeHint().height() + STATUS_BAR_PX
                  + self.tabs.tabBar().sizeHint().height() + 1)
        return need + chrome

    def _fit_window(self) -> None:
        """把窗口套到「帧 × z」上；**用户拖过之后就不再动**（`32-…` §0.3 / §4.3）。

        为什么不是"只按首帧定一次"：实测（s7pro，2026-10-18）—— `up` 完 2 s 抓到的第一帧是
        **640×480**（guest 的 DRM mode 还没设，QEMU 还是早期 scanout），真正到声明的
        1020×240 要等客机起完。按首帧定一次会把窗口锁在错的尺寸上，所以改成"跟着分辨率走，
        直到用户接手"。

        `z` 的来源分两种：**用户选的固定倍率**（`self._zoom`，锁住）或**自动适合窗口**
        （`scaling.initial_scale`）。倍率**总是**应用到画布；窗口尺寸仍受 `_user_sized` 约束
        —— 用户拖过窗口之后，他选的倍率照样生效，但窗口归他自己。
        """
        cw, ch = self.canvas.oriented_size()
        if not cw or not ch:
            return
        z = self._zoom if self._zoom else scaling.initial_scale(cw, ch, *self._canvas_avail())
        self.cfg.set("display.initial_zoom", z)
        self.canvas.set_config(self.cfg)
        self.canvas.updateGeometry()
        if self._user_sized or self.isFullScreen():
            return                          # 用户拖过 / 正在全屏：窗口归他（或归窗口管理器），只改画布

        hint = self.canvas.sizeHint()
        drawer = self.drawer.width() if self._drawer_open else 0
        chrome_h = self.toolbar.sizeHint().height() + STATUS_BAR_PX + 24
        w, h = hint.width() + drawer, hint.height() + chrome_h
        # U4c B1：默认高度取「七页内容所需」与「可用高 × 0.85」的较小值。
        # 允许默认窗口出现纵向滚动条（U4b 0.2 要的是列出页名与像素，不是把窗口撑高）；
        # 0.85 的余量同时保证含标题栏的窗口框不越出可用区域。
        if not self._user_sized and not self._height_locked:
            h = max(h, self._pages_need_height())
        scr = self.screen()
        if scr is not None:                        # 别开出一个比屏还大的窗口
            geo = scr.availableGeometry()
            w = min(w, geo.width())
            if not self._height_locked:
                h = min(h, int(geo.height() * DEFAULT_HEIGHT_RATIO))
        if self._height_locked:
            h = self.height()                      # 用户定过高度：只按包改宽度
        if (w, h) == (self.width(), self.height()):
            return                          # 尺寸已经一致：不请求，也不会来事件
        self._self_size = (w, h)
        self._expect_resize = True          # 下一个 resize 事件是**我们**的（Qt 可能钳它）
        self.resize(w, h)

    def _clamp_to_screen(self) -> None:
        """第一次显示时夹到「含标题栏仍不出可用区域」的高度（B1/B3）。

        用户自己拖过高度之后，任何自动逻辑都不再改高度。
        """
        if self._user_sized or self._height_locked:
            return
        scr = self.screen()
        if scr is None:
            return
        avail = scr.availableGeometry().height()
        frame_extra = max(0, self.frameGeometry().height() - self.height())
        avail_client = avail - frame_extra
        if self.height() <= avail_client:
            return
        floor = max(self.minimumHeight(), self.minimumSizeHint().height())
        h = max(floor, avail_client)
        self._expect_resize = True
        self._self_size = (self.width(), h)
        self.resize(self.width(), h)

    def _visible_crop(self):
        """G1 D5：当前可见区域的帧坐标 ``(w, h, x, y)``；整帧/无效时 None。"""
        if self._full_frame:
            return None
        gw, gh = self.canvas.guest_size
        if not gw or not gh:
            return None
        result = crop_rect(self.cfg.get("display.crop") or {}, gw, gh)
        if not result.valid or result.rect == (gw, gh, 0, 0):
            return None
        return result.rect

    def _toggle_full_frame(self, on: bool) -> None:
        """G1 D5：显示整帧（含灰带）；再点回到裁剪。不持久化。"""
        self._full_frame = bool(on)
        if self._full_frame:
            self.cfg.set_runtime("display.crop",
                                 {"enabled": False, "x": 0, "y": 0, "w": 0, "h": 0})
        else:
            self.cfg.clear_runtime()
            self._apply_crop_from_frame()
        self.canvas.set_config(self.cfg)
        self.canvas.updateGeometry()
        self._fit_window()
        if self._decision is not None:
            self._render_status(self._decision)

    def _shot_clicked(self) -> None:
        # G1 D5：所见即所存 —— 先记下当前可见矩形，文件落盘后再裁。
        self._shot_rect = self._visible_crop()
        dest = os.path.join(harness.VM, "screen.png")
        if self.session.screenshot(dest, "png"):
            self._note(T.status_shot_requested(os.path.relpath(dest, harness.ROOT)))
        else:
            self._note(T.STATUS_FRAME_UNAVAILABLE_STATE)

    def _tap_guest(self, gx: int, gy: int) -> None:
        """在 guest 坐标上点一下（按下 → 按住 TAP_HOLD_MS → 抬起）。走 QMP，与点画布同一条链。"""
        if self._readonly:
            self._note(T.STATUS_READONLY_INPUT_STATE)
            return
        self.canvas.set_marker((gx, gy))
        self.session.pointer(gx, gy, 1, True)
        QTimer.singleShot(TAP_HOLD_MS, lambda: self.session.pointer(gx, gy, 0, True))

    def _escape_clicked(self) -> None:
        """「点左上角」应急键（#74）：把左上角那个返回位按**面板比例**点一下。

        为什么需要它：拦路页（"开始激活"）实测**整页纯黑 + 一颗发光按钮，无 ×、无返回**，
        `sendkey esc/backspace` 对它**零作用** —— 触摸链一断人就被锁死。
        这颗键按的是画面上的坐标，**不依赖 guest 的 UI 有没有给我们留出口**。
        """
        cw, ch = self.canvas.content_size()
        if not cw or not ch:
            self._note(T.STATUS_NO_FRAME_STATE)
            return
        gx, gy = escape_tap_point(cw, ch, self.pack or "")
        self._tap_guest(gx, gy)
        self._note(T.status_escape_clicked(gx, gy))

    def _on_mouse_move(self, pos, buttons) -> None:
        buttons = getattr(buttons, "value", buttons)
        if self._back_swipe_active:
            return                      # 返回手势发完之前，物理鼠标的事件不掺进去
        if not self._touch_active and not self._on_picture(pos):
            return                      # 画面外的悬停：不钳到边缘去打扰客机
        self._deliver(pos, buttons, absolute=True)

    def _on_mouse_press(self, pos, buttons) -> None:
        buttons = getattr(buttons, "value", buttons)
        if buttons & BUTTON_RIGHT:
            # 右键不发给客机：笔要的是「从左缘往右滑」这条触摸手势，
            # 右键本身只会被应用当成一次无关的鼠标按键。
            self._start_back_swipe()
            return
        if not self._on_picture(pos):
            return                      # 点黑边不算触摸（钳到边缘 = 点在画面最上/最下一行）
        self._touch_active = True
        self._deliver(pos, buttons, absolute=True)

    def _on_mouse_release(self, pos, buttons) -> None:
        buttons = getattr(buttons, "value", buttons)
        if self._back_swipe_active:
            return                      # 手势由 worker 自己收尾；这里只挡住物理右键的抬起
        if not self._touch_active:
            return                      # 没在画面里按下过，就没有"抬起"要发
        self._touch_active = False      # 手指拖到画面外再抬，也得把按压松开
        self._deliver(pos, buttons, absolute=True)

    def _start_back_swipe(self) -> None:
        """右键 = 笔的返回手势：画面左缘 → 右侧 45%，一次单向拖动。

        坐标取**画面内容**（裁剪后）而不是画布：手势是笔屏上的语义，窗口缩放/黑边
        不该改变起点。没有帧（还没连上/没画面）时什么也不做。
        """
        if self._readonly or self._back_swipe_active:
            return
        t = self.canvas.transform()
        if t is None:
            return
        x0 = t.crop_x
        x1 = t.crop_x + max(2, int(t.content_w * BACK_SWIPE_DISTANCE_RATIO))
        y = t.crop_y + t.content_h // 2
        self._back_swipe_active = True
        threading.Thread(target=self._back_swipe_worker, args=(x0, y, x1),
                         daemon=True).start()

    def _back_swipe_worker(self, x0: int, y: int, x1: int) -> None:
        """按步发 abs + 左键拖动；触控桥会把左键翻译成 BTN_TOUCH 的按下/移动/抬起。"""
        try:
            self.session.pointer(x0, y, 0, True)             # 先落到左缘（按前定位）
            time.sleep(BACK_SWIPE_STEP_DELAY_S)
            self.session.pointer(x0, y, BUTTON_LEFT, True)   # 按下
            time.sleep(BACK_SWIPE_STEP_DELAY_S)
            for i in range(1, BACK_SWIPE_STEPS + 1):
                x = int(round(x0 + (x1 - x0) * i / BACK_SWIPE_STEPS))
                self.session.pointer(x, y, BUTTON_LEFT, True)
                time.sleep(BACK_SWIPE_STEP_DELAY_S)
            self.session.pointer(x1, y, 0, True)             # 抬起
        finally:
            self._back_swipe_active = False

    def _send_key(self, name: str) -> None:
        """按一次"实体键"：码按包查，再往 fake-keys 的 FIFO 写（Q87/Q88/Q92）。"""
        code = harness.keys_for(self.pack).get(name)
        label = {"home": "Home", "vol_down": T.STATUS_KEY_DOWN_LABEL, "vol_up": T.STATUS_KEY_UP_LABEL}.get(name, name)
        if not code:
            self._note(T.status_key_unconfigured(label))
            return
        if not harness.vm_running():
            self._note(T.STATUS_KEY_VM_STOPPED_STATE)
            return
        cmd = (f"if [ -p /tmp/fake-keys.fifo ]; then echo {code} > /tmp/fake-keys.fifo; "
               f"else echo NO_FIFO; fi")
        threading.Thread(
            target=lambda: self.bridge.shell.emit(
                f"key {name}={code}", *harness.run_dpctl(["sh", "-c", cmd], timeout=20)),
            daemon=True).start()

    def _on_picture(self, pos) -> bool:
        t = self.canvas.transform()
        return t is not None and mapper.inside(pos.x(), pos.y(), t)

    def _deliver(self, pos, buttons, absolute: bool) -> None:
        if self._readonly:
            return
        t = self.canvas.transform()
        if t is None:
            return
        gx, gy = mapper.screen_to_guest(pos.x(), pos.y(), t)
        self.canvas.set_marker((gx, gy))
        self.session.pointer(gx, gy, buttons, absolute)

    def _toggle_fullscreen(self) -> None:
        """F11：窗口铺满屏幕；再按 F11 或 Esc 回来。

        全屏的是**窗口**，工具条/状态栏/抽屉都还在（抽屉用 Tab 收）；画面本身仍按「适合」摆 ——
        全屏之后画布更高，画面会更大，但**不裁**（`build_transform` 的 fit 语义）。
        """
        self._expect_resize = True          # 这次 resize 是我们自己发起的，不算"用户拖过窗口"
        if self.isFullScreen():
            self.showNormal()
            self._fit_window()              # 回到窗口态：按新的画布重套一次「帧 × 倍率」
        else:
            self.showFullScreen()

    def _zoom_token(self) -> str:
        t = self.canvas.transform()
        z = t.sx if t is not None else float(self.cfg.get("display.initial_zoom", 1.0))
        return _zoom_text(z)
