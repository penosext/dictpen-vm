"""U4b 0.4：窗口测试统一基类。

窗口一建出来就会启动探针/串口/取帧三个定时器，`__init__` 里还排了一个
`singleShot(0, _kick_probe)`。测试若靠 `qWait` 等布局，这些真实定时器会
偶发地在中间跑一轮探针并改掉按钮状态 —— 断言就抖。

这里统一用构造参数 `autostart=False`（注入点，不改方法名）关掉它们；
再把三个 QTimer 停一遍作防御。
"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from vmgui.backends.base import Frame  # noqa: E402
from vmgui.config import Config  # noqa: E402
from vmgui.console import harness as H  # noqa: E402
from vmgui.console import theme  # noqa: E402
from vmgui.console import window as W  # noqa: E402
from vmgui.core import probe as P  # noqa: E402
from vmgui.core import rules as R  # noqa: E402
from vmgui.core.session import Session  # noqa: E402

STUB_NAMES = ("packs_state", "panel", "vm_running", "current_pack",
              "fast_status", "state_image", "scan_enabled", "serial_tail",
              "machine_next", "state_mib", "guest_machine", "guest_fs_mib",
              "format_size")

# U4d A2：Windows、Microsoft YaHei UI 13px、DPR 1.5 实测（U4c C1：
# need_all=976、need_dev=728）。宽度表测试全部改为注入这张表，不再依赖
# 跑测试的机器装了什么字体。
REAL_TOOLBAR_WIDTHS = {
    "btn_pack": 79, "btn_start": 63, "act_fast": 73, "act_fast_save": 73,
    "btn_stop": 47, "act_restart": 47, "act_escape": 47, "home": 56,
    "vol_down": 60, "vol_up": 60, "act_shot": 47, "chk_pause": 73,
    "btn_zoom": 77, "act_drawer": 72, "spacer": 0, "btn_overflow": 31,
}

# 第二组「宽字体」：同样只改宽度，不变式必须继续成立。
WIDE_FONT_SCALE = 1.3
WIDE_TOOLBAR_WIDTHS = {name: int(round(width * WIDE_FONT_SCALE))
                       for name, width in REAL_TOOLBAR_WIDTHS.items()}

REAL_STATUS_WIDTHS = {
    "statusLeft": 300, "rate": 180, "statusFrame": 90, "statusZoom": 52,
    "statusBadges": 120, "statusWarnings": 120, "statusBadge": 120,
}
WIDE_STATUS_WIDTHS = {name: int(round(width * WIDE_FONT_SCALE))
                      for name, width in REAL_STATUS_WIDTHS.items()}


class FixedWidths:
    """U4d A1：注入给 ConsoleWindow 的固定宽度来源（生产为 None）。"""

    def __init__(self, toolbar=None, status=None):
        self.toolbar = dict(toolbar or REAL_TOOLBAR_WIDTHS)
        self.status = dict(status or REAL_STATUS_WIDTHS)

    def toolbar_item(self, name, widget):
        return self.toolbar.get(name, 0)

    def status_item(self, widget):
        return self.status.get(widget.objectName(), 0)


FRAME = Frame(pixels=bytes((40, 60, 90)) * (960 * 480), width=960, height=480,
              stride=960 * 3, fmt="rgb888")


class WindowTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls._old_css = cls.app.styleSheet()
        cls.app.setStyleSheet(theme.stylesheet())

    @classmethod
    def tearDownClass(cls):
        cls.app.setStyleSheet(cls._old_css)

    def setUp(self):
        self._saved = {name: getattr(H, name) for name in STUB_NAMES}
        H.packs_state = lambda: "fresh"
        H.panel = lambda pack: (960, 480)
        H.vm_running = lambda: False
        H.current_pack = lambda: "p5"
        H.fast_status = lambda pack: {"ready": False, "pack": pack}
        H.state_image = lambda pack: ("state-p5.img", 2 * 1024 ** 3)
        H.scan_enabled = lambda: True
        H.serial_tail = lambda *a, **k: "Booting Linux...\n"
        # 「配置」页：切到那一页会刷宿主读数并起一条问客机的线程 ——
        # 测试里全换成定值，别真去 SSH / 读宿主文件。
        H.machine_next = lambda pack: ("4096", 4, {"memory": "runtime",
                                                   "smp": "runtime"}, "", pack)
        H.state_mib = lambda pack: 8192
        H.guest_machine = lambda: {}
        H.guest_fs_mib = lambda: None
        H.format_size = lambda n: "8.0 GiB"
        self._saved_host_mem = H.DPCTL.host_memory_mb
        H.DPCTL.host_memory_mb = lambda: 8192
        self.addCleanup(lambda: setattr(H.DPCTL, "host_memory_mb",
                                        self._saved_host_mem))
        self.addCleanup(self._restore)

    def _restore(self):
        for name, fn in self._saved.items():
            setattr(H, name, fn)

    def make_window(self, *, running=False, width=1280, height=820,
                    show=True, resize=True, apply_decision=True,
                    width_source=None):
        cfg = Config.load(cli_overrides={
            "connection": {"uri": "tcp:127.0.0.1:9", "timeout_ms": 200,
                           "reconnect": {"enabled": False}},
            "display": {"frame_poll_ms": 200, "initial_zoom": 0.9}},
            profiles=[], user_path=os.devnull)
        win = W.ConsoleWindow(cfg, Session(cfg), "p5", autostart=False,
                              width_source=width_source)
        # 注入点之外再停一遍：以后有人把 autostart 接错，测试也不会偷偷跑探针。
        for timer in (win._probe_timer, win._serial_timer, win._rate_timer):
            timer.stop()
        # 这是状态位，不是换掉方法：按钮/换包触发的探针一律不起。
        win._probe_busy = True
        win._packs = [{"name": "p5", "runtime": "rockchip-linux-ext4",
                       "ready": True, "panel": [960, 480]}]
        if apply_decision and running:
            H.vm_running = lambda: True
            win.canvas.set_frame(FRAME)
            win._probe = P.Probe(values={"holder": "1:x", "uptime": "100"},
                                 channel="ssh")
            win._apply_decision(R.Decision(R.VIEW_NONE))
        elif apply_decision:
            win.canvas.clear()
            win._apply_decision(R.Decision(R.VIEW_VM_DOWN))
        if resize:
            win.resize(width, height)
        if show:
            win.show()
            win.activateWindow()
            QTest.qWait(80)
            win._update_overflow()
        self.addCleanup(win.close)
        self.addCleanup(win.deleteLater)
        return win


__all__ = ["WindowTestBase", "FRAME", "FixedWidths", "REAL_TOOLBAR_WIDTHS",
           "WIDE_TOOLBAR_WIDTHS", "REAL_STATUS_WIDTHS", "WIDE_STATUS_WIDTHS"]
