"""测试分级标记（T4 B1）。

**discover 仍然跑全部**：这里的标记只被 `scripts/dev/run_tests.py --fast` 读取。
标了 `slow` 的用例在 `--full`、`--check-tags` 与 `python -m unittest discover` 里照跑。

用法：

    from vmgui.tests.tiers import slow

    class TestFoo(unittest.TestCase):
        @slow("随机游走 300 步，每步重排工具条")
        def test_random_walk(self):
            ...
"""
from __future__ import annotations

TIER_FAST = "fast"
TIER_SLOW = "slow"

__all__ = ["TIER_FAST", "TIER_SLOW", "slow", "tier_of", "slow_reason_of"]


def slow(reason):
    """把一个测试方法或整个 TestCase 类标成 slow；理由不能为空。"""
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("slow 必须带理由：说明这条用例为什么慢（做了什么重活）")
    text = reason.strip()

    def decorate(obj):
        setattr(obj, "__tier__", TIER_SLOW)
        setattr(obj, "__slow_reason__", text)
        return obj

    return decorate


def _method_of(test):
    name = getattr(test, "_testMethodName", None)
    if not name:
        return None
    return getattr(type(test), name, None)


def tier_of(test):
    """用例档位："slow" / "fast"。方法上的标记优先于类上的（类标记会被子类继承）。"""
    fn = _method_of(test)
    tier = getattr(fn, "__tier__", None) if fn is not None else None
    if tier is None:
        tier = getattr(type(test), "__tier__", None)
    return TIER_SLOW if tier == TIER_SLOW else TIER_FAST


def slow_reason_of(test):
    """slow 的理由；不是 slow 时返回 ""。"""
    fn = _method_of(test)
    reason = getattr(fn, "__slow_reason__", None) if fn is not None else None
    if reason is None:
        reason = getattr(type(test), "__slow_reason__", None)
    return reason or ""
