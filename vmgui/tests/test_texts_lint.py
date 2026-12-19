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
        self.assertNotIn("字面反引号", self.rule("tooltip", "显示或隐藏终端面板（Ctrl+`）"))
        self.assertNotIn("字面反引号", self.rule("tooltip", "显示或隐藏终端面板（Ctrl+` 或 F12）"))
        self.assertIn("字面反引号", self.rule("正文", "fooCtrl+`"))
        self.assertIn("字面反引号", self.rule("正文", "Ctrl+` 之后还有一个 `"))
        self.assertIn("字面反引号", self.rule("正文", "开头 `Ctrl+`"))

    def test_markdown_bold(self):
        self.assertIn("markdown 语法", self.rule("正文", "**下次起机才生效**"))

    def test_definition_style(self):
        self.assertIn("定义式写法", self.rule("正文", "接管 = 关掉那个实例"))

    def test_colloquial_verb(self):
        self.assertIn("口语动词", self.rule("正文", "接管会关掉那个实例"))
        self.assertIn("口语动词", self.rule("正文", "这一步别整"))

    # U4a 0.2：「整」只按动词用法报，整机/整屏/整盘是名词组合，不该误伤。
    def test_zheng_nouns_are_not_colloquial(self):
        for text in ("整机模式", "整屏刷新", "整盘复制"):
            self.assertNotIn("口语动词", self.rule("正文", text), text)

    def test_zheng_verb_forms_are_colloquial(self):
        for text in ("把这一页整一下", "整成两段", "整好了"):
            self.assertIn("口语动词", self.rule("正文", text), text)

    # U4a 0.1：指固件包时不许用「设备」，单独一颗按钮也算。
    def test_device_alone_is_flagged(self):
        self.assertIn("指固件包时的设备", self.rule("按钮", "设备"))
        self.assertIn("指固件包时的设备", self.rule("按钮", "设备 p5"))


class TestPackTerminology(unittest.TestCase):
    """U4a 0.1：工具条那颗下拉的文案与常量名一起改。"""

    def test_pack_button_constant(self):
        from vmgui.console import texts as T
        self.assertEqual(T.TB_PACK_BTN, "固件包")

    def test_selected_pack_text(self):
        from vmgui.console import texts as T
        self.assertEqual(T.machine_pack_selected("p5"), "固件包 p5")


if __name__ == "__main__":
    unittest.main()
