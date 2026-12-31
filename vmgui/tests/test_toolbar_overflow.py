"""U4a：工具条分组、分裂按钮、溢出「⋯」与键盘可达。

先写测试：当前实现（U3.1）没有 `_tb_actions` / `btn_overflow` / 分裂按钮，
本文件应整体失败；实现后按宽度表精确断言。

    python -m unittest vmgui.tests.test_toolbar_overflow
    QT_SCALE_FACTOR=1.5 python -m unittest vmgui.tests.test_toolbar_overflow
"""
from __future__ import annotations

import os
import random
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QToolButton  # noqa: E402

from vmgui.console import texts as T  # noqa: E402
from vmgui.console import window as W  # noqa: E402
from vmgui.tests.tiers import slow  # noqa: E402
from vmgui.core import rules as R  # noqa: E402
from vmgui.tests.window_base import (REAL_TOOLBAR_WIDTHS,  # noqa: E402
                                     WIDE_TOOLBAR_WIDTHS, FixedWidths,
                                     WindowTestBase)

# 工具条里的“可命名项”按视觉顺序排列（分隔线与右侧读数不在表里）。
ITEM_NAMES = ("btn_pack", "btn_start", "act_develop", "act_fast", "act_fast_save",
              "btn_stop", "act_restart", "act_escape", "home", "vol_down",
              "vol_up", "act_shot", "chk_pause", "btn_zoom", "act_terminal",
              "act_drawer")

ALWAYS = ("btn_pack", "btn_start", "act_develop", "btn_stop", "act_terminal", "act_drawer")

TEXTS = {
    "btn_pack": "固件包 p5",
    "btn_start": "启动",
    "act_develop": "小程序开发",
    "act_fast": "快速启动",
    "act_fast_save": "保存快照",
    "btn_stop": "关机",
    "act_restart": "重启",
    "act_escape": "返回",
    "home": "Home",
    "vol_down": "音量－",
    "vol_up": "音量＋",
    "act_shot": "截图",
    "chk_pause": "暂停画面",
    "btn_zoom": "缩放",
    "act_terminal": "终端",
    "act_drawer": "右侧栏",
}

# 收起优先级（U4b 2.1）：这四组按序整组收起。
GROUPS = (
    ("act_escape", "home", "vol_down", "vol_up"),
    ("btn_zoom", "act_shot", "chk_pause"),
    ("act_fast", "act_fast_save", "act_restart"),
)

# 宽度表：{窗口宽: 被收起的项集合}。U4d A2 起用固定宽度表（注入），
# 不再随跑测试的机器的字体度量变化。REAL = Windows YaHei UI 13px DPR1.5 实测；
# WIDE = 每项 ×1.3，只改宽度、不变式不变。
CASES_REAL = {
    900: {"act_escape", "home", "vol_down", "vol_up"},
    1024: {"act_escape", "home", "vol_down", "vol_up"},
    1280: set(),
    1920: set(),
}
CASES_WIDE = {
    900: {"act_escape", "home", "vol_down", "vol_up", "btn_zoom",
          "act_shot", "chk_pause"},
    1024: {"act_escape", "home", "vol_down", "vol_up", "btn_zoom", "act_shot", "chk_pause"},
    1280: {"act_escape", "home", "vol_down", "vol_up"},
    1920: set(),
}


class Base(WindowTestBase):
    def _window(self, width=1280, height=820):
        return self.make_window(width=width, height=height,
                                apply_decision=False,
                                width_source=FixedWidths())

    def _visible(self, win):
        actions = set(win.toolbar.actions())
        return [n for n in ITEM_NAMES
                if n in win._tb_actions and win._tb_actions[n] in actions]

    def _collapsed(self, win):
        return set(ITEM_NAMES) - set(self._visible(win))

    def _menu_texts(self, win):
        return [a.text() for a in win.overflow_menu.actions()
                if not a.isSeparator()]


class TestStructure(Base):
    def test_order_and_separators(self):
        win = self._window()
        order = [n for n in win._tb_order if n in ITEM_NAMES]
        self.assertEqual(order, list(ITEM_NAMES), "工具条顺序与规范 1.1 不一致")
        # 四个分组边界各一条分隔线（pack|动词 动词|实体键 实体键|画面 画面|⋯）
        self.assertEqual(len(win._tb_separators), 5)
        for a in win._tb_separators:
            self.assertTrue(a.isSeparator())

    def test_minimum_width_and_tooltip(self):
        win = self._window()
        self.assertEqual(win.minimumWidth(), 900)
        self.assertEqual(win.act_drawer.toolTip(), "展开或收起右侧栏（Ctrl+B）")

    def test_no_drawer_head_leftovers(self):
        """1.5：右侧栏顶部直接是标签页，两个复选框和两个按钮整块消失。"""
        win = self._window()
        from PySide6.QtWidgets import QCheckBox
        self.assertEqual(win.drawer.findChildren(QCheckBox), [])
        self.assertIs(win.drawer.layout().itemAt(0).widget(), win.tabs)


class TestSplitButtons(Base):
    def test_start_split(self):
        win = self._window()
        self.assertIsInstance(win.btn_start, QToolButton)
        self.assertEqual(win.btn_start.popupMode(), QToolButton.MenuButtonPopup)
        self.assertIs(win.btn_start.defaultAction(), win.act_start)
        self.assertEqual(win.chk_scan.text(), "启动时预加载扫描翻译")
        self.assertTrue(win.chk_scan.isCheckable())
        self.assertTrue(win.chk_scan.isChecked())
        self.assertIn(win.chk_scan, win.start_menu.actions())

    def test_stop_split(self):
        win = self._window()
        self.assertEqual(win.btn_stop.popupMode(), QToolButton.MenuButtonPopup)
        self.assertIs(win.btn_stop.defaultAction(), win.act_stop)
        self.assertEqual(win.btn_cut.text(), "立即断电")
        self.assertEqual(win.btn_cut.property("kind"), "danger")
        self.assertIn(win.btn_cut, win.stop_menu.actions())

    def test_main_click_runs_start(self):
        for kind in ("qmp", "vnc"):
            with self.subTest(kind=kind):
                win = self._window()
                win.cfg.set_runtime("connection.kind", kind)
                with mock.patch.object(W.harness, "start_vm", return_value=(0, "")) as start, \
                        self.runtime(thread=_SyncThread):
                    win.btn_start.click()
                start.assert_called_once_with("p5", scan=True, vnc=kind == "vnc")

    def test_menu_item_runs_cut(self):
        win = self._window()
        win.btn_cut.setEnabled(True)
        calls = []
        with mock.patch.object(W.harness, "stop_vm",
                               lambda force=False: (calls.append(force) or (0, ""))), \
                self.runtime(thread=_SyncThread):
            win.btn_cut.trigger()
        self.assertEqual(calls, [True], "菜单项必须和原 btn_cut 同一处理函数")

    def test_scan_item_toggles_same_flag(self):
        win = self._window()
        calls = []
        with mock.patch.object(W.harness, "set_scan_enabled",
                               lambda on: calls.append(on)):
            win.chk_scan.setChecked(False)
        self.assertEqual(calls, [False])

    def test_start_kind_keeps_u3_primary_secondary(self):
        win = self._window()
        sig = R.Signals(packs=[{"name": "p5", "ready": True}], packs_known=True,
                        pack="p5", vm_running=True, frames_ok=False,
                        probe_ok="no-shell", probe={})
        win._on_decision((sig, None))
        self.assertEqual(win.btn_start.property("kind"), "secondary")
        sig2 = R.Signals(packs=[{"name": "p5", "ready": True}], packs_known=True,
                         pack="p5", vm_running=False, frames_ok=False,
                         probe_ok="no-shell", probe={})
        win._on_decision((sig2, None))
        self.assertEqual(win.btn_start.property("kind"), "primary")


class _SyncThread:
    def __init__(self, target=None, args=(), kwargs=None, daemon=None,
                 name=None, **_ignored):
        self._t, self._a, self._k = target, tuple(args), dict(kwargs or {})

    def start(self):
        if self._t:
            self._t(*self._a, **self._k)

    def is_alive(self):
        return False

    def join(self, timeout=None):
        return None


def _visible_separators(win):
    out = []
    for index, action in enumerate(win._tb_separators):
        if not action.isVisible():
            continue
        widget = win.toolbar.widgetForAction(action)
        if widget is not None and widget.isVisible():
            out.append(index + 1)
    return out


def _expected_separators(collapsed):
    """U4c H2.2：只在两侧都有可见项时画线；尾线与 ⋯ 前的线都不画。"""
    expected = [1]
    if not set(W.OVERFLOW_GROUPS[0]) <= collapsed:
        expected.append(2)
    if not set(W.OVERFLOW_GROUPS[1]) <= collapsed:
        expected.append(3)
    return expected


def _has_item_between(win, x1, x2):
    for name, action in win._tb_actions.items():
        if action.isSeparator() or name in ("spacer", "btn_overflow"):
            continue
        widget = win.toolbar.widgetForAction(action)
        if widget is None or not widget.isVisible():
            continue
        if x1 < widget.geometry().center().x() < x2:
            return True
    return False


class TestOverflow(Base):
    def test_width_table(self):
        for label, widths, table in (("real", REAL_TOOLBAR_WIDTHS, CASES_REAL),
                                     ("wide", WIDE_TOOLBAR_WIDTHS, CASES_WIDE)):
            win = self.make_window(width=1280, height=820,
                                   width_source=FixedWidths(widths))
            for width, want in table.items():
                with self.subTest(width=width, table=label):
                    win.resize(width, 820)
                    QTest.qWait(120)
                    win._update_overflow()
                    self.assertEqual(self._collapsed(win), want,
                                     f"{label} 宽度 {width} 下收起集合不符")
                    self.assertEqual(win.btn_overflow.isVisible(), bool(want))
                    if want:
                        self.assertEqual(
                            set(self._menu_texts(win)),
                            {TEXTS[n] if n != "btn_zoom" else TEXTS[n] for n in want},
                            f"{label} 宽度 {width} 下 ⋯ 菜单内容不符")
                    ext = win.toolbar.findChild(QToolButton,
                                                "qt_toolbar_ext_button")
                    if ext is not None:
                        self.assertFalse(ext.isVisible(),
                                         "Qt 自带扩展按钮在任何宽度都必须不可见")
            win.close()

    def test_always_visible_never_collapses(self):
        win = self._window(900)
        for name in ALWAYS:
            self.assertIn(name, self._visible(win), f"{name} 必须常驻")

    def test_overflow_menu_reuses_same_actions(self):
        win = self._window(900)
        collapsed = self._collapsed(win)
        self.assertTrue(collapsed, "900 宽必须有收起项，否则本测试无意义")
        menu_actions = {a.text(): a for a in win.overflow_menu.actions()
                        if not a.isSeparator()}
        for name in collapsed:
            if name == "btn_zoom":
                continue
            self.assertIs(menu_actions[TEXTS[name]], win._tb_actions[name],
                          f"{name} 在 ⋯ 菜单里必须是同一个 QAction")

    def test_menu_rebuilds_only_when_set_changes(self):
        win = self._window(900)
        self.assertTrue(self._collapsed(win))
        clears = []
        orig = win.overflow_menu.clear
        win.overflow_menu.clear = lambda: clears.append(1) or orig()
        win._update_overflow()
        self.assertEqual(clears, [], "收起集合没变，菜单不该重建")
        win.resize(1920, 820)
        QTest.qWait(120)
        win._update_overflow()
        self.assertGreaterEqual(len(clears), 1, "集合变了，菜单必须重建")

    def test_menu_trigger_runs_same_handler(self):
        """从 ⋯ 里点一项，走的就是工具条那颗 QAction 的处理函数（同一个对象、同一条链）。"""
        win = self._window(900)
        collapsed = self._collapsed(win)
        if "act_escape" not in collapsed:
            self.fail("900 宽下「返回」应被收起，本测试无意义")
        win.canvas.content_size = lambda: (960, 480)
        calls = []
        win._tap_guest = lambda gx, gy: calls.append((gx, gy))
        for a in win.overflow_menu.actions():
            if a.text() == TEXTS["act_escape"]:
                a.trigger()
                break
        else:
            self.fail("「返回」没进 ⋯ 菜单")
        self.assertEqual(len(calls), 1, "⋯ 菜单项没有调用工具条上的同一个处理函数")


class TestSeparatorInvariants(Base):
    """U4c H2.3：900/1024/1280/1920 × {运行, 停止} 的 ⋯ 与分隔线不变式。"""

    def test_width_table(self):
        for running in (True, False):
            win = self.make_window(running=running, width=1280, height=820,
                                   width_source=FixedWidths())
            for width in (900, 1024, 1280, 1920):
                with self.subTest(width=width, running=running):
                    win.resize(width, 820)
                    QTest.qWait(120)
                    win._update_overflow()
                    self.app.processEvents()
                    QTest.qWait(30)
                    collapsed = win._overflow_collapsed
                    self.assertEqual(win.btn_overflow.isVisible(),
                                     bool(collapsed),
                                     "没有收起项时 ⋯ 不可见")
                    visible = _visible_separators(win)
                    self.assertEqual(visible, _expected_separators(collapsed),
                                     "可见分隔线与分组边界不符")
                    self.assertNotIn(4, visible, "工具条尾部不许有分隔线")
                    self.assertNotIn(5, visible, "⋯ 前不许有分隔线")
                    xs = []
                    for index in visible:
                        widget = win.toolbar.widgetForAction(
                            win._tb_separators[index - 1])
                        xs.append(widget.geometry().center().x())
                    for first, second in zip(xs, xs[1:]):
                        self.assertTrue(
                            _has_item_between(win, first, second),
                            f"分隔线 {first} 与 {second} 之间只有空白，算相邻双线")
            win.close()


class TestRealFontSmoke(Base):
    """U4d A3：真实字体下的冒烟 —— 只验不变式，不断言阈值。

    离屏字体库没有中文字形时跳过并写明原因（换机器/CI 不误报）。
    """

    def test_invariants_with_real_metrics(self):
        from PySide6.QtGui import QFontMetrics

        if not QFontMetrics(self.app.font()).inFontUcs4(ord("中")):
            self.skipTest("离屏字体库没有中文字形（方块字），跳过真实字体冒烟")
        win = self.make_window(width=1280, height=820)   # 不注入：走生产度量
        candidates = [set()]
        acc = set()
        for group in W.OVERFLOW_GROUPS:
            acc |= set(group)
            candidates.append(set(acc))
        for width in (900, 1024, 1280, 1920):
            with self.subTest(width=width):
                win.resize(width, 820)
                QTest.qWait(120)
                win._update_overflow()
                self.app.processEvents()
                QTest.qWait(30)
                collapsed = win._overflow_collapsed
                self.assertIn(collapsed, candidates,
                              "收起集合必须是某个整组前缀")
                self.assertEqual(win.btn_overflow.isVisible(), bool(collapsed))
                visible = _visible_separators(win)
                self.assertEqual(visible, _expected_separators(collapsed))
                self.assertNotIn(4, visible)
                self.assertNotIn(5, visible)
                for name in ALWAYS:
                    self.assertIn(name, self._visible(win))
        win.close()


class TestRandomWalk(Base):
    """U4b 0.3：宽度随机游走 300 步，每一步都满足溢出不变式。"""

    def _expected(self, win, widths):
        candidates = [set()]
        acc = set()
        for group in W.OVERFLOW_GROUPS:
            acc |= set(group)
            candidates.append(set(acc))
        for collapsed in candidates:
            if win._need_width(widths, collapsed) <= win.toolbar.width():
                return collapsed
        return candidates[-1]

    @slow("随机游走 300 步：每步重排工具条并比对宽度表（约 19 s）")
    def test_random_walk(self):
        win = self._window(1280)
        rng = random.Random(20261206)
        width = 1280
        for step in range(300):
            width = max(900, min(2000, width + rng.randint(-250, 250)))
            win.resize(width, 820)
            self.app.processEvents()
            QTest.qWait(5)
            widths = win._item_widths()
            win._update_overflow()
            self.app.processEvents()
            QTest.qWait(20)
            expected = self._expected(win, widths)
            collapsed = set(ITEM_NAMES) - set(self._visible(win))
            msg = f"step={step} width={width}"
            self.assertEqual(collapsed, expected, msg)
            self.assertEqual(win._overflow_collapsed, expected, msg)
            self.assertEqual(bool(collapsed), win.btn_overflow.isVisible(), msg)
            menu = [a.text() for a in win.overflow_menu.actions()
                    if not a.isSeparator()]
            want_menu = [TEXTS[n] if n != "btn_zoom" else TEXTS["btn_zoom"]
                         for n in win._tb_order if n in expected]
            self.assertEqual(menu, want_menu, msg)
            for name in expected:
                if name != "btn_zoom":
                    self.assertIs(win.overflow_menu.actions()[
                        menu.index(TEXTS[name])], win._tb_actions[name], msg)
            self.assertEqual(set(self._visible(win)) | collapsed,
                             set(ITEM_NAMES), msg)
            visible_seps = _visible_separators(win)
            self.assertEqual(visible_seps, _expected_separators(collapsed), msg)
            self.assertNotIn(4, visible_seps, msg)
            self.assertNotIn(5, visible_seps, msg)
            sep_xs = []
            for index in visible_seps:
                widget = win.toolbar.widgetForAction(
                    win._tb_separators[index - 1])
                sep_xs.append(widget.geometry().center().x())
            for first, second in zip(sep_xs, sep_xs[1:]):
                self.assertTrue(_has_item_between(win, first, second), msg)
            ext = win.toolbar.findChild(QToolButton, "qt_toolbar_ext_button")
            if ext is not None:
                self.assertFalse(ext.isVisible(), msg)


class _HideCounter(QObject):
    """U4c E1：数每个工具条控件的 Hide 事件。"""

    def __init__(self):
        super().__init__()
        self.counts = {}
        self.names = {}

    def watch(self, name, widget):
        self.names[widget] = name
        widget.installEventFilter(self)

    def eventFilter(self, obj, event):                        # noqa: N802
        if event.type() == QEvent.Hide:
            name = self.names.get(obj, "?")
            self.counts[name] = self.counts.get(name, 0) + 1
        return False


class TestNoFlicker(Base):
    """U4c E1：900→2000→900 每 20 px 一步，不该收起的控件 Hide 计数必须为 0。"""

    @slow("900→2000→900 每 20 px 一步的宽度扫描（约 5 s）")
    def test_no_hide_events_during_width_sweep(self):
        win = self._window(900)
        counter = _HideCounter()
        widgets = {}
        for name in ITEM_NAMES:
            if name not in win._tb_actions:
                continue
            widget = win.toolbar.widgetForAction(win._tb_actions[name])
            if widget is None:
                continue
            widgets[name] = widget
            counter.watch(name, widget)
        violations = []
        widths = list(range(900, 2001, 20)) + list(range(2000, 899, -20))
        for width in widths:
            counter.counts = {}
            win.resize(width, 820)
            self.app.processEvents()
            QTest.qWait(20)
            for name, widget in widgets.items():
                if widget.isVisible() and counter.counts.get(name):
                    violations.append((width, name, counter.counts[name]))
        self.assertEqual(violations, [], "宽度扫描中出现了瞬时隐藏（闪烁）")


class TestKeyboard(Base):
    def test_split_buttons_and_overflow_are_focusable(self):
        win = self._window(900)
        win._update_overflow()          # 钉住布局，别让 Qt 的瞬时隐藏影响焦点链
        QTest.qWait(20)
        order = win._focus_order()
        for widget in (win.btn_start, win.btn_stop):
            self.assertIn(widget, order, "分裂按钮整体要进 Tab 链")
            self.assertEqual(widget.focusPolicy(), Qt.TabFocus)
        if win.btn_overflow.isVisible():
            self.assertIn(win.btn_overflow, order)


if __name__ == "__main__":
    unittest.main()
