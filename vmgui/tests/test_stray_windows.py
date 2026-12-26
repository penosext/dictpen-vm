"""U4e A3：无名顶层窗口防护与控件泄漏。

背景（A1 复现）：`_render_status` 每次刷新都 `StatusBadge(item.text, item.state)`
新建一个徽标，而 `StatusBadge.__init__` 里的 `set_text()` 会 `setVisible(True)` ——
无父的 QWidget 一旦 show 就是顶层窗口，于是工具条上闪一个 96×12 的无标题小窗口
（真实平台带标题栏约 180×28）。1000 次刷新实测：strays=1750、控件 215→5469。
"""
from __future__ import annotations

import os
import random
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from vmgui.backends.base import Frame  # noqa: E402
from vmgui.console import harness as H  # noqa: E402
from vmgui.console import window as W  # noqa: E402
from vmgui.core import probe as P  # noqa: E402
from vmgui.core import rules as R  # noqa: E402
from vmgui.tests.tiers import slow  # noqa: E402
from vmgui.tests.window_base import WindowTestBase  # noqa: E402

FRAME = Frame(pixels=bytes((40, 60, 90)) * (960 * 480), width=960, height=480,
              stride=960 * 3, fmt="rgb888")


def _drive(win, rng, times):
    """在 ok / warn / bad / unknown / 无数据 与 900–2000 宽之间来回刷。"""
    views = [R.VIEW_NONE, R.VIEW_NONE, R.VIEW_VM_DOWN, R.VIEW_BOOTING,
             R.VIEW_QMP_BUSY]
    values = [
        {"holder": "1:x", "state": "20%", "core": "5", "uptime": "100",
         "apps": "22"},                                   # 全 ok
        {"holder": "", "state": "97%", "core": "626", "uptime": "100",
         "apps": "22"},                                   # touch 关 + 盘满 + core
        {"state": "-", "core": "-", "uptime": "100"},     # 缺项 → unknown
        {},
    ]
    for i in range(times):
        win._probe = P.Probe(values=dict(values[rng.randrange(len(values))]),
                             channel="ssh")
        view = views[i % len(views)]
        if i % 3 == 0:
            win.canvas.set_frame(FRAME)
        dec = R.Decision(view=view)
        win._decision = dec
        win.resize(rng.randint(900, 2000), win.height())
        win._render_status(dec)
        win._update_status_collapse()


class TestStrayWindows(WindowTestBase):
    def test_badge_without_parent_never_shows(self):
        """A3 兜底：即便有人不带父建徽标，set_text 也不许把它变成顶层窗口。"""
        badge = W.StatusBadge("诊断")
        self.assertTrue(badge.isWindow())
        self.assertFalse(badge.isVisible(), "无父徽标被 show 了")
        self.assertEqual(self.guard.violations, [], self.guard.report())
        badge.deleteLater()

    @slow("驱动 1030 次状态刷新并清 DeferredDelete（约 9 s）")
    def test_1000_refreshes_emit_no_top_level_window(self):
        win = self.make_window(running=True, resize=False)
        win.resize(1280, 820)
        win.show()
        QApplication.processEvents()
        # 先热一轮：徽标池按"最多同时几只"一次性长到位，之后 1000 次刷新应零增长。
        _drive(win, random.Random(7), 30)
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        QApplication.processEvents()
        before = len(QApplication.allWidgets())
        _drive(win, random.Random(20261212), 1000)
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        QApplication.processEvents()
        after = len(QApplication.allWidgets())

        self.assertEqual(self.guard.violations, [], self.guard.report())
        self.assertLessEqual(after - before, 20,
                             f"控件泄漏：{before} → {after}")
        orphans = [f"{type(w).__name__}#{w.objectName()}"
                   for w in QApplication.allWidgets()
                   if w.parentWidget() is None and not w.isWindow()
                   and isinstance(w, QWidget)]
        self.assertEqual(orphans, [], f"无父且非窗口的控件残留：{orphans}")

    def test_badges_are_reused_not_rebuilt(self):
        win = self.make_window(running=True, resize=False)
        win.show()
        QApplication.processEvents()
        warned = {"holder": "", "state": "97%", "core": "626", "uptime": "100",
                  "apps": "22"}
        win._probe = P.Probe(values=dict(warned), channel="ssh")
        win._render_status(R.Decision(view=R.VIEW_NONE))
        first = list(win._warn_badges)
        self.assertTrue(first)
        for _ in range(50):
            win._render_status(R.Decision(view=R.VIEW_NONE))
        again = list(win._warn_badges)
        self.assertEqual([id(b) for b in first], [id(b) for b in again],
                         "同一批警告徽标被重建了")
        probed = P.Probe(values={"holder": "1:x", "state": "20%", "core": "5",
                                 "uptime": "100", "apps": "22"}, channel="ssh")
        win._probe = probed
        win._render_status(R.Decision(view=R.VIEW_NONE))
        self.assertEqual([b.text.text() for b in win._status_badges],
                         ["诊断"])
        self.assertEqual(win._warn_badges, [])


if __name__ == "__main__":
    unittest.main()
