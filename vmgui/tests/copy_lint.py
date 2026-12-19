"""控制台文案 lint（可后续改成单测）。

用法：
  python copy_lint.py style-guide-v2.md
  python copy_lint.py --csv strings.csv

Markdown 只检查 ```text 代码块；每行一条示例，可用
  tooltip: / 标题: / 正文: / 按钮: / 状态行: / 链接:
前缀提供上下文。
"""
from __future__ import annotations

import argparse
import ast
import csv
import re
import sys
from pathlib import Path

MODELS = re.compile(
    r"(a6pro|a7p|a7pro|p5|x6pro|x3s342|x5pro|x7|s6pro|s7pro|"
    r"rv1106|rk3566|almond|melon|pear|olive|apollo)", re.I)
FORBIDDEN = [
    ("开发笔记腔", re.compile(r"(实测|踩坑|这一轮|本轮|看一眼|不算故障)")),
    ("内部编号", re.compile(r"(决策|#\d+)")),
    ("符号", re.compile(r"[⚠✓✗]")),
    ("原始回执", re.compile(r"rc=")),
    ("机型名", MODELS),
    ("禁用术语 guest", re.compile(r"\bguest\b", re.I)),
    ("禁用术语 VM", re.compile(r"\bVM\b")),
    ("禁用术语 抽屉", re.compile(r"抽屉")),
    ("禁用术语 侧栏(Tab)", re.compile(r"侧栏（Tab）")),
    ("口语化", re.compile(r"(?:吧|呢|啊|嘛|啦|哦|呀)(?=[。！？!?]|$)|一下|就说|看一眼|拔插头|搞|弄|你")),
    ("双重否定", re.compile(r"(不得不|不能不|不是不|不会不|没有不)")),
    ("字面反引号", re.compile(r"(?<!Ctrl\+)`|(?<=[A-Za-z0-9_\u4e00-\u9fff])Ctrl\+`")),
    ("markdown 语法", re.compile(r"\*\*")),
    ("定义式写法", re.compile(r"[\u4e00-\u9fffA-Za-z0-9]+\s*=\s*[\u4e00-\u9fff]")),
    ("口语动词", re.compile(
        r"关掉|搞|弄|整(?=一下|成|好|完|了|$|[。！？!?，,、；;：:])")),
]
TIME = re.compile(r"约\s*\d+(?:\.\d+)?\s*(?:秒|分钟)")
PID = re.compile(r"\w+\(\d+\)")
TECH = ["QEMU", "QMP", "SSH", "adb", "sysfs", "hci0", "miniapp", ".amr",
        "vCPU", "MiB", "GiB", "ext4", "ubus", "dpctl", "resize2fs",
        "qemu-img", "pack.toml", "state-*.img", "app.js.bin"]
SENT = re.compile(r"[。！？!?]")


def item(kind: str, text: str, loc: str):
    return {"kind": kind, "text": text.strip(), "loc": loc}


def from_markdown(path: Path):
    out = []
    in_text = False
    dialog = None
    for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip().startswith("```"):
            lang = line.strip()[3:].strip().lower()
            in_text = lang in ("text", "txt") and not in_text
            dialog = None
            continue
        if not in_text or not line.strip():
            continue
        raw = line.strip()
        if raw.startswith("对话框:"):
            dialog = item("对话框正文", "", f"{path.name}:{no}")
            out.append(dialog)
            continue
        kind = "正文"
        for prefix in ("tooltip:", "标题:", "正文:", "按钮:", "状态行:",
                       "链接:"):
            if raw.startswith(prefix):
                kind = prefix[:-1]
                raw = raw[len(prefix):].strip()
                break
        if dialog is not None and kind == "正文":
            dialog["text"] += raw
        else:
            out.append(item(kind, raw, f"{path.name}:{no}"))
    return out


def from_csv(path: Path, scope: str = "all"):
    out = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            fn = r.get("文件") or ""
            if scope == "console" and not fn.startswith("vmgui/console/"):
                continue
            scene = (r.get("控件或场景") or "").lower()
            kind = "tooltip" if "tooltip" in scene else (
                "正文" if "informative" in scene or "返回值" in scene else "文本")
            out.append(item(kind, r.get("文案原文") or "",
                             f"{r.get('文件')}:{r.get('行号')}"))
    return out


def check(it):
    bad = []
    text = it["text"]
    for label, rx in FORBIDDEN:
        if rx.search(text):
            if (label == "机型名" and (
                    (it["kind"] in ("标题", "正文", "对话框正文")
                     and ("切换" in text or "状态盘" in text))
                    or "state-" in text or "packs/" in text
                    or (it["kind"] == "标题" and "启动" in text))):
                continue
            bad.append(label)
    if "设备" in text and re.search(r"(固件|包|切换|选择|目标|管理|机型|镜像)", text):
        bad.append("指固件包时的设备")
    # U4a 0.1：单独一颗「设备」按钮 / 「设备 p5」也一样在指固件包。
    if re.match(r"^设备(?:\s|$)", text.strip()):
        if "指固件包时的设备" not in bad:
            bad.append("指固件包时的设备")
    if it["kind"] == "tooltip" and len(text) > 40:
        bad.append("tooltip 超 40 字")
    if it["kind"] in ("正文", "对话框正文") and len([x for x in SENT.split(text) if x.strip()]) > 3:
        bad.append("对话框正文超 3 句")
    for sent in [x for x in SENT.split(text) if x.strip()]:
        if len(re.findall(r"[,，;；]", sent)) >= 3:
            bad.append("一句 ≥3 个逗号/分号")
            break
    if it["kind"] == "按钮" and text.strip() in ("确定", "改", "测一下"):
        bad.append("旧按钮名")
    if it["kind"] in ("tooltip", "正文", "对话框正文") and TIME.search(text):
        bad.append("tooltip/正文含约 N 秒/分钟")
    if it["kind"] == "状态行" and PID.search(text):
        bad.append("状态行含进程名(pid)")
    if it["kind"] == "按钮" and text.strip() == "确定":
        bad.append('按钮写"确定"')
    # 技术白名单：只有整条都是技术名词时不判（目前没有其他规则会命中）
    return bad


def from_py(path: Path, only=None):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in tree.body:
        name = text = None
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            if isinstance(node.value.value, str):
                name = getattr(node.targets[0], "id", "")
                text = node.value.value
        elif isinstance(node, ast.FunctionDef):
            name = node.name
            for sub in ast.walk(node):
                if isinstance(sub, ast.JoinedStr):
                    parts = []
                    for v in sub.values:
                        if isinstance(v, ast.Constant):
                            parts.append(v.value)
                        else:
                            parts.append("{}")
                    text = "".join(parts)
                    break
        if not name or text is None:
            continue
        if only is not None and name not in only:
            continue
        if name.endswith("_BTN"):
            kind = "按钮"
        elif name.endswith("_TIP"):
            kind = "tooltip"
        elif name.startswith("DLG_") and (
                name.endswith("_TITLE") or "_BODY" in name):
            kind = "对话框正文"
        elif name.startswith("STATUS_") or name.startswith("status_"):
            kind = "状态行"
        else:
            kind = "文本"
        out.append(item(kind, text, f"{path.name}:{node.lineno}"))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--csv", action="store_true")
    ap.add_argument("--py", action="store_true")
    ap.add_argument("--only", default=None,
                    help="--py 时的名称白名单（每行一个）")
    ap.add_argument("--scope", choices=("all", "console"), default="all")
    args = ap.parse_args(argv)
    path = Path(args.file)
    only = None
    if args.only:
        only = set(Path(args.only).read_text(encoding="utf-8").split())
    if args.py:
        items = from_py(path, only)
    else:
        items = from_csv(path, args.scope) if args.csv else from_markdown(path)
    rows = []
    for it in items:
        bad = check(it)
        if bad:
            rows.append((it, bad))
    if args.csv or args.py:
        print(f"items={len(items)} violations={len(rows)}")
        counts = {}
        for _, bad in rows:
            for b in bad:
                counts[b] = counts.get(b, 0) + 1
        for k in sorted(counts, key=lambda x: -counts[x]):
            print(f"{k}\t{counts[k]}")
        for it, bad in rows[:12]:
            print(f"  {it['loc']} [{'/'.join(bad)}] {it['text'][:70]}")
        print("（CSV/--py 为基线，退出码 0）")
        return 0
    for it, bad in rows:
        print(f"FAIL {it['loc']} [{'/'.join(bad)}] {it['text']}")
    print(f"items={len(items)} violations={len(rows)}")
    return 1 if rows else 0


if __name__ == "__main__":
    raise SystemExit(main())
