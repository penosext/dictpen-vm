"""M2 证明：window.py 拆分前后的等价性（只用于搬运当下，不进测试套件）。

子命令::

    # P1：AST 函数集合 + 函数体哈希对照（基线 vs 拆分后的模块）
    python scripts/dev/window_split_proof.py p1 --baseline vm/scratch/window_m2_baseline.py

    # P2：公开名字存在，且 re-export 是同一个对象
    python scripts/dev/window_split_proof.py p2

    # P5：每个模块在全新解释器里单独 import，并打印依赖图
    python scripts/dev/window_split_proof.py p5

    # P3 的一半：把窗口结构 dump 成 JSON（在 HEAD worktree 与工作树各跑一次再比较）
    python scripts/dev/window_split_proof.py dump --out vm/scratch/window_head.json

P3 的另一半与 P4 的像素比较见 `window_render_compare.py` 与报告里的 diff 命令。
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
MODULES = (
    "vmgui.console.window", "vmgui.console.window_bwrap",
    "vmgui.console.window_const", "vmgui.console.window_pure",
    "vmgui.console.window_status", "vmgui.console.window_toolbar",
    "vmgui.console.window_actions", "vmgui.console.window_view",
    "vmgui.console.pages.common", "vmgui.console.pages.serial",
    "vmgui.console.pages.command", "vmgui.console.pages.files",
    "vmgui.console.pages.machine", "vmgui.console.pages.bluetooth",
    "vmgui.console.pages.sound",
)
FLAT_CLASSES = {"ConsoleWindow", "BwrapMixin", "StatusMixin", "ToolbarMixin",
                "ActionsMixin", "ViewMixin", "PagesCommonMixin", "SerialMixin",
                "CommandMixin", "FilesMixin", "MachineMixin", "BluetoothMixin",
                "SoundMixin"}


def digest(node):
    return hashlib.sha256(ast.dump(ast.parse(ast.unparse(node))).encode()).hexdigest()[:16]


def collect(src, where, flat_extra=()):
    out, dups = {}, []
    flat_names = FLAT_CLASSES | set(flat_extra)
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef):
            out[node.name] = (digest(node), where(node.name, ""))
        elif isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, ast.FunctionDef):
                    key = sub.name if node.name in flat_names else f"{node.name}.{sub.name}"
                    if key in out:
                        dups.append(key)
                    out[key] = (digest(sub), where(key, node.name))
    return out, dups


def p1(args):
    baseline = Path(args.baseline).read_text(encoding="utf-8")
    old, _ = collect(baseline, lambda k, c: f"window.ConsoleWindow.{k}")
    new, new_dups = {}, []
    for name in MODULES:
        module = importlib.import_module(name)
        src = Path(module.__file__).read_text(encoding="utf-8")
        table, dups = collect(src, lambda k, c, m=name: f"{m}.{c or ''}.{k}")
        new_dups.extend(dups)
        for key, value in table.items():
            if key in new:
                new_dups.append(f"{key} in {name}")
            new[key] = value
    missing = sorted(set(old) - set(new))
    extra = sorted(set(new) - set(old))
    differ = sorted(k for k in old if k in new and old[k][0] != new[k][0])
    print(f"函数总数：基线 {len(old)}，拆分后 {len(new)}")
    print("missing:", missing)
    print("extra:", extra)
    print("重名：", sorted(set(new_dups)))
    print("hash differ:", differ)
    print("all_same:", not (missing or extra or differ or new_dups))
    print("\n对应表（前 40 行）：名字 | sha256[:16] | 新位置")
    for index, key in enumerate(sorted(old)[:40], 1):
        print(f"{index:3d} {key:38s} {old[key][0]} {new[key][1] if key in new else '??'}")
    return 0 if not (missing or extra or differ or new_dups) else 1


def p2(args):
    from vmgui.console import window as W
    from vmgui.console import window_const as C
    from vmgui.console import window_pure as P
    from vmgui.console import window_status as S
    from vmgui.console import window_bwrap as B
    pairs = [("status_items", W, S), ("StatusBadge", W, S),
             ("parse_bt_report", W, P), ("set_kind", W, P),
             ("amr_target", W, P), ("ConsoleWindow", W, W),
             ("BwrapMixin", W, B)]
    bad = [name for name, left, right in pairs if getattr(left, name) is not getattr(right, name)]
    consts = [name for name in dir(C) if name.isupper()]
    missing = [name for name in consts if not hasattr(W, name)]
    bad_const = [name for name in consts
                 if hasattr(W, name) and getattr(W, name) is not getattr(C, name)]
    print(f"公开函数/类身份不一致：{bad}")
    print(f"常量缺失：{missing}，常量身份不一致：{bad_const}")
    print(f"常量数：{len(consts)}")
    return 0 if not (bad or missing or bad_const) else 1


def p5(args):
    env = {**os.environ, "PYTHONPATH": str(ROOT), "QT_QPA_PLATFORM": "offscreen"}
    failures = []
    for name in MODULES:
        out = subprocess.run([sys.executable, "-c", f"import {name}"],
                             cwd=ROOT, env=env, capture_output=True, text=True)
        ok = out.returncode == 0
        print(f"{name:34s} import={'ok' if ok else 'FAIL'}")
        if not ok:
            failures.append(name)
            print(out.stderr.splitlines()[-4:])
    print("\n依赖图（只列被拆出来的模块之间的边）：")
    local = {name.split(".")[-1]: name for name in MODULES}
    for name in MODULES:
        src = Path(importlib.import_module(name).__file__).read_text(encoding="utf-8")
        edges = set()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.ImportFrom) and node.module:
                tail = node.module.split(".")[-1]
                if tail in local and local[tail] != name:
                    edges.add(tail)
        print(f"  {name.split('.')[-1]:18s} -> {sorted(edges)}")
    return 0 if not failures else 1


class _Widths:
    TOOLBAR = {"btn_pack": 79, "btn_start": 63, "act_fast": 73, "act_fast_save": 73,
               "btn_stop": 47, "act_restart": 47, "act_escape": 47, "home": 56,
               "vol_down": 60, "vol_up": 60, "act_shot": 47, "chk_pause": 73,
               "btn_zoom": 77, "act_drawer": 72, "spacer": 0, "btn_overflow": 31}
    STATUS = {"statusLeft": 300, "rate": 180, "statusFrame": 90, "statusZoom": 52,
              "statusBadges": 120, "statusWarnings": 120, "statusBadge": 120}

    def toolbar_item(self, name, widget):
        return self.TOOLBAR.get(name, 0)

    def status_item(self, widget):
        return self.STATUS.get(widget.objectName(), 0)


def _stub_harness():
    from vmgui.console import harness as H
    H.packs_state = lambda: "fresh"
    H.panel = lambda pack: (960, 480)
    H.vm_running = lambda: False
    H.current_pack = lambda: "p5"
    H.fast_status = lambda pack: {"ready": False, "pack": pack}
    H.state_image = lambda pack: ("state-p5.img", 2 * 1024 ** 3)
    H.scan_enabled = lambda: True
    H.serial_tail = lambda *a, **k: "Booting Linux...\n"
    H.machine_next = lambda pack: ("4096", 4, {"memory": "runtime", "smp": "runtime"}, "", pack)
    H.state_mib = lambda pack: 8192
    H.guest_machine = lambda: {}
    H.guest_fs_mib = lambda: None
    H.format_size = lambda n: "8.0 GiB"
    H.DPCTL.host_memory_mb = lambda: 8192


def _tree(widget):
    from PySide6.QtWidgets import QWidget
    rows = []
    stack = [widget]
    while stack:
        node = stack.pop(0)
        rows.append((type(node).__name__, node.objectName()))
        stack.extend(child for child in node.children() if isinstance(child, QWidget))
    return rows


def _menu(menu):
    if menu is None:
        return None
    return [("---" if a.isSeparator() else a.text()) for a in menu.actions()]


def dump(args):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from vmgui.config import Config
    from vmgui.console import window as W
    from vmgui.core import rules as R
    from vmgui.core.session import Session

    _stub_harness()
    app = QApplication.instance() or QApplication([])
    cfg = Config.load(cli_overrides={
        "connection": {"uri": "tcp:127.0.0.1:9", "timeout_ms": 200,
                       "reconnect": {"enabled": False}},
        "display": {"frame_poll_ms": 200, "initial_zoom": 0.9}},
        profiles=[], user_path=os.devnull)
    win = W.ConsoleWindow(cfg, Session(cfg), "p5", autostart=False,
                          width_source=_Widths())
    for timer in (win._probe_timer, win._serial_timer, win._rate_timer):
        timer.stop()
    win._probe_busy = True
    win._packs = [{"name": "p5", "runtime": "rockchip-linux-ext4",
                   "ready": True, "panel": [960, 480]}]
    win.canvas.clear()
    win._apply_decision(R.Decision(R.VIEW_VM_DOWN))
    win.resize(1280, 820)
    win.show()
    win.activateWindow()
    app.processEvents()
    win._update_overflow()

    widgets = _tree(win)
    meta = []
    from PySide6.QtCore import QMetaMethod
    for cls in (W.UiBridge, W.ConsoleWindow):
        static = cls.staticMetaObject
        for index in range(static.methodCount()):
            method = static.method(index)
            kind = method.methodType()
            if kind in (QMetaMethod.Signal, QMetaMethod.Slot):
                meta.append(f"{cls.__name__}|{kind.name}|"
                            + method.methodSignature().data().decode())
    data = {
        "dir": sorted(dir(win)),
        "widgets": widgets,
        "toolbar": [("---" if a.isSeparator() else a.text())
                    for a in win.toolbar.actions()],
        "start_menu": _menu(win.start_menu),
        "stop_menu": _menu(win.stop_menu),
        "overflow_menu": _menu(win.overflow_menu),
        "zoom_menu": _menu(win.btn_zoom.menu()),
        "pack_menu": _menu(win.btn_pack.menu()),
        "meta": meta,
        "title": win.windowTitle(),
        "minimumWidth": win.minimumWidth(),
        "size": [win.width(), win.height()],
        "actions": sorted(name for name in dir(win)
                          if name.startswith(("act_", "btn_", "chk_"))),
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(data, ensure_ascii=False, indent=1),
                              encoding="utf-8")
    print("wrote", args.out, "widgets:", len(widgets), "meta:", len(meta))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("p1", "p2", "p5", "dump"))
    ap.add_argument("--baseline")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    if args.command == "p1":
        return p1(args)
    if args.command == "p2":
        return p2(args)
    if args.command == "p5":
        return p5(args)
    dump(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
