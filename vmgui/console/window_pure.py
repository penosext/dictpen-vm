"""M2/U5：不依赖窗口状态的纯函数与小控件（自 window.py 拆出；基线 f6c3448）。"""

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


def set_kind(widget, kind: str) -> None:
    """设置按钮档位并立即重算样式；`kind` ∈ primary/secondary/text/danger。"""
    if kind not in ("primary", "secondary", "text", "danger"):
        raise ValueError(f"未知按钮档位：{kind}")
    if widget is None:
        return
    try:
        if widget.property("kind") == kind:
            return
        widget.setProperty("kind", kind)
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()
    except AttributeError:
        # 测试里的 QMessageBox 桩不是真 QWidget。
        pass

def _wrap_hard(text: str, width: int = TAIL_LINE_MAX) -> str:
    """把过长的单行按字符硬折成多行（`QLabel` 的 wordWrap 对无空格长行无效）。"""
    out = []
    for line in text.splitlines() or [""]:
        while len(line) > width:
            out.append(line[:width])
            line = line[width:]
        out.append(line)
    return "\n".join(out)

def owner_display(owner) -> str:
    """把 `dpctl.qmp_owner` 的原始串换成给人看的持有者名。

    `qmp_owner` 返回 `console pid 27592` / `vmgui pid 41`；规范写的是
    `控制台（pid 27592）` / `图形前端 vmgui（pid 41）`。不认识的串原样保留
    （诊断信息不能吞），没有持有者时写“未知”。
    """
    if not owner:
        return T.STATUS_UNKNOWN_LABEL
    label, sep, pid = str(owner).partition(" pid ")
    if sep and pid.isdigit():
        if label == "console":
            return f"控制台（pid {pid}）"
        if label == "vmgui":
            return f"图形前端 vmgui（pid {pid}）"
    return str(owner)

def fresh_warning_text(pack: str, path: str, size: int) -> str:
    """`--fresh` 二次确认弹窗的正文（决策 #15 / #71）。

    三条硬要求：① **写出盘名与大小**（让人认得出自己丢的是什么）；② 写清**作用域**只这一台；
    ③ **不许**写"清除数据"这类抽象词，也不许承诺"可以恢复"。
    """
    name = os.path.basename(path) if path else f"state-{pack}.img"
    where = f"vm\\{name}（{harness.format_size(size)}）"
    return (T.err_fresh_warning_body(where))

def disk_full_note(pct, core) -> tuple[str, str]:
    """把 `disk-full` 这条警告翻成人话，并给出它属于哪一档（档名拿去当去重键）。

    为什么要分档（Q49）：`rules.py:163-165` 是**或** —— a6pro 实测「盘只用 20% + 目录 626 项」
    也命中，旧文案照实印成 **「状态盘快满：20%」**，一句话里自己打自己。分档之后：只有目录超
    就不说"快满"（那是**稳定性**不是空间），只有盘超就不提目录数（`core=None` 会被印成字面
    `None`，#30）。措辞与四分支表见 `31-console-copy.md` §9。
    """
    over_pct = pct is not None and pct >= R.DEGRADE_STATE_PCT
    over_core = core is not None and core > R.DEGRADE_CORE
    if over_pct and over_core:
        return (T.status_disk_usage_note(BRANCH_DISK_PCT_CORE, pct=pct,
                                        core=core), BRANCH_DISK_PCT_CORE)
    if over_pct:
        return (T.status_disk_usage_note(BRANCH_DISK_PCT, pct=pct),
                BRANCH_DISK_PCT)
    tail = (T.status_disk_usage_note('low', pct=pct) if pct is not None
            else T.STATUS_DISK_SAMPLE_MISSING_STATE)
    return (T.status_disk_usage_note(BRANCH_DISK_CORE, core=core, tail=tail),
            BRANCH_DISK_CORE)

def identity_note(values: dict) -> str:
    """抽屉「guest 应用」页首行：**虚拟热点 + 设备身份并列**（决策 #75 / #78）。

    为什么并列、不给单一结论：拦路页（"开始激活"）实测**至少三种成因同形**（没 AP / 没身份 /
    jsapi 链断）—— 按优先级猜一个，就会把人支去改一个没坏的东西。
    这里只摆**我们真的能观测到**的两把钥匙，第三把（jsapi）明确写"只能看日志"。
    """
    if not values:
        return ""
    ap = P.ap_state(values)
    ap_txt = {"up": T.MACHINE_AP_UP_LABEL, "cfg": T.MACHINE_AP_CONFIGURED_LABEL,
              "off": T.MACHINE_AP_DISABLED_LABEL}.get(ap, T.MACHINE_AP_UNKNOWN_LABEL)

    def one(tail) -> str:
        if tail is None:
            return T.STATUS_UNKNOWN_LABEL
        return T.STATUS_EMPTY_LABEL if tail == "" else "…" + tail

    sn, uuid = P.identity_tail(values)
    return (T.machine_identity_note(ap_txt, one(sn), one(uuid)))

def app_adapt_note(values: dict) -> str:
    """「guest 应用」页第二行：**应用注册表逐条对盘**的体检结果（Q70）。

    四态分开说，绝不共用一句话（#30 那条老规矩）：整轮没值 ／ 这台没有注册表 ／ 都在 ／ 有缺。
    只报 **appid**（ASCII）不报应用名：注册表里是中文，而串口通道是 cp936（Q52/Q68 实测会把
    中文解成豆腐块），宁可让人拿号去查，也不在界面上演一遍乱码。
    """
    if not values:
        return ""
    if "apps" not in values:
        return T.MACHINE_ADAPT_MISSING_LABEL
    adapt = P.app_adapt(values)
    if adapt is None:
        return (T.MACHINE_ADAPT_NO_REGISTRY_BODY)
    total, bad, ids, _at = adapt
    if bad == 0:
        return (T.machine_adapt_ok(total))
    show = " ".join(ids[:6]) + (" …" if len(ids) > 6 else "")
    return (T.machine_adapt_broken(total, bad, show))

def app_missing_ls_cmd(at) -> str:
    """警告出口的**填充内容**：一条只读的 `ls -ld`，回车由人按（不自动执行）。

    只收绝对路径：探针里 `installPath` 缺失会发 `?`，那种 token 进命令就是让客机去 glob
    单字符，宁可少列。
    """
    paths = [p for p in (at or []) if p.startswith("/")]
    return "ls -ld " + " ".join(paths[:12]) if paths else ""

def escape_tap_point(cw: int, ch: int, pack: str = "") -> tuple[int, int]:
    """面板内容尺寸 → 「点左上角」那颗键的 guest 坐标。"""
    rx, ry = ESCAPE_TAP_RATIO.get(pack, ESCAPE_TAP_RATIO["default"])
    return int(round(int(cw) * rx)), int(round(int(ch) * ry))

def open_path(path: str) -> bool:
    """用系统文件管理器打开路径（Windows Explorer / Linux xdg-open；Qt 跨平台）。"""
    return QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(path)))

def _size_text(n: int) -> str:
    """字节 → 人读得懂（**空闲空间**用）。

    与 `harness.format_size` 分开：那个的 0 是"还没有状态盘"（重建弹窗用），
    这里 0 就是 0 —— 两种场合的 0 含义不同，共用一个函数迟早说错话。
    """
    for unit, div in (("GiB", 1 << 30), ("MiB", 1 << 20), ("KiB", 1 << 10)):
        if n >= div:
            return f"{n / div:.1f}\u00a0{unit}"
    return f"{n} B"

def space_note(path: str, nbytes) -> str:
    """落点旁那行剩余空间（`42` §2.2）。

    `/userdata` **就是状态盘**：一边报"状态盘快满"、一边开一条往同一个盘里堆的通道，
    等于自己拆自己的报警 —— 所以这一行不是装饰。
    **采不到就写"未知"**（#30 同一条：不许把"没采到"显示成 0）。
    """
    if nbytes is None or nbytes < 0:
        return T.file_space_unknown(path)
    return T.file_space_known(path, _size_text(int(nbytes)))

def amr_target(local: str) -> str:
    """.amr 在笔里的落点：`/userdata/<原名>`，**原名照原样带过去**（中文/空格都不改）。

    `put` 那条通道本来就是"名字照原样"的前提（sftp，`42` §2.8），所以这里只做一件事：
    把宿主路径折成笔里那一个 POSIX 路径。宿主分隔符两种都吃 —— 粘 `D:\\x\\a.amr`
    和 `D:/x/a.amr` 得到同一个落点。
    """
    name = os.path.basename(local.replace("\\", "/").rstrip("/")) or "miniapp.amr"
    return f"{FILE_DEFAULT_DIR}/{name}"

def _zoom_text(z: float) -> str:
    """#31：一位小数、去尾零 —— `1×` / `1.5×` / `2×`。`z<1` 用**正常形状**（不是降级）。"""
    s = f"{z:.1f}"
    return (s[:-2] if s.endswith(".0") else s) + "×"

def _age_text(age: float) -> str:
    """把"多久没收到帧"写成一个**粗**读数：`12 s` / `3 分` / `2 小时`。

    粗是有意的 —— 这一格挂在工具条上、每秒被心跳刷一次，给它秒级精度只会让它变成一个
    跳动倒计时，而"停了 4 分"和"停了 4 分 12 秒"对要不要动手是同一句话。单位混用
    （`s` 配 `分`）也是跟着同一行既有的写法走：`取帧 … ms` 用拉丁、`运行 35 分` 用汉字。
    """
    if age < 60:
        return f"{int(age)} s"
    if age < 3600:
        return T.status_uptime_text(int(age // 60), 'min')
    return T.status_uptime_text(int(age // 3600), 'hour')

def snd_report_cmd(card: int) -> str:
    return ("echo @@cards; cat /proc/asound/cards 2>&1 | head -8; "
            "echo @@mix; amixer -c %d sget '%s' 2>&1 | head -8" % (card, SND_CTL))

def parse_snd_report(text: str) -> dict:
    """解析 `@@cards / @@mix` 报告：有没有声卡、卡名、音量百分比、是否静音。"""
    absent, card, desc, vol, muted, ctl = False, "", "", None, False, ""
    sect = ""
    for raw in (text or "").splitlines():
        t = raw.strip()
        if t == "@@cards":
            sect = "c"
            continue
        if t == "@@mix":
            sect = "m"
            continue
        low = t.lower()
        if "no soundcards" in low or "no such device" in low:
            absent = True
        if sect == "c":
            m = re.match(r"^\s*(\d+)\s+\[([^\]]+)\]\s*:\s*(.+)$", t)
            if m:
                card, desc = m.group(2).strip(), m.group(3).strip()
            elif card and not desc and t and not t.startswith("---"):
                desc = t
        elif sect == "m":
            if t.startswith("Simple mixer control"):
                m = re.search(r"'([^']+)'", t)
                if m:
                    ctl = m.group(1)
            if t.startswith("Front Left:"):
                m = re.search(r"\[(\d+)%\]", t)
                if m:
                    vol = int(m.group(1))
                muted = "[off]" in t
    return {"absent": absent and not card, "card": card, "desc": desc,
            "vol": vol, "muted": muted, "ctl": ctl}

def parse_bt_report(text: str) -> dict:
    """解析客机那段 `@@status / @@devices` 报告（`vm/_qwen_bt_probe.sh` 同形状）。

    两种"没得玩"要分开，别都写成"出错"：
    · `hciconfig` 印 `No such device` → **这台固件没有蓝牙**（不是所有型号都有，人点名过）；
    · `bluetoothctl` 印 `No default controller available` → 有控制器但**没开**（按「开」就行）。
    """
    state, addr, name, devs = "unknown", "", "", []
    absent = powered_off = False
    sect = ""
    for raw in (text or "").splitlines():
        t = raw.strip()
        if t == "@@status":
            sect = "s"
            continue
        if t == "@@devices":
            sect = "d"
            continue
        low = t.lower()
        if ("index list with 0 items" in low or "no such device" in low
                or "can't open hci" in low):
            absent = True
        if "no default controller" in low:
            powered_off = True
        if sect == "s":
            # `btmgmt info`：`addr 01:00:..` / `current settings: powered ...` / `name dictpen-vm`；
            # 只带 `hciconfig` 的包也认（`BD Address:` / `UP RUNNING`）。
            m = (re.search(r"\baddr\s+([0-9A-Fa-f:]{17})", t)
                 or re.search(r"BD Address:\s*([0-9A-Fa-f:]{17})", t))
            if m:
                addr = m.group(1)
            m = re.search(r"^name\s+(\S.*)$", t)
            if m:
                name = m.group(1).strip()
            if t.startswith("current settings:"):
                on = "powered" in t.split(":", 1)[1].split()
                state, powered_off = ("up" if on else "down"), not on
            if "UP RUNNING" in t:
                state = "up"
            elif "DOWN" in t:
                state = "down"
        elif sect == "d":
            m = re.search(r"^Device\s+([0-9A-Fa-f:]{17})\s+(.+)$", t)
            if m:
                devs.append((m.group(1), m.group(2).strip()))
    return {"state": state, "addr": addr, "name": name, "devices": devs,
            "absent": absent and not addr, "powered_off": powered_off}

class _EmptyPane(QWidget):
    """视图区的空态：标题 + 正文 + 出口按钮（`31-console-copy.md` §3）。"""

    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        self.title = QLabel("")
        self.title.setObjectName("emptyTitle")
        self.title.setWordWrap(True)
        self.body = QLabel("")
        self.body.setObjectName("emptyBody")
        self.body.setWordWrap(True)
        # Q48 的第二道闸：即便将来有人喂进一条没折好的长行，也别让空态把窗口撑到屏外。
        self.setMaximumWidth(1100)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.row = QWidget()
        self.row_lay = QHBoxLayout(self.row)
        self.row_lay.setContentsMargins(0, 0, 0, 0)
        lay.addStretch(1)
        lay.addWidget(self.title)
        lay.addWidget(self.body)
        lay.addWidget(self.row)
        lay.addStretch(2)

    def set_content(self, content) -> None:
        title, body, buttons = content
        self.title.setText(title)
        self.body.setText(body)
        while self.row_lay.count():
            item = self.row_lay.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        for i, (label, slot) in enumerate(buttons):
            b = QPushButton(label)
            if i == 0:
                # 一组出口里的**第一个**是主按钮（`31-…` §3 的排法就是主动词在前）
                set_kind(b, "primary")
            b.setToolTip(TOOLTIPS.get(label.split()[0], ""))
            b.clicked.connect(lambda _=False, s=slot: s())
            self.row_lay.addWidget(b)
        self.row_lay.addStretch(1)

def _crop_image_file(dest: str, rect) -> None:
    """G1 D5：把 QMP 存下的整帧 PNG 裁成可见区域（原地覆盖）。"""
    if not rect:
        return
    w, h, x, y = rect
    image = QImage(dest)
    if image.isNull() or x + w > image.width() or y + h > image.height():
        return
    image.copy(x, y, w, h).save(dest)
