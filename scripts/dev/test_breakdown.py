#!/usr/bin/env python3
"""把一次测试运行的时间拆开（T4.1 第 1 步）。

四类：
  * 用例时间（unittest 的 startTest→stopTest，**含** setUp / tearDown）；
  * setUpModule / tearDownModule（模块夹具，同时包含"切模块"时的 import 抖动）；
  * setUpClass / tearDownClass（类夹具）；
  * 相邻用例之间的空隙（含 gc；gc 单独计一份作为参考）。

口径：用 perf_counter 记录每个事件的 (start, stop)，空隙 = 前一个事件结束到下一个事件开始，
首尾也算。因此「四项之和 == 墙钟」是构造出来的恒等式；脚本会把差额打出来，要求 ≤5%。

    python scripts/dev/test_breakdown.py --fast
    python scripts/dev/test_breakdown.py --fast --warm      # 先统一预热，预热时间单独记
"""
from __future__ import annotations

import argparse
import gc
import os
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEV_DIR = os.path.join(ROOT, "scripts", "dev")
for _p in (ROOT, DEV_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from test_timing import discover_suite, warmup  # noqa: E402

import run_tests  # noqa: E402

EVENTS = []
GC = {"time": 0.0, "count": 0, "_t0": None}


def _gc_callback(phase, info):
    if phase == "start":
        GC["_t0"] = time.perf_counter()
    elif GC["_t0"] is not None:
        GC["time"] += time.perf_counter() - GC["_t0"]
        GC["count"] += 1
        GC["_t0"] = None


class TimelineResult(unittest.TextTestResult):
    def startTest(self, test):                     # noqa: N802
        self._t0 = time.perf_counter()
        super().startTest(test)

    def stopTest(self, test):                      # noqa: N802
        t1 = time.perf_counter()
        super().stopTest(test)
        EVENTS.append(("case", test.id(), self._t0, t1))


def _install_probes():
    """给 TestSuite 的三个夹具钩子套计时（只在**真的换模块/类**时产生可见耗时）。"""
    Suite = unittest.suite.TestSuite

    def wrap(orig, kind):
        def wrapper(self, test, result, *args, **kwargs):
            t0 = time.perf_counter()
            try:
                return orig(self, test, result, *args, **kwargs)
            finally:
                EVENTS.append((kind, type(test).__name__, t0, time.perf_counter()))
        return wrapper

    Suite._handleModuleFixture = wrap(Suite._handleModuleFixture, "module")
    Suite._handleClassSetUp = wrap(Suite._handleClassSetUp, "class-setup")
    Suite._tearDownPreviousClass = wrap(Suite._tearDownPreviousClass, "class-teardown")


def analyse(wall_start, wall_end):
    rows = sorted(EVENTS, key=lambda e: (e[2], e[3]))
    sums = {"case": 0.0, "module": 0.0, "class-setup": 0.0, "class-teardown": 0.0}
    gaps, gap_detail = 0.0, []
    prev_end = wall_start
    for kind, label, start, stop in rows:
        if start > prev_end:
            g = start - prev_end
            gaps += g
            gap_detail.append((g, label))
        sums[kind] += max(0.0, stop - start)
        prev_end = max(prev_end, stop)
    if wall_end > prev_end:
        gaps += wall_end - prev_end
        gap_detail.append((wall_end - prev_end, "<尾>"))
    total = wall_end - wall_start
    accounted = sum(sums.values()) + gaps
    return sums, gaps, gap_detail, total, accounted


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--fast", action="store_true", help="快速集（默认）")
    mode.add_argument("--full", action="store_true", help="全量")
    ap.add_argument("--warm", action="store_true", help="先统一预热（时间单独记）")
    ap.add_argument("--top-gaps", type=int, default=5)
    args = ap.parse_args(argv)

    warm_s = 0.0
    if args.warm:
        warm_s = warmup()
        print(f"预热：{warm_s:.1f} s（不计入下面的表）", flush=True)

    suite = run_tests.discover_suite()
    target = run_tests.select(suite, fast=not args.full)

    _install_probes()
    gc.callbacks.append(_gc_callback)
    EVENTS.clear()
    stream = open(os.devnull, "w", encoding="utf-8")
    runner = unittest.TextTestRunner(stream=stream, verbosity=0,
                                     resultclass=TimelineResult)
    wall_start = time.perf_counter()
    result = runner.run(target)
    wall_end = time.perf_counter()
    stream.close()
    gc.callbacks.remove(_gc_callback)

    sums, gaps, gap_detail, total, accounted = analyse(wall_start, wall_end)
    label = "全量" if args.full else "快速"
    print(f"\n运行：{result.testsRun} 条，墙钟 {total:.1f} s（{label}）\n")
    print(f"{'项':<28}{'秒':>10}{'占比':>9}")
    print(f"{'用例（含 setUp/tearDown）':<28}{sums['case']:>10.1f}{sums['case']/total*100:>8.1f}%")
    print(f"{'setUpModule/tearDownModule':<28}{sums['module']:>10.1f}{sums['module']/total*100:>8.1f}%")
    print(f"{'setUpClass':<28}{sums['class-setup']:>10.1f}{sums['class-setup']/total*100:>8.1f}%")
    print(f"{'tearDownClass':<28}{sums['class-teardown']:>10.1f}{sums['class-teardown']/total*100:>8.1f}%")
    print(f"{'相邻用例空隙（含 gc）':<28}{gaps:>10.1f}{gaps/total*100:>8.1f}%")
    print(f"{'  └ 其中 gc':<28}{GC['time']:>10.1f}"
          f"{GC['time']/total*100:>8.1f}%   （{GC['count']} 次回收）")
    print(f"{'四项之和':<28}{accounted:>10.1f}{accounted/total*100:>8.1f}%")
    print(f"{'差额（记账 vs 墙钟）':<28}{accounted - total:>10.2f}"
          f"   {abs(accounted - total)/total*100:.2f}%")
    ok = abs(accounted - total) / total <= 0.05
    print(f"判定：{'≤5% 通过' if ok else '>5% 不通过'}"
          + (f"；预热 {warm_s:.1f} s 另计" if args.warm else ""))

    if args.top_gaps and gap_detail:
        print(f"\n最长的 {min(args.top_gaps, len(gap_detail))} 段空隙：")
        for g, label_ in sorted(gap_detail, reverse=True)[:args.top_gaps]:
            print(f"  {g:7.3f}s  下一个事件是 {label_}")
    return 0 if (ok and result.wasSuccessful()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
