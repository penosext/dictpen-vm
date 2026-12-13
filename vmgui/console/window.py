"""控制台主窗口：设备视图 + 常驻状态栏 + 可收起右抽屉（`30-console-ui.md` §1 B 布局）。

三条纪律照抄不改：

* 设备视图**只画宿主收到的那帧**，尺寸从帧读、**按面板声明裁剪**（决策 #8 / #27）。
* 触摸**单点**，滚轮 → 一次整屏 swipe（决策 #9）；鼠标右键 → 从左往右滑（返回/退出）。
* 必须有一条**不依赖 VM 通道**的日志出口 —— 抽屉「串口」读宿主 `vm\\serial.log`（决策 #7）。

空态文案与按钮见 `31-console-copy.md` §3；判据来自 `core/rules.py`，采集来自
`core/probe.py`。本文件只负责把它们摆出来，不做判定、不发探针命令。
"""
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
# 「取帧」那格的断流阈值 = max(2 s, 请求节奏 ×6)。两个数都是**为了不误伤**：
# ×6 让"慢但活着"的流（客机忙时一次截屏要 900 ms）不闪成断流；2 s 的下限是因为
# 心跳是 1 s 一跳，比这更短只会抖。实测节奏 216~240 ms（#50 / Q60）→ 2 s ≈ 少 8 帧。
RATE_STALE_FLOOR_S = 2.0
RATE_STALE_FACTOR = 6.0
RATE_TICK_MS = 1000           # 只为重估「取帧」一格：断流后没有别的定时器会去碰它
# 实际尺寸与"我们请求的那对"差多少才算用户拖过窗口。Qt 会因为布局最小尺寸 / 屏幕钳制
# 把一个请求改掉几像素，而且那类调整可能**延后投递** —— 精确比对会把程序自己的 resize
# 误判成用户接管，从此窗口不再跟着 guest 分辨率走。
RESIZE_TOLERANCE_PX = 16

# 内部键与日志格式：不是用户文案，窗口层自己命名（A2）。
KEY_DISK_FULL = "disk-full:"
BRANCH_DISK_PCT_CORE = "pct+core"
BRANCH_DISK_PCT = "pct"
BRANCH_DISK_CORE = "core"
LOG_FRAME_SIZE_MISMATCH = "尺寸 %dx%d 与我们的 %dx%d 差得超过 %d px → 视为用户接管"

# 重建确认与中止框的按钮顺序（默认键都是「取消」，由调用处 setDefaultButton 保证）。
FRESH_CONFIRM_CHOICES = (T.DLG_FRESH_CONFIRM_BTN, T.DLG_CANCEL_BTN)
FRESH_ABORT_CHOICES = (T.DLG_FRESH_SKIP_BACKUP_BTN, T.DLG_CANCEL_BTN)

# U3 C3/T3：终端要放行的宿主快捷键。本步只定义，不接线。
RESERVED_TERMINAL_SHORTCUTS = ("Ctrl+B", "Ctrl+`")
TOGGLE_SIDEBAR_SHORTCUT = "Ctrl+B"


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

TOOLTIPS = {T.TB_START_BTN: T.TIP_START_TIP,
            T.TB_STOP_BTN: T.TIP_STOP_TIP,
            T.TB_RESTART_BTN: T.TIP_RESTART_TIP,
            T.TB_SHOT_BTN: T.TIP_SHOT_TIP,
            T.TB_PACK_BTN: T.TIP_DEVICE_TIP,
            T.TB_BACK_BTN: T.TIP_BACK_TIP,
            T.TB_PAUSE_LABEL: T.TIP_PAUSE_TIP,
            T.TB_SCAN_BTN: T.TIP_SCAN_TIP,
            T.TB_SIDEBAR_KEY_BTN: T.TIP_SIDEBAR_TIP}

# U4a 1.6 / 0.3：窗口最小宽度与对话框最小宽度（逻辑像素）。
WINDOW_MIN_WIDTH = 900
WINDOW_MIN_HEIGHT = 420
DEFAULT_HEIGHT_RATIO = 0.85   # 默认窗口最多占可用高 85%，给标题栏/任务栏留余量
DIALOG_MIN_WIDTH = 480

# U4a 1.7 / U4b 2.1：溢出收起的优先级 —— 整组依次收起，前一组收完还不够才动下一组。
# 1024 只收设备键；900 再收缩放与截图/暂停（它们同组，避免半组悬空）。
OVERFLOW_GROUPS = (("act_escape", "home", "vol_down", "vol_up"),
                   ("btn_zoom", "act_shot", "chk_pause"),
                   ("act_fast", "act_fast_save", "act_restart"))
# 始终留在工具条上的项（其余都可以被 ⋯ 收走）。
ALWAYS_VISIBLE = ("btn_pack", "btn_start", "btn_stop", "act_drawer")

# `39` §2 #2 / §5 #8：面板里那行引导**不许**出现 `dpctl`（人不知道它是什么）。
SHELL_PLACEHOLDER = T.CMD_SHELL_PLACEHOLDER
SHELL_INPUT_PLACEHOLDER = T.CMD_SHELL_INPUT_PLACEHOLDER

# 「文件」页的默认落点：文档里那条 canonical 例子就是 `/userdata`（`dpctl put a.txt /userdata/a.txt`）。
# ⚠ 它**就是状态盘**，所以这一页必须一直显示"还剩多少"（`42` §2.2）。
FILE_DEFAULT_DIR = "/userdata"

# 「装 miniapp」那一行（人点名要的功能）：只吃 `.amr`、落点固定 `/userdata/<原名>`、
# **落地成功了才发安装命令**。对话框过滤器就写这一个类型 —— 这一行不是通用文件行，
# 别的文件要用上面那行「放进去」（误选一个 `.so` 装下去是要改设备的）。
AMR_FILTER = T.FILE_AMR_FILTER_STATE
AMR_SUFFIX = ".amr"

# Q49 那条警告的出口 `看这个目录` 填的是**列目录的命令**，不是「文件」页"取回来"那格的路径。
# 原因（千问读码，`31` §9 原来那条设计是错的）：`dpctl get` 先 sftp `get` 再回落 `ssh cat`，
# 两头都只吃**单个文件**（`dpctl.py:1128-1148`）—— 把目录填进"取回来"只会换来一次
# "不是常规文件"的失败回执，比不给出口更糟。命令里只用 `ls -l` + `head`（探针本来就在用
# `ls | wc -l`、`tail -c`，busybox 这两样实测有）；**不用 `-S`**，那个在最弱的 rv1106 一族没验过。
COREFILE_DIR = "/userdisk/corefile"
COREFILE_LS_CMD = f"ls -l {COREFILE_DIR} | head -40"

# 空态正文里单行最多显示多少个字符。串口里出现过 **4111 字符**的 `echo <base64>` 回显
# （Q48，千问实测）：`QLabel` 的 wordWrap 只在词边界折行，那种没有空格的超长行会原样量宽
# → 窗口被撑到 **5950 px**、右侧全在屏外。所以这里**硬折**（按字符切），不指望 wordWrap。
TAIL_LINE_MAX = 100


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


# 「点左上角」应急键的落点（决策 #74）：按**面板比例**，不写绝对像素（换族就废）。
# 千问实测两颗样本**都在 s7pro 1020×240**：`规范扫描 ×`≈(44,42) = 4.3%/17.5%、
# `配置网络 <`≈(43,37) = 4.2%/15.4% → 取 **4.2% / 16%**。
# ⚠ 另外两族（a6pro/a7pro）的实测落点还没到 —— 所以下面留了**按包覆盖**的表，
#   拿到数就填一行，不必改算法（绝对像素换族就废这件事是千问自己纠正的）。
ESCAPE_TAP_RATIO = {"default": (0.042, 0.16)}

# 按住多久（ms）：与 `dpctl tap` 同口径 —— 太短会被 mousedev 当成抖动，不是一次点击。
TAP_HOLD_MS = 220

# 右键 → 「从左往右滑」返回手势：起点贴画面左缘，终点走到画面 45% 处。
# 笔的返回是左缘手势（`LeftSwipeBackGesture`），起手必须贴着左边；步数/间隔与触控桥
# 的拖动判定（CLICK_SLOP=4 px）配套 —— 640 宽的面板每步约 29 px，不会被当成点击抖动。
BACK_SWIPE_STEPS = 10
BACK_SWIPE_STEP_DELAY_S = 0.02
BACK_SWIPE_DISTANCE_RATIO = 0.45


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



# ⚠ 别用 `bluetoothctl devices` 取清单：蓝牙没上电/没有 bluetoothd 时它会**挂住**
# （实测 `dpctl sh` 直接超时 60 s）。这里只读两个不吃守护进程的地方：
# `hciconfig`（控制器状态）＋ `/var/lib/bluetooth/*/*/info`（配对库）。
BT_REPORT_CMD = ("echo @@status; btmgmt info 2>&1 | head -12; "
                 "echo @@devices; for f in /var/lib/bluetooth/*/*/info; do "
                 "[ -f \"$f\" ] || continue; "
                 "a=$(basename $(dirname $f)); "
                 "n=$(sed -n 's/^Name=//p' \"$f\" | head -1); "
                 "echo \"Device $a ${n:-?}\"; done")
# 扫描不经过 bluetoothd：客机固件里 bluetoothd 由笔的蓝牙入口拉起，控制台没开那个入口时
# `bluetoothctl --timeout 8 scan on` 会卡在 D-Bus（实测直接挂住 60 s）。btmgmt 直接和
# 内核 HCI 说话，`--timeout` 到了就退。
BT_UP_CMD = "btmgmt power on 2>&1; btmgmt le on 2>&1"
BT_SCAN_CMD = "btmgmt --timeout 8 find 2>&1 | tail -20"


# 声音页：只读两处 —— 声卡清单与那颗 mixer 控件；控件名是 QEMU USB Audio 报的原文。
# 卡号不写死：厂商 HAL 把音量写到哪张卡由包声明（`[audio].volume_card`），盯错卡就是
# "滑杆动了、值不动"（s7pro 在 card2，见 harness.volume_card 的注释）。
SND_CTL = "Audio Output Volume Control"


def snd_report_cmd(card: int) -> str:
    return ("echo @@cards; cat /proc/asound/cards 2>&1 | head -8; "
            "echo @@mix; amixer -c %d sget '%s' 2>&1 | head -8" % (card, SND_CTL))


SND_TONE = "/tmp/vm-tone.wav"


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


class UiBridge(QObject):
    """后端/工作线程 → UI 线程的转接。emit 在别的线程，Qt 自动排队到此对象所在线程。"""
    frame = Signal(object)
    resolution = Signal(int, int)
    state = Signal(str, str)
    shot = Signal(str, bool, str)
    decision = Signal(object)
    dpctl = Signal(str, int, str)
    miniapp_started = Signal(int, str)
    shell = Signal(str, int, str)
    file_op = Signal(str, int, str)
    space = Signal(int, str)
    machine = Signal(object)             # 「配置」页的客机侧读数（内存 / CPU / 文件系统）
    machine_note = Signal(str, int, str)  # 「配置」页动作的回执（改参数 / 扩容 / resize2fs）
    bt = Signal(str, int, str)           # 「蓝牙」页的回执（刷新 / 开关 / 扫描 / 连断）
    snd = Signal(int, str, int, str)     # 「声音」页的回执（代次 / 刷新 / 测一下 / 音量）
    backup_failed = Signal(str)           # 重建前备份失败（原因）


@dataclass(frozen=True)
class Item:
    """状态栏的一项：窗口只按 side/priority 摆放与收起，不再拼字符串。"""
    side: str                      # left | right
    kind: str                      # pack / vm / rate / frame_size / zoom / badge
    text: str
    state: str = "none"            # ok | warn | bad | unknown | none
    tooltip: str = ""
    priority: int = 100            # 右侧：数字越小越先被收起


@dataclass(frozen=True)
class StatusInput:
    """`status_items()` 的全部输入（纯数据，函数不碰窗口）。"""
    pack: str
    runtime: str
    pstate: str
    vm_running: bool
    view: str
    has_frame: bool
    frame_w: int
    frame_h: int
    panel_w: int
    panel_h: int
    zoom: str
    uptime_token: str
    probe_ok: str
    probe_values: dict
    ui_starting: bool
    waited_text: str
    rate_text: str
    # G1 D6：可见区域之外还要知道整帧与裁剪声明（tooltip 用）。
    full_w: int = 0
    full_h: int = 0
    crop: dict = field(default_factory=dict)
    crop_valid: bool = True
    crop_reason: str = ""


def _diag_entries(inp: StatusInput):
    """诊断四项（触摸 / 状态盘 / corefile / 应用）：(state, text, tooltip)。"""
    vals = inp.probe_values or {}
    alive = inp.probe_ok in ("ok", "serial") and bool(vals)
    if not alive:
        return [("unknown", T.STATUS_DIAG_EMPTY_STATE, T.STATUS_PROBE_EMPTY_LOG)]
    entries = []
    if inp.ui_starting:
        entries.append(("unknown", T.STATUS_TOUCH_UI_STARTING_STATE,
                        T.STATUS_TOUCH_UI_STARTING_LOG))
    elif "holder" not in vals:
        entries.append(("unknown", T.STATUS_TOUCH_NO_DATA_STATE, ""))
    elif vals.get("holder"):
        entries.append(("ok", T.STATUS_TOUCH_OPEN_STATE, ""))
    else:
        entries.append(("warn", T.STATUS_TOUCH_CLOSED_STATE,
                        T.STATUS_DIAG_TOUCH_CLOSED_TIP))

    pct = P.state_pct(vals)
    if pct is None:
        entries.append(("unknown", T.STATUS_DISK_SAMPLE_MISSING_LOG, ""))
    elif pct >= R.DEGRADE_STATE_PCT:
        entries.append(("warn", T.status_disk_line(pct), T.STATUS_DISK_FULL_KEY_LABEL))
    else:
        entries.append(("ok", T.status_disk_line(pct), ""))

    core = P.core_count(vals)
    if core is None:
        entries.append(("unknown", T.STATUS_COREFILE_SAMPLE_MISSING_LOG, ""))
    elif core > R.DEGRADE_CORE:
        entries.append(("warn", T.status_corefile_line(core),
                        T.STATUS_DISK_FULL_KEY_LABEL))
    else:
        entries.append(("ok", T.status_corefile_line(core), ""))

    adapt = P.app_adapt(vals)
    if "apps" not in vals:
        entries.append(("unknown", T.STATUS_APPS_SAMPLE_MISSING_LOG, ""))
    elif adapt and adapt[1]:
        entries.append(("warn", T.status_apps_line(adapt[1]),
                        T.STATUS_APPS_PATH_MISSING_LOG))
    elif vals.get("apps") == "-":
        entries.append(("ok", T.STATUS_APPS_UNKNOWN_LOG, ""))
    else:
        entries.append(("ok", T.STATUS_APPS_OK_LOG, ""))
    return entries


def _crop_tooltip(inp: StatusInput) -> str:
    """G1 D6：可见尺寸之外的补充 —— 整帧多大、自哪裁；无效时说原因。"""
    if not inp.crop.get("enabled") or not inp.full_w or not inp.full_h:
        return ""
    if inp.crop_valid:
        return T.status_crop_tip(inp.full_w, inp.full_h,
                                 int(inp.crop.get("x") or 0),
                                 int(inp.crop.get("y") or 0))
    return {"size": T.STATUS_CROP_INVALID_SIZE_STATE,
            "out": T.STATUS_CROP_INVALID_OUT_STATE}.get(
                inp.crop_reason, T.STATUS_CROP_INVALID_TYPE_STATE)


def status_items(inp: StatusInput) -> list:
    """U4b 1.1：状态栏的纯函数模型（左右两段 + 诊断徽标折叠规则）。"""
    items = []
    pack_name = inp.pack or (
        T.STATUS_NO_PACK_STATE if inp.pstate == "fresh"
        else T.STATUS_PACK_UNKNOWN_STATE)
    items.append(Item("left", "pack", T.status_pack_item_line(pack_name),
                      "ok" if inp.pack else "unknown",
                      inp.runtime or "-", 0))

    if inp.view == R.VIEW_VM_DOWN:
        items.append(Item("left", "vm", T.STATUS_VM_STOPPED_STATE, "none", "", 0))
    elif inp.view == R.VIEW_BOOTING:
        items.append(Item("left", "vm", T.status_vm_starting_line(inp.waited_text),
                          "none", "", 0))
    elif inp.vm_running:
        known = inp.uptime_token != T.STATUS_VM_UPTIME_UNKNOWN_LABEL
        items.append(Item("left", "vm",
                          T.status_vm_running_line(inp.uptime_token),
                          "ok" if known else "unknown", "", 0))
    else:
        items.append(Item("left", "vm", T.STATUS_VM_STOPPED_STATE, "none", "", 0))

    if inp.view == R.VIEW_QMP_BUSY:
        items.append(Item("right", "frame_occupied",
                          T.STATUS_FRAME_OCCUPIED_STATE, "warn",
                          T.STATUS_QMP_TAKEOVER_TIP, 30))
    elif inp.has_frame:
        stale = "" if inp.vm_running else T.STATUS_STALE_LABEL
        items.append(Item("right", "frame_size",
                          T.status_frame_size_line(inp.frame_w, inp.frame_h, stale),
                          "ok", _crop_tooltip(inp), 30))
    elif inp.panel_w and inp.panel_h:
        items.append(Item("right", "frame_size",
                          T.status_panel_line(inp.panel_w, inp.panel_h),
                          "unknown", "", 30))
    else:
        items.append(Item("right", "frame_size", T.STATUS_FRAME_UNKNOWN_LOG,
                          "unknown", "", 30))

    items.append(Item("right", "zoom", inp.zoom, "none", "", 20))
    items.append(Item("right", "rate", inp.rate_text, "none", "", 40))

    entries = _diag_entries(inp)
    warn = [e for e in entries if e[0] in ("warn", "bad")]
    ok = [e for e in entries if e[0] == "ok"]
    unknown = [e for e in entries if e[0] == "unknown"]
    for state, text, tip in warn:
        items.append(Item("right", "badge", text, state, tip, 10))
    if unknown:
        items.append(Item("right", "badge", T.STATUS_DIAG_EMPTY_STATE, "unknown",
                          "\n".join(e[1] for e in unknown), 10))
    elif ok:
        items.append(Item("right", "badge", T.STATUS_DIAG_BADGE_LABEL, "ok",
                          "\n".join(e[1] for e in ok), 10))
    return items


class StatusBadge(QWidget):
    """U4b 1.3：圆点 + 文字。颜色只做辅助，文字必须保留。"""

    COLORS = {"ok": "success", "warn": "warn", "bad": "danger_text",
              "unknown": "text_faint", "none": "text_faint"}

    def __init__(self, text: str = "", state: str = "none", parent=None):
        super().__init__(parent)
        self.setObjectName("statusBadge")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.dot = QLabel()
        self.dot.setObjectName("statusDot")
        self.dot.setFixedSize(8, 8)
        self.text = QLabel()
        self.text.setObjectName("statusBadgeText")
        lay.addWidget(self.dot)
        lay.addWidget(self.text)
        self.set_state(state)
        self.set_text(text)

    def set_state(self, state: str) -> None:
        self.state = state
        color = theme.TOKENS[self.COLORS.get(state, "text_faint")]
        self.dot.setStyleSheet(f"background: {color}; border-radius: 4px;")

    def set_text(self, text: str) -> None:
        self.text.setText(text)
        if self.parentWidget() is None:
            # U4e A1：无父的 QWidget 一 `setVisible(True)` 就成**顶层窗口**。
            # 复现到的无名小窗口（96×12 客户区 + 标题栏）就是这里：
            # `StatusBadge("诊断 暂无数据")` 在 `addWidget` 之前先把自己 show 了。
            # 创建时必须带父（A2）；这一条只是兜底，绝不让人再踩。
            self.setVisible(False)
        else:
            self.setVisible(bool(text))


class ConsoleWindow(QMainWindow):
    def __init__(self, cfg, session, pack: Optional[str] = None,
                 *, autostart: bool = True, width_source=None) -> None:
        super().__init__()
        self.setMinimumWidth(WINDOW_MIN_WIDTH)
        # U4b 0.1：再矮就成一条缝了；420 仍够滚动区里的内容用。
        self.setMinimumHeight(WINDOW_MIN_HEIGHT)
        # U4d A1：宽度来源的注入点。生产为 None（走 QFontMetrics）；
        # 测试传 FixedWidths —— 宽度表不依赖机器上的字体度量。
        self._width_source = width_source
        self.cfg = cfg
        self.session = session
        self.pack = pack or harness.current_pack()
        # 开局就把颜色通道对齐到这台（`__main__` 也设了一次，但窗口可以带着
        # 与 args 不同的 pack 构造 —— 两个值不许各说各话）。
        session.set_swap_rb(harness.swap_rb(self.pack))
        self.keymap = KeyMapper(cfg.get("input.keymap"))
        self._pointer_mode = "absolute"
        self._decision: Optional[R.Decision] = None
        self._probe: Optional[P.Probe] = None
        self._packs: list = []
        self._pending_pack = ""                         # 「关机并切到 X」里那个 X（回执来了才生效）
        self._prev_bridge_pids: Optional[tuple] = None   # F4：记集合，不记一个 int
        self._prev_holder_pid: Optional[int] = None
        self._probe_busy = False                          # 上一轮探针没回来就不起新的
        self._shell_busy = False                          # 窗口内 shell 同时只跑一条
        self._file_busy_flag = False                      # 「文件」页同时只跑一个取/放/装
        self._bt_busy = False                             # 「蓝牙」页同时只跑一条命令
        self._snd_job = None                              # 「声音」页当前命令（可中断）
        self._snd_gen = 0                                 # 声音页代次：旧命令的回执不认
        self._last_flags_key = ""
        # 后端报上来的连接状态（`""` = 还没收到过任何一次 STATE 事件，**不等于**"没连上"）。
        # `_on_state` 以前只拿它改指针模式、把 state/detail 整个丢掉，于是"从没连上 QMP"和
        # "连上了但没画面"在界面里是同一句话 —— 见 `_note_flags` 的 `no-frame` 分支。
        self._sess_state = ""
        self._busy = False
        self._readonly = False
        self._bwrap_view = None
        self._close_after_bwrap = False
        # 画面是"字盒居中"的（x7 的 960×266 塞进 960×541 的画布，上下各一大条黑边）。
        # 画布上任何一点都会被 `screen_to_guest` **钳到画面边缘**再发出去 —— 于是点黑边等于
        # 在画面最上/最下一行上点了一下，人看到的就是"点在画面外，客机却动了，还动错地方"。
        # 所以要在"画面外"这一层挡住，而不是让钳位替人决定（`mapper.inside()` 本来就有）。
        self._touch_active = False    # 这一按是从画面内开始的（后续滑到画面外也要把抬起发出去）
        self._back_swipe_active = False   # 右键返回手势正在发（期间的鼠标事件一律不转发）
        self._self_size = (0, 0)      # 我们最后一次"打算"的尺寸
        self._full_frame = False      # G1 D5：缩放菜单里的「显示整帧」
        self._shot_rect = None        # G1 D5：本次存图要裁的帧坐标矩形
        self._expect_resize = False   # 刚请求过 resize：下一个事件是我们的，不是用户的
        self._user_sized = False      # 用户拖过窗口，之后只改画布不改窗口
        # U4a.1 B3：用户改过高度之后，换包/缩放/帧/侧栏都不许再改高度（宽度仍可跟包走）。
        self._height_locked = False
        self._initial_clamped = False     # 首次 show 夹到屏幕可用高度，之后不再替用户决定
        self._refit_next_frame = False  # 换过设备：下一帧按新面板重新套窗口（见 `_on_frame`）
        self._started_at = time.time()
        self._paused = False                              # 「暂停画面」开关
        self._auto_paused = False                         # 窗口最小化时自动停取帧
        self._minimized = False                           # 最小化期间探针也停
        self._zoom = None                                 # None = 适合窗口（`39` §4.2 的缩放档位）
        self._frame_gaps = deque(maxlen=24)               # 取帧节奏（我们自己量的 ms）
        self._last_frame_t = 0.0
        self._gap_discard = False     # True = 下一帧的间隔**不当节奏样本**（跨暂停边界用）
        self._rate_text = ""          # 最后一次写进工具条的那串字（1 s 心跳靠它省重排）

        self._set_title()
        # U4b 0.4：溢出重算的两个延迟槽。用窗口自己的 QTimer（而不是
        # QTimer.singleShot）——窗口销毁时定时器随之取消，不会在被 deleteLater 之后
        # 再回调到已删除的 QToolBar 上。
        self._overflow_timer = QTimer(self)
        self._overflow_timer.setSingleShot(True)
        self._overflow_timer.timeout.connect(self._on_layout_tick)
        self._overflow_late_timer = QTimer(self)
        self._overflow_late_timer.setSingleShot(True)
        self._overflow_late_timer.timeout.connect(self._on_layout_tick)

        self._build_chrome()
        self._build_toolbar()
        self._build_status()
        self._build_drawer()

        self.bridge = UiBridge()
        session.bus.on(ev.FRAME, self.bridge.frame.emit)
        session.bus.on(ev.RESOLUTION, self.bridge.resolution.emit)
        session.bus.on(ev.STATE, self.bridge.state.emit)
        session.bus.on(ev.SHOT, self.bridge.shot.emit)
        self.bridge.frame.connect(self._on_frame)
        self.bridge.resolution.connect(self._on_resolution)
        self.bridge.state.connect(self._on_state)
        self.bridge.shot.connect(self._on_shot)
        self.bridge.decision.connect(self._on_decision)
        self.bridge.dpctl.connect(self._on_dpctl)
        self.bridge.miniapp_started.connect(self._on_miniapp_started)
        self.bridge.shell.connect(self._on_shell)
        self.bridge.file_op.connect(self._on_file_op)
        self.bridge.space.connect(self._on_space)
        self.bridge.machine.connect(self._on_machine)
        self.bridge.machine_note.connect(self._on_machine_note)
        self.bridge.bt.connect(self._on_bt)
        self.bridge.snd.connect(self._on_snd)
        self.bridge.backup_failed.connect(self._fresh_backup_failed)

        self.canvas.mouse_moved.connect(self._on_mouse_move)
        self.canvas.mouse_pressed.connect(self._on_mouse_press)
        self.canvas.mouse_released.connect(self._on_mouse_release)
        self.grab = PointerGrab(self.canvas)

        self._probe_timer = QTimer(self)
        self._probe_timer.timeout.connect(self._kick_probe)
        self._serial_timer = QTimer(self)
        self._serial_timer.timeout.connect(self._refresh_serial)
        # 「取帧」一格**必须**有东西在断流之后来敲它一次。旧写法只在帧到达和按暂停时刷，
        # 于是流一断，那一格就停在最后量到的数上、永远用现在时报一个已经结束的节奏
        # （Q64 第一条）。这一跳不读文件、不探活、不开进程，只做一次减法 + 条件 setText。
        self._rate_timer = QTimer(self)
        self._rate_timer.timeout.connect(self._refresh_rate_label)
        # U4b 0.4：测试传 autostart=False，不启定时器、不排首轮探针 ——
        # 测试不再依赖真实定时器，也不需要 monkeypatch 方法名。
        if autostart:
            self._probe_timer.start(PROBE_INTERVAL_MS)
            self._serial_timer.start(SERIAL_INTERVAL_MS)
            self._refresh_serial()
            self._rate_timer.start(RATE_TICK_MS)
            QTimer.singleShot(0, self._kick_probe)
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._on_focus_changed)

    # ------------------------------------------------------------------ #
    # 构建
    # ------------------------------------------------------------------ #
    def _build_chrome(self) -> None:
        self.canvas = Canvas(self.cfg)
        self.canvas.setMinimumHeight(160)     # U4a.1 B2：画布可缩，但不许缩到看不见
        self.empty = _EmptyPane()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.canvas)
        self.stack.addWidget(self.empty)

        self.drawer = QWidget()
        self.drawer.setObjectName("drawer")       # QSS 只在这里给抽屉上底色 + 左侧 hairline
        self.drawer.setMinimumWidth(300)
        self.drawer.setMaximumWidth(420)
        self._drawer_open = True

        central = QWidget()
        lay = QHBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.stack, 1)
        lay.addWidget(self.drawer, 0)
        self.pages = QStackedWidget()
        self.pages.addWidget(central)
        self.setCentralWidget(self.pages)

    def _set_title(self) -> None:
        """`39` §2 #4：标题里不出现内部词（"设备视图"是 `view` 的名字），只写包名。"""
        self.setWindowTitle(T.dlg_main_title(self.pack) if self.pack else T.DLG_MAIN_TITLE)

    def _refresh_rate_label(self) -> None:
        """把取帧节奏写成一行读数（`39` §2 #3 / #69）。四档，**每档都只说量到的事**：

        * `取帧 —`：本次会话一帧都没收到过 —— 没量过就没有数，不许编（#30）。
        * `取帧 233 ms（199~264）`：**当前还在流**时才有这一档。断流之后旧读数必须让位，
          否则这一格会用现在时报一个已经结束的节奏（Q64 第一条：同一行状态栏写
          `帧 …（上次）`，工具条却写"正在每 233 ms 出一帧"—— 两个读数两套真相）。
        * `取帧 停了 4 分`：收到过，然后断了，而**不是你按的暂停**。它说的只是
          "控制台这一侧没收到帧"，不等于"客机卡住了" —— 出口在 tooltip 里。
        * `取帧 暂停`：用户自己的动作，优先级最高（否则"暂停"会被"停了"覆盖成故障味）。
        """
        if self._paused:
            self._set_rate(T.STATUS_FRAME_PAUSED_STATE)
            return
        if not self._last_frame_t:
            self._set_rate(T.STATUS_FRAME_INTERVAL_UNKNOWN_STATE)
            return
        age = time.monotonic() - self._last_frame_t
        poll = max(0.005, int(self.cfg.get("display.frame_poll_ms", 30)) / 1000.0)
        if age > max(RATE_STALE_FLOOR_S, RATE_STALE_FACTOR * poll):
            self._set_rate(T.STATUS_FRAME_INTERVAL_STOPPED_STATE + _age_text(age))
            return
        if not self._frame_gaps:
            self._set_rate(T.STATUS_FRAME_INTERVAL_UNKNOWN_STATE)
            return
        gaps = sorted(self._frame_gaps)
        self._set_rate(T.status_frame_interval_line(sum(gaps) / len(gaps), gaps[0], gaps[-1]))

    def _set_rate(self, text: str) -> None:
        """只在字**真的变了**时才写标签。心跳是 1 s 一跳，`停了 4 分` 会连着 60 次一模一样，
        而 `QLabel.setText` 不看内容是否相同、每次都重排版 —— 省掉它，别的都不省。"""
        if text == self._rate_text:
            return
        self._rate_text = text
        self.lbl_rate.setText(text)
        if hasattr(self, "status_right"):
            self._update_status_collapse()

    def _build_toolbar(self) -> None:
        """U4a 1.1：按视觉规范 v1.1 的第 1、3 条分组，右侧只留「⋯」溢出。

        分组：固件包 ｜ 电源/快照 ｜ 应急与实体键 ｜ 画面（截图/暂停/缩放/右侧栏） ｜ ⋯
        U4b 1.2：「画面间隔」已移到状态栏右侧。
        """
        tb = QToolBar(T.TB_CONSOLE_LABEL, self)
        tb.setMovable(False)
        tb.setFloatable(False)
        self.addToolBar(tb)
        self.toolbar = tb
        self._tb_actions = {}
        self._tb_order = []
        self._tb_separators = []
        self._overflow_collapsed = set()
        self._overflow_sig = None
        self._overflow_busy = False

        def sep():
            a = tb.addSeparator()
            self._tb_separators.append(a)
            self._tb_order.append(f"sep{len(self._tb_separators)}")
            return a

        def put(name, action):
            self._tb_actions[name] = action
            self._tb_order.append(name)
            tb.addAction(action)
            return action

        def put_widget(name, widget):
            action = tb.addWidget(widget)
            self._tb_actions[name] = action
            self._tb_order.append(name)
            return action

        # 1) 固件包
        self._build_pack_menu()
        put_widget("btn_pack", self.btn_pack)
        sep()

        # 2) 启动（分裂）→ 快速启动 → 保存快照 → 关机（分裂）→ 重启
        self._build_start_button()
        put_widget("btn_start", self.btn_start)
        self.act_fast = self._tb_action(T.TB_FAST_BTN, self._fast_start_clicked)
        self.act_fast.setToolTip(T.TIP_FAST_TIP)
        put("act_fast", self.act_fast)
        self.act_fast_save = self._tb_action(T.TB_FAST_SAVE_BTN, self._fast_save_clicked)
        self.act_fast_save.setToolTip(T.TIP_FAST_SAVE_TIP)
        put("act_fast_save", self.act_fast_save)
        self._build_stop_button()
        put_widget("btn_stop", self.btn_stop)
        self.act_restart = self._tb_action(T.TB_RESTART_BTN, self._restart_clicked)
        put("act_restart", self.act_restart)
        sep()

        # 3) 返回 / 实体键
        self.act_escape = self._tb_action(T.TB_BACK_BTN, self._escape_clicked)
        put("act_escape", self.act_escape)
        self._key_actions = {}
        for _name, _t, _tip in (("home", "Home", T.TB_HOME_TIP),
                                ("vol_down", T.TB_VOLUME_DOWN_LABEL, T.TB_VOLUME_DOWN_TIP),
                                ("vol_up", T.TB_VOLUME_UP_LABEL, T.TB_VOLUME_UP_TIP)):
            _act = self._tb_action(_t, lambda _=False, n=_name: self._send_key(n))
            _act.setToolTip(_tip)
            _act.setProperty("tip_ok", _tip)
            self._key_actions[_name] = _act
            put(_name, _act)
        self._sync_key_actions()
        sep()

        # 4) 画面：截图 / 暂停 / 缩放 / 右侧栏
        self.act_shot = self._tb_action(T.TB_SHOT_BTN, self._shot_clicked)
        put("act_shot", self.act_shot)
        self.chk_pause = QAction(T.TB_PAUSE_LABEL, self, checkable=True)
        self.chk_pause.setToolTip(T.TIP_PAUSE_TIP)
        self.chk_pause.toggled.connect(self._pause_toggled)
        put("chk_pause", self.chk_pause)
        self._build_zoom_menu()
        put_widget("btn_zoom", self.btn_zoom)
        self.act_drawer = self._tb_action(T.TB_SIDEBAR_BTN, self._toggle_drawer,
                                          checkable=True)
        self.act_drawer.setShortcut(QKeySequence(TOGGLE_SIDEBAR_SHORTCUT))
        self.act_drawer.setChecked(True)
        put("act_drawer", self.act_drawer)
        sep()

        # 右侧：「⋯」溢出（「画面间隔」已移到状态栏，见 U4b 1.2）
        spacer = QWidget(self.toolbar)
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        put_widget("spacer", spacer)
        self._sep_overflow = sep()

        self.overflow_menu = QMenu(self)
        self.btn_overflow = QToolButton(self.toolbar)
        self.btn_overflow.setObjectName("overflowBtn")
        self.btn_overflow.setText("⋯")
        self.btn_overflow.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_overflow.setPopupMode(QToolButton.InstantPopup)
        self.btn_overflow.setMenu(self.overflow_menu)
        self.btn_overflow.setToolTip("更多操作")
        put_widget("btn_overflow", self.btn_overflow)

        # 工具条按钮只在键盘导航时出现焦点环（鼠标点击不抢焦点）。
        for button in tb.findChildren(QToolButton):
            button.setFocusPolicy(Qt.TabFocus)
        self._defer_overflow()

    def _build_start_button(self) -> None:
        """1.2 分裂按钮：主键 = 启动，箭头菜单 = 启动选项。

        M1：bwrap 三个入口是**菜单项**，放在「启动时预加载扫描翻译」之后，
        用一条分隔线隔开；工具条上不出现（宽度表与溢出集合保持合并前不变）。
        """
        self.act_start = self._tb_action(T.TB_START_BTN, self._start_clicked)
        self.start_menu = QMenu(self)
        self.chk_scan = QAction(T.TB_SCAN_LABEL, self, checkable=True)
        self.chk_scan.setToolTip(T.TIP_SCAN_TIP)
        self.chk_scan.setChecked(harness.scan_enabled())
        self.chk_scan.toggled.connect(self._scan_toggled)
        self.start_menu.addAction(self.chk_scan)
        self.start_menu.addSeparator()
        # 槽函数与文案选择都来自 origin/main，只改承载位置（菜单项，不是工具条）。
        self.act_bwrap = self._tb_action(T.TB_BWRAP_BTN, self._start_bwrap)
        self.act_miniapp = self._tb_action(T.TB_MINIAPP_BTN, self._start_miniapp_clicked)
        self.act_miniapp_reuse = self._tb_action(
            T.TB_MINIAPP_REUSE_BTN,
            lambda: self._start_bwrap(choose_amr=True, reuse=True))
        for action in (self.act_bwrap, self.act_miniapp, self.act_miniapp_reuse):
            self.start_menu.addAction(action)
        self.btn_start = SplitToolButton(self.toolbar)
        self.btn_start.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_start.setPopupMode(QToolButton.MenuButtonPopup)
        self.btn_start.setDefaultAction(self.act_start)
        self.btn_start.setMenu(self.start_menu)

    def _build_stop_button(self) -> None:
        """1.2 分裂按钮：主键 = 关机，箭头菜单 = 「立即断电」（danger）。"""
        self.act_stop = self._tb_action(T.TB_STOP_BTN, self._stop_clicked)
        self.stop_menu = QMenu(self)
        cut_box = QPushButton(T.TB_CUT_BTN, self.stop_menu)
        cut_box.setProperty("kind", "danger")
        self.btn_cut = QWidgetAction(self)
        self.btn_cut.setText(T.TB_CUT_BTN)
        self.btn_cut.setProperty("kind", "danger")
        self.btn_cut.setDefaultWidget(cut_box)
        cut_box.clicked.connect(self.btn_cut.trigger)
        self.btn_cut.setEnabled(False)
        self.btn_cut.triggered.connect(self._cut_clicked)
        self.stop_menu.addAction(self.btn_cut)
        self.btn_stop = SplitToolButton(self.toolbar)
        self.btn_stop.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_stop.setPopupMode(QToolButton.MenuButtonPopup)
        self.btn_stop.setDefaultAction(self.act_stop)
        self.btn_stop.setMenu(self.stop_menu)

    def _on_layout_tick(self) -> None:
        """延迟槽：工具条溢出与状态栏收起一起重算。"""
        self._update_overflow()
        self._update_status_collapse()

    def _defer_overflow(self, ms: int = 0) -> None:
        """在事件循环末尾重算溢出（窗口销毁时定时器一起没，不会回调到死对象）。"""
        timer = self._overflow_late_timer if ms else self._overflow_timer
        timer.start(ms)

    def _update_overflow(self) -> None:
        """1.7：宽度不够时按优先级整组收进「⋯」；有重入保护。"""
        if getattr(self, "_overflow_busy", False) or not hasattr(self, "toolbar"):
            return
        self._overflow_busy = True
        try:
            # 两趟：第一趟把项放回去并触发一次真实布局，第二趟量到的才是带皮肤的宽度。
            for _ in range(2):
                widths = self._item_widths()
                candidates = [set()]
                acc = set()
                for group in OVERFLOW_GROUPS:
                    acc |= set(group)
                    candidates.append(set(acc))
                chosen = candidates[-1]
                for collapsed in candidates:
                    if self._need_width(widths, collapsed) <= self.toolbar.width():
                        chosen = collapsed
                        break
                self._apply_collapse(chosen)
                self.toolbar.layout().activate()
            self._set_overflow_menu(chosen)
            self._sync_separators(chosen)
            self._overflow_collapsed = set(chosen)
            # 「在不在工具条」由 _apply_collapse 的 removeAction/insertAction 决定（QAction 层面）；
            # 控件是否可见是 Qt 布局的结果。随机游走 900..2000 证明 _need_width 的余量足够，
            # Qt 不会再把已放回的项藏起来，所以不再逐个 setVisible(True)（0.3 变异证明其冗余）。
            widget = self.toolbar.widgetForAction(
                self._tb_actions["btn_overflow"])
            if widget is not None:
                widget.setVisible(bool(chosen))
        finally:
            self._overflow_busy = False
        self._hide_ext_button()

    def _item_widths(self) -> dict:
        """先把所有项放回工具条量一次自然宽度 —— 不依赖 QToolBarLayout 的缓存。"""
        self._apply_collapse(())
        tb = self.toolbar
        tb.ensurePolished()
        out = {}
        for name in self._tb_order:
            action = self._tb_actions.get(name)
            widget = tb.widgetForAction(action) if action is not None else None
            if self._width_source is not None:
                out[name] = max(0, int(self._width_source.toolbar_item(name, widget)))
                continue
            if widget is not None:
                widget.ensurePolished()
            out[name] = max(0, widget.sizeHint().width()) if widget is not None else 0
        return out

    def _need_width(self, widths, collapsed) -> int:
        """4 px 栅格 + 工具条左右各 8 px padding 的算术模型（与真窗几何对得上）。"""
        names = []
        for name in self._tb_order:
            if name not in self._tb_actions:
                continue
            if name == "btn_overflow":
                if collapsed:
                    names.append(name)
                continue
            if name in ALWAYS_VISIBLE or name not in collapsed:
                names.append(name)
        total = sum(widths.get(name, 0) for name in names)
        # +38：Qt 的 QToolBarLayout 还额外算左右 padding 与扩展位（实测差 36~40 px）。
        # +56：没有收起项时「⋯」按钮本身也隐形，但 Qt 仍为它预留一个扩展位。
        reserve = 56 if not collapsed else 0
        return total + 8 + 38 + reserve

    def _apply_collapse(self, collapsed) -> None:
        tb = self.toolbar
        present = set(tb.actions())
        for name in self._tb_order:
            if name not in self._tb_actions or name in ALWAYS_VISIBLE:
                continue
            action = self._tb_actions[name]
            want = name not in collapsed
            if want and action not in present:
                self._insert_toolbar_action(name, action)
            elif not want and action in present:
                tb.removeAction(action)

    def _tb_action_for(self, name):
        """`_tb_order` 里的名字 → QAction（分隔线也在 `_tb_order` 里）。"""
        action = self._tb_actions.get(name)
        if action is not None:
            return action
        if name.startswith("sep"):
            try:
                return self._tb_separators[int(name[3:]) - 1]
            except (ValueError, IndexError):
                return None
        return None

    def _insert_toolbar_action(self, name, action) -> None:
        """按 `_tb_order` 的原位插回去，保持分组顺序（含分隔线边界）。"""
        tb = self.toolbar
        try:
            pos = self._tb_order.index(name)
        except ValueError:
            tb.addAction(action)
            return
        present = set(tb.actions())
        for later in self._tb_order[pos + 1:]:
            # 分隔线也要当锚点：否则收起后再放回来，动作会插到分组分隔线的另一边，
            # 视觉上变成「两条相邻分隔线」。
            nxt = self._tb_action_for(later)
            if nxt is not None and nxt in present:
                tb.insertAction(nxt, action)
                return
        tb.addAction(action)

    def _set_overflow_menu(self, collapsed) -> None:
        """收起集合变化时才重建菜单；菜单里放**同一个 QAction**，不复制处理逻辑。"""
        sig = tuple(n for n in self._tb_order if n in collapsed)
        if sig == self._overflow_sig:
            return
        self._overflow_sig = sig
        self.overflow_menu.clear()
        for name in sig:
            if name == "btn_zoom":
                sub = self.overflow_menu.addMenu(T.TB_ZOOM_BTN.strip())
                for action in self.zoom_actions.values():
                    sub.addAction(action)
                sub.addSeparator()
                sub.addAction(self.act_full_frame)
            else:
                self.overflow_menu.addAction(self._tb_actions[name])
        self._tb_actions["btn_overflow"].setVisible(bool(sig))

    def _sync_separators(self, collapsed) -> None:
        """U4c H2.2：只在两侧都有可见项时画分隔线。

        sep4 在「右侧栏」之后只剩弹性空白（尾部线），sep5 在 ⋯ 之前 ——
        两条都不许出现；sep2/sep3 跟着相邻分组一起收。
        """
        nav = not set(OVERFLOW_GROUPS[0]) <= collapsed
        screen = not set(OVERFLOW_GROUPS[1]) <= collapsed
        vis = (True, nav, screen, False, False)
        for action, on in zip(self._tb_separators, vis):
            action.setVisible(on)
        self._sep_overflow.setVisible(False)

    def _hide_ext_button(self) -> None:
        """Qt 自带的扩展按钮任何宽度都不许出现（1.7）。

        Qt 在每次布局里都会把它 `show()` 回来，所以只隐藏一次不成立 —— 装事件过滤器，
        Show 事件直接吞掉。
        """
        ext = self.toolbar.findChild(QToolButton, "qt_toolbar_ext_button")
        if ext is None:
            return
        if getattr(self, "_ext_button", None) is not ext:
            self._ext_button = ext
            ext.installEventFilter(self)
        ext.setVisible(False)
        ext.setEnabled(False)

    def eventFilter(self, obj, event) -> bool:                     # noqa: N802
        if (obj is getattr(self, "_ext_button", None)
                and event.type() == QEvent.Show):
            obj.setVisible(False)
            return True
        return super().eventFilter(obj, event)

    def _build_zoom_menu(self) -> None:
        """缩放档位（`39` §4.2）：扁屏在 `fit` 下由**高度**定倍率（1020×240 只能 1×），
        画面在宽屏上偏小 —— 人想要的是"**我能自己拧**"，不是我们替他算好。

        「适合窗口」= 现在那套自动算法（跟着分辨率走、拖过窗口就停）。
        选了具体倍率就**锁住**（分辨率变了也按这个倍率重排），点回「适合窗口」才解锁。
        """
        self.btn_zoom = QToolButton(self.toolbar)
        self.btn_zoom.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_zoom.setPopupMode(QToolButton.InstantPopup)
        self.btn_zoom.setToolTip(T.TIP_ZOOM_TIP)
        menu = QMenu(self.btn_zoom)
        self.zoom_actions = {}
        for label, z in ((T.TB_ZOOM_FIT_LABEL, None), ("1×", 1.0), ("1.5×", 1.5),
                         ("2×", 2.0), ("3×", 3.0)):
            a = QAction(label, self, checkable=True)
            a.triggered.connect(lambda _=False, zz=z: self._set_zoom(zz))
            menu.addAction(a)
            self.zoom_actions[label] = a
        # G1 D5：「显示整帧」不持久化，只影响本次显示的裁剪。
        menu.addSeparator()
        self.act_full_frame = QAction(T.TB_FULL_FRAME_LABEL, self, checkable=True)
        self.act_full_frame.setToolTip(T.TIP_FULL_FRAME_TIP)
        self.act_full_frame.toggled.connect(self._toggle_full_frame)
        menu.addAction(self.act_full_frame)
        self.btn_zoom.setMenu(menu)
        self._refresh_zoom_button()

    def _refresh_zoom_button(self) -> None:
        z = self._zoom
        self.btn_zoom.setText(T.TB_ZOOM_BTN + (T.TB_ZOOM_FIT_BTN if z is None else _zoom_text(z)))
        for label, act in self.zoom_actions.items():
            act.setChecked((z is None and label == T.TB_ZOOM_FIT_LABEL)
                           or (z is not None and label == _zoom_text(z)))

    def _set_zoom(self, z) -> None:
        """切档：始终改画布倍率；只有没被用户拖过窗口时才顺手把窗口套上去（#57/#60）。"""
        self._zoom = z
        self._refresh_zoom_button()
        if z is None:
            self._user_sized = False          # 「适合窗口」= 回到"跟着分辨率走"
        self._fit_window()
        if self._decision is not None:
            # 状态栏那个 `· 1×` 是**实际**倍率（画布变换算出来的），切档后必须重画，
            # 否则菜单写着 2×、读数还停在 1×。
            self._render_status(self._decision)

    def _build_pack_menu(self) -> None:
        """「固件包」那颗下拉（人点名：「控制台没有切换设备选项」）。

        形状抄「缩放」：InstantPopup 的 QToolButton，一台一行、正在管的那台打勾。
        为什么**不做**成每台一颗「起这台」（另一条候选）：那颗键把"选目标"和"动手"合成一步，
        而这一族最贵的错就是对着错的机器动手 —— 七台各有一套状态盘、面板、rootfs。
        选择留在这里，执行还是「启动」那颗（它是灰的时候自己会说为什么）。
        """
        self.btn_pack = QToolButton(self.toolbar)
        self.btn_pack.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_pack.setPopupMode(QToolButton.InstantPopup)
        self.btn_pack.setToolTip(TOOLTIPS[T.TB_PACK_BTN])
        self.pack_menu = QMenu(self.btn_pack)
        self.btn_pack.setMenu(self.pack_menu)
        self._pack_menu_sig: Optional[tuple] = None
        self._refresh_pack_menu()

    def _refresh_pack_menu(self) -> None:
        """重建菜单，**只在清单或选中项真的变了之后**才重建。

        每 5 s 一轮探针都会敲这里；不设闸门就是每轮 new 七个 QAction —— 这条 UI 线程
        已经为"每帧重排"付过两次账（#69 / Q64 那一族）。签名里把 `ready` 与面板一起带上：
        补完镜像、或「重扫 packs」之后，灰着的那行要能自己亮起来。
        """
        sig = tuple((str(p.get("name", "?")), bool(p.get("ready")),
                     str(p.get("panel") or "")) for p in self._packs) + (self.pack or "",)
        if sig == self._pack_menu_sig:
            return
        self._pack_menu_sig = sig
        self.pack_menu.clear()
        if not self._packs:
            self.pack_menu.addAction(T.MACHINE_PACK_EMPTY_LABEL).setEnabled(False)
        for p in self._packs:
            name = str(p.get("name", "?"))
            ready = bool(p.get("ready"))
            panel = str(p.get("panel") or "")
            a = self.pack_menu.addAction(
                f"{name}  {panel}" if ready and panel else
                (name if ready else T.machine_pack_line(name)))
            a.setCheckable(True)
            a.setChecked(name == self.pack)
            a.setEnabled(ready)                 # #28：缺镜像的那台不许被选中
            if ready:
                a.triggered.connect(lambda _=False, n=name: self._pack_chosen(n))
                a.setToolTip(T.tip_pack_line(p.get('soc') or '?', p.get('runtime') or '?'))
            else:
                # 错误串用 packlib 的**原文**（`31-console-copy.md` §8：控制台别自己造文案）
                bad = list(p.get("missing") or []) + list(p.get("md5_bad") or [])
                a.setToolTip("；".join(str(x) for x in bad)
                             if bad else str(p.get("reason") or T.TIP_PACK_UNAVAILABLE_LABEL))
        # 标签里**别自己写 ▾**：`InstantPopup` 的 QToolButton 已经画了一颗箭头，手动再加
        # 就是截图上那种「设备 x5pro ▾ ⌄」双箭头（真窗复核时抓到的）。参照系是「缩放」。
        self.btn_pack.setText(T.machine_pack_selected(self.pack or '—'))

    def _pack_chosen(self, name: str) -> None:
        if not name or name == self.pack:
            return            # 点的就是正在管的这台：不重画、不写日志、不动 VM
        if harness.vm_running():
            self._confirm_switch_while_running(name)
            return
        self._apply_pack(name)

    def _confirm_switch_while_running(self, name: str) -> None:
        """跑着的时候不许直接换目标：这一屏**整个是照着一台在跑的机器算的**（画面、探针、
        命令页、状态盘那一格）。改了目标不等于那些跟着改 —— 只会让人以为看到的就是新那台。
        所以先把那台停下来，再改目标。

        默认键是「取消」（#15/#71 那一族：回车不该落在"停掉你正在看的这台"上）；
        同意之后**只做关机这一步，不自动起机** —— 起机要 3~6 分钟，那是人的决定（#71）。
        """
        cur = harness.current_pack() or self.pack or "?"
        box = self._dialog_box(QMessageBox.Question)
        box.setWindowTitle(T.dlg_switch_title(name))
        box.setText(T.dlg_switch_question(cur, name))
        box.setInformativeText(
            T.dlg_switch_body(cur, name))
        ok = box.addButton(T.dlg_switch_confirm_label(name), QMessageBox.AcceptRole)
        cancel = box.addButton(T.DLG_CANCEL_BTN, QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is not ok:
            self._note(T.status_switch_cancelled(cur))
            return
        self._pending_pack = name
        self._busy = True
        self.act_start.setEnabled(False)
        threading.Thread(target=lambda: self.bridge.dpctl.emit(T.STATUS_ACTION_STOP_LOG, *harness.stop_vm()),
                         daemon=True).start()

    def _apply_pack(self, name: str, announce: bool = True) -> None:
        """改目标，并把所有**按包算**的读数一起换掉。

        必须一起清掉的是旧那台的**客机**读数（`_m_live`）：留着它，「配置」页会写成
        「下次 2G（新包）｜客机看到 1.93 GiB（旧那台）」—— 两个数不是同一台机器的，
        这正是 #30 那一族（不许拿别人的实测值给这台作证）。

        `announce=False` 给"顺手替他选上、但同一刻就要起机"那条路用（`_start_clicked`）：
        这时候写「按「启动」起这台」是在指一个他已经按过的键。
        """
        self.pack = name
        self._pending_pack = ""
        # 颜色通道是按包算的，而帧是逐帧取的：`Session.start()` 里只问一次，
        # 从 a6pro/a7pro 切走（或切进来）就会整屏 R/B 反着显示（2026-10-22 实测）。
        self.session.set_swap_rb(harness.swap_rb(name))
        self._set_title()
        # 画面上的一切都**属于旧那台**：最后一帧、缩放档、被拖过的窗口形状。换目标还留着它们，
        # 人看到的就是"新设备名字下挂着旧机器的画面"（再叠上旧面板的裁切线，像是被裁/错位）。
        # 清帧不是"看不见了"——空态会写「等待虚拟机画面…」，新机第一帧到了自己套窗口。
        self.canvas.clear()
        self._zoom = None
        self._user_sized = False
        self._refit_next_frame = True
        self._refresh_zoom_button()
        self._m_live = {}
        on_page = (self.tabs.widget(self.tabs.currentIndex())
                   is getattr(self, "machine_page", None))
        self._refresh_machine(ask_guest=on_page)
        if self._decision is not None:
            self._render_status(self._decision)
        self._refresh_pack_menu()      # 打勾与按钮上的包名立刻跟上，不等下一轮探针
        self._sync_key_actions()       # 实体键是**按包**的（只有 x6pro 有 fake-keys.pl）
        if announce:
            self._note(T.machine_apply_note(name))
        self._kick_probe()

    def _tb_action(self, text, slot, checkable=False) -> QAction:
        a = QAction(text, self, checkable=checkable)
        a.setToolTip(TOOLTIPS.get(text.split()[0], ""))
        a.triggered.connect(slot)
        return a

    def _build_status(self) -> None:
        """U4b 1.2：左（固件包 · 虚拟机状态）＋ 右（画面间隔 · 尺寸 · 倍率 · 徽标）。"""
        bar = QStatusBar()
        bar.setFixedHeight(STATUS_BAR_PX)
        bar.setSizeGripEnabled(False)
        self.lbl_status = QLabel(T.TB_STATUS_LABEL)
        self.lbl_status.setObjectName("statusLeft")
        bar.addWidget(self.lbl_status, 1)

        self.status_right = QWidget()
        self.status_right.setObjectName("statusRight")
        right = QHBoxLayout(self.status_right)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(8)

        self.lbl_rate = QLabel(T.TB_FRAME_INTERVAL_LABEL)
        self.lbl_rate.setObjectName("rate")
        self.lbl_rate.setToolTip(T.TIP_FRAME_INTERVAL_TIP)

        self.lbl_frame_size = QLabel("")
        self.lbl_frame_size.setObjectName("statusFrame")
        self.frame_badge = StatusBadge(parent=self.status_right)
        self.frame_badge.setVisible(False)
        self.lbl_zoom = QLabel("")
        self.lbl_zoom.setObjectName("statusZoom")

        self.badges_box = QWidget(self.status_right)
        self.badges_box.setObjectName("statusBadges")
        self._badges_lay = QHBoxLayout(self.badges_box)
        self._badges_lay.setContentsMargins(0, 0, 0, 0)
        self._badges_lay.setSpacing(8)
        # U4c D1：warn/bad 单独一只盒子 —— 窄窗只收 dismissible 的诊断，
        # 这类警告任何宽度都留在状态栏上（放不下才合并）。
        self.warn_box = QWidget(self.status_right)
        self.warn_box.setObjectName("statusWarnings")
        self._warn_lay = QHBoxLayout(self.warn_box)
        self._warn_lay.setContentsMargins(0, 0, 0, 0)
        self._warn_lay.setSpacing(8)
        self.merged_warn = StatusBadge(parent=self.warn_box)
        self.merged_warn.setVisible(False)
        self._warn_lay.addWidget(self.merged_warn)
        self._status_badges = []
        self._warn_badges = []
        self._diag_badges = []
        self._warn_pool = []                 # U4e A2：warn/bad 与诊断各一个复用池
        self._diag_pool = []
        self._warn_texts = []
        self._diag_present = False
        self._status_widget_items = {}
        self._status_dec = None

        # 视觉顺序（左→右）：画面间隔 · 画面尺寸 · 倍率 · 警告 · 诊断。
        right.addWidget(self.lbl_rate)
        right.addWidget(self.lbl_frame_size)
        right.addWidget(self.frame_badge)
        right.addWidget(self.lbl_zoom)
        right.addWidget(self.warn_box)
        right.addWidget(self.badges_box)
        bar.addPermanentWidget(self.status_right, 0)
        self.setStatusBar(bar)

    def _status_input(self, dec: R.Decision) -> StatusInput:
        entry = self._pack_entry()
        cw, ch = self.canvas.oriented_size()
        probe = self._probe
        ok = probe.ok if probe else "no-shell"
        vals = probe.values if probe else {}
        alive = ok in ("ok", "serial") and bool(vals)
        pw, ph = harness.panel(self.pack) if self.pack else (0, 0)
        if dec.view == R.VIEW_BOOTING:
            up = P.uptime_s(vals) if alive else None
            waited = (T.empty_waited_text(int(up), int(up) >= 60) if up
                      else T.empty_waited_text(
                          int(time.time() - self._started_at), False))
        else:
            waited = ""
        gw, gh = self.canvas.guest_size
        crop = self.cfg.get("display.crop") or {}
        crect = crop_rect(crop, gw or 1, gh or 1)
        return StatusInput(
            pack=self.pack or "",
            runtime=(entry or {}).get("runtime") or "",
            pstate=harness.packs_state(),
            vm_running=harness.vm_running(),
            view=dec.view,
            has_frame=self.canvas.has_frame,
            frame_w=cw, frame_h=ch, panel_w=pw, panel_h=ph,
            zoom=self._zoom_token(),
            uptime_token=(self._uptime_token(vals, alive) if alive
                          else T.STATUS_VM_UPTIME_UNKNOWN_LABEL),
            probe_ok=ok, probe_values=vals,
            ui_starting=dec.has(R.FLAG_UI_STARTING),
            waited_text=waited,
            rate_text=self.lbl_rate.text(),
            full_w=gw, full_h=gh,
            crop=crop, crop_valid=crect.valid, crop_reason=crect.reason)

    def _reset_badges(self) -> None:
        """U4e A2：徽标**复用**，只改文本/状态/可见性，不再每次刷新 new 一批。

        旧写法是 removeWidget + deleteLater + new StatusBadge()，两个毛病：
        ① `deleteLater` 要等事件循环，1000 次刷新能积 5000+ 个控件（A1 探针实测 215→5469）；
        ② new 出来的徽标没有父，`set_text()` 又直接 `setVisible(True)` —— 那是一个顶层窗口，
           于是每次刷新都在工具条上闪一个 96×12 的无标题小窗口（A1 复现到的就是它）。
        """
        for badge in self._warn_pool + self._diag_pool:
            badge.setVisible(False)
        self._status_badges = []
        self._warn_badges = []
        self._warn_texts = []
        self._diag_present = False
        self.merged_warn.setVisible(False)
        self.warn_box.setVisible(False)

    def _fill_badges(self, pool: list, layout, items: list) -> list:
        """按 items 复用 pool 里的徽标；多出来的隐藏，不够的带父新建。"""
        parent = layout.parentWidget()
        while len(pool) < len(items):
            badge = StatusBadge(parent=parent)          # A2：创建必须带父
            layout.addWidget(badge)
            pool.append(badge)
        for badge, item in zip(pool, items):
            badge.set_state(item.state)
            badge.set_text(item.text)
            badge.setToolTip(item.tooltip)
            badge.setVisible(True)
        for badge in pool[len(items):]:
            badge.setVisible(False)
        return pool[:len(items)]

    def _render_status(self, dec: R.Decision) -> None:
        """U4b 1.1：窗口只渲染 `status_items()` 的结果。"""
        self._status_dec = dec
        items = status_items(self._status_input(dec))
        left = [item for item in items if item.side == "left"]
        right = [item for item in items if item.side == "right"]
        self.lbl_status.setText(" · ".join(item.text for item in left))
        self.lbl_status.setToolTip(
            "\n".join(item.tooltip for item in left if item.tooltip))

        self._status_widget_items = {}
        frame = next((i for i in right if i.kind == "frame_occupied"), None)
        size = next((i for i in right if i.kind == "frame_size"), None)
        if frame is not None:
            self.lbl_frame_size.setText("")
            self.lbl_frame_size.setVisible(False)
            self.frame_badge.set_state(frame.state)
            self.frame_badge.set_text(frame.text)
            self.frame_badge.setToolTip(frame.tooltip)
            self.frame_badge.setVisible(True)
            self._status_widget_items[self.frame_badge] = frame.text
        else:
            self.frame_badge.setVisible(False)
            self.lbl_frame_size.setText(size.text if size else "")
            self.lbl_frame_size.setToolTip(size.tooltip if size else "")
            self.lbl_frame_size.setVisible(bool(size and size.text))
            if size is not None:
                self._status_widget_items[self.lbl_frame_size] = size.text

        zoom = next((i for i in right if i.kind == "zoom"), None)
        self.lbl_zoom.setText(zoom.text if zoom else "")
        self.lbl_zoom.setVisible(bool(zoom and zoom.text))
        if zoom is not None:
            self._status_widget_items[self.lbl_zoom] = zoom.text

        rate = next((i for i in right if i.kind == "rate"), None)
        if rate is not None:
            self._set_rate(rate.text)
            self._status_widget_items[self.lbl_rate] = rate.text

        self._reset_badges()
        warn_items = [i for i in right
                      if i.kind == "badge" and i.state in ("warn", "bad")]
        diag_items = [i for i in right
                      if i.kind == "badge" and i.state not in ("warn", "bad")]
        self._warn_badges = self._fill_badges(self._warn_pool, self._warn_lay,
                                              warn_items)
        self._diag_badges = self._fill_badges(self._diag_pool, self._badges_lay,
                                              diag_items)
        self._status_badges = self._warn_badges + self._diag_badges
        warn_texts = [i.text for i in warn_items]
        diag = [i.text for i in diag_items]
        self._warn_texts = warn_texts
        self._diag_present = bool(diag)
        self.warn_box.setVisible(bool(self._warn_badges))
        self.badges_box.setVisible(bool(diag))
        if warn_texts:
            self._status_widget_items[self.warn_box] = " · ".join(warn_texts)
        if diag:
            self._status_widget_items[self.badges_box] = " · ".join(diag)
        self._update_status_collapse()

    def _status_groups(self):
        """按收起优先级（小 → 大）列出**当前有内容且可收**的右侧组。

        U4c D1：warn/bad 徽标不在可收清单里 —— 它们在任何宽度都留着。
        """
        groups = []
        if self._diag_present:
            groups.append((10, [self.badges_box]))
        if self.lbl_zoom.text():
            groups.append((20, [self.lbl_zoom]))
        frame = [w for w in (self.lbl_frame_size, self.frame_badge)
                 if (w.text() if w is self.lbl_frame_size
                     else w.text.text())]
        if frame:
            groups.append((30, frame))
        groups.append((40, [self.lbl_rate]))
        return groups

    def _status_width(self, widget) -> int:
        """U4d A1：状态栏单项宽度（生产走 QFontMetrics，测试可注入固定值）。"""
        if self._width_source is not None:
            return max(0, int(self._width_source.status_item(widget)))
        return max(0, widget.sizeHint().width())

    def _status_row_width(self) -> int:
        """状态栏右侧一行的总宽；固定宽度模式下按逐项求和，不走 sizeHint。"""
        if self._width_source is None:
            return self.status_right.sizeHint().width()
        widgets = [w for w in (self.lbl_rate, self.lbl_frame_size,
                               self.frame_badge, self.lbl_zoom,
                               self.warn_box, self.badges_box)
                   if w.isVisible()]
        spacing = self.status_right.layout().spacing()
        return (sum(self._status_width(w) for w in widgets)
                + spacing * max(0, len(widgets) - 1))

    def _update_status_collapse(self) -> None:
        """U4c D1：窄窗按优先级收起：诊断（ok/unknown）→ 倍率 → 画面尺寸。

        warn/bad 徽标不参与收起；实在放不下时合并成一枚「N 项警告」。
        先按宽度档位（与测试宽度表一致），仍放不下再按同一优先级继续收。
        """
        if not hasattr(self, "status_right"):
            return
        groups = self._status_groups()
        if not groups:
            return
        self.status_right.layout().activate()
        self.badges_box.layout().activate()
        self.warn_box.layout().activate()
        width = self.statusBar().width()
        limits = {10: 1280, 20: 1024, 30: 900}
        hidden = []
        visible = []
        for pri, widgets in groups:
            if pri == 30:
                hide = width <= limits[30]
            else:
                hide = width < limits.get(pri, 0)
            for widget in widgets:
                widget.setVisible(not hide)
                if hide:
                    text = self._status_widget_items.get(widget, "")
                    if text:
                        hidden.append(text)
                else:
                    visible.append(widget)
        avail = width - self._status_width(self.lbl_status) - 24
        for _pri, widgets in groups:
            total = sum(self._status_width(w) for w in visible)
            if total <= avail:
                break
            for widget in widgets:
                if widget in visible:
                    visible.remove(widget)
                    widget.setVisible(False)
                    text = self._status_widget_items.get(widget, "")
                    if text:
                        hidden.append(text)
        self._fit_warn_badges(avail)
        self.statusBar().setToolTip(" · ".join(hidden))

    def _fit_warn_badges(self, avail: int) -> None:
        """D1：warn/bad 徽标放不下时合并成一枚，tooltip 列明细。"""
        if not self._warn_badges:
            self.merged_warn.setVisible(False)
            return
        # 先恢复个体再量 —— 否则上一轮的合并会让 sizeHint 偏小，窗口变宽也不解开。
        self.merged_warn.setVisible(False)
        for badge in self._warn_badges:
            badge.setVisible(True)
        self.warn_box.layout().activate()
        if self._status_row_width() <= avail:
            return
        for badge in self._warn_badges:
            badge.setVisible(False)
        self.merged_warn.set_text(T.status_warnings_merged(len(self._warn_badges)))
        self.merged_warn.setToolTip("\n".join(self._warn_texts))
        self.merged_warn.setVisible(True)

    def _build_drawer(self) -> None:
        """U4a 1.5：顶部杂物区整块删除，右侧栏顶部直接是标签页。

        U4a.1 B2：每页再包一层 QScrollArea —— 页面内容再长也不许撑高窗口最小高度。
        """
        lay = QVBoxLayout(self.drawer)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tabs = ScrollableTabs(self.drawer)
        self.tabs.strip.reduce_motion = bool(
            self.cfg.get("display.reduce_motion", False))
        self.serial = self._log_pane()
        self.serial.setMaximumBlockCount(4000)
        self.serial_page = self._scroll_page(self.serial)
        self.tabs.addTab(self.serial_page, T.TB_TAB_SERIAL_LABEL)
        self.applog = self._build_applog()
        self.applog_page = self._scroll_page(self.applog)
        self.tabs.addTab(self.applog_page, T.TB_TAB_APP_LABEL)
        self.shell_page = self._scroll_page(self._build_shell())
        self.tabs.addTab(self.shell_page, T.TB_TAB_CMD_LABEL)
        self.files_page = self._scroll_page(self._build_files())
        self.tabs.addTab(self.files_page, T.TB_TAB_FILE_LABEL)
        self.machine_page = self._scroll_page(self._build_machine())
        self.tabs.addTab(self.machine_page, T.TB_TAB_MACHINE_LABEL)
        self.bt_page = self._scroll_page(self._build_bt())
        self.tabs.addTab(self.bt_page, T.TB_TAB_BT_LABEL)
        self.snd_page = self._scroll_page(self._build_snd())
        self.tabs.addTab(self.snd_page, T.TB_TAB_SOUND_LABEL)
        self.tabs.setTabToolTip(0, T.TIP_TAB_SERIAL_TIP)
        self.tabs.setTabToolTip(2, T.TIP_TAB_CMD_TIP)
        self.tabs.setTabToolTip(3, T.TIP_TAB_FILE_TIP)
        self.tabs.setTabToolTip(4, T.TIP_TAB_MACHINE_TIP)
        self.tabs.setTabToolTip(5, T.TIP_TAB_BT_TIP)
        self.tabs.setTabToolTip(6, T.TIP_TAB_SOUND_TIP)
        # `39` §2 #2：三页全空时别把人扔在一个空画布上 —— 默认停在唯一的**可交互**那页。
        self.tabs.setCurrentIndex(2)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        lay.addWidget(self.tabs)

    def _focus_order(self) -> list:
        """Tab 链：工具条 → 画面 → 标签页 → 当前页控件 → 其余可聚焦控件。"""
        chain = [b for b in self.toolbar.findChildren(QToolButton)
                 if b.isVisible() and b.isEnabled()
                 and b.focusPolicy() != Qt.NoFocus]
        chain += [self.canvas, self.tabs.tabBar()]
        page = self.tabs.currentWidget()
        if page is not None:
            for widget in page.findChildren(QWidget):
                if (widget.isVisible() and widget.isEnabled()
                        and widget.focusPolicy() != Qt.NoFocus):
                    chain.append(widget)
        for widget in self.findChildren(QWidget):
            if (widget not in chain and widget.isVisible() and widget.isEnabled()
                    and widget.focusPolicy() != Qt.NoFocus):
                chain.append(widget)
        return chain

    def focusNextPrevChild(self, next: bool) -> bool:       # noqa: N802
        order = self._focus_order()
        if not order:
            return False
        current = QApplication.focusWidget()
        try:
            index = order.index(current)
        except ValueError:
            index = -1
        step = 1 if next else -1
        for i in range(1, len(order) + 1):
            widget = order[(index + step * i) % len(order)]
            if widget.isVisible() and widget.isEnabled():
                widget.setFocus(Qt.TabFocusReason)
                return True
        return False

    def _on_tab_changed(self, index: int) -> None:
        """进「配置」页刷一次读数：这一页的数**全是别人的动作改的**（起机、关机、扩容），
        停在原地的话"改了没生效"就只能靠猜。"""
        if self.tabs.widget(index) is getattr(self, "machine_page", None):
            self._refresh_machine()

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
        v.addWidget(self.shell_in, 0)
        return box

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

    # ------------------------------------------------------------ 「配置」页 --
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

    # ------------------------------------------------------------------ #
    # 蓝牙页（只有带 BT 的机器才有；判据是客机里有没有 hci0）
    # ------------------------------------------------------------------ #
    def _build_bt(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)
        self.lbl_bt = QLabel(T.BT_EMPTY_STATE)
        self.lbl_bt.setWordWrap(True)
        lay.addWidget(self.lbl_bt)
        self.lbl_bt_host = QLabel(
            T.BT_HOST_NOTE_LABEL)
        self.lbl_bt_host.setWordWrap(True)
        lay.addWidget(self.lbl_bt_host)
        self.lst_bt = QListWidget()
        self.lst_bt.setSelectionMode(QAbstractItemView.SingleSelection)
        self.lst_bt.setToolTip(T.TIP_BT_PAIRED_TIP)
        lay.addWidget(self.lst_bt, 1)
        # 两行三列：六颗按钮横排会把页面最小宽度顶出视口（1284 宽下横向溢出 16 px），
        # 默认窗口就会出现横向滚动；换行后最窄的 900 窗口也不会横向裁切。
        row = QGridLayout()
        row.setSpacing(6)
        self._bt_buttons = []
        for index, (text, tip, slot) in enumerate((
                (T.BT_REFRESH_BTN, T.BT_REFRESH_TIP,
                 lambda: self._bt_run("refresh", BT_REPORT_CMD, 40)),
                (T.BT_POWER_ON_BTN, T.BT_POWER_ON_TIP,
                 lambda: self._bt_run("up", BT_UP_CMD, 25)),
                (T.BT_POWER_OFF_BTN, "btmgmt power off",
                 lambda: self._bt_run("down", "btmgmt power off 2>&1", 25)),
                (T.BT_SCAN_BTN, T.BT_SCAN_TIP,
                 lambda: self._bt_run("scan", BT_SCAN_CMD, 30)),
                (T.BT_CONNECT_BTN, T.BT_CONNECT_TIP, self._bt_connect),
                (T.BT_DISCONNECT_BTN, T.BT_DISCONNECT_TIP, self._bt_disconnect))):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            row.addWidget(b, index // 3, index % 3)
            self._bt_buttons.append(b)
        self._bt_buttons[4].setEnabled(False)
        self._bt_buttons[5].setEnabled(False)
        row.setColumnStretch(3, 1)
        lay.addLayout(row)
        self.bt_out = self._log_pane()
        self.bt_out.setMaximumBlockCount(300)
        self.bt_out.setMaximumHeight(120)
        lay.addWidget(self.bt_out)
        return page

    def _bt_run(self, what: str, cmd: str, timeout: int = 30) -> None:
        if self._bt_busy:
            self._bt_show(T.BT_BUSY_LABEL)
            return
        if not harness.vm_running():
            self._bt_show(T.BT_VM_STOPPED_LABEL)
            return
        self._bt_busy = True
        self.lbl_bt.setText(T.BT_READING_LABEL)
        threading.Thread(target=self._bt_worker, args=(what, cmd, timeout), daemon=True).start()

    def _bt_worker(self, what: str, cmd: str, timeout: int) -> None:
        rc, out = harness.run_dpctl(["sh", "-c", cmd], timeout=timeout)
        self.bridge.bt.emit(what, rc, out)

    def _on_bt(self, what: str, rc: int, out: str) -> None:
        self._bt_busy = False
        self.bt_out.appendPlainText(("$ %s  (rc=%s)\n%s"
                                     % (what, rc, (out or "").strip()[-1500:])))
        if what == "refresh":
            self._bt_render(parse_bt_report(out))
            return
        if rc != 0:
            self.lbl_bt.setText(T.status_bt_action_failed(what, rc))
            return
        self._bt_run("refresh", BT_REPORT_CMD, 40)   # 改完自动再读一遍，省一次点击

    def _bt_render(self, rep: dict) -> None:
        self.lst_bt.clear()
        for addr, name in rep["devices"]:
            it = QListWidgetItem(f"{name}  ({addr})")
            it.setData(Qt.UserRole, addr)
            self.lst_bt.addItem(it)
        if rep["absent"]:
            self.lbl_bt.setText(T.BT_NO_CONTROLLER_LABEL)
            for b in self._bt_buttons[1:]:
                b.setEnabled(False)
            return
        for b in self._bt_buttons[1:4]:
            b.setEnabled(True)
        st = {"up": T.BT_POWERED_ON_LABEL, "down": T.BT_POWERED_OFF_LABEL}.get(rep["state"], T.BT_POWER_UNKNOWN_LABEL)
        name = f"（{rep['name']}）" if rep.get("name") else ""
        line = T.bt_controller_line(name, st) + (f" · {rep['addr']}" if rep["addr"] else "")
        line += T.bt_paired_line(len(rep['devices']))
        if rep["powered_off"]:
            line += T.BT_POWER_OFF_HINT_LABEL
        self.lbl_bt.setText(line)

    def _bt_selected(self) -> str:
        it = self.lst_bt.currentItem()
        if it is None:
            self._bt_show(T.BT_SELECT_DEVICE_LABEL)
            return ""
        return it.data(Qt.UserRole) or ""

    def _bt_connect(self) -> None:
        self._bt_show(T.BT_LINK_UNSUPPORTED_LABEL)

    def _bt_disconnect(self) -> None:
        self._bt_show(T.BT_LINK_UNSUPPORTED_LABEL)

    def _bt_show(self, text: str) -> None:
        self.lbl_bt.setText(text)

    # ------------------------------------------------------------------ #
    # 声音页（声卡是起机时 `--audio` 挂上的 QEMU USB Audio）
    # ------------------------------------------------------------------ #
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

    @staticmethod
    def _log_pane(placeholder: str = "") -> QPlainTextEdit:
        w = QPlainTextEdit()
        w.setObjectName("pageLog")       # QSS 里给它 min-height 120（setMinimumHeight 会被 QSS 覆盖）
        w.setReadOnly(True)
        w.setMinimumHeight(120)          # U4a.1 B2：日志可缩，但留一小块可读区
        if placeholder:
            w.setPlainText(placeholder)
        return w

    def _scroll_page(self, page: QWidget) -> QScrollArea:
        """把标签页内容包进滚动区：页面再高也不撑窗口，横向不出滚动条。"""
        area = QScrollArea()
        area.setObjectName("pageScroll")
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        # 容器本身不接焦点：Tab 直接走到页面里的控件，别在滚动区上停一下。
        area.setFocusPolicy(Qt.NoFocus)
        # U4c H1：纯容器页打上标记，由 QSS 给令牌底色（串口/客机应用自带
        # @bg_sunken 的 QPlainTextEdit 保持自己的底色）。
        if not isinstance(page, QPlainTextEdit):
            page.setProperty("pageSurface", "panel")
        area.setWidget(page)
        return area

    def _on_focus_changed(self, _old, new) -> None:
        """Tab 到滚动区里的控件时，把它滚到可见（B2/B4）。"""
        if new is None:
            return
        parent = new.parentWidget()
        while parent is not None and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        if isinstance(parent, QScrollArea):
            parent.ensureWidgetVisible(new, 8, 8)

    def _toggle_drawer(self, on: bool) -> None:
        # bwrap 页在前时右侧栏属于控制台页（已被 QStackedWidget 藏起来）：Ctrl+B 的
        # QAction 快捷键仍会触发，这里让它彻底无动作，避免回到控制台页时侧栏莫名关掉。
        if self._bwrap_view:
            self.act_drawer.setChecked(self._drawer_open)
            return
        self._drawer_open = bool(on)
        self.drawer.setVisible(self._drawer_open)
        self.act_drawer.setText(T.TB_SIDEBAR_BTN if self._drawer_open else T.TB_SIDEBAR_CLOSED_LABEL)

    # ------------------------------------------------------------------ #
    # 探针 / 判定（后台线程采，UI 线程判 + 画）
    # ------------------------------------------------------------------ #
    def _kick_probe(self) -> None:
        """起一轮探针。**上一轮没回来就不起新的**。

        5 s 到点时上一轮可能还在跑（宿主 SSH 握手 ~0.45 s + guest 脚本），重叠起来会在
        后台线程读、在 UI 线程写同一份"上次的桥/持有者 pid" —— 那是数据竞争。
        宁可少采一轮，也不要两轮同时改状态。
        """
        if self._probe_busy or self._minimized:
            return
        self._probe_busy = True
        threading.Thread(target=self._probe_worker, name="probe", daemon=True).start()

    def _probe_worker(self) -> None:
        try:
            pr = P.collect(harness.probe_transport)
            other = harness.qmp_owner(exclude_pid=os.getpid())
            sig = R.Signals(
                packs=harness.packs(),
                packs_known=harness.packs_known(),
                pack=self.pack or "",
                vm_running=harness.vm_running(),
                frames_ok=self.canvas.has_frame,
                other_owner=other or "",
                serial_state_error=harness.serial_state_unavailable(),
                ui_started_hint=harness.ui_started_hint(),
                probe=pr.values,
                probe_ok=pr.ok,
                prev_bridge_pids=self._prev_bridge_pids,
                prev_holder_pid=self._prev_holder_pid,
            )
            self.bridge.decision.emit((sig, pr))
        finally:
            self._probe_busy = False

    def _on_decision(self, payload) -> None:
        sig, pr = payload
        dec = R.decide(sig)
        # 本轮的记忆写回（F4：桥记**集合**；#25 的 pid 事件只作信息位）
        if dec.next_bridge_pids:
            self._prev_bridge_pids = dec.next_bridge_pids
        if dec.next_holder_pid is not None:
            self._prev_holder_pid = dec.next_holder_pid
        self._probe = pr
        self._decision = dec
        self._packs = sig.packs
        self._refresh_pack_menu()         # 里面有 sig 闸门：没变就只是比一次元组
        self._refresh_identity(pr)
        self._apply_decision(dec)
        self._render_status(dec)

    def _refresh_identity(self, pr) -> None:
        """把这一轮的身份/热点与应用体检摆进抽屉首两行（#75 / Q70）。**没采到就说没采到**，不编。"""
        note = identity_note(pr.values if pr else {})
        self.lbl_identity.setText(note or T.MACHINE_IDENTITY_CHANNEL_LABEL)
        adapt = app_adapt_note(pr.values if pr else {})
        self.lbl_adapt.setText(adapt or T.MACHINE_ADAPT_CHANNEL_LABEL)

    def _apply_decision(self, dec: R.Decision) -> None:
        # F7：**接管视图的唯一资格是"没有帧可画"**。有帧就画帧，警告一律不擦画面。
        if dec.view == R.VIEW_BOOTING:
            if self.canvas.has_frame:
                self.stack.setCurrentWidget(self.canvas)   # 画面还在动就别拿 6~7 分钟的空态盖它
            else:
                self.empty.set_content(self._empty_content(dec))
                self.stack.setCurrentWidget(self.empty)
        elif dec.view == R.VIEW_NONE:
            self.stack.setCurrentWidget(self.canvas)       # 没帧时画布自己会说"等待虚拟机画面…"
        else:
            self.empty.set_content(self._empty_content(dec))
            self.stack.setCurrentWidget(self.empty)
        self.act_start.setEnabled(self._can_start(dec))
        running = dec.view not in (R.VIEW_VM_DOWN, R.VIEW_NO_PACK)
        if hasattr(self, "btn_start"):
            set_kind(self.btn_start, "secondary" if running else "primary")
        st_fast = harness.fast_status(self.pack)
        self.act_fast.setEnabled(bool(st_fast.get("ready")) and self._can_start(dec))
        self.act_fast.setToolTip(
            T.TIP_FAST_TIP if st_fast.get("ready")
            else T.TIP_FAST_MISSING_TIP)
        _, state_size = harness.state_image(self.pack or "")
        self.act_fast_save.setEnabled(not running and not self._busy and state_size > 0
                                      and bool(self.pack))
        self.act_fast_save.setToolTip(
            T.TIP_FAST_SAVE_RUNNING_TIP if running
            else T.TIP_FAST_SAVE_TIP)
        self.act_stop.setEnabled(running and not self._busy)
        self.act_restart.setEnabled(running and not self._busy)
        self.btn_cut.setEnabled(running and not self._busy)
        # 重建状态盘：必须**关机**才能做（盘正被 QEMU 用着），且盘得真的存在
        _, size = harness.state_image(self.pack or "")
        self.btn_fresh.setEnabled(not running and not self._busy and size > 0)
        self.act_shot.setEnabled(self.canvas.has_frame)
        # 应急键与存图同一条件：得有画面才点得着；只读视图不注入任何输入
        self.act_escape.setEnabled(self.canvas.has_frame and not self._readonly)
        self._note_flags(dec)

    def _can_start(self, dec: R.Decision) -> bool:
        if self._busy:
            return False
        if dec.view in (R.VIEW_NONE, R.VIEW_BOOTING, R.VIEW_QMP_BUSY):
            return False                    # VM 已经在跑（哪怕画不出来 / 被别的实例占着）
        if not self._packs:                 # #28：缺镜像时不许出现「启动」
            return False
        if self.pack:
            return any(p.get("name") == self.pack and p.get("ready") for p in self._packs)
        return any(p.get("ready") for p in self._packs)

    def _note_flags(self, dec: R.Decision) -> None:
        """警告进抽屉（F7）：视图只画帧，警告不擦画面，正文与出口放抽屉。

        去重键**故意不含数字**：旧写法拿整句话当键，可 `corefile 626` 每轮都在涨
        （a6pro 的 Capframe 日志实测 0.86 个/秒）→ 键永远在变 → **每 5 s 追加一行一模一样的
        警告**（实测截图 `vm/_qwen_ui_after.png` 抽屉里连着 10 行）。键只记"哪几档在响"，
        数字归状态栏那一格（它是活的，日志不是）。
        """
        texts, keys = [], []
        for f in dec.flags:
            if f.code == R.FLAG_TOUCH:
                reason = self._touch_reason(f.vars.get("reason"), f.vars.get("tp"))
                texts.append(T.status_touch_note(reason))
                keys.append(f"touch:{reason}")
            elif f.code == R.FLAG_DISK_FULL:
                note, branch = disk_full_note(f.vars.get("state_pct"),
                                              f.vars.get("core_count"))
                texts.append(note)
                keys.append(KEY_DISK_FULL + branch)
            elif f.code == R.FLAG_APP_MISSING:
                ids = f.vars.get("apps_ids") or []
                texts.append(T.status_apps_note(f.vars.get('apps_bad'), f.vars.get('apps_total')))
                # 键里放**是哪几条**、不放条数（Q49 那条：会动的数字进键 = 每轮重播一句）。
                # ids 由探针截到 12 条，超出的算不进键也无妨：条数那一格是活的。
                keys.append("app-missing:" + ",".join(sorted(ids)))
            elif f.code == R.FLAG_STATE_RO:
                texts.append(T.STATUS_STATE_UNAVAILABLE_LOG)
                keys.append(f.code)
            elif f.code == R.FLAG_NO_FRAME:
                # **两件事不许混成一句**。旧文案一律说"QMP 通了但没有画面"，可判据 `frames_ok`
                # 就是 `canvas.has_frame`（`:703`），"**从没连上**"也走这一支 —— 实测：没起 VM 的
                # 控制台在后台重连了 22 次（`vm/_qwen_ui_am.out` 07:17 起每 7 s 一条），
                # 界面还在说"QMP 通了"。而 `_on_state` 本来收得到真状态，只是以前把它丢了。
                if self._sess_state == "connected":
                    texts.append(T.STATUS_FRAME_NO_QMP_LOG)
                elif not self._sess_state:
                    texts.append(T.STATUS_FRAME_NO_LINK_LOG)
                else:
                    retry = (T.STATUS_RECONNECTING_STATE
                             if self.cfg.get("connection.reconnect.enabled", True)
                             else T.STATUS_RECONNECT_DISABLED_LOG)
                    texts.append(T.status_frame_note(retry))
                coarse = ("connected" if self._sess_state == "connected"
                          else "unknown" if not self._sess_state else "down")
                # 键里只放**粗档**，不放 `_sess_state` 原值：实测没 VM 时后端在
                # `connecting` ↔ `disconnected` 之间每 ~3 s 抖一次（`vm/_qwen_state.py`），
                # 原值进键 = 每 3 s 重播一条警告 —— 正是 Q49 刚修掉的那个形状（那次是键里
                # 含一个每轮都在涨的数字）。三档文案与三档键**一一对应**，不会说了另一件事。
                # ⚠ "一一对应"查过依据：这项**在 SCHEMA 里**（`config.py:75`，标签「断线自动重连」），
                # 老客户端 `view/window.py:407` 的设置面板能改它 —— 但控制台不挂那个面板
                # （grep `SettingsDialog` 在 `vmgui/console/` 零命中），且后端只在建会话时读一次
                # （`qmp.py:196`）。哪天给控制台加设置入口，这一档必须并进键，否则关掉重连后
                # 抽屉还挂着"会自己重连"那句旧话。
                keys.append(f"no-frame:{coarse}")
            elif f.code == R.FLAG_UI_STARTING:
                texts.append(T.STATUS_TOUCH_UI_STARTING_LOG)
                keys.append(f.code)
            elif f.code == R.FLAG_BRIDGE_RESTARTED:
                texts.append(T.STATUS_TOUCH_PID_CHANGED_LOG)
                keys.append(f.code)
        # 现象 A：通道在、却一个键都没回来 —— 既不出平安也不出故障，说出来就够
        probe = self._probe
        if probe is not None and probe.ok != "no-shell" and not probe.values:
            texts.append(T.STATUS_PROBE_EMPTY_LOG)
            keys.append("probe-empty")
        if harness.packs_state() == "failed":
            texts.append(T.status_pack_list_failed_note(harness.packs_error()))
            keys.append("packs-failed")
        # 放在去重早退**之前**。⚠ 今天这两种放法**行为一致**（千问拿错位版实测过）：键里含
        # `disk-full:<branch>`，所以"可见性要变"必然伴随"键要变"，早退那条路永远走不到不一致。
        # 还是放前面，是因为它让可见性**只依赖 `dec.flags`**，不必再借"日志没被去重"这条运气 ——
        # 哪天键的组成一改（比如把 branch 摘出去），错位版会悄悄坏而测试照样绿。
        self.btn_corefile.setVisible(any(f.code == R.FLAG_DISK_FULL for f in dec.flags))
        self.btn_apps.setVisible(any(f.code == R.FLAG_APP_MISSING for f in dec.flags))
        key = " | ".join(keys)
        if key == self._last_flags_key:
            return
        self._last_flags_key = key
        if texts:
            self._log_append(T.STATUS_WARNING_PREFIX_LOG + " | ".join(texts))

    # ------------------------------------------------------------------ #
    # 文案（照 `31-console-copy.md` §3 / §5 抄）
    # ------------------------------------------------------------------ #
    def _empty_content(self, dec: R.Decision):
        v = dec.vars
        if dec.view == R.VIEW_NO_PACK:
            if not self._packs:
                return (T.EMPTY_NO_IMAGE_TITLE,
                        T.EMPTY_NO_PACKS_BODY,
                        [(T.EMPTY_OPEN_PACKS_BTN, self._open_packs),
                         (T.EMPTY_RESCAN_BTN, self._rescan)])
            missing = "、".join(v.get("missing") or [T.EMPTY_MISSING_LABEL])
            return (T.EMPTY_NO_IMAGE_TITLE,
                    T.empty_pack_missing_body(v.get('pack', '?'), missing),
                    [(T.EMPTY_OPEN_PACKS_BTN, self._open_packs),
                     (T.EMPTY_RESCAN_BTN, self._rescan)])
        if dec.view == R.VIEW_VM_DOWN:
            tail = _wrap_hard(harness.serial_tail(40).strip()[-600:])
            # "现在管的是哪台"必须写进正文：标题只说"没在跑"，而下面那格串口尾是**上一次开机**
            # 的日志（可能是别的包）—— 刚换完设备时，不写明目标就会让人以为画面/日志都是新机器的。
            pw, ph = harness.panel(self.pack)
            target = T.empty_target_line(self.pack, pw, ph) if self.pack else ""
            return (T.EMPTY_VM_STOPPED_TITLE,
                    target + T.empty_serial_body(tail),
                    [(T.TB_START_BTN, self._start_clicked), (T.EMPTY_SHOW_SERIAL_BTN, self._focus_serial)])
        if dec.view == R.VIEW_BOOTING:
            up = P.uptime_s(self._probe.values) if self._probe else None
            waited = (T.empty_waited_text(int(up), int(up) >= 60) if up
                      else T.empty_waited_text(
                          int(time.time() - self._started_at), False))
            if dec.has(R.FLAG_UI_STARTING):
                # 有 shell，但笔的界面还没接上触摸 —— 实测起机 ~38 s 空、~185 s 接上
                return (T.empty_boot_waited_text(waited),
                        T.EMPTY_TOUCH_BODY,
                        [])
            return (T.empty_boot_waited_text(waited),
                    T.EMPTY_BOOTING_BODY,
                    [])
        if dec.view == R.VIEW_QMP_BUSY:
            return (T.EMPTY_TAKEOVER_TITLE,
                    T.empty_owner_body(owner_display(v.get('owner'))),
                    [(T.EMPTY_TAKEOVER_BTN, self._take_over), (T.EMPTY_READONLY_BTN, self._readonly_note)])
        # #3/#4/#5 都只是**警告**（F7）：它们不该接管视图 —— 盘 95% 不等于没得看，
        # 触摸坏了更不等于没得看。正文与出口在抽屉里（`_note_flags`），这里不出空态。
        return ("", "", [])

    def _touch_reason(self, reason, tp) -> str:
        """触摸三环的措辞（#46：第四条已从判据里删除，不再有 `bridge-restarted` 这一支）。

        坐标恒 `(0,0)` 只是**排查提示**，不进判据 —— #42 实测"读者会自己关掉已销毁的节点、
        桥回来后同名 pid 重开新节点"，所以"读者还握着旧节点"是推不出来的。
        """
        return {R.RING_NO_BRIDGE: T.STATUS_TOUCH_NO_BRIDGE_STATE,
                R.RING_NO_UINPUT: T.STATUS_TOUCH_NO_UINPUT_STATE,
                R.RING_NO_READER: T.status_touch_reason(tp or T.STATUS_TOUCH_NODE_LABEL)}.get(reason, T.STATUS_TOUCH_UNKNOWN_REASON_LABEL)

    # ------------------------------------------------------------------ #
    # 状态栏串（`31-console-copy.md` §2 + `32-…` §5 的倍数 token）
    # ------------------------------------------------------------------ #
    def _status_text(self, dec: R.Decision) -> str:
        entry = self._pack_entry()
        cw, ch = self.canvas.oriented_size()
        probe = self._probe
        ok = probe.ok if probe else "no-shell"
        vals = probe.values if probe else {}
        alive = ok in ("ok", "serial") and bool(vals)   # 采到了东西才算"活着"
        pct, core = P.state_pct(vals), P.core_count(vals)
        holder = P.holder_pid(vals)
        pstate = harness.packs_state()          # #52：fresh / scanning / failed

        parts = [self.pack or (T.STATUS_NO_PACK_STATE if pstate == "fresh" else T.STATUS_PACK_UNKNOWN_STATE),
                 (entry or {}).get("runtime") or "-"]
        # 三态（Q56 / `31-console-copy.md` §10）：**从没收到过帧，就无所谓"上次"**。
        # 旧写法只问"机器在不在跑"，于是"空控制台、VM 从没起过、一帧没收过"会印
        # `帧 560×170（上次）` —— 替没发生过的事背书。判据换成 `has_frame`（与"存图"那颗键同一个）。
        # ⚠ 没帧这一档的尺寸**不许**取 `oriented_size()`：它无帧时兜底的是 `display.crop`
        # （`canvas.py:53-56`），而裁剪线是**上一次会话**写进 config 的、可能是**别的包**的尺寸。
        # 所以这里直接读包声明 `harness.panel(self.pack)` —— 这一格的本意就是"这个包说自己是多大"。
        if self.canvas.has_frame:
            stale = "" if harness.vm_running() else T.STATUS_STALE_LABEL
            parts.append(T.status_pack_line(cw, ch, stale, self._zoom_token()))
        else:
            pw, ph = harness.panel(self.pack) if self.pack else (0, 0)
            parts.append(T.status_panel_line(pw, ph) if pw and ph else T.STATUS_FRAME_UNKNOWN_LOG)
        # `39` §2 #5/#6：**未达阈值就不占位**。常驻的 `状态盘 88%` 与 `corefile 5`
        # 让人以为在报警、也分不出哪个要紧（s7pro 29% 与 a7pro 88% 同串同权重）。
        # ⚠ 但"没读到"与"读到了、没事"**不能共用"不占位"**（#30）：旧写法在 `alive` 却
        # `pct is None` 时让整格蒸发，用户看到的就是"没有状态盘这回事"。所以分三档 ——
        # 整轮没结果 `—` ／ 这一轮没这个字段 `未知` ／ 有结果但未达阈值 不占位。
        # 用词跟「文件」页那条"剩余空间 未知"保持一致（`42` §2.2）。
        if not alive:
            parts.append(T.STATUS_DISK_UNKNOWN_LOG)
            parts.append(T.STATUS_COREFILE_UNKNOWN_LOG)
            parts.append(T.STATUS_APPS_UNKNOWN_LOG)
        else:
            if pct is None:
                parts.append(T.STATUS_DISK_SAMPLE_MISSING_LOG)
            elif pct >= R.DEGRADE_STATE_PCT:
                parts.append(T.status_disk_line(pct))
            # 这一格也要过阈值才占位（上面那条注释对两格都成立）。旧写法是 `if core:` ——
            # 于是"没事"的机器也常驻一个 `corefile 目录 5 项`，而抽屉里根本不报警：**两个面
            # 对"什么时候该提这件事"两套说法**（Q49 的同一族）。措辞见 `31` §9：这里数的是
            # **目录条目**，不是 core 转储（a6pro 实测 750 项、真 core 0 个）。
            if core is None:
                parts.append(T.STATUS_COREFILE_SAMPLE_MISSING_LOG)
            elif core > R.DEGRADE_CORE:
                parts.append(T.status_corefile_line(core))
            # Q70 那一格：与上面两格同一套三档（整轮没结果 `—` ／ 这一轮没这个字段 `未知` ／
            # 有结果但未达阈值 **不占位**）。`apps=-`（这台没有应用注册表）走的是"采到了、
            # 但没有可体检的对象"，与"没采到"不是一件事，所以**不占位**，解释留在抽屉那行。
            adapt = P.app_adapt(vals)
            if "apps" not in vals:
                parts.append(T.STATUS_APPS_SAMPLE_MISSING_LOG)
            elif adapt and adapt[1]:
                parts.append(T.status_apps_line(adapt[1]))
        if alive:
            if holder:
                parts.append(T.STATUS_TOUCH_OPEN_STATE)
            elif dec.has(R.FLAG_UI_STARTING):
                parts.append(T.STATUS_TOUCH_UI_STARTING_STATE)        # 起机 38~185 s 实测：还没接上，不算故障
            elif "holder" not in vals:
                # `holder_pid()` 对"字段没回来"和"字段是空的"回同一个 None（`probe.py:205-214`），
                # 而"这一轮没人打开触摸节点"是**结论**、"不知道"不是 —— 不许替前者说话。
                parts.append(T.STATUS_TOUCH_NO_DATA_STATE)
            else:
                parts.append(T.STATUS_TOUCH_CLOSED_STATE)
        else:
            parts.append(T.STATUS_TOUCH_NO_DATA_STATE)
        parts.append(T.status_uptime_line(self._uptime_token(vals, alive)))
        if ok == "serial":
            parts.append(T.STATUS_PROBE_SERIAL_LOG)            # 串口输出里混着历史控制台日志，字段可能是旧的
        elif ok == "no-shell":
            parts.append(T.STATUS_PROBE_NO_OUTPUT_LOG)
        if self._paused:
            # 画面停了必须说出来 —— 否则一行读数会替一个不再更新的画面背书
            parts.append(T.STATUS_FRAME_PAUSED_LOG)
        elif (self._sess_state and self._sess_state != "connected"
              and not self.canvas.has_frame and harness.vm_running()):
            # 同一条规则的另一半：机器在跑、一帧没收过，而原因住在控制台自己手里
            # （QMP 没连上）。抽屉平时是关着的，状态栏是**唯一**说得出这件事的地方。
            # ⚠ 三个条件缺一不可：`_sess_state == ""` 是"还没收到状态"不是"没连上"（#30）；
            #    已经有帧就不该再说没连上（那是上一轮的旧状态）；VM 没在跑时空态已经讲过了。
            parts.append(T.STATUS_FRAME_OFFLINE_LOG)
        text = " · ".join(parts)

        # #31：`z<1` 只是几何事实（宿主屏放不下），原因进提示行，不画虚线
        t = self.canvas.transform()
        z = t.sx if t is not None else float(self.cfg.get("display.initial_zoom", 1.0))
        tip = ""
        if pstate == "scanning":
            tip = T.STATUS_PACK_READING_STATE          # #52：不许承诺"几十秒"（第一趟不算 MD5）
        elif pstate == "failed":
            tip = T.status_pack_list_failed_state(harness.packs_error())
        if not tip and z < 1.0:
            tip = T.STATUS_ZOOM_HOST_STATE
        if not tip and alive and P.uptime_s(vals) is None:
            # 那一格写成"未知"就完事了，但**为什么未知**得有个出口（§7 禁第 2 条）。
            # 命令进提示行是允许的（§7 禁第 3 条只禁正文）。
            tip = (T.STATUS_UPTIME_MISSING_LOG)
        self.lbl_status.setToolTip(tip)

        if dec.view == R.VIEW_QMP_BUSY:
            return T.STATUS_FRAME_OCCUPIED_STATE
        # U4b 1.4：状态栏不再用「▍ / (故障) / (降级)」这类括注 —— 严重程度交给
        # 徽标（StatusBadge）的圆点与 state 表达，文本只说实话。
        return text

    def _zoom_token(self) -> str:
        t = self.canvas.transform()
        z = t.sx if t is not None else float(self.cfg.get("display.initial_zoom", 1.0))
        return _zoom_text(z)

    def _uptime_token(self, vals, alive: bool = True) -> str:
        """`运行` 那一格**只印客机的 uptime**，采不到就写"未知"。

        旧写法在 uptime 缺失时回落到 `time.time() - self._started_at`（控制台自己开机的时刻，
        点「启动」时还会重置），于是那一格改口说的是"这个界面开了多久"、标签却还是"运行"。
        两个方向都会坏：接管一台已经跑了 3 小时的机器 → 印 `运行 0 分`；机器中途自己重启
        （正是这一格的用途，`30-console-ui.md` §4 那行写的就是"判是不是刚自己重启过"）→
        数字继续单调往上涨，**把重启抹平了**。`31-console-copy.md` §5 早就禁过墙钟
        （"重启过会倒退"），只是这条路径没照做。
        ⚠ 附带好处：这一支不再问 `harness.vm_running()`（Q60 那条热路径上的又一省）。
        """
        if not alive:
            return "—"
        up = P.uptime_s(vals)
        return T.status_uptime_minutes(int(up // 60)) if up is not None else T.STATUS_UNKNOWN_LABEL

    def _pack_entry(self):
        return next((p for p in self._packs if p.get("name") == self.pack), None)

    # ------------------------------------------------------------------ #
    # 动作
    # ------------------------------------------------------------------ #
    def _start_clicked(self) -> None:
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
        rc, out = harness.start_vm(pack, scan=scan)
        self.bridge.dpctl.emit(T.STATUS_ACTION_START_LOG, rc, out)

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
        rc, out = harness.start_vm_fast(pack)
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
        self._busy = True
        self.act_fast_save.setEnabled(False)
        threading.Thread(target=self._fast_save_worker, args=(pack,), daemon=True).start()

    def _fast_save_worker(self, pack: str) -> None:
        rc, out = harness.save_fast(pack)
        self.bridge.dpctl.emit(T.STATUS_ACTION_SAVE_SNAPSHOT_LOG, rc, out)

    def _stop_clicked(self) -> None:
        self._busy = True
        threading.Thread(target=lambda: self.bridge.dpctl.emit(T.STATUS_ACTION_STOP_LOG, *harness.stop_vm()),
                         daemon=True).start()

    def _restart_clicked(self) -> None:
        """重启：**看得见两步**（决策 #71）—— 每一步都进「命令」格，不藏起来。"""
        pack = self.pack
        self._busy = True
        self.act_restart.setEnabled(False)

        def work():
            for label, rc, out in harness.restart_vm(pack):
                self.bridge.dpctl.emit(label, rc, out)

        threading.Thread(target=work, daemon=True).start()

    def _cut_clicked(self) -> None:
        """立即断电（`dpctl down --force`）：不请 guest 关机，直接收进程。"""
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
        rc, out = harness.start_vm_fresh(pack, skip_backup=True)
        self.bridge.dpctl.emit(T.STATUS_ACTION_REBUILD_STATE_LOG, rc, out)

    def _fresh_skip_work(self, pack: str) -> None:
        rc, out = harness.start_vm_fresh(pack, skip_backup=True)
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
        self._busy = False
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
        self._log_append(f"$ {cmd}")
        threading.Thread(target=self._shell_worker, args=(cmd,), daemon=True).start()

    def _shell_worker(self, cmd: str) -> None:
        rc, out = harness.run_dpctl(["sh", "-c", cmd], timeout=60)
        self.bridge.shell.emit(cmd, rc, out)

    def _on_shell(self, cmd: str, rc: int, out: str) -> None:
        self._shell_busy = False
        self.shell_in.setEnabled(True)
        self.shell_in.setFocus()
        self._log_append((out.rstrip() or T.CMD_NO_OUTPUT_LOG) + f"\n[rc={rc}]")
        self._kick_probe()                    # 命令会改机器状态 → 立刻重采一轮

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

    def changeEvent(self, event) -> None:
        """最小化时停掉取帧，恢复时回到用户自己的暂停状态。

        取帧每帧要 QEMU 写一份 ~800 KB 的 PPM；窗口不在前台时这份开销白花。
        `session.set_paused` 与「暂停画面」共用同一条通道，所以用 `_auto_paused`
        区分"我替你停的"和"你自己停的"，恢复时不要把人手动勾的暂停也解开。
        """
        if event.type() == QEvent.ActivationChange:
            # U4e C3：窗口失活时暂停标签栏的脉冲/缓动（看不见的呼吸只是白烧 CPU）。
            if hasattr(self, "tabs"):
                self.tabs.strip.set_active(self.isActiveWindow())
        if event.type() == QEvent.WindowStateChange:
            minimized = self.isMinimized()
            if minimized and not self._minimized:
                self._minimized = True
                # 探针每轮要扫一遍客机的 /proc/*/fd（实测 ~0.75 s 客机 CPU），5 s 一轮
                # 就是常驻负载；窗口看不见时这些读数没人看，停掉，恢复时立刻补一轮。
                self._probe_timer.stop()
                if not self._paused:
                    self._auto_paused = True
                    self._gap_discard = True
                    self.session.set_paused(True)
            elif not minimized and self._minimized:
                self._minimized = False
                self._probe_timer.start(PROBE_INTERVAL_MS)
                self._kick_probe()
                if self._auto_paused:
                    self._auto_paused = False
                    self._gap_discard = True
                    self.session.set_paused(self._paused)
                    self._refresh_rate_label()
        super().changeEvent(event)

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
        self.session.set_paused(self._paused)
        self._refresh_rate_label()
        if self._decision is not None:
            self._render_status(self._decision)

    def _scan_toggled(self, on: bool) -> None:
        """「启动时启用扫描翻译」：只记到下次冷启动，不打扰正在跑的这台。"""
        harness.set_scan_enabled(bool(on))
        self._note(T.STATUS_SCAN_PRELOAD_STATE if on
                   else T.STATUS_SCAN_SKIP_STATE)

    def _focus_serial(self) -> None:
        if not self._drawer_open:
            self._toggle_drawer(True)
            self.act_drawer.setChecked(True)
        self.tabs.setCurrentWidget(self.serial_page)

    def _open_packs(self) -> None:
        path = os.path.join(harness.ROOT, "packs")
        if not open_path(path):
            self._note(T.machine_open_packs_failed(path))

    def _rescan(self) -> None:
        harness.rescan()
        self._note(T.STATUS_PACKS_RESCANNED_STATE)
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

    def _note(self, text: str) -> None:
        self._log_append("· " + text)

    def _log_append(self, text: str) -> None:
        """往「命令」格追加 —— 构造时那句占位说明先擦掉（它只是空态引导，不该留成历史）。"""
        if self.cmdlog.toPlainText().startswith(SHELL_PLACEHOLDER):
            self.cmdlog.clear()
        self.cmdlog.appendPlainText(text)

    def _refresh_serial(self) -> None:
        tail = harness.serial_tail(300)
        if tail == self.serial.toPlainText():
            return
        sb = self.serial.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 4
        self.serial.setPlainText(tail)
        if at_bottom:
            sb.setValue(sb.maximum())

    # ------------------------------------------------------------------ #
    # 会话事件（帧 / 分辨率 / 状态 / 存图）—— 都在 UI 线程里跑
    # ------------------------------------------------------------------ #
    def _on_frame(self, frame) -> None:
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
        self._apply_crop_from_frame()
        self._fit_window()
        self._refresh_rate_label()
        if self._decision is not None:
            self._render_status(self._decision)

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

    def resizeEvent(self, event) -> None:                       # noqa: N802
        """判"用户拖过窗口"靠**事件序列**，不靠尺寸数值比对。

        三条踩过的坑：

        * 设"self-resize 标志然后在末尾复位"不行：Qt 的 resize 事件可能**延后投递**，
          事件到达时标志早复位了 → 程序自己的 resize 被当成用户拖拽。
        * 拿实际尺寸和请求尺寸**精确**比对也不行：Qt 会因为布局最小尺寸 / 屏幕钳制把请求改掉，
          实测被改掉过 **24 px**（请求 `800x127`，实际 `800x151`）→ 同样误判。
        * `show()` 时 Qt 会先按默认几何摆一次窗口，那时我们还没请求过任何尺寸 —— 不算用户接管。

        所以：**我们一请求 resize，就预期紧接着来一个事件**（不管 Qt 把它钳成多少），
        在那个事件里把基线校正成实际值；此后尺寸再变才算用户拖的。
        """
        super().resizeEvent(event)
        if hasattr(self, "toolbar"):
            # 1.7：放到事件循环末尾做，避免在 resize 里再触发一次 resize（重入）。
            self._defer_overflow()
        w, h = self.width(), self.height()
        if self._expect_resize:
            self._expect_resize = False
            self._self_size = (w, h)        # 校正基线：接受 Qt 的钳制
            return
        if self._self_size == (0, 0):
            return                          # show() 的初始几何，还没请求过任何尺寸
        sw, sh = self._self_size
        if abs(w - sw) <= RESIZE_TOLERANCE_PX and abs(h - sh) <= RESIZE_TOLERANCE_PX:
            self._self_size = (w, h)        # 几像素的布局微调：吸收掉，别累积漂移
            return
        log.debug(LOG_FRAME_SIZE_MISMATCH,
                  w, h, sw, sh, RESIZE_TOLERANCE_PX)
        self._user_sized = True
        if abs(h - sh) > RESIZE_TOLERANCE_PX:
            self._height_locked = True      # 用户自己定了高度，之后任何自动逻辑都不许改

    def showEvent(self, event) -> None:                            # noqa: N802
        """首次显示后工具条才有真实宽度，溢出「⋯」要在那一刻再算一次。"""
        super().showEvent(event)
        if hasattr(self, "tabs"):
            self.tabs.strip.set_active(True)
        if hasattr(self, "toolbar"):
            self._defer_overflow()
            self._defer_overflow()
            # 第一趟可能量到还没套上皮肤的宽度；布局稳定后再算一次（1.7 重入保护不变）。
            self._defer_overflow(150)
        if not self._initial_clamped:
            self._initial_clamped = True
            self._clamp_to_screen()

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

    # ------------------------------------------------------------------ #
    # 输入（单点；滚轮 → 一次整屏 swipe 由 canvas 的按钮位表达，决策 #9；
    #       右键 → 从左往右滑，笔的返回/退出手势）
    # ------------------------------------------------------------------ #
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

    def _sync_key_actions(self) -> None:
        """按包刷新三颗实体键：亮不亮、发什么码都来自 patches/vm-keys.env。"""
        codes = harness.keys_for(self.pack)
        for name, a in self._key_actions.items():
            code = codes.get(name)
            a.setEnabled(bool(code))
            a.setToolTip(a.property("tip_ok") if code else
                         T.TIP_SYNC_KEY_TIP)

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

    def keyPressEvent(self, event) -> None:              # noqa: N802
        # F11 全屏必须在窗口这一层消化掉，**不能**落到 keymap：那里 F11 映射成客机键码 87，
        # 按下去只是把 F11 塞给笔（笔不认），人看到的就是"按了 F11 没反应"。
        if event.key() == Qt.Key_F11:
            self._toggle_fullscreen()
            return
        if self.isFullScreen() and event.key() == Qt.Key_Escape:
            self._toggle_fullscreen()                     # 全屏下 Esc 退出（不然只能再按 F11）
            return
        if self._bwrap_view:
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key_Tab:
            self.act_drawer.toggle()
            return
        code = self.keymap.code_for(event.key(), event.text())
        if code:
            self.session.key(code, True)
        else:
            super().keyPressEvent(event)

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

    def keyReleaseEvent(self, event) -> None:            # noqa: N802
        if self._bwrap_view:
            super().keyReleaseEvent(event)
            return
        if event.key() == Qt.Key_F11:
            return                       # 按下被我们拿去切全屏了，抬起也不能发给笔（否则笔收到孤立的 key-up）
        code = self.keymap.code_for(event.key(), event.text())
        if code:
            self.session.key(code, False)
        else:
            super().keyReleaseEvent(event)

    def closeEvent(self, event) -> None:                 # noqa: N802
        if self._bwrap_view:
            self._close_after_bwrap = True
            self._bwrap_view.stop()
            event.ignore()
            return
        self.session.stop()
        harness.release_console_pid()
        super().closeEvent(event)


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
