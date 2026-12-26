"""T4 C2：分级机制本身的测试（全部在快速集里，别把守卫做成慢用例）。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
