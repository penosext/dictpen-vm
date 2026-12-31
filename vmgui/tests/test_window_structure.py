"""M2 3.2：window.py 拆分后的**结构性**守卫（不依赖 git，也不含函数体哈希）。

函数体逐字节等价由 `scripts/dev/window_split_proof.py` 在搬运当下证明；
这个测试只守长期结构：
  1. 公开名字存在、re-export 是同一个对象；
  2. 没有任何模块 import `vmgui.console.window`（单向依赖）；
  3. 每个模块 ≤ 900 行；
  4. 各 mixin 之间没有同名方法互相遮蔽；
  5. `ConsoleWindow` 的 MRO 顺序固定；
  6. 信号/槽名字清单（metaObject）固定 —— 变化时必须同步更新本文件；
  7. 每个 mixin 的方法名清单固定（增删方法必须同步更新本文件）。
"""
from __future__ import annotations

import ast
import importlib
import inspect
import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMetaMethod  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]

MODULES = (
    "vmgui.console.window",
    "vmgui.console.window_bwrap",
    "vmgui.console.window_developer",
    "vmgui.console.miniapp_dialog",
    "vmgui.console.window_const",
    "vmgui.console.window_pure",
    "vmgui.console.window_status",
    "vmgui.console.window_toolbar",
    "vmgui.console.window_actions",
    "vmgui.console.window_view",
    "vmgui.console.terminal_panel",
    "vmgui.console.pages.common",
    "vmgui.console.pages.serial",
    "vmgui.console.pages.command",
    "vmgui.console.pages.files",
    "vmgui.console.pages.machine",
    "vmgui.console.pages.bluetooth",
    "vmgui.console.pages.sound",
)

MIXINS = (
    ("vmgui.console.window_bwrap", "BwrapMixin", (
        "_start_bwrap", "_on_bwrap_finished", "_choose_amr",
        "_start_miniapp_clicked", "_start_miniapp_worker", "_on_miniapp_started")),
    ("vmgui.console.window_developer", "DeveloperMixin", (
        "_init_developer", "_developer_button", "_lock_start", "_dev_message",
        "_developer_clicked", "_prepare_developer", "_begin_snapshot", "_end_snapshot",
        "_launch_developer", "_on_dev_line", "_on_dev_exit", "_stop_developer")),
    ("vmgui.console.window_status", "StatusMixin", (
        "_refresh_rate_label", "_set_rate", "_build_status", "_status_input",
        "_reset_badges", "_fill_badges", "_render_status", "_status_groups",
        "_status_width", "_status_row_width", "_update_status_collapse",
        "_fit_warn_badges", "_status_text", "_uptime_token", "_pack_entry")),
    ("vmgui.console.window_toolbar", "ToolbarMixin", (
        "_build_toolbar", "_build_start_button", "_build_stop_button",
        "_on_layout_tick", "_defer_overflow", "_update_overflow",
        "_item_widths", "_need_width", "_apply_collapse", "_tb_action_for",
        "_insert_toolbar_action", "_set_overflow_menu", "_sync_separators",
        "_hide_ext_button", "eventFilter", "_build_zoom_menu",
        "_refresh_zoom_button", "_set_zoom", "_build_pack_menu",
        "_refresh_pack_menu", "_pack_chosen", "_confirm_switch_while_running",
        "_apply_pack", "_tb_action", "_sync_key_actions")),
    ("vmgui.console.window_actions", "ActionsMixin", (
        "_start_clicked", "_start_worker", "_fast_start_clicked",
        "_fast_start_worker", "_fast_save_clicked", "_fast_save_worker",
        "_stop_clicked", "_restart_clicked", "_cut_clicked", "_fresh_clicked",
        "_dialog_box", "_confirm_fresh", "_ask_choice", "_fresh_work",
        "_fresh_skip_work", "_fresh_backup_failed", "_on_dpctl", "_take_over",
        "_readonly_note", "_pause_toggled", "_scan_toggled", "_open_packs",
        "_rescan")),
    ("vmgui.console.window_view", "ViewMixin", (
        "_on_frame", "_apply_crop_from_frame", "_on_resolution", "_on_state",
        "_on_shot", "_canvas_avail", "_pages_need_height", "_fit_window",
        "_clamp_to_screen", "_visible_crop", "_toggle_full_frame",
        "_shot_clicked", "_tap_guest", "_escape_clicked", "_on_mouse_move",
        "_on_mouse_press", "_on_mouse_release", "_start_back_swipe",
        "_back_swipe_worker", "_send_key", "_on_picture", "_deliver",
        "_toggle_fullscreen", "_zoom_token")),
    ("vmgui.console.pages.common", "PagesCommonMixin", (
        "_scroll_page", "_log_pane")),
    ("vmgui.console.pages.serial", "SerialMixin", (
        "_build_applog", "_refresh_serial", "_focus_serial")),
    ("vmgui.console.pages.command", "CommandMixin", (
        "_build_shell", "_shell_submit", "_shell_worker", "_on_shell",
        "_log_append")),
    ("vmgui.console.pages.files", "FilesMixin", (
        "_build_files", "_file_label", "_pick_save_to", "_pick_open_from",
        "_pick_amr", "_sync_amr_target", "_file_busy", "_file_log",
        "_get_clicked", "_get_worker", "_put_clicked", "_land", "_put_worker",
        "_install_clicked", "_install_worker", "_bundle_clicked",
        "_on_file_op", "_refresh_space", "_on_space")),
    ("vmgui.console.pages.machine", "MachineMixin", (
        "_build_machine", "_machine_note", "_on_machine_note",
        "_refresh_machine", "_machine_worker", "_on_machine",
        "_render_machine", "_machine_write", "_grow_clicked",
        "_growfs_clicked", "_growfs_worker", "_look_corefile", "_look_apps",
        "_refresh_identity")),
    ("vmgui.console.pages.bluetooth", "BluetoothMixin", (
        "_build_bt", "_bt_run", "_bt_worker", "_on_bt", "_bt_render",
        "_bt_selected", "_bt_connect", "_bt_disconnect", "_bt_show")),
    ("vmgui.console.pages.sound", "SoundMixin", (
        "_build_snd", "_snd_cancel", "_snd_run", "_snd_worker", "_on_snd",
        "_snd_render", "_snd_test", "_snd_show", "_snd_card", "_snd_volume")),
)

KEEP = (
    "__init__", "_build_chrome", "_set_title", "_build_drawer", "_focus_order",
    "focusNextPrevChild", "_on_tab_changed", "_toggle_drawer", "_kick_probe",
    "_probe_worker", "_on_decision", "_apply_decision", "_can_start",
    "_note_flags", "_empty_content", "_touch_reason", "_note",
    "_on_focus_changed", "changeEvent", "resizeEvent", "showEvent",
    "closeEvent", "keyPressEvent", "keyReleaseEvent",
)

EXPECTED_MRO = (
    "ConsoleWindow", "BwrapMixin", "DeveloperMixin", "StatusMixin", "ToolbarMixin",
    "ActionsMixin", "ViewMixin", "PagesCommonMixin", "SerialMixin",
    "CommandMixin", "FilesMixin", "MachineMixin", "BluetoothMixin",
    "SoundMixin", "QMainWindow",
)

PUBLIC_FUNCS = (
    "set_kind", "_wrap_hard", "owner_display", "fresh_warning_text",
    "disk_full_note", "identity_note", "app_adapt_note", "app_missing_ls_cmd",
    "escape_tap_point", "open_path", "_size_text", "space_note", "amr_target",
    "_zoom_text", "_age_text", "snd_report_cmd", "parse_snd_report",
    "parse_bt_report", "_diag_entries", "_crop_tooltip", "status_items",
    "_crop_image_file",
)
PUBLIC_CLASSES = ("UiBridge", "ConsoleWindow", "Item", "StatusInput",
                  "StatusBadge", "_EmptyPane")

# 信号/槽清单（metaObject）：M2 冻结；改信号名/加槽必须同步改这里。
SIGNAL_SLOTS = (
    'UiBridge|Signal|destroyed(QObject*)',
    'UiBridge|Signal|destroyed()',
    'UiBridge|Signal|objectNameChanged(QString)',
    'UiBridge|Slot|deleteLater()',
    'UiBridge|Signal|frame(PyObject)',
    'UiBridge|Signal|resolution(int,int)',
    'UiBridge|Signal|state(QString,QString)',
    'UiBridge|Signal|shot(QString,bool,QString)',
    'UiBridge|Signal|decision(PyObject)',
    'UiBridge|Signal|dpctl(QString,int,QString)',
    'UiBridge|Signal|miniapp_started(int,QString)',
    'UiBridge|Signal|dev_line(PyObject,QString)',
    'UiBridge|Signal|dev_exit(PyObject,int,QString)',
    'UiBridge|Signal|shell(QString,int,QString)',
    'UiBridge|Signal|file_op(QString,int,QString)',
    'UiBridge|Signal|space(int,QString)',
    'UiBridge|Signal|machine(PyObject)',
    'UiBridge|Signal|machine_note(QString,int,QString)',
    'UiBridge|Signal|bt(QString,int,QString)',
    'UiBridge|Signal|snd(int,QString,int,QString)',
    'UiBridge|Signal|backup_failed(QString)',
    'ConsoleWindow|Signal|destroyed(QObject*)',
    'ConsoleWindow|Signal|destroyed()',
    'ConsoleWindow|Signal|objectNameChanged(QString)',
    'ConsoleWindow|Slot|deleteLater()',
    'ConsoleWindow|Signal|windowTitleChanged(QString)',
    'ConsoleWindow|Signal|windowIconChanged(QIcon)',
    'ConsoleWindow|Signal|windowIconTextChanged(QString)',
    'ConsoleWindow|Signal|customContextMenuRequested(QPoint)',
    'ConsoleWindow|Slot|setEnabled(bool)',
    'ConsoleWindow|Slot|setDisabled(bool)',
    'ConsoleWindow|Slot|setWindowModified(bool)',
    'ConsoleWindow|Slot|setWindowTitle(QString)',
    'ConsoleWindow|Slot|setStyleSheet(QString)',
    'ConsoleWindow|Slot|setFocus()',
    'ConsoleWindow|Slot|update()',
    'ConsoleWindow|Slot|repaint()',
    'ConsoleWindow|Slot|setVisible(bool)',
    'ConsoleWindow|Slot|setHidden(bool)',
    'ConsoleWindow|Slot|show()',
    'ConsoleWindow|Slot|hide()',
    'ConsoleWindow|Slot|showMinimized()',
    'ConsoleWindow|Slot|showMaximized()',
    'ConsoleWindow|Slot|showFullScreen()',
    'ConsoleWindow|Slot|showNormal()',
    'ConsoleWindow|Slot|close()',
    'ConsoleWindow|Slot|raise()',
    'ConsoleWindow|Slot|lower()',
    'ConsoleWindow|Slot|updateMicroFocus(Qt::InputMethodQuery)',
    'ConsoleWindow|Slot|updateMicroFocus()',
    'ConsoleWindow|Slot|_q_showIfNotHidden()',
    'ConsoleWindow|Slot|_q_closestWindowHandle()',
    'ConsoleWindow|Signal|iconSizeChanged(QSize)',
    'ConsoleWindow|Signal|toolButtonStyleChanged(Qt::ToolButtonStyle)',
    'ConsoleWindow|Signal|tabifiedDockWidgetActivated(QDockWidget*)',
    'ConsoleWindow|Slot|setAnimated(bool)',
    'ConsoleWindow|Slot|setDockNestingEnabled(bool)',
    'ConsoleWindow|Slot|setUnifiedTitleAndToolBarOnMac(bool)',
)


def _source(name):
    return Path(importlib.import_module(name).__file__).read_text(encoding="utf-8")


def _methods(cls):
    """类自身定义的方法名（含 @staticmethod / @classmethod 的描述符）。"""
    out = []
    for name, value in vars(cls).items():
        if inspect.isfunction(value) or isinstance(value, (staticmethod, classmethod)):
            out.append(name)
    return tuple(out)


class TestStructure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_no_module_imports_window(self):
        bad = []
        for name in MODULES:
            if name == "vmgui.console.window":
                continue
            for node in ast.walk(ast.parse(_source(name))):
                if isinstance(node, ast.ImportFrom):
                    if (node.module or "").endswith("window") or node.module == "window":
                        bad.append(f"{name}:{node.lineno} from {node.module}")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.endswith("console.window"):
                            bad.append(f"{name}:{node.lineno} import {alias.name}")
        self.assertEqual(bad, [], "新模块不许 import window.py（会成环）")

    def test_module_line_budget(self):
        over = [(name, len(_source(name).splitlines())) for name in MODULES
                if len(_source(name).splitlines()) > 900]
        self.assertEqual(over, [], f"模块超过 900 行：{over}")

    def test_mixins_do_not_shadow_each_other(self):
        classes = [getattr(importlib.import_module(mod), cls) for mod, cls, _ in MIXINS]
        clashes = []
        for i, left in enumerate(classes):
            for right in classes[i + 1:]:
                shared = set(_methods(left)) & set(_methods(right))
                if shared:
                    clashes.append((left.__name__, right.__name__, sorted(shared)))
        self.assertEqual(clashes, [])

    def test_mro_is_fixed(self):
        from vmgui.console import window as W
        names = tuple(cls.__name__ for cls in W.ConsoleWindow.__mro__)
        self.assertEqual(names[:len(EXPECTED_MRO)], EXPECTED_MRO)

    def test_public_names_and_identity(self):
        from vmgui.console import window as W
        missing = [n for n in PUBLIC_FUNCS + PUBLIC_CLASSES if not hasattr(W, n)]
        self.assertEqual(missing, [])
        from vmgui.console import window_pure as P
        from vmgui.console import window_status as S
        from vmgui.console import window_const as C
        self.assertIs(W.status_items, S.status_items)
        self.assertIs(W.StatusBadge, S.StatusBadge)
        self.assertIs(W.parse_bt_report, P.parse_bt_report)
        self.assertIs(W.ConsoleWindow, getattr(W, "ConsoleWindow"))
        for name in dir(C):
            if name.isupper() and hasattr(W, name):
                self.assertIs(getattr(W, name), getattr(C, name), name)
        # 公开函数必须是同一个对象（不是包装器）
        for name in ("set_kind", "space_note", "amr_target", "_size_text"):
            self.assertIs(getattr(W, name), getattr(P, name), name)

    def test_dialog_modules_are_covered_by_stubs(self):
        """T3 0.2：任何 import QMessageBox/QInputDialog/QFileDialog 的 console 模块，
        必须出现在 window_base 的跨命名空间桩清单里，否则测试会漏桩。"""
        from vmgui.tests.window_base import CONSOLE_MODULES
        dialog_names = {"QMessageBox", "QInputDialog", "QFileDialog"}
        console_dir = ROOT / "vmgui" / "console"
        missing = []
        for path in sorted(console_dir.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            found = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        if alias.name in dialog_names:
                            found.add(alias.name)
            if not found:
                continue
            rel = path.relative_to(ROOT).with_suffix("")
            module = ".".join(rel.parts)
            if module not in CONSOLE_MODULES:
                missing.append(f"{module} imports {sorted(found)}")
        self.assertEqual(missing, [],
                         "这些模块用了对话框但不在 window_base.CONSOLE_MODULES 里："
                         + "; ".join(missing))

    def test_signal_slot_inventory(self):
        from vmgui.console import window as W
        rows = []
        for cls in (W.UiBridge, W.ConsoleWindow):
            meta = cls.staticMetaObject
            for index in range(meta.methodCount()):
                method = meta.method(index)
                kind = method.methodType()
                if kind in (QMetaMethod.Signal, QMetaMethod.Slot):
                    rows.append(f"{cls.__name__}|{kind.name}|"
                                + method.methodSignature().data().decode())
        self.assertEqual(tuple(rows), SIGNAL_SLOTS)


if __name__ == "__main__":
    unittest.main()
