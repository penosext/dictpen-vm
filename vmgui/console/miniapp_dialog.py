"""整机开发快照与小程序输入。只记录当前控制台的上次选择。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QStackedWidget, QTabBar, QVBoxLayout, QWidget)

from . import harness, theme
from .window_pure import set_kind


@dataclass(frozen=True)
class DevInputs:
    source: bool = False
    amr: str = ""
    project: str = ""
    sdk: str = ""
    watch: bool = True

    def options(self):
        if self.source:
            return ["--project", self.project, "--sdk", self.sdk, "--until-eof"]
        options = ["--amr", self.amr]
        if self.watch:
            options += ["--watch-amr", "--until-eof"]
        return options


def snapshot_ready(pack, status):
    return (bool(status.get("ready")) and status.get("amr_ready") is True and
            (pack not in ("s6pro", "x7") or status.get("amr_touch") is True))


def _label(text, *, muted=False):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    if muted:
        label.setObjectName("emptyBody")
    return label


class MiniAppDialog(QDialog):
    prepare = Signal(bool)

    def __init__(self, parent, pack, inputs):
        super().__init__(parent)
        self.pack = pack
        self.setObjectName("miniappDevelopment")
        self.setWindowTitle("小程序开发")
        self.setMinimumWidth(544)
        self.setWindowModality(Qt.WindowModal)
        self.saving = False
        self.ready = False
        colors = theme.tokens()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        self.title = _label("")
        self.title.setObjectName("emptyTitle")
        self.prepare_btn = QPushButton()
        self.prepare_btn.setAutoDefault(False)
        self.prepare_btn.clicked.connect(self.request_save)
        row = QHBoxLayout()
        row.addWidget(self.title, 1)
        row.addWidget(self.prepare_btn)
        layout.addLayout(row)
        self.hint = _label("", muted=True)
        layout.addWidget(self.hint)

        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.addTab("运行 AMR")
        self.tabs.addTab("从源码开发")
        layout.addWidget(self.tabs)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)
        self.tabs.currentChanged.connect(self.stack.setCurrentIndex)
        amr = self.form()
        self.amr = self.field(amr, 0, "应用包", "选择 .amr 文件", inputs.amr, directory=False)
        self.watch = QCheckBox("文件更新后自动重新安装并打开")
        self.watch.setChecked(inputs.watch)
        amr.addWidget(self.watch, 1, 1, 1, 2)
        amr.addWidget(_label("可直接运行已有的包，无需 Node.js 或 SDK。", muted=True), 2, 1, 1, 2)
        source = self.form()
        self.project = self.field(source, 0, "工程", "包含 package.json 和 src 的目录", inputs.project)
        self.sdk = self.field(source, 1, "SDK", "aiot-vue-cli 1.0.32 包目录", inputs.sdk)
        self.example = QPushButton("载入计数器示例")
        self.example.setAutoDefault(False)
        self.example.clicked.connect(self.load_example)
        source.addWidget(self.example, 2, 0, 1, 2, Qt.AlignLeft)
        source.addWidget(_label("仅打开可信工程。Node.js 在临时副本里编译，保存后自动重载。",
                                muted=True), 3, 0, 1, 3)
        self.tabs.setCurrentIndex(int(inputs.source))
        self.feedback = _label("")
        self.feedback.setStyleSheet(f"color: {colors['danger_text']}")
        self.feedback.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.feedback.hide()
        layout.addWidget(self.feedback)
        row = QHBoxLayout()
        row.addWidget(_label("开发快照不含声音。", muted=True))
        row.addStretch()
        self.cancel = QPushButton("取消")
        self.cancel.clicked.connect(self.reject)
        row.addWidget(self.cancel)
        self.run = QPushButton()
        set_kind(self.run, "primary")
        self.run.setDefault(True)
        self.run.clicked.connect(self.accept)
        row.addWidget(self.run)
        layout.addLayout(row)
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.update_elapsed)
        self.tabs.currentChanged.connect(self.refresh_action)
        self.watch.toggled.connect(self.refresh_action)
        for edit in (self.amr, self.project, self.sdk):
            edit.textChanged.connect(self.refresh_action)
        self.refresh_snapshot()
        if self.ready:
            (self.project if inputs.source else self.amr).setFocus()

    def form(self):
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 4, 0, 4)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(4, 1)
        self.stack.addWidget(page)
        return grid

    def field(self, grid, row, title, placeholder, initial, *, directory=True):
        label = QLabel(title)
        edit = QLineEdit(initial)
        edit.setAccessibleName(title)
        edit.setPlaceholderText(placeholder)
        edit.setClearButtonEnabled(True)
        label.setBuddy(edit)
        browse = QPushButton("浏览…")
        browse.setAccessibleName("浏览" + title)
        browse.setAutoDefault(False)

        def select():
            if directory:
                path = QFileDialog.getExistingDirectory(self, placeholder, edit.text())
            else:
                path, _ = QFileDialog.getOpenFileName(self, placeholder, edit.text(), "MiniApp (*.amr)")
            if path:
                edit.setText(path)
                if edit is self.project and not self.sdk.text():
                    local = Path(path) / "node_modules" / "aiot-vue-cli"
                    if (local / "package.json").is_file():
                        self.sdk.setText(str(local))

        browse.clicked.connect(select)
        grid.addWidget(label, row, 0)
        grid.addWidget(edit, row, 1)
        grid.addWidget(browse, row, 2)
        return edit

    def load_example(self):
        self.project.setText(str(Path(harness.ROOT) / "examples" / "counter"))
        self.sdk.setFocus()

    def inputs(self):
        return DevInputs(bool(self.tabs.currentIndex()), self.amr.text().strip(),
                         self.project.text().strip(), self.sdk.text().strip(), self.watch.isChecked())

    def refresh_action(self):
        data = self.inputs()
        self.feedback.hide()
        self.run.setText("编译并启动" if data.source else ("启动并监视" if data.watch else "启动一次"))
        complete = (data.project and data.sdk) if data.source else data.amr
        self.run.setEnabled(self.ready and bool(complete) and not self.saving)

    def refresh_snapshot(self):
        status = harness.fast_status(self.pack)
        self.ready = snapshot_ready(self.pack, status)
        self.has_state = harness.state_image(self.pack)[1] > 0
        self.prepare_btn.setEnabled(self.has_state)
        self.prepare_btn.setText("重建开发快照" if status.get("ready") else "创建开发快照")
        if self.ready:
            title, hint = "开发快照已就绪", "从快照恢复整机，自动安装并打开小程序。"
        elif not self.has_state:
            title, hint = "还没有状态盘", "请先普通启动一次，进入首页后关机，再来创建开发快照。"
        elif status.get("ready"):
            title, hint = "快照需要更新", "当前快照未完成开发环境检查。请重建后再启动小程序。"
        else:
            title, hint = "首次使用", "先从关机状态盘的副本创建开发快照，只需准备一次。"
        self.title.setText(f"{self.pack}   ·   {title}")
        self.hint.setText(hint)
        self.refresh_action()

    def request_save(self):
        if self.saving or not self.has_state:
            return
        exists = Path(harness.DPCTL.fast_state_for(self.pack)).exists()
        if exists:
            result = QMessageBox.question(
                self, "重建开发快照", f"替换 {self.pack} 现有的快速启动快照？\n"
                "新快照通过检查后才会替换。普通启动的状态盘会保留。",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if result != QMessageBox.Yes:
                return
        self.prepare.emit(exists)

    def begin_save(self):
        self.saving = True
        self.start_time = time.monotonic()
        self.prepare_btn.setEnabled(False)
        self.cancel.setText("后台继续")
        self.hint.setText("准备状态盘副本，等待首页和小程序调试服务就绪。")
        self.refresh_action()
        self.update_elapsed()
        self.timer.start()

    def update_elapsed(self):
        self.title.setText(f"{self.pack}   ·   正在创建开发快照   {int(time.monotonic() - self.start_time)} 秒")

    def end_save(self, rc, out):
        self.timer.stop()
        self.saving = False
        self.cancel.setText("取消")
        self.refresh_snapshot()
        if rc:
            self.error(out.strip()[-360:] or "创建开发快照失败，请查看命令日志。")

    def error(self, text):
        self.feedback.setText(text)
        self.feedback.show()

    def accept(self):
        if not self.run.isEnabled():
            return
        data = self.inputs()
        try:
            if data.source:
                import watch_source
                source, _ = watch_source.validate_inputs(data.project, data.sdk)
                watch_source.manifest(source)
                if not all((source / "src" / name).is_file() for name in ("app.js", "app.json")):
                    raise ValueError("工程需要 src/app.js 和 src/app.json")
            else:
                app = Path(data.amr).expanduser()
                if app.suffix.lower() != ".amr" or not app.is_file() or not app.stat().st_size:
                    raise ValueError("请选择存在且非空的 .amr 文件。")
        except (OSError, ValueError) as exc:
            self.error(str(exc))
            return
        super().accept()
