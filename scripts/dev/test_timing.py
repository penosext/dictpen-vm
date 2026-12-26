#!/usr/bin/env python3
"""按用例计时跑全量单测（T4 A1）。

输出：每个用例的 (模块, 类, 方法, 秒) → JSON；按耗时降序的表；可选 --repeat N
取每个用例的中位数（跑 N 遍，用例集合取交集，缺的按 N 计为缺失并在表里标注）。

用法（在工作树根目录）：
    python scripts/dev/test_timing.py
    python scripts/dev/test_timing.py --repeat 3 --json timing.json --top 40
"""
from __future__ import annotations

import argparse
import io
import json
import os
import statistics
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TESTS_DIR = os.path.join(ROOT, "vmgui", "tests")


def case_key(test):
    """(模块, 类, 方法) —— 不是 TestCase（如 setUpClass 失败的 holder）返回 None。"""
    cls = type(test)
    method = getattr(test, "_testMethodName", None)
    if method is None:
        return None
    return (cls.__module__, cls.__name__, method)


class TimingResult(unittest.TextTestResult):
    """记录每个用例的耗时；不打印点号（调用方把 stream 抓走）。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.records = []

    def startTest(self, test):                     # noqa: N802
        self._t0 = time.perf_counter()
        super().startTest(test)

    def stopTest(self, test):                      # noqa: N802
        dt = time.perf_counter() - getattr(self, "_t0", time.perf_counter())
        super().stopTest(test)
        key = case_key(test)
        if key is not None:
            self.records.append((key, dt))


def discover_suite(pattern=None):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    suite = unittest.TestLoader().discover(TESTS_DIR, top_level_dir=ROOT)
    if pattern:
        suite = filter_suite(suite, lambda cid: pattern in cid)
    return suite


def filter_suite(suite, predicate):
    """按谓词保留用例（谓词吃 id 字符串）；递归进 TestSuite。"""
    out = unittest.TestSuite()
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            sub = filter_suite(item, predicate)
            if sub.countTestCases():
                out.addTest(sub)
        elif predicate(item.id()):
            out.addTest(item)
    return out


def run_once(pattern=None):
    suite = discover_suite(pattern)
    stream = io.StringIO()
    runner = unittest.TextTestRunner(stream=stream, verbosity=0,
                                     resultclass=TimingResult)
    t0 = time.perf_counter()
    result = runner.run(suite)
    total = time.perf_counter() - t0
    result.output = stream.getvalue()
    return result, total


def median_per_case(runs):
    """[(key, 秒)] 列表 → {key: 中位数}；只保留出现在全部 run 里的用例。"""
    acc = {}
    n = len(runs)
    for records in runs:
        for key, dt in records:
            acc.setdefault(key, []).append(dt)
    return {k: statistics.median(v) for k, v in acc.items() if len(v) == n}


def module_totals(per_case):
    out = {}
    for (module, _cls, _method), dt in per_case.items():
        out[module] = out.get(module, 0.0) + dt
    return dict(sorted(out.items(), key=lambda kv: kv[1], reverse=True))


def print_table(per_case, total, top=40):
    rows = sorted(per_case.items(), key=lambda kv: kv[1], reverse=True)
    print(f"\n按用例耗时降序（前 {min(top, len(rows))} 条）：")
    print(f"{'#':>3}  {'秒':>7}  {'累计%':>6}  {'占比%':>6}  用例")
    acc = 0.0
    for i, (key, dt) in enumerate(rows[:top], 1):
        acc += dt
        module, cls, method = key
        print(f"{i:>3}  {dt:>7.2f}  {acc / total * 100 if total else 0:>5.1f}%  "
              f"{dt / total * 100 if total else 0:>5.1f}%  "
              f"{module}.{cls}.{method}")
    print("\n累计占比：")
    for n in (10, 20, 40, 80, 160):
        if n > len(rows):
            continue
        share = sum(dt for _k, dt in rows[:n]) / total * 100 if total else 0
        print(f"  前 {n:>3} 个用例 = {share:>5.1f}% 的总耗时")
    print(f"\n用例数 {len(rows)}，合计（中位数相加）{total:.1f} s")
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repeat", type=int, default=1, help="跑 N 遍取每个用例的中位数")
    ap.add_argument("--json", metavar="PATH", help="把每个用例的耗时写成 JSON")
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--pattern", help="只跑 id 含该子串的用例")
    ap.add_argument("--quiet", action="store_true", help="不打印每遍的点号输出")
    args = ap.parse_args(argv)

    runs, totals, failures = [], [], 0
    for i in range(max(1, args.repeat)):
        result, total = run_once(args.pattern)
        runs.append(result.records)
        totals.append(total)
        failures += (len(result.failures) + len(result.errors)
                     + len(result.unexpectedSuccesses))
        print(f"第 {i + 1}/{args.repeat} 遍：{result.testsRun} 条，"
              f"{total:.1f} s，失败/错误 {len(result.failures)}/"
              f"{len(result.errors)}，跳过 {len(result.skipped)}", flush=True)
        if not args.quiet and (result.failures or result.errors):
            print(result.output)

    per_case = median_per_case(runs)
    wall = statistics.median(totals)
    print(f"\n总耗时：中位数 {wall:.1f} s（各遍 {', '.join(f'{t:.1f}' for t in totals)}）")
    mods = module_totals(per_case)
    print("\n每模块耗时占比：")
    print(f"{'模块':<44} {'秒':>8} {'占比':>7}")
    for module, dt in mods.items():
        print(f"{module:<44} {dt:>8.1f} {dt / wall * 100 if wall else 0:>6.1f}%")
    print_table(per_case, wall, args.top)

    if args.json:
        payload = {
            "totals": totals,
            "wall_median": wall,
            "repeat": args.repeat,
            "cases": [{"module": k[0], "class": k[1], "method": k[2],
                       "seconds": round(dt, 4)}
                      for k, dt in sorted(per_case.items(),
                                          key=lambda kv: kv[1], reverse=True)],
        }
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
        print(f"\nJSON 已写入 {args.json}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
