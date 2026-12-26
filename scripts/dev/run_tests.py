#!/usr/bin/env python3
"""按档位跑测试（T4 B2 / T4.1 并行）。

    python scripts/dev/run_tests.py                 # --fast（默认）：跳过 slow
    python scripts/dev/run_tests.py --full          # 全跑（与 discover 相同的用例集）
    python scripts/dev/run_tests.py --only test_terminal_panel
    python scripts/dev/run_tests.py --durations 30
    python scripts/dev/run_tests.py --list-slow     # 列出 slow 用例与理由
    python scripts/dev/run_tests.py --check-tags    # 守护：未标 slow 却 >5 s 判失败
    python scripts/dev/run_tests.py --fast --jobs 4 # 按模块分进程并行（默认 1 = 串行）

`python -m unittest discover -s vmgui/tests -t .` 的行为不变：仍然跑全部。
退出码与 unittest 一致（0 成功，1 失败/错误；子进程崩溃或超时也算失败）。
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TESTS_DIR = os.path.join(ROOT, "vmgui", "tests")
DEV_DIR = os.path.join(ROOT, "scripts", "dev")
for _p in (ROOT, DEV_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from test_timing import TimingResult, discover_suite, warmup  # noqa: E402

from vmgui.tests import tiers  # noqa: E402

SLOW = tiers.TIER_SLOW
FAST = tiers.TIER_FAST
# C1 守护阈值：未标 slow 但超过这么多秒 → 失败；标了 slow 却低于下限 → 警告
CHECK_UNMARKED_LIMIT = 5.0
CHECK_MARKED_FLOOR = 1.0
# 子进程模式的单模块超时（merge_helper 这类真 git 模块约 36 s）
CHILD_TIMEOUT = 600.0

# T4.1 并行审计：这些模块里有**墙钟阈值**断言，CPU 争抢下会误报，必须串行跑。
SERIAL_MODULES = {
    "vmgui.tests.test_terminal_panel":
        "断言 _begin_connect 在 GUI 线程 <50 ms（并行争抢会误报）",
    "vmgui.tests.test_term_session":
        "断言写入/等待 <10 ms、<50 ms（并行争抢会误报）",
    "vmgui.tests.test_own_vm":
        "断言 vm_running 中位 <5 ms（并行争抢会误报）",
}


class StatusResult(TimingResult):
    """T4.1：给每条用例记 pass/fail/error/skip，供并行子进程回传。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.status = {}

    def addSuccess(self, test):                    # noqa: N802
        super().addSuccess(test)
        self.status[test.id()] = "pass"

    def addFailure(self, test, err):               # noqa: N802
        super().addFailure(test, err)
        self.status[test.id()] = "fail"

    def addError(self, test, err):                 # noqa: N802
        super().addError(test, err)
        self.status[test.id()] = "error"

    def addSkip(self, test, reason):               # noqa: N802
        super().addSkip(test, reason)
        self.status[test.id()] = "skip"

    def addExpectedFailure(self, test, err):       # noqa: N802
        super().addExpectedFailure(test, err)
        self.status[test.id()] = "expected-failure"

    def addUnexpectedSuccess(self, test):          # noqa: N802
        super().addUnexpectedSuccess(test)
        self.status[test.id()] = "unexpected-success"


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


def _run(suite, resultclass=TimingResult):
    stream = open(os.devnull, "w", encoding="utf-8")
    runner = unittest.TextTestRunner(stream=stream, verbosity=0,
                                     resultclass=resultclass)
    t0 = time.perf_counter()
    result = runner.run(suite)
    stream.close()
    return result, time.perf_counter() - t0


def _print_problems(result):
    for test, tb in result.failures + result.errors:
        print(f"\nFAIL/ERROR: {test.id()}\n{tb}")


def _print_durations(pairs, top):
    rows = sorted(pairs, key=lambda kv: kv[1], reverse=True)[:max(0, top)]
    if not rows:
        return
    print(f"\n最慢的 {len(rows)} 条：")
    for cid, dt in rows:
        print(f"  {dt:7.2f}s  {cid}")


def check_tags(pairs, marks):
    """C1：返回 (未标且过慢, 标了却过快)。pairs = [(id, 秒)]。"""
    unmarked, marked = [], []
    for cid, dt in pairs:
        tier = marks.get(cid, (FAST, ""))[0]
        if tier != SLOW and dt > CHECK_UNMARKED_LIMIT:
            unmarked.append((cid, dt))
        elif tier == SLOW and dt < CHECK_MARKED_FLOOR:
            marked.append((cid, dt))
    return sorted(unmarked, key=lambda kv: kv[1], reverse=True), marked


# --------------------------------------------------------------------------- #
# 并行（T4.1 第 3 步）
# --------------------------------------------------------------------------- #
@dataclasses.dataclass
class ChildRun:
    module: str
    rc: int
    timed_out: bool
    payload: Optional[dict]
    output: str = ""


def merge_children(runs, expected_ids, timeout=CHILD_TIMEOUT):
    """合并子进程结果。

    返回 (cases{id: (status, 秒)}, problems[list], ok)。
    崩溃（rc 不在 0/1）、超时、缺 JSON、用例集合不一致都进 problems → ok=False。
    """
    cases, problems = {}, []
    for run in runs:
        if run.timed_out:
            problems.append(f"{run.module}: 超时（>{timeout:.0f}s），已杀掉")
        elif run.rc not in (0, 1):
            tail = (run.output or "").strip().splitlines()[-3:]
            problems.append(f"{run.module}: 子进程崩溃（rc={run.rc}）"
                            + (f"：{' / '.join(tail)}" if tail else ""))
        if run.payload is None:
            problems.append(f"{run.module}: 没有结果 JSON")
            continue
        for case in run.payload.get("cases", []):
            cases[case["id"]] = (case.get("status", "error"),
                                 float(case.get("seconds", 0.0)))
    missing = sorted(expected_ids - set(cases))
    extra = sorted(set(cases) - expected_ids)
    if missing:
        problems.append(f"并行缺用例 {len(missing)} 条：{missing[:3]}")
    if extra:
        problems.append(f"并行多用例 {len(extra)} 条：{extra[:3]}")
    bad = [cid for cid, (st, _s) in cases.items()
           if st not in ("pass", "skip", "expected-failure")]
    ok = not problems and not bad
    return cases, problems, ok


def _module_groups(suite):
    groups = {}
    for test in flatten(suite):
        groups.setdefault(type(test).__module__, []).append(test)
    return groups


def run_child(module, out_path, fast=True, only=None, timeout=CHILD_TIMEOUT):
    cmd = [sys.executable, "-X", "utf8", os.path.abspath(__file__),
           "--_module", module, "--_json", out_path,
           "--fast" if fast else "--full"]
    if only:
        cmd += ["--only", only]
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        return ChildRun(module, -1, True, None, out)
    payload = None
    try:
        with open(out_path, encoding="utf-8") as fh:
            payload = json.load(fh)
    except (OSError, ValueError):
        payload = None
    return ChildRun(module, proc.returncode, False, payload,
                    (proc.stdout or "") + (proc.stderr or ""))


def run_parallel(suite, jobs, fast=True, only=None, timeout=CHILD_TIMEOUT):
    """并行跑「可并行模块」，再把 SERIAL_MODULES 放回父进程串行跑。

    返回 (cases, problems, serial_result, serial_seconds, 并行模块顺序)。
    """
    groups = _module_groups(suite)
    parallel = {m: t for m, t in groups.items() if m not in SERIAL_MODULES}
    serial = {m: t for m, t in groups.items() if m in SERIAL_MODULES}

    tmpdir = tempfile.mkdtemp(prefix="run-tests-par-")
    order = sorted(parallel, key=lambda m: -len(parallel[m]))
    runs = [None] * len(order)
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        futures = {}
        for index, module in enumerate(order):
            out_path = os.path.join(tmpdir, f"{index}.json")
            futures[pool.submit(run_child, module, out_path, fast, only, timeout)] = index
        for fut, index in futures.items():
            runs[index] = fut.result()

    expected_par = {t.id() for t in flatten(suite) if type(t).__module__ in parallel}
    cases, problems, _ok = merge_children(runs, expected_par, timeout)

    serial_result = None
    serial_seconds = 0.0
    serial_expected = set()
    for module in sorted(serial):
        tests = serial[module]
        sub = unittest.TestSuite()
        ids = []
        for test in tests:
            sub.addTest(test)
            ids.append(test.id())
            serial_expected.add(test.id())
        result, dt = _run(sub, resultclass=StatusResult)
        serial_seconds += dt
        result.output = ""
        serial_result = result            # 只需要最后一份来打印失败明细
        by_id = {".".join(key): sec for key, sec in result.records}
        for cid in ids:                   # 运行后 suite 会被清空，不能用它再遍历
            cases[cid] = (result.status.get(cid, "error"), by_id.get(cid, 0.0))
        if not result.wasSuccessful():
            problems.append(f"{module}: 串行阶段有失败")
    if serial_expected - set(cases):
        problems.append("串行阶段用例集合不一致")
    return cases, problems, serial_result, serial_seconds, order


# --------------------------------------------------------------------------- #
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--fast", action="store_true", help="跳过 slow（默认）")
    mode.add_argument("--full", action="store_true", help="全跑")
    mode.add_argument("--check-tags", action="store_true",
                      help="跑全量并检查 slow 标记是否与耗时相符")
    ap.add_argument("--only", metavar="PATTERN", help="只跑 id 含该子串的用例")
    ap.add_argument("--durations", type=int, default=15, metavar="N",
                    help="打印最慢的 N 条（默认 15，0 关闭）")
    ap.add_argument("--list-slow", action="store_true",
                    help="列出 slow 用例与理由后退出")
    ap.add_argument("--jobs", type=int, default=1, metavar="N",
                    help="按模块分进程并行（默认 1 = 串行）")
    ap.add_argument("--no-warm", action="store_true", help="不做统一预热")
    ap.add_argument("--json", metavar="PATH", help="把每条用例的 id/状态/秒写成 JSON")
    ap.add_argument("--_module", metavar="NAME", help=argparse.SUPPRESS)
    ap.add_argument("--_json", metavar="PATH", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if args.list_slow:
        rows = slow_cases()
        print(f"slow 用例 {len(rows)} 条：")
        for cid, reason in rows:
            print(f"  {cid}\n      —— {reason}")
        return 0

    if args._module:
        return _child_main(args)

    full = args.full or args.check_tags
    suite = discover_suite()
    marks = tier_map(suite)
    target = select(suite, fast=not full, only=args.only)
    count = target.countTestCases()
    if count == 0:
        print("没有选中任何用例（检查 --only 或标记）")
        return 1

    warm_s = 0.0
    if not args.no_warm:
        try:
            warm_s = warmup()
        except Exception as exc:               # 预热失败不能拖垮测试
            print(f"预热失败（忽略）：{exc}")
            warm_s = 0.0

    jobs = max(1, args.jobs)
    t0 = time.perf_counter()
    if jobs > 1:
        cases, problems, serial_result, serial_s, order = run_parallel(
            target, jobs=jobs, fast=not full, only=args.only)
        wall = time.perf_counter() - t0
        pairs = [(cid, sec) for cid, (_st, sec)
                 in sorted(cases.items(), key=lambda kv: kv[1][1], reverse=True)]
        dur_pairs = pairs
        failed = [cid for cid, (st, _s) in cases.items()
                  if st not in ("pass", "skip", "expected-failure")]
        for cid in failed:
            print(f"\nFAIL/ERROR: {cid}")
        for line in problems:
            print(f"\n并行问题：{line}")
        _print_durations(dur_pairs, args.durations)
        skipped = sum(1 for _cid, (st, _s) in cases.items() if st == "skip")
        print(f"\n模式={'全量' if full else '快速'}(jobs={jobs})  "
              f"用例={len(cases)}  跳过={skipped}  失败={len(failed)}  "
              f"耗时={wall:.1f}s（用例合计 {sum(s for _c, s in dur_pairs):.1f}s，"
              f"串行阶段 {serial_s:.1f}s，预热 {warm_s:.1f}s 另计）")
        print("并行模块：" + ", ".join(m.rsplit('.', 1)[-1] for m in order))
        rc = 0 if (not problems and not failed) else 1
        statuses = {cid: st for cid, (st, _s) in cases.items()}
    else:
        result, dt = _run(target, resultclass=StatusResult)
        wall = time.perf_counter() - t0
        _print_problems(result)
        pairs = [(".".join(key), sec) for key, sec in result.records]
        _print_durations(pairs, args.durations)
        failed_n = len(result.failures) + len(result.errors)
        case_time = sum(sec for _c, sec in pairs)
        print(f"\n模式={'全量' if full else '快速'}  用例={result.testsRun}  "
              f"跳过={len(result.skipped)}  失败={failed_n}  耗时={wall:.1f}s"
              f"（用例合计 {case_time:.1f}s，预热 {warm_s:.1f}s 另计）")
        rc = 0 if result.wasSuccessful() else 1
        statuses = dict(result.status)

    if args.json:
        payload = {"mode": "full" if full else "fast", "jobs": jobs,
                   "cases": [{"id": cid, "seconds": round(sec, 4),
                              "status": statuses.get(cid, "")}
                             for cid, sec in sorted(pairs)]}
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)

    if args.check_tags:
        unmarked, marked = check_tags(pairs, marks)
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


def _child_main(args):
    """子进程：只跑一个模块，把每条用例的状态与耗时写成 JSON。"""
    suite = unittest.TestLoader().loadTestsFromName(args._module)
    target = select(suite, fast=not args.full, only=args.only)
    result, dt = _run(target, resultclass=StatusResult)
    cases = []
    for key, seconds in result.records:
        cid = ".".join(key)
        cases.append({"id": cid, "seconds": round(seconds, 4),
                      "status": result.status.get(cid, "error")})
    payload = {"module": args._module, "seconds": round(dt, 3), "cases": cases}
    with open(args._json, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False)
    for test, tb in result.failures + result.errors:
        print(f"FAIL/ERROR: {test.id()}\n{tb}", file=sys.stderr)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
