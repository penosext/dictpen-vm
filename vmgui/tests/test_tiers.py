"""T4 C2：分级机制本身的测试（全部在快速集里，别把守卫做成慢用例）。"""
from __future__ import annotations

import os
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from vmgui.tests.tiers import (TIER_FAST, TIER_SLOW, slow,  # noqa: E402
                               slow_reason_of, tier_of)

DEV = Path(__file__).resolve().parents[2] / "scripts" / "dev"
if str(DEV) not in sys.path:
    sys.path.insert(0, str(DEV))
import run_tests  # noqa: E402


class TestTierOf(unittest.TestCase):
    def test_unmarked_is_fast(self):
        class Plain(unittest.TestCase):
            def test_x(self):
                pass

        self.assertEqual(tier_of(Plain("test_x")), TIER_FAST)
        self.assertEqual(slow_reason_of(Plain("test_x")), "")

    def test_method_mark_only_affects_that_method(self):
        class Mixed(unittest.TestCase):
            @slow("假的慢")
            def test_slow_one(self):
                pass

            def test_fast_one(self):
                pass

        self.assertEqual(tier_of(Mixed("test_slow_one")), TIER_SLOW)
        self.assertEqual(slow_reason_of(Mixed("test_slow_one")), "假的慢")
        self.assertEqual(tier_of(Mixed("test_fast_one")), TIER_FAST)

    def test_class_mark_is_inherited(self):
        @slow("整类慢")
        class Parent(unittest.TestCase):
            def test_x(self):
                pass

        class Child(Parent):
            pass

        self.assertEqual(tier_of(Parent("test_x")), TIER_SLOW)
        self.assertEqual(tier_of(Child("test_x")), TIER_SLOW)
        self.assertEqual(slow_reason_of(Child("test_x")), "整类慢")

    def test_slow_requires_non_empty_reason(self):
        for bad in ("", "   ", None, 3):
            with self.subTest(reason=bad):
                with self.assertRaises(ValueError):
                    slow(bad)


class TestSelection(unittest.TestCase):
    """假套件：一条 fast、一条 slow。"""

    @staticmethod
    def _suite():
        class FakeFast(unittest.TestCase):
            def test_fast(self):
                pass

        class FakeSlow(unittest.TestCase):
            @slow("假慢")
            def test_slow(self):
                pass

        return unittest.TestSuite([FakeFast("test_fast"), FakeSlow("test_slow")])

    def test_fast_mode_filters_out_slow(self):
        picked = run_tests.select(self._suite(), fast=True)
        ids = [t.id() for t in run_tests.flatten(picked)]
        self.assertEqual(len(ids), 1, ids)
        self.assertTrue(ids[0].endswith(".test_fast"), ids[0])
        self.assertEqual(run_tests.select(self._suite(), fast=False).countTestCases(), 2)

    def test_only_pattern_keeps_matches(self):
        picked = run_tests.select(self._suite(), fast=False, only="test_slow")
        ids = [t.id() for t in run_tests.flatten(picked)]
        self.assertEqual(len(ids), 1, ids)
        self.assertTrue(ids[0].endswith(".test_slow"), ids[0])

    def test_fast_plus_slow_equals_full(self):
        suite = run_tests.discover_suite()
        full = suite.countTestCases()
        fast = run_tests.select(suite, fast=True).countTestCases()
        slow_n = sum(1 for t in run_tests.flatten(suite) if tier_of(t) == TIER_SLOW)
        self.assertEqual(fast + slow_n, full)


class TestListSlowMatchesDiscovery(unittest.TestCase):
    def test_every_marked_case_is_listed_with_reason(self):
        suite = run_tests.discover_suite()
        expected = {t.id() for t in run_tests.flatten(suite)
                    if tier_of(t) == TIER_SLOW}
        listed = run_tests.slow_cases()
        self.assertEqual({cid for cid, _reason in listed}, expected)
        self.assertGreaterEqual(len(listed), 1)
        for cid, reason in listed:
            self.assertTrue(reason.strip(), f"{cid} 没有理由")

    def test_marked_cases_are_not_in_fast_set(self):
        suite = run_tests.discover_suite()
        fast_ids = {t.id() for t in run_tests.flatten(
            run_tests.select(suite, fast=True))}
        marked = {cid for cid, _reason in run_tests.slow_cases()}
        self.assertFalse(fast_ids & marked)


class TestParallelMerge(unittest.TestCase):
    """T4.1：并行子进程崩溃/超时/缺用例都必须让整体判失败。"""

    def test_crash_makes_overall_fail(self):
        run = run_tests.ChildRun("m", 3, False, None, "Traceback: boom")
        cases, problems, ok = run_tests.merge_children([run], {"m.T.test_a"})
        self.assertFalse(ok)
        self.assertTrue(any("崩溃" in p for p in problems), problems)
        self.assertEqual(cases, {})

    def test_timeout_makes_overall_fail(self):
        run = run_tests.ChildRun("m", -1, True, None)
        cases, problems, ok = run_tests.merge_children([run], {"m.T.test_a"})
        self.assertFalse(ok)
        self.assertTrue(any("超时" in p for p in problems), problems)

    def test_missing_case_makes_overall_fail(self):
        payload = {"module": "m", "cases": []}
        _cases, problems, ok = run_tests.merge_children(
            [run_tests.ChildRun("m", 0, False, payload)], {"m.T.test_a"})
        self.assertFalse(ok)
        self.assertTrue(any("缺用例" in p for p in problems), problems)

    def test_clean_children_pass(self):
        payload = {"module": "m", "cases": [
            {"id": "m.T.test_a", "status": "pass", "seconds": 0.1}]}
        cases, problems, ok = run_tests.merge_children(
            [run_tests.ChildRun("m", 0, False, payload)], {"m.T.test_a"})
        self.assertTrue(ok, problems)
        self.assertEqual(cases["m.T.test_a"], ("pass", 0.1))

    def test_child_timeout_is_reported_not_raised(self):
        boom = subprocess.TimeoutExpired(cmd="x", timeout=1)
        with mock.patch.object(run_tests.subprocess, "run", side_effect=boom):
            run = run_tests.run_child("vmgui.tests.test_tiers", "unused.json",
                                      timeout=1)
        self.assertTrue(run.timed_out)
        self.assertIsNone(run.payload)

    def test_child_payload_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "c.json")
            with open(out, "w", encoding="utf-8") as fh:
                json.dump({"module": "m", "cases": [
                    {"id": "m.T.test_a", "status": "pass", "seconds": 0.2}]}, fh)
            done = subprocess.CompletedProcess([], 0, "", "")
            with mock.patch.object(run_tests.subprocess, "run", return_value=done):
                run = run_tests.run_child("m", out)
        self.assertFalse(run.timed_out)
        self.assertEqual(run.rc, 0)
        self.assertEqual(run.payload["cases"][0]["id"], "m.T.test_a")


class TestWarmupRestoresStubs(unittest.TestCase):
    """T4.2：warmup() 装的桩必须全部复原（同一对象），异常路径也要复原。"""

    @staticmethod
    def _snapshot():
        from vmgui.console import harness as H
        from vmgui.tests.window_base import STUB_NAMES
        return H, STUB_NAMES, {n: getattr(H, n) for n in STUB_NAMES}

    def test_stubs_are_same_objects_after_warmup(self):
        H, names, before = self._snapshot()
        from test_timing import warmup
        warmup()
        changed = [n for n in names if getattr(H, n) is not before[n]]
        self.assertEqual(changed, [], f"这些桩没复原：{changed}")

    def test_stubs_restored_when_window_build_raises(self):
        H, names, before = self._snapshot()
        import test_timing
        from vmgui.console import window as W
        with mock.patch.object(W, "ConsoleWindow",
                               side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                test_timing.warmup()
        changed = [n for n in names if getattr(H, n) is not before[n]]
        self.assertEqual(changed, [], f"异常路径没复原：{changed}")


if __name__ == "__main__":
    unittest.main()
