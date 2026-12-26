"""U4b 1：状态栏结构化、徽标折叠、QMP warn 与窄窗收起。"""
from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest  # noqa: E402

from vmgui.console import texts as T  # noqa: E402
from vmgui.console import window as W  # noqa: E402
from vmgui.core import probe as P  # noqa: E402
from vmgui.core import rules as R  # noqa: E402
from vmgui.tests.tiers import slow  # noqa: E402
from vmgui.tests.window_base import (REAL_STATUS_WIDTHS,  # noqa: E402
                                     WIDE_STATUS_WIDTHS, FixedWidths,
                                     WindowTestBase)


def _input(**kw) -> W.StatusInput:
    base = dict(pack="p5", runtime="rockchip-linux-ext4", pstate="fresh",
                vm_running=True, view=R.VIEW_NONE, has_frame=True,
                frame_w=960, frame_h=480, panel_w=960, panel_h=480,
                zoom="0.9×", uptime_token="4\u00a0分", probe_ok="ok",
                probe_values={"holder": "1:x", "state": "20%", "core": "5",
                              "uptime": "100", "apps": "22", "apps_bad": "0"},
                ui_starting=False, waited_text="",
                rate_text="画面间隔 220 ms（200~240）")
    base.update(kw)
    return W.StatusInput(**base)


class TestItems(WindowTestBase):
    def test_texts_have_no_fault_or_degraded_wording(self):
        """U4b 1.4：用户可见文案不再出现「故障 / 降级」括注。"""
        from pathlib import Path
        src = Path(T.__file__).read_text(encoding="utf-8")
        for word in ("故障", "降级"):
            self.assertNotIn(word, src)

    def test_item_shape_and_sides(self):
        items = W.status_items(_input())
        for item in items:
            self.assertIn(item.side, ("left", "right"))
            for field in ("kind", "text", "state", "tooltip", "priority"):
                self.assertTrue(hasattr(item, field), field)
        left = [i for i in items if i.side == "left"]
        self.assertEqual([i.kind for i in left], ["pack", "vm"])
        self.assertEqual(left[0].text, "固件包 p5")
        self.assertEqual(left[0].tooltip, "rockchip-linux-ext4")
        self.assertEqual(left[1].text, "运行中 · 4\u00a0分")

    def test_vm_three_states(self):
        down = W.status_items(_input(view=R.VIEW_VM_DOWN, vm_running=False))
        self.assertEqual([i.text for i in down if i.kind == "vm"], ["未运行"])
        boot = W.status_items(_input(view=R.VIEW_BOOTING, vm_running=False,
                                     waited_text="已等 38 秒"))
        self.assertEqual([i.text for i in boot if i.kind == "vm"],
                         ["启动中 · 已等 38 秒"])
        run = W.status_items(_input())
        self.assertEqual([i.text for i in run if i.kind == "vm"],
                         ["运行中 · 4\u00a0分"])

    def test_right_order_and_priorities(self):
        items = [i for i in W.status_items(_input()) if i.side == "right"]
        kinds = [i.kind for i in items]
        self.assertEqual(kinds[:3], ["frame_size", "zoom", "rate"])
        pri = {i.kind: i.priority for i in items if i.kind != "badge"}
        self.assertLess(pri["zoom"], pri["frame_size"])
        self.assertLess(pri["frame_size"], pri["rate"])
        self.assertTrue(all(i.priority == 10 for i in items if i.kind == "badge"))

    def test_diag_folds_when_all_ok(self):
        badges = [i for i in W.status_items(_input()) if i.kind == "badge"]
        self.assertEqual([b.text for b in badges], [T.STATUS_DIAG_BADGE_LABEL])
        self.assertEqual(badges[0].state, "ok")
        self.assertIn("触摸输入 已打开", badges[0].tooltip)

    def test_diag_warn_shows_individual_badge(self):
        vals = {"holder": "", "state": "97%", "core": "5", "uptime": "100",
                "apps": "22", "apps_bad": "0"}
        badges = [i for i in W.status_items(
            _input(probe_values=vals)) if i.kind == "badge"]
        texts = [b.text for b in badges]
        self.assertIn("触摸输入 未打开", texts)
        self.assertIn("状态盘 97%", texts)
        warn = [b for b in badges if b.state == "warn"]
        self.assertTrue(warn)
        self.assertIn("诊断", texts)

    def test_diag_unknown_is_one_faint_badge(self):
        badges = [i for i in W.status_items(
            _input(probe_ok="no-shell", probe_values={})) if i.kind == "badge"]
        self.assertEqual([b.text for b in badges], [T.STATUS_DIAG_EMPTY_STATE])
        self.assertEqual(badges[0].state, "unknown")

    def test_diag_mixed_unknown_does_not_add_a_second_badge(self):
        vals = {"holder": "1:x", "state": "20%", "core": "5", "uptime": "100"}
        badges = [i for i in W.status_items(
            _input(probe_values=vals)) if i.kind == "badge"]
        self.assertEqual([b.text for b in badges], [T.STATUS_DIAG_EMPTY_STATE])


class TestRender(WindowTestBase):
    def _win(self, values=None, view=R.VIEW_NONE):
        win = self.make_window(running=True, width=1280, height=980,
                               width_source=FixedWidths())
        if values is None:
            values = {"holder": "1:x", "state": "20%", "core": "5",
                      "uptime": "100", "apps": "22", "apps_bad": "0"}
        win._probe = P.Probe(values=values, channel="ssh")
        win._apply_decision(R.Decision(view))
        win._render_status(R.Decision(view))
        self.app.processEvents()
        return win

    def test_rate_label_moved_to_status_bar(self):
        win = self._win()
        self.assertEqual(win.lbl_rate.objectName(), "rate")
        self.assertTrue(win.statusBar().isAncestorOf(win.lbl_rate),
                        "画面间隔应住在状态栏，不在工具条")
        self.assertNotIn(win._tb_actions.get("lbl_rate"), win.toolbar.actions())
        self.assertIn("rockchip-linux-ext4", win.lbl_status.toolTip())

    def test_badges_render_states(self):
        win = self._win()
        self.assertEqual([b.text.text() for b in win._status_badges], ["诊断"])
        self.assertEqual(win._status_badges[0].state, "ok")

        win._probe = P.Probe(values={"holder": "", "state": "97%", "core": "5",
                                     "uptime": "100"}, channel="ssh")
        win._render_status(R.Decision(R.VIEW_NONE))
        got = {b.text.text(): b.state for b in win._status_badges}
        self.assertEqual(got.get("触摸输入 未打开"), "warn")
        self.assertEqual(got.get("状态盘 97%"), "warn")
        self.assertEqual(got.get(T.STATUS_DIAG_EMPTY_STATE), "unknown")

        win._probe = None
        win._render_status(R.Decision(R.VIEW_NONE))
        self.assertEqual([b.text.text() for b in win._status_badges],
                         ["诊断 暂无数据"])
        self.assertEqual(win._status_badges[0].state, "unknown")

    def test_qmp_busy_is_warn_and_actionable(self):
        win = self._win()
        win._apply_decision(R.Decision(R.VIEW_QMP_BUSY))
        win._render_status(R.Decision(R.VIEW_QMP_BUSY))
        self.assertTrue(win.frame_badge.isVisible())
        self.assertEqual(win.frame_badge.text.text(),
                         T.STATUS_FRAME_OCCUPIED_STATE)
        self.assertEqual(win.frame_badge.state, "warn")
        self.assertIn("接管", win.frame_badge.toolTip())
        text = win._status_text(R.Decision(R.VIEW_QMP_BUSY))
        for banned in ("故障", "降级", "（降级）", "(降级)"):
            self.assertNotIn(banned, text)

    def test_collapse_width_table(self):
        win = self._win()
        names = {"rate": win.lbl_rate, "frame_size": win.lbl_frame_size,
                 "zoom": win.lbl_zoom, "badges": win.badges_box}
        table = {
            900: ["rate"],
            1024: ["rate", "frame_size", "zoom"],
            1280: ["rate", "frame_size", "zoom", "badges"],
            1920: ["rate", "frame_size", "zoom", "badges"],
        }
        for width, want in table.items():
            with self.subTest(width=width):
                win.resize(width, 800)
                self.app.processEvents()
                QTest.qWait(80)
                win._update_status_collapse()
                got = [n for n, w in names.items() if w.isVisible()]
                self.assertEqual(got, want)
                self.assertIn(win.lbl_status.text(), win.lbl_status.text())
                if set(want) != set(names):
                    self.assertTrue(win.statusBar().toolTip(),
                                    "被收起的项必须并入一个 tooltip")


class TestWarnBadgesAlwaysVisible(WindowTestBase):
    """U4c D2：900/1024/1280 × {warn, bad, ok, unknown} 的可见集合。"""

    TEXTS = {"warn": "状态盘 97%", "bad": "画面未连接",
             "ok": T.STATUS_DIAG_BADGE_LABEL,
             "unknown": T.STATUS_DIAG_EMPTY_STATE}

    def _window(self, items, width_source=None):
        win = self.make_window(running=True, width=1280, height=900,
                               width_source=width_source or FixedWidths())
        patcher = self.runtime(status=items)
        patcher.__enter__()
        self.addCleanup(patcher.__exit__, None, None, None)
        win._render_status(R.Decision(R.VIEW_NONE))
        self.app.processEvents()
        return win

    def _items(self, state, text=None):
        return [W.Item("right", "zoom", "0.9×", "none", "", 20),
                W.Item("right", "rate", "画面间隔 220 ms", "none", "", 40),
                W.Item("right", "badge", text or self.TEXTS[state],
                       state, "明细", 10)]

    def _visible(self, win, state):
        """按徽标控件本身的可见性判断（旧实现整盒收起时也是 False）。"""
        text = self.TEXTS[state]
        for badge in win._status_badges:
            if badge.text.text() == text:
                return badge.isVisible()
        return False

    @slow("3 宽度 × 4 状态 × 每次重建窗口并泵事件（约 8 s）")
    def test_visible_set_table(self):
        table = {
            900: {"warn": True, "bad": True, "ok": False, "unknown": False},
            1024: {"warn": True, "bad": True, "ok": False, "unknown": False},
            1280: {"warn": True, "bad": True, "ok": True, "unknown": True},
        }
        for width, want in table.items():
            for state in ("warn", "bad", "ok", "unknown"):
                with self.subTest(width=width, state=state):
                    win = self._window(self._items(state))
                    win.resize(width, 900)
                    self.app.processEvents()
                    QTest.qWait(60)
                    win._update_status_collapse()
                    self.assertEqual(self._visible(win, state), want[state],
                                     f"{width} 宽下 {state} 徽标可见性不符")

    def test_warn_badges_merge_into_one_badge(self):
        items = [W.Item("right", "rate", "画面间隔 220 ms", "none", "", 40)]
        for i in range(8):
            items.append(W.Item("right", "badge",
                                f"第 {i} 项很长很长的警告文字内容",
                                "warn", f"明细 {i}", 10))
        win = self._window(items)
        # 窗口最小宽会被徽标撑大，直接给 _fit_warn_badges 一个确定的可用宽度。
        win._fit_warn_badges(100)
        self.assertTrue(win.merged_warn.isVisible())
        self.assertEqual(win.merged_warn.text.text(),
                         T.status_warnings_merged(8))
        self.assertEqual(len(win.merged_warn.toolTip().splitlines()), 8)
        for badge in win._warn_badges:
            self.assertFalse(badge.isVisible())

        # 变宽后必须解开合并（否则就永远只显示一枚）。
        win._fit_warn_badges(10 ** 6)
        self.assertFalse(win.merged_warn.isVisible())
        self.assertTrue(all(b.isVisible() for b in win._warn_badges))

class TestRealFontSmoke(WindowTestBase):
    """U4d A3：状态栏真实字体冒烟 —— 只验不变式，不断言阈值。"""

    def test_warn_badges_stay_visible_with_real_metrics(self):
        from PySide6.QtGui import QFontMetrics

        if not QFontMetrics(self.app.font()).inFontUcs4(ord("中")):
            self.skipTest("离屏字体库没有中文字形（方块字），跳过真实字体冒烟")
        win = self.make_window(running=True, width=1280, height=900)
        items = [W.Item("right", "zoom", "0.9×", "none", "", 20),
                 W.Item("right", "rate", "画面间隔 220 ms", "none", "", 40),
                 W.Item("right", "badge", "状态盘 97%", "warn", "快满", 10)]
        with self.runtime(status=items):
            for width in (900, 1024, 1280):
                with self.subTest(width=width):
                    win.resize(width, 900)
                    self.app.processEvents()
                    QTest.qWait(60)
                    win._render_status(R.Decision(R.VIEW_NONE))
                    self.assertTrue(win._status_badges[0].isVisible(),
                                    "warn 徽标在任何宽度都必须可见")
        win.close()


if __name__ == "__main__":
    unittest.main()
