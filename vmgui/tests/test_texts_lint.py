"""U2 A4：texts.py 文案 lint。违规只能是 texts_lint_allow.txt 里列出的例外。"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

from vmgui.tests import copy_lint

HERE = Path(__file__).resolve().parent
TEXTS = HERE.parent / "console" / "texts.py"
ALLOW = HERE / "texts_lint_allow.txt"


def _names_by_line():
    tree = ast.parse(TEXTS.read_text(encoding="utf-8"))
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            out[node.lineno] = node.targets[0].id
        elif isinstance(node, ast.FunctionDef):
            out[node.lineno] = node.name
    return out


def _allow():
    allowed = {}
    for raw in ALLOW.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, _, reason = line.partition(" ")
        allowed[name] = reason.strip()
    return allowed


class TestTextsLint(unittest.TestCase):
    def test_violations_are_allowlisted(self):
        allowed = _allow()
        self.assertLessEqual(len(allowed), 5, "例外清单不得超过 5 条")
        names = _names_by_line()
        bad = []
        items = copy_lint.from_py(TEXTS)
        for it in items:
            line = int(it["loc"].rsplit(":", 1)[1])
            name = names.get(line, it["loc"])
            rules = copy_lint.check(it)
            if rules and name not in allowed:
                bad.append(f"{name}: {'/'.join(rules)} :: {it['text'][:80]}")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_allow_entries_have_reason(self):
        for name, reason in _allow().items():
            self.assertTrue(reason, f"{name} 缺理由")


class TestNewRules(unittest.TestCase):
    """U2.1 C：新增规则的违规样例必须被报出来。"""

    def rule(self, kind, text):
        return copy_lint.check(copy_lint.item(kind, text, "x:1"))

    def test_literal_backtick(self):
        self.assertIn("字面反引号", self.rule("正文", "packs/ 是反引号 `packs/`"))

    def test_markdown_bold(self):
        self.assertIn("markdown 语法", self.rule("正文", "**下次起机才生效**"))

    def test_definition_style(self):
        self.assertIn("定义式写法", self.rule("正文", "接管 = 关掉那个实例"))

    def test_colloquial_verb(self):
        self.assertIn("口语动词", self.rule("正文", "接管会关掉那个实例"))
        self.assertIn("口语动词", self.rule("正文", "这一步别整"))


if __name__ == "__main__":
    unittest.main()
