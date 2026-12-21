"""U2.1 B：docs/界面文案规范.md 的 ```text 示例必须逐行存在于 texts.py。"""
from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "docs" / "界面文案规范.md"
TEXTS = ROOT / "vmgui" / "console" / "texts.py"

PREFIXES = ("对话框:", "正文:", "按钮:", "tooltip:", "状态行:", "标题:",
            "链接:")

# 规范第 0 节声明的样例值；示例里出现 {name} 时按这里渲染。
SAMPLES = {"cur": "ls /userdata"}

# texts.py 里 f-string 用到的业务名 -> 样例值（只用于把插值求成字面量）。
ENV = {
    "cur": "ls /userdata",
    "cur_text": "ls /userdata",
    "pack": "p5",
    "pack_name": "p5",
    "current_pack": "p5",
    "target_pack": "a6pro",
    "owner": "控制台（pid 27592）",
    "location": "vm\\state-p5.img（2.0 GiB）",
    "missing": "rootfs 文件",
    "size_text": "2.0 GiB",
    "frame_w": 960,
    "frame_h": 480,
    "stale_mark": "",
    "zoom_token": "0.9×",
    "panel_w": 960,
    "panel_h": 480,
    "mean_ms": 156,
    "min_ms": 104,
    "max_ms": 204,
    "minutes": 4,
    "amount": 4,
    "unit": "min",
    "seconds": 4,
    "with_minutes": False,
    "token": "4 分",
    "waited_text": "已等 38 秒",
    "pct": 97,
    "n": 3,
    "x": 0,
    "y": 107,
    "core_count": 626,
    "app_count": 5,
    "port": 2222,
    "pid": 1234,
    "program": "python.exe",
    "port_label": "SSH",
    "pids": "1234, 5678",
}


def parse_spec():
    """返回 [(行号, 前缀, 文本)]；示例块里的空行忽略。"""
    rows = []
    in_text = False
    for no, raw in enumerate(SPEC.read_text(encoding="utf-8").splitlines(), 1):
        if raw.strip().startswith("```"):
            lang = raw.strip()[3:].strip().lower()
            if in_text:
                in_text = False          # 任何围栏都能关闭当前示例块
            elif lang in ("text", "txt"):
                in_text = True
            continue
        if not in_text or not raw.strip():
            continue
        line = raw.strip()
        for prefix in PREFIXES:
            if line.startswith(prefix):
                rows.append((no, prefix[:-1], line[len(prefix):].strip()))
                break
        else:
            raise AssertionError(
                f"规范第 {no} 行缺少可解析前缀：{line!r}（允许 {PREFIXES}）")
    return rows


def render_expected(text):
    """把示例里的 {cur} 换成样例值；未知占位符直接失败。"""
    def sub(m):
        name = m.group(1)
        if name not in SAMPLES:
            raise AssertionError(f"规范声明了未知占位符 {{{name}}}")
        return SAMPLES[name]
    return re.sub(r"\{([a-z_]+)\}", sub, text)


def _eval_expr(node, env):
    try:
        return eval(compile(ast.Expression(node), "<spec>", "eval"),
                    {"__builtins__": {}}, env)
    except Exception:
        return None


def _render(node, env):
    """把 f-string / 字符串常量 / 加法拼接渲染成字面量；渲染不了返回 None。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out = []
        for part in node.values:
            if isinstance(part, ast.Constant):
                out.append(str(part.value))
                continue
            if not isinstance(part, ast.FormattedValue):
                return None
            value = _eval_expr(part.value, env)
            if value is None:
                return None
            spec = _render(part.format_spec, env) if part.format_spec else ""
            if spec is None:
                return None
            try:
                out.append(format(value, spec))
            except (TypeError, ValueError):
                return None
        return "".join(out)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _render(node.left, env)
        right = _render(node.right, env)
        return None if left is None or right is None else left + right
    return None


def actual_strings():
    """texts.py 里的全部字面量，以及多行文案的每一行。"""
    tree = ast.parse(TEXTS.read_text(encoding="utf-8"))
    out = set()
    consts = {}

    def add(value):
        if isinstance(value, str) and value:
            out.add(value)
            out.update(value.splitlines())

    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            name = getattr(node.targets[0], "id", "")
            if name and isinstance(node.value.value, str):
                consts[name] = node.value.value
            add(node.value.value)
    env = {**ENV, **consts}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            for sub in ast.walk(node):
                add(_render(sub, env))
    return out


class TestCopySpec(unittest.TestCase):
    def test_every_example_line_exists(self):
        rows = parse_spec()
        self.assertGreaterEqual(len(rows), 30, "示例条数异常")
        actual = actual_strings()
        missing = []
        for no, kind, text in rows:
            expected = render_expected(text)
            if expected not in actual:
                missing.append(f"{SPEC.name}:{no} [{kind}] {expected}")
        self.assertEqual(missing, [], "\n".join(missing))

    def test_placeholders_are_declared(self):
        # parse_spec 已对未知前缀报错；这里只保证占位符表本身可解析。
        text = SPEC.read_text(encoding="utf-8")
        self.assertIn("| `{cur}` | `ls /userdata` |", text)


if __name__ == "__main__":
    unittest.main()
