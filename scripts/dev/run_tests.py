#!/usr/bin/env python3
"""按档位跑测试（T4 B2）。

    python scripts/dev/run_tests.py                 # --fast（默认）：跳过 slow
    python scripts/dev/run_tests.py --full          # 全跑（与 discover 相同的用例集）
    python scripts/dev/run_tests.py --only test_terminal_panel
    python scripts/dev/run_tests.py --durations 30
    python scripts/dev/run_tests.py --list-slow     # 列出 slow 用例与理由
    python scripts/dev/run_tests.py --check-tags    # 守护：未标 slow 却 >5 s 判失败

`python -m unittest discover -s vmgui/tests -t .` 的行为不变：仍然跑全部。
退出码与 unittest 一致（0 成功，1 失败/错误）。
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TESTS_DIR = os.path.join(ROOT, "vmgui", "tests")
DEV_DIR = os.path.join(ROOT, "scripts", "dev")
for _p in (ROOT, DEV_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from test_timing import TimingResult, discover_suite  # noqa: E402

from vmgui.tests import tiers  # noqa: E402

SLOW = tiers.TIER_SLOW
FAST = tiers.TIER_FAST
# C1 守护阈值：未标 slow 但超过这么多秒 → 失败；标了 slow 却低于下限 → 警告
CHECK_UNMARKED_LIMIT = 5.0
CHECK_MARKED_FLOOR = 1.0


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def select(suite, fast=True, only=None):
    """保留嵌套结构（类级 setUpClass 靠它），只按档位与子串过滤用例。"""
    out = unittest.TestSuite()
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            sub = select(item, fast=fast, only=only)
            if sub.countTestCases():
                out.addTest(sub)
            continue
        if only and only not in item.id():
            continue
        if fast and tiers.tier_of(item) == SLOW:
            continue
        out.addTest(item)
    return out


def tier_map(suite):
    """{用例 id: (档位, 理由)} —— 从发现结果里读标记，不执行用例。"""
    return {t.id(): (tiers.tier_of(t), tiers.slow_reason_of(t))
            for t in flatten(suite)}


def slow_cases():
    return sorted((cid, info[1]) for cid, info in tier_map(discover_suite()).items()
                  if info[0] == SLOW)


def _run(suite):
    stream = open(os.devnull, "w", encoding="utf-8")
    runner = unittest.TextTestRunner(stream=stream, verbosity=0,
                                     resultclass=TimingResult)
    t0 = time.perf_counter()
    result = runner.run(suite)
    stream.close()
    return result, time.perf_counter() - t0


def _print_problems(result):
    for test, tb in result.failures + result.errors:
        print(f"\nFAIL/ERROR: {test.id()}\n{tb}")


def _print_durations(records, top):
    rows = sorted(records, key=lambda kv: kv[1], reverse=True)[:max(0, top)]
    if not rows:
        return
    print(f"\n最慢的 {len(rows)} 条：")
    for key, dt in rows:
        print(f"  {dt:7.2f}s  {key[0].split('.')[-1]}.{key[1]}.{key[2]}")


def check_tags(records, marks):
    """C1：返回 (未标且过慢, 标了却过快)。"""
    unmarked, marked = [], []
    for key, dt in records:
        cid = ".".join(key)
        tier = marks.get(cid, (FAST, ""))[0]
        if tier != SLOW and dt > CHECK_UNMARKED_LIMIT:
            unmarked.append((cid, dt))
        elif tier == SLOW and dt < CHECK_MARKED_FLOOR:
            marked.append((cid, dt))
    return sorted(unmarked, key=lambda kv: kv[1], reverse=True), marked


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--fast", action="store_true",
                      help="跳过 slow（默认）")
    mode.add_argument("--full", action="store_true", help="全跑")
    mode.add_argument("--check-tags", action="store_true",
                      help="跑全量并检查 slow 标记是否与耗时相符")
    ap.add_argument("--only", metavar="PATTERN", help="只跑 id 含该子串的用例")
    ap.add_argument("--durations", type=int, default=15, metavar="N",
                    help="打印最慢的 N 条（默认 15，0 关闭）")
    ap.add_argument("--list-slow", action="store_true",
                    help="列出 slow 用例与理由后退出")
    args = ap.parse_args(argv)

    if args.list_slow:
        rows = slow_cases()
        print(f"slow 用例 {len(rows)} 条：")
        for cid, reason in rows:
            print(f"  {cid}\n      —— {reason}")
        return 0

    full = args.full or args.check_tags
    suite = discover_suite()
    marks = tier_map(suite)
    target = select(suite, fast=not full, only=args.only)
    count = target.countTestCases()
    if count == 0:
        print("没有选中任何用例（检查 --only 或标记）")
        return 1

    result, dt = _run(target)
    _print_problems(result)
    _print_durations(result.records, args.durations)

    label = "全量" if full else "快速"
    failed = len(result.failures) + len(result.errors)
    case_time = sum(dt for _key, dt in result.records)
    print(f"\n模式={label}  用例={result.testsRun}  跳过={len(result.skipped)}  "
          f"失败={failed}  耗时={dt:.1f}s（用例合计 {case_time:.1f}s，"
          f"其余为导入/发现/类夹具）")
    rc = 0 if result.wasSuccessful() else 1

    if args.check_tags:
        unmarked, marked = check_tags(result.records, marks)
        if marked:
            print(f"\n警告：{len(marked)} 条标了 slow 但实际 <{CHECK_MARKED_FLOOR:g}s"
                  "（可以撤掉标记或说明原因）：")
            for cid, t in marked:
                print(f"  {t:6.2f}s  {cid}")
        if unmarked:
            print(f"\n失败：{len(unmarked)} 条未标 slow 却 >{CHECK_UNMARKED_LIMIT:g}s：")
            for cid, t in unmarked:
                print(f"  {t:6.2f}s  {cid}")
            print("处理：给它加 @slow(\"理由\")，或把这条用例拆小。")
            rc = 1
        elif not marked:
            print("\n标签检查通过：没有未标却过慢的用例。")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
