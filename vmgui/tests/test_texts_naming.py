"""U1.2 B3：texts.py 命名与函数签名规则（AST 检查）。"""
from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

CONSOLE = Path(__file__).resolve().parents[1] / "console"
TEXTS = CONSOLE / "texts.py"
WINDOW = CONSOLE / "window.py"

PREFIXES = ("TB", "TIP", "DLG", "EMPTY", "STATUS", "FILE", "MACHINE",
            "BT", "SND", "CMD", "ERR")
ROLES = ("BTN", "TIP", "TITLE", "BODY", "LABEL", "STATE", "PLACEHOLDER",
         "LOG")
CONST_RE = re.compile(
    r"^(TB|TIP|DLG|EMPTY|STATUS|FILE|MACHINE|BT|SND|CMD|ERR)"
    r"_[A-Z][A-Z0-9]*(_[A-Z][A-Z0-9]*)*$")
FUNC_RE = re.compile(
    r"^(tb|tip|dlg|empty|status|file|machine|bt|snd|cmd|err)"
    r"_[a-z][a-z0-9]*(_[a-z0-9]+)+$")
BANNED_WORDS = {"VALUE", "TXT", "TAIL", "TMP", "AP_TXT"}
PARAM_BLACKLIST = re.compile(
    r"^(value(_\d+)?|get_value(_\d+)?|int_value(_\d+)?|strftime_value"
    r"|len_value(_\d+)?|basename_value|format_size_value|join_value"
    r"|size_text_value|relpath_value|packs_error_value|amr_target_value"
    r"|one_value(_\d+)?|cpu_count_value|waited|lab|name|st|fs|pw|ph)$")


def _tree(path: Path):
    return ast.parse(path.read_text(encoding="utf-8"))


def _entries():
    out = []
    for node in _tree(TEXTS).body:
        if isinstance(node, ast.Assign):
            out.append(("const", node.targets[0].id, node, node.lineno))
        elif isinstance(node, ast.FunctionDef):
            out.append(("func", node.name, node, node.lineno))
    return out


def _parts(name: str):
    words = name.split("_")
    if words[0] in PREFIXES:
        words = words[1:]
    if words and words[-1] in ROLES:
        words = words[:-1]
    return words


class TestConstantNames(unittest.TestCase):
    def test_regex_and_role(self):
        bad = []
        for kind, name, node, line in _entries():
            if kind != "const":
                continue
            if not CONST_RE.match(name):
                bad.append(f"{line}:{name} 不匹配前缀/大写规则")
            elif name.rsplit("_", 1)[-1] not in ROLES:
                bad.append(f"{line}:{name} 缺少角色后缀 {ROLES}")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_no_trailing_number(self):
        bad = []
        for kind, name, node, line in _entries():
            if kind != "const":
                continue
            m = re.search(r"_(\d+)$", name)
            if m and not re.search(r"_BODY_[12]$", name):
                bad.append(f"{line}:{name} 以数字结尾")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_no_duplicate_or_banned_words(self):
        bad = []
        for kind, name, node, line in _entries():
            if kind != "const":
                continue
            words = _parts(name)
            for a, b in zip(words, words[1:]):
                if a == b:
                    bad.append(f"{line}:{name} 重复词 {a}_{b}")
            for w in words:
                if w in BANNED_WORDS:
                    bad.append(f"{line}:{name} 无意义词 {w}")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_unique_and_no_alias(self):
        seen = {}
        bad = []
        for kind, name, node, line in _entries():
            if name in seen:
                bad.append(f"{line}:{name} 与 {seen[name]} 重名")
            seen[name] = line
            if kind == "const" and not (
                    isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)):
                bad.append(f"{line}:{name} 是别名，不是字面量")
        self.assertEqual(bad, [], "\n".join(bad))


class TestFunctionNames(unittest.TestCase):
    def test_regex_and_no_trailing_number(self):
        bad = []
        for kind, name, node, line in _entries():
            if kind != "func":
                continue
            if not FUNC_RE.match(name):
                bad.append(f"{line}:{name} 不匹配 <区域>_<对象>_<动作>")
            if re.search(r"_\d+$", name):
                bad.append(f"{line}:{name} 以数字结尾")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_params_are_business_names(self):
        bad = []
        for kind, name, node, line in _entries():
            if kind != "func":
                continue
            args = [a.arg for a in node.args.args]
            for arg in args:
                if PARAM_BLACKLIST.match(arg) or re.search(
                        r"(^|_)value(_\d+)?$", arg):
                    bad.append(f"{line}:{name}({arg}) 参数名不是业务名")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_docstring_one_line_with_params(self):
        bad = []
        for kind, name, node, line in _entries():
            if kind != "func":
                continue
            doc = ast.get_docstring(node) or ""
            if not doc.strip():
                bad.append(f"{line}:{name} 缺 docstring")
            elif "\n" in doc.strip():
                bad.append(f"{line}:{name} docstring 不是一行")
            else:
                args = [a.arg for a in node.args.args]
                for arg in args:
                    if arg not in doc:
                        bad.append(f"{line}:{name} docstring 未写参数 {arg}")
        self.assertEqual(bad, [], "\n".join(bad))


class TestTooltipKeys(unittest.TestCase):
    def test_tooltips_keys_are_tb(self):
        bad = []
        for node in _tree(WINDOW).body:
            if not (isinstance(node, ast.Assign)
                    and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id == "TOOLTIPS"):
                continue
            for key in node.value.keys:
                if not (isinstance(key, ast.Attribute)
                        and isinstance(key.value, ast.Name)
                        and key.value.id == "T"
                        and key.attr.startswith("TB_")):
                    bad.append(f"{node.lineno}: TOOLTIPS 键 {ast.unparse(key)} "
                               "不是 T.TB_*")
        self.assertEqual(bad, [], "\n".join(bad))


if __name__ == "__main__":
    unittest.main()
