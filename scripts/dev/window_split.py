"""把 window.py 按职责拆成 mixin 模块（纯搬运：函数体逐字节不变）。

用法::

    # 1) 从任意基线取出单体 window.py（推荐用 git show，避免依赖工作树状态）
    git show <基线>:vmgui/console/window.py > vm/scratch/window_base.py

    # 2) 只检查划分与行数，不写文件
    python scripts/dev/window_split.py --source vm/scratch/window_base.py --check

    # 3) 真写（覆盖 vmgui/console/window*.py、vmgui/console/pages/*.py）
    python scripts/dev/window_split.py --source vm/scratch/window_base.py --write

设计：
* 按 AST 的 lineno/end_lineno 切原文，方法整体 dedent 4 空格塞进 mixin 类 ——
  函数体（含注释、空行）一个字节都不改。
* 每个新模块复制同一份 import 块；谁也不 import vmgui.console.window，因此无环。
* **输入假设全部显式校验**：类名、必须存在的类/函数、每个方法的归属必须恰好一次；
  对不上就报错退出，不静默产生半套模块。
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import os
import sys

REQUIRED_CLASSES = {"UiBridge", "Item", "StatusInput", "StatusBadge",
                    "ConsoleWindow", "_EmptyPane"}
REQUIRED_FUNCS = {"set_kind", "status_items", "_diag_entries", "_crop_tooltip",
                  "parse_bt_report", "parse_snd_report", "snd_report_cmd"}

CONST_NAMES = []
FUNCS = {}
CLASSES = {}
IMPORT_LINES = []

PURE = ["set_kind", "_wrap_hard", "owner_display", "fresh_warning_text",
        "disk_full_note", "identity_note", "app_adapt_note", "app_missing_ls_cmd",
        "escape_tap_point", "open_path", "_size_text", "space_note", "amr_target",
        "_zoom_text", "_age_text", "snd_report_cmd", "parse_snd_report",
        "parse_bt_report"]
PURE_CLASSES = ["_EmptyPane"]
PURE_TAIL = ["_crop_image_file"]

STATUS_CLASSES = ["Item", "StatusInput", "StatusBadge"]
STATUS_FUNCS = ["_diag_entries", "_crop_tooltip", "status_items"]

# 每个 mixin：模块文件 → (类名, 说明, 方法名列表)
MIXINS = {
    "window_bwrap.py": ("BwrapMixin", "bwrap 会话与小程序入口（M1/M2 合并新增）", [
        "_start_bwrap", "_on_bwrap_finished", "_choose_amr",
        "_start_miniapp_clicked", "_start_miniapp_worker", "_on_miniapp_started",
    ]),
    "window_status.py": ("StatusMixin", "状态栏：条目模型、徽标、收起与合并", [
        "_refresh_rate_label", "_set_rate", "_build_status", "_status_input",
        "_reset_badges", "_fill_badges", "_render_status", "_status_groups",
        "_status_width", "_status_row_width", "_update_status_collapse",
        "_fit_warn_badges", "_status_text", "_uptime_token", "_pack_entry",
    ]),
    "window_toolbar.py": ("ToolbarMixin", "工具条：分组、溢出、分隔线、分裂按钮装配", [
        "_build_toolbar", "_build_start_button", "_build_stop_button",
        "_on_layout_tick", "_defer_overflow", "_update_overflow",
        "_item_widths", "_need_width", "_apply_collapse", "_tb_action_for",
        "_insert_toolbar_action", "_set_overflow_menu", "_sync_separators",
        "_hide_ext_button", "eventFilter", "_build_zoom_menu",
        "_refresh_zoom_button", "_set_zoom", "_build_pack_menu",
        "_refresh_pack_menu", "_pack_chosen", "_confirm_switch_while_running",
        "_apply_pack", "_tb_action", "_sync_key_actions",
    ]),
    "window_actions.py": ("ActionsMixin", "电源/快照/重建/接管等动作与其对话框", [
        "_start_clicked", "_start_worker", "_fast_start_clicked",
        "_fast_start_worker", "_fast_save_clicked", "_fast_save_worker",
        "_stop_clicked", "_restart_clicked", "_cut_clicked", "_fresh_clicked",
        "_dialog_box", "_confirm_fresh", "_ask_choice", "_fresh_work",
        "_fresh_skip_work", "_fresh_backup_failed", "_on_dpctl", "_take_over",
        "_readonly_note", "_pause_toggled", "_scan_toggled", "_open_packs",
        "_rescan",
    ]),
    "window_view.py": ("ViewMixin", "画面：帧到达、缩放、裁剪、截图、指针", [
        "_on_frame", "_apply_crop_from_frame", "_on_resolution", "_on_state",
        "_on_shot", "_canvas_avail", "_pages_need_height", "_fit_window",
        "_clamp_to_screen", "_visible_crop", "_toggle_full_frame",
        "_shot_clicked", "_tap_guest", "_escape_clicked", "_on_mouse_move",
        "_on_mouse_press", "_on_mouse_release", "_start_back_swipe",
        "_back_swipe_worker", "_send_key", "_on_picture", "_deliver",
        "_toggle_fullscreen", "_zoom_token",
    ]),
    "pages/common.py": ("PagesCommonMixin", "页面公共件：滚动区容器、日志格", [
        "_scroll_page", "_log_pane",
    ]),
    "pages/serial.py": ("SerialMixin", "串口页与客机应用页（日志流）", [
        "_build_applog", "_refresh_serial", "_focus_serial",
    ]),
    "pages/command.py": ("CommandMixin", "命令页", [
        "_build_shell", "_shell_submit", "_shell_worker", "_on_shell",
        "_log_append",
    ]),
    "pages/files.py": ("FilesMixin", "文件页", [
        "_build_files", "_file_label", "_pick_save_to", "_pick_open_from",
        "_pick_amr", "_sync_amr_target", "_file_busy", "_file_log",
        "_get_clicked", "_get_worker", "_put_clicked", "_land", "_put_worker",
        "_install_clicked", "_install_worker", "_bundle_clicked",
        "_on_file_op", "_refresh_space", "_on_space",
    ]),
    "pages/machine.py": ("MachineMixin", "配置页与客机应用清单", [
        "_build_machine", "_machine_note", "_on_machine_note",
        "_refresh_machine", "_machine_worker", "_on_machine",
        "_render_machine", "_machine_write", "_grow_clicked",
        "_growfs_clicked", "_growfs_worker", "_look_corefile", "_look_apps",
        "_refresh_identity",
    ]),
    "pages/bluetooth.py": ("BluetoothMixin", "蓝牙页", [
        "_build_bt", "_bt_run", "_bt_worker", "_on_bt", "_bt_render",
        "_bt_selected", "_bt_connect", "_bt_disconnect", "_bt_show",
    ]),
    "pages/sound.py": ("SoundMixin", "声音页", [
        "_build_snd", "_snd_cancel", "_snd_run", "_snd_worker", "_on_snd",
        "_snd_render", "_snd_test", "_snd_show", "_snd_card", "_snd_volume",
    ]),
}

# 留在 window.py：装配、生命周期、抽屉、探针判定，以及键盘/关窗事件本身
KEEP = [
    "__init__", "_build_chrome", "_set_title", "_build_drawer", "_focus_order",
    "focusNextPrevChild", "_on_tab_changed", "_toggle_drawer", "_kick_probe",
    "_probe_worker", "_on_decision", "_apply_decision", "_can_start",
    "_note_flags", "_empty_content", "_touch_reason", "_note",
    "_on_focus_changed", "changeEvent", "resizeEvent", "showEvent",
    "closeEvent", "keyPressEvent", "keyReleaseEvent",
]


class SplitError(SystemExit):
    """输入不满足假设时直接退出（不做任何写入）。"""


def parse(source):
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise SplitError(f"window.py 语法错误：{exc}")
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            IMPORT_LINES.extend(range(node.lineno, node.end_lineno + 1))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            if isinstance(target, ast.Name):
                CONST_NAMES.append(target.id)
        elif isinstance(node, ast.FunctionDef):
            FUNCS[node.name] = node
        elif isinstance(node, ast.ClassDef):
            CLASSES[node.name] = node
    return tree


def validate(methods):
    errors = []
    if "ConsoleWindow" not in CLASSES:
        errors.append("找不到 class ConsoleWindow")
    missing_classes = sorted(REQUIRED_CLASSES - set(CLASSES))
    if missing_classes:
        errors.append(f"缺少类：{missing_classes}")
    missing_funcs = sorted(REQUIRED_FUNCS - set(FUNCS))
    if missing_funcs:
        errors.append(f"缺少模块级函数：{missing_funcs}")
    assigned = [m for _f, (_c, _d, ms) in MIXINS.items() for m in ms] + KEEP
    unknown = sorted(set(assigned) - set(methods))
    missing = sorted(set(methods) - set(assigned))
    dupes = sorted({m for m in assigned if assigned.count(m) > 1})
    if unknown:
        errors.append(f"映射里有 window.py 不存在的方法：{unknown}")
    if missing:
        errors.append(f"这些方法没有归属（新增方法必须显式加进映射）：{missing}")
    if dupes:
        errors.append(f"同一方法被映射到多个模块：{dupes}")
    if errors:
        raise SplitError("拒绝生成：\n  - " + "\n  - ".join(errors))


def body(node, lines, dedent=True):
    start = min([d.lineno for d in getattr(node, "decorator_list", [])]
                + [node.lineno])
    chunk = "".join(lines[start - 1:node.end_lineno])
    rows = chunk.splitlines()
    if dedent:
        rows = [row[4:] if row.startswith("    ") else row for row in rows]
    return "\n".join(rows) + "\n"


def deepen(text):
    """`pages/` 里的模块比原 window.py 深一层：所有相对 import 多加一个点。"""
    import re
    return re.sub(r"(?m)^from (\.+)", lambda m: "from ." + m.group(1), text)


class Splitter:
    def __init__(self, source, source_label):
        self.source = source
        self.lines = source.splitlines(keepends=True)
        self.tree = parse(source)
        cw = CLASSES.get("ConsoleWindow")
        if cw is None:
            raise SplitError("找不到 class ConsoleWindow")
        self.methods = {n.name: n for n in cw.body if isinstance(n, ast.FunctionDef)}
        validate(self.methods)
        self.import_block = "".join(self.lines[n - 1] for n in sorted(set(IMPORT_LINES)))
        self.digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]
        self.label = source_label
        self.outputs = {}

    def header(self, desc):
        return (f'"""M2/U5：{desc}（自 window.py 拆出；基线 {self.label}）。"""\n\n'
                "from __future__ import annotations\n\n")

    def emit(self, path, desc, text, depth=0):
        imports = self.import_block
        if depth:
            imports = deepen(imports)
            text = deepen(text)
        self.outputs[path] = self.header(desc) + imports + "\n" + text

    def const_module(self):
        parts = [body(n, self.lines, dedent=False) for n in self.tree.body
                 if isinstance(n, (ast.Assign, ast.AnnAssign))
                 and isinstance((n.targets[0] if isinstance(n, ast.Assign) else n.target),
                                ast.Name)]
        self.emit("window_const.py",
                  "模块级常量（窗口尺寸、节奏、命令模板、分组表）", "".join(parts))

    def pure_module(self):
        text = "from .window_const import (" + ", ".join(CONST_NAMES) + ")\n\n\n"
        text += "".join(body(FUNCS[n], self.lines, dedent=False) + "\n" for n in PURE)
        text += "".join(body(CLASSES[n], self.lines, dedent=False) + "\n" for n in PURE_CLASSES)
        text += "".join(body(FUNCS[n], self.lines, dedent=False) + "\n" for n in PURE_TAIL)
        self.emit("window_pure.py", "不依赖窗口状态的纯函数与小控件", text)

    def status_module(self):
        text = "from .window_const import (" + ", ".join(CONST_NAMES) + ")\n"
        text += "from .window_pure import (" + ", ".join(PURE + PURE_CLASSES + PURE_TAIL) + ")\n\n\n"
        text += "".join(body(CLASSES[n], self.lines, dedent=False) + "\n" for n in STATUS_CLASSES)
        text += "".join(body(FUNCS[n], self.lines, dedent=False) + "\n" for n in STATUS_FUNCS)
        cls, desc, methods = MIXINS["window_status.py"]
        text += f"\nclass {cls}:\n    \"\"\"{desc}。\"\"\"\n\n"
        text += "".join(body(self.methods[n], self.lines, dedent=False) + "\n"
                       for n in methods)
        self.emit("window_status.py", desc, text)

    def mixin_module(self, path):
        cls, desc, methods = MIXINS[path]
        text = "from .window_const import (" + ", ".join(CONST_NAMES) + ")\n"
        text += "from .window_pure import (" + ", ".join(PURE + PURE_CLASSES + PURE_TAIL) + ")\n"
        text += "from .window_status import (" + ", ".join(
            sorted(STATUS_CLASSES + STATUS_FUNCS)) + ")\n\n\n"
        text += f"class {cls}:\n    \"\"\"{desc}。\"\"\"\n\n"
        text += "".join(body(self.methods[n], self.lines, dedent=False) + "\n"
                       for n in methods)
        self.emit(path, desc, text, depth=path.count("/"))

    def window_module(self):
        names = [f"from .{path[:-3].replace('/', '.')} import {MIXINS[path][0]}"
                 for path in MIXINS]
        names.append("from .window_const import *          # noqa: F401,F403  (re-export)")
        names.append("from .window_pure import (          # noqa: F401  (re-export)")
        names.append("    " + ", ".join(sorted(PURE + PURE_CLASSES + PURE_TAIL)) + ")")
        names.append("from .window_status import (        # noqa: F401  (re-export)")
        names.append("    " + ", ".join(sorted(STATUS_CLASSES + STATUS_FUNCS)) + ")")
        text = "\n".join(names) + "\n\n\n"
        text += body(CLASSES["UiBridge"], self.lines, dedent=False) + "\n\n"
        bases = [MIXINS[p][0] for p in MIXINS] + ["QMainWindow"]
        text += "class ConsoleWindow(" + ", ".join(bases) + "):\n"
        text += '    """控制台主窗口：装配 + 生命周期（其余方法在各自的 mixin 里）。"""\n\n'
        text += "".join(body(self.methods[n], self.lines, dedent=False) + "\n" for n in KEEP)
        self.outputs["window.py"] = (
            self.header("控制台主窗口：装配、信号、生命周期与 re-export")
            + self.import_block + "\n" + text)

    def build(self):
        self.const_module()
        self.pure_module()
        self.status_module()
        self.mixin_module("window_bwrap.py")
        self.window_module()
        for path in MIXINS:
            if path in ("window_status.py", "window_bwrap.py"):
                continue
            self.mixin_module(path)
        return {path: text.rstrip("\n") + "\n" for path, text in self.outputs.items()}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", required=True, help="单体 window.py（基线）")
    ap.add_argument("--out", default="vmgui/console", help="输出目录（默认 vmgui/console）")
    ap.add_argument("--label", default="", help="写进模块头部的基线标签（默认取 source 文件名）")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="只检查与打印，不写文件")
    mode.add_argument("--write", action="store_true", help="写文件")
    args = ap.parse_args(argv)

    source = open(args.source, encoding="utf-8").read()
    label = args.label or os.path.basename(args.source)
    split = Splitter(source, label)
    outputs = split.build()
    print(f"baseline sha256[:12] = {split.digest}  methods={len(split.methods)} "
          f"consts={len(CONST_NAMES)} funcs={len(FUNCS)}")
    for path in sorted(outputs):
        text = outputs[path]
        print(f"{path:28s} {text.count(chr(10)):5d} lines")
        if text.count(chr(10)) > 900:
            raise SplitError(f"{path} 超过 900 行，必须再拆")
    if args.write:
        for path, text in outputs.items():
            target = os.path.join(args.out, path.replace("/", os.sep))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        print(f"wrote {len(outputs)} files into {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
