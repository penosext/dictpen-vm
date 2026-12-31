"""U4b 0.4：窗口测试统一基类。

窗口一建出来就会启动探针/串口/取帧三个定时器，`__init__` 里还排了一个
`singleShot(0, _kick_probe)`。测试若靠 `qWait` 等布局，这些真实定时器会
偶发地在中间跑一轮探针并改掉按钮状态 —— 断言就抖。

这里统一用构造参数 `autostart=False`（注入点，不改方法名）关掉它们；
再把三个 QTimer 停一遍作防御。
"""
from __future__ import annotations

import importlib
import os
import traceback
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QFileDialog,  # noqa: E402
                               QMenu, QMessageBox, QWidget)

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

# M2：窗口被拆成 mixin 后，同一个符号在每个模块各有一份绑定；
# 跨命名空间的桩必须按这份清单逐个盖（见 RuntimeStubs）。
CONSOLE_MODULES = (
    "vmgui.console.window", "vmgui.console.window_bwrap",
    "vmgui.console.window_developer", "vmgui.console.miniapp_dialog",
    "vmgui.console.window_status", "vmgui.console.window_toolbar",
    "vmgui.console.window_actions", "vmgui.console.window_view",
    "vmgui.console.window_const", "vmgui.console.window_pure",
    "vmgui.console.bwrap_view",
    "vmgui.console.pages.common", "vmgui.console.pages.serial",
    "vmgui.console.pages.command", "vmgui.console.pages.files",
    "vmgui.console.pages.machine", "vmgui.console.pages.bluetooth",
    "vmgui.console.pages.sound",
)

# U4d A2：Windows、Microsoft YaHei UI 13px、DPR 1.5 实测（U4c C1：
# need_all=976、need_dev=728）。宽度表测试全部改为注入这张表，不再依赖
# 跑测试的机器装了什么字体。
REAL_TOOLBAR_WIDTHS = {
    "btn_pack": 79, "btn_start": 63, "act_develop": 86, "act_fast": 73, "act_fast_save": 73,
    "btn_stop": 47, "act_restart": 47, "act_escape": 47, "home": 56,
    "vol_down": 60, "vol_up": 60, "act_shot": 47, "chk_pause": 73,
    "btn_zoom": 77, "act_terminal": 47, "act_drawer": 72, "spacer": 0,
    "btn_overflow": 31,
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


class DialogStubs:
    """M1：所有模态框的唯一替换点。

    以前各用例散着写 `patch.object(QInputDialog, "getItem")`、`patch.object(
    QFileDialog, "getOpenFileName")` —— 同一个框在不同文件里换法还不一样。
    这里统一成一处：`with self.dialogs(item=..., open_file=..., directory=...)`，
    返回的桩对象可直接断言（`dlg.open_file.assert_not_called()`）。

    `item/open_file/directory` 接受：None（不设返回值）、普通返回值、列表
    （依次作为 side_effect）、可调用对象（直接当 side_effect）。
    """

    def __init__(self, *, item=None, open_file=None, directory=None,
                 message=None):
        self.item = mock.MagicMock(name="QInputDialog.getItem")
        self.open_file = mock.MagicMock(name="QFileDialog.getOpenFileName")
        self.directory = mock.MagicMock(name="QFileDialog.getExistingDirectory")
        self.warning = mock.MagicMock(name="QMessageBox.warning")
        self.information = mock.MagicMock(name="QMessageBox.information")
        self._set(self.item, item)
        self._set(self.open_file, open_file)
        self._set(self.directory, directory)
        if message is not None:
            self.warning.return_value = message
            self.information.return_value = message
        self._contexts = []

    @staticmethod
    def _set(stub, value):
        if value is None:
            return
        if isinstance(value, list) or callable(value):
            stub.side_effect = value
        else:
            stub.return_value = value

    def __enter__(self):
        self._contexts = [
            mock.patch.object(W.QInputDialog, "getItem", self.item),
            mock.patch.object(W.QFileDialog, "getOpenFileName", self.open_file),
            mock.patch.object(W.QFileDialog, "getExistingDirectory", self.directory),
            mock.patch.object(W.QMessageBox, "warning", self.warning),
            mock.patch.object(W.QMessageBox, "information", self.information),
        ]
        for context in self._contexts:
            context.__enter__()
        return self

    def __exit__(self, *exc):
        for context in reversed(self._contexts):
            context.__exit__(*exc)
        self._contexts = []
        return False


class RuntimeStubs:
    """M2 4.1：窗口相关模块的**跨命名空间**统一打桩。

    拆分后同一个符号在每个 mixin 模块里各有一份模块级绑定，只 patch
    `vmgui.console.window` 那一份是无效的。这个上下文管理器一次盖住：

    * `QMessageBox`：按模块替换绑定（`box` 传一个类，例如读文案的 `Box`）；
    * `QInputDialog.getItem` / `QFileDialog.*`：类是共享对象，patch 类方法即可
      覆盖所有模块的调用（不再按模块逐个换）；
    * `threading.Thread`：所有模块引用同一个 threading 模块对象，patch 一次即可；
    * `status_items`：按模块替换各自的绑定。

    用法::

        with self.runtime(box=Box):                 # 只换 QMessageBox
        with self.runtime(thread=_SyncThread):      # 只换线程
        with self.runtime(status=items):            # 只换状态条目
    """

    def __init__(self, *, box=None, item=None, open_file=None, directory=None,
                 thread=None, status=None, message=None):
        self._box = box
        self._item = item
        self._open_file = open_file
        self._directory = directory
        self._thread = thread
        self._status = status
        self._message = message
        self._contexts = []

    @staticmethod
    def _modules():
        return [importlib.import_module(name) for name in CONSOLE_MODULES]

    def __enter__(self):
        contexts = []
        if self._box is not None:
            for module in self._modules():
                if hasattr(module, "QMessageBox"):
                    contexts.append(mock.patch.object(module, "QMessageBox", self._box))
        if self._item is not None:
            contexts.append(mock.patch.object(W.QInputDialog, "getItem",
                                              side_effect=self._item
                                              if isinstance(self._item, list) or callable(self._item)
                                              else None,
                                              return_value=None if isinstance(self._item, list)
                                              or callable(self._item) else self._item))
        if self._open_file is not None:
            contexts.append(mock.patch.object(W.QFileDialog, "getOpenFileName",
                                              return_value=self._open_file))
        if self._directory is not None:
            contexts.append(mock.patch.object(W.QFileDialog, "getExistingDirectory",
                                              return_value=self._directory))
        if self._thread is not None:
            contexts.append(mock.patch.object(W.threading, "Thread", self._thread))
        if self._status is not None:
            for module in self._modules():
                if hasattr(module, "status_items"):
                    contexts.append(mock.patch.object(module, "status_items",
                                                      return_value=self._status))
        if self._message is not None:
            contexts.append(mock.patch.object(W.QMessageBox, "warning",
                                              return_value=self._message))
            contexts.append(mock.patch.object(W.QMessageBox, "information",
                                              return_value=self._message))
        self._contexts = contexts
        for context in self._contexts:
            context.__enter__()
        return self

    def __exit__(self, *exc):
        for context in reversed(self._contexts):
            context.__exit__(*exc)
        self._contexts = []
        return False


def install_all(name, value):
    """把模块级绑定 `name` 换到所有 console 模块；返回 {模块名: 旧值}。"""
    saved = {}
    for module in RuntimeStubs._modules():
        if hasattr(module, name):
            saved[module.__name__] = getattr(module, name)
            setattr(module, name, value)
    return saved


def restore_all(name, saved):
    for module_name, old in saved.items():
        setattr(importlib.import_module(module_name), name, old)


def install_thread(cls):
    """跨模块统一替换 `threading.Thread`（所有模块引用同一个模块对象）。"""
    import threading
    old = threading.Thread
    threading.Thread = cls
    return old


def restore_thread(old):
    import threading
    threading.Thread = old


class AllBindings:
    """`with AllBindings("QMessageBox", Box):` —— 一次盖住所有模块命名空间。"""

    def __init__(self, name, value):
        self.name = name
        self.value = value
        self.saved = {}

    def __enter__(self):
        self.saved = install_all(self.name, self.value)
        return self

    def __exit__(self, *exc):
        restore_all(self.name, self.saved)
        self.saved = {}
        return False


FRAME = Frame(pixels=bytes((40, 60, 90)) * (960 * 480), width=960, height=480,
              stride=960 * 3, fmt="rgb888")


class StrayWindowGuard(QObject):
    """U4e A3：整个测试期间盯着「非白名单顶层窗口的 Show」。

    无名小窗口（U4e A1）的成因是无父 QWidget 被 show：它不在任何 layout 里、
    也没有 objectName，肉眼只在某一帧看到一闪。等到断言几何/文案时它早没了，
    所以只能从事件流上抓 —— 每个 Show 都记类名、objectName、标题、几何与调用栈。

    白名单只放**明确打开的**窗口：控制台主窗口、菜单、消息框、文件对话框、tooltip。
    新增顶层窗口必须先有 windowTitle 与 objectName，再登记到这里（界面设计.md 维护约束）。
    """

    ALLOWED_TYPES = (W.ConsoleWindow, QMenu, QMessageBox, QFileDialog)
    # QToolTip 的实际类型在不同 Qt 绑定里是 QLabel/QTipLabel，objectName 恒为
    # qtooltip_label（PySide6 实测），两个都认。
    ALLOWED_NAMES = ("QTipLabel", "QMessageBox", "qtooltip_label", "TerminalWindow")

    def __init__(self, app, whitelist=()):
        super().__init__()
        self.app = app
        self.whitelist = tuple(whitelist)
        self.violations = []
        self.shows = 0
        self._allowed_ids = set()
        app.installEventFilter(self)

    def stop(self) -> None:
        self.app.removeEventFilter(self)

    def allow(self, *widgets) -> None:
        """登记"本用例明确打开的顶层控件"（A4：新增顶层窗口必须登记）。"""
        for widget in widgets:
            if isinstance(widget, type):
                self.whitelist = self.whitelist + (widget,)
            else:
                self._allowed_ids.add(id(widget))

    def reset(self) -> None:
        self.violations = []
        self.shows = 0

    def _allowed(self, widget) -> bool:
        if id(widget) in self._allowed_ids:
            return True
        if isinstance(widget, self.ALLOWED_TYPES):
            return True
        if type(widget).__name__ in self.ALLOWED_NAMES:
            return True
        if widget.objectName() in self.ALLOWED_NAMES:
            return True
        return type(widget) in self.whitelist

    @staticmethod
    def _text(widget) -> str:
        attr = getattr(widget, "text", None)
        if callable(attr):
            try:
                return attr()
            except Exception:
                return ""
        if isinstance(attr, QWidget) and hasattr(attr, "text"):
            try:
                return attr.text()
            except Exception:
                return ""
        return ""

    @staticmethod
    def _chain(widget) -> list:
        out = []
        node = widget.parentWidget()
        while node is not None and len(out) < 6:
            out.append(f"{type(node).__name__}#{node.objectName()}")
            node = node.parentWidget()
        return out

    def eventFilter(self, obj, event):                # noqa: N802
        if event.type() == QEvent.Show and isinstance(obj, QWidget) \
                and obj.isWindow() and not self._allowed(obj):
            self.shows += 1
            self.violations.append({
                "cls": type(obj).__name__,
                "name": obj.objectName(),
                "title": obj.windowTitle(),
                "geom": [obj.width(), obj.height()],
                "text": self._text(obj),
                "parents": self._chain(obj),
                "stack": "".join(traceback.format_stack()[-8:]),
            })
        return False

    def report(self) -> str:
        if not self.violations:
            return "没有无名顶层窗口"
        lines = [f"无名顶层窗口 Show {self.shows} 次，前 5 条："]
        for item in self.violations[:5]:
            lines.append(f"  {item['cls']}#{item['name']} title={item['title']!r} "
                         f"geom={item['geom']} text={item['text']!r} "
                         f"parents={item['parents']}")
            lines.append("  " + item["stack"].replace("\n", "\n  ").rstrip())
        return "\n".join(lines)


class WindowTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls._old_css = cls.app.styleSheet()
        cls.app.setStyleSheet(theme.stylesheet())
        cls.guard = StrayWindowGuard(cls.app)
        cls.addClassCleanup(cls.guard.stop)

    @classmethod
    def tearDownClass(cls):
        cls.app.setStyleSheet(cls._old_css)

    def tearDown(self):
        # U4e A3：任何窗口测试都不许闪出无名顶层窗口。
        self.assertEqual(self.guard.violations, [], self.guard.report())
        self.guard.reset()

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

    def dialogs(self, **kwargs):
        """统一的模态框桩工厂（用法见 DialogStubs）。"""
        return DialogStubs(**kwargs)

    def runtime(self, **kwargs):
        """跨模块运行时的统一桩（用法见 RuntimeStubs）。"""
        return RuntimeStubs(**kwargs)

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
        # U4e C4：窗口测试默认不做动效（脉冲/缓动），用例要测动画自己打开。
        win.tabs.strip.reduce_motion = True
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


__all__ = ["WindowTestBase", "StrayWindowGuard", "DialogStubs", "RuntimeStubs",
           "AllBindings", "install_all", "restore_all", "install_thread",
           "restore_thread", "CONSOLE_MODULES", "FRAME",
           "FixedWidths", "REAL_TOOLBAR_WIDTHS", "WIDE_TOOLBAR_WIDTHS",
           "REAL_STATUS_WIDTHS", "WIDE_STATUS_WIDTHS"]
