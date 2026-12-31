"""在控制台里显示 dpctl 的 bwrap 帧盘，触摸经启动器的标准输入转发。"""
import json
import os
import re
from collections import deque
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer, Signal
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..backends.base import BUTTON_LEFT, Frame
from ..input import mapper
from ..view.canvas import Canvas
from . import harness, texts as T
import bwrap_launch


class BwrapView(QWidget):
    finished = Signal(int, str)

    def __init__(self, pack, amr, *, reuse=False, direct_init=None):
        super().__init__()
        self.argv = harness.bwrap_console_argv(pack, amr)
        if reuse:
            self.argv.append("--reuse")
        if direct_init:
            self.argv.extend(["--direct-init", direct_init])
        self.width_px, self.height_px = harness.panel(pack)
        self.frame_path = None
        self.poll = bwrap_launch.FramePoll(self.width_px * self.height_px * 4)
        self.touch_down = False
        self.stopping = False
        self.messages = deque(maxlen=30)
        self.caption = QLabel(" · ".join(filter(None, [T.DLG_MINIAPP_BUILTIN_LABEL, pack,
                                                     os.path.basename(amr) if amr else ""])), self)
        self.caption.setObjectName("bwrapCaption")
        self.caption.setTextFormat(Qt.PlainText)
        self.stop_button = QPushButton(T.TB_BWRAP_STOP_BTN, self)
        self.stop_button.setObjectName("bwrapStop")
        self.stop_button.clicked.connect(self.stop)
        header = QHBoxLayout()
        header.addWidget(self.caption, 1)
        self.open_button = QPushButton(T.TB_BWRAP_OPEN_BTN, self)
        self.open_button.setObjectName("bwrapOpen")
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self._open_amr)
        header.addWidget(self.open_button)
        header.addWidget(self.stop_button)
        # 先建布局再 setVisible：控件一律带父，任何一刻都不许成为顶层窗口。
        self.open_button.setVisible(reuse)
        self.status = QLabel(T.STATUS_BWRAP_STARTING_LOG, self)
        self.status.setObjectName("bwrapStatus")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        # 帧盘就是完整面板，不套用整机的 QMP 裁剪或旋转设置。
        self.canvas = Canvas({}, self)
        self.canvas.setObjectName("bwrapCanvas")
        self.canvas.mouse_pressed.connect(self._press)
        self.canvas.mouse_released.connect(self._release)
        layout = QVBoxLayout(self)
        layout.addLayout(header)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.status)

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(self.poll.IDLE_MS)
        self.timer.timeout.connect(self._refresh)
        self.process = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert(bwrap_launch.CONSOLE_ENV, "1")
        self.process.setProcessEnvironment(env)
        self.process.setWorkingDirectory(harness.ROOT)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self._output)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._error)

    def start(self):
        self.process.start(self.argv[0], self.argv[1:])

    def _open_amr(self):
        path = QFileDialog.getOpenFileName(self, T.DLG_MINIAPP_FILE_TITLE, "", T.DLG_MINIAPP_FILE_FILTER_LABEL)[0]
        if path:
            self.open_button.setEnabled(False)
            self.status.setText(T.STATUS_MINIAPP_STARTING_LOG)
            self.process.write(("open " + json.dumps(path) + "\n").encode("ascii"))

    def stop(self):
        if self.stopping:
            return
        self.stopping = True
        self.stop_button.setEnabled(False)
        self.open_button.setEnabled(False)
        self.status.setText(T.STATUS_BWRAP_STOPPING_STATE)
        self.timer.stop()
        self.process.closeWriteChannel()

    def _output(self):
        while self.process.canReadLine():
            line = bytes(self.process.readLine()).decode("utf-8", "replace").rstrip()
            folder = line.removeprefix(bwrap_launch.FRAME_PREFIX)
            if (not self.frame_path and not self.stopping and folder != line
                    and re.fullmatch(r"tmp[\w-]+", folder, re.ASCII)):
                self.open_button.setEnabled(True)
                self.frame_path = Path(harness.VM) / "bwrap" / folder / "frame.raw"
                self._refresh()
                self.timer.start()
            else:
                if line.startswith(bwrap_launch.REUSE_PREFIX) and not self.stopping:
                    self.open_button.setEnabled(True)
                    line = line.removeprefix(bwrap_launch.REUSE_PREFIX)
                self.messages.append(line)
                if not self.stopping:
                    self.status.setText(line)

    def _refresh(self):
        # 每次读完就放开文件，启动器退出时可立即清理 Windows 临时目录。
        try:
            with open(self.frame_path, "rb", buffering=0) as stream:
                pixels = self.poll.read(stream)
        except FileNotFoundError:
            return
        interval = self.poll.interval_ms()
        if interval != self.timer.interval():
            self.timer.setInterval(interval)
        if pixels:
            self.canvas.set_frame(Frame(pixels, self.width_px, self.height_px,
                                        self.width_px * 4, "xrgb8888"))

    def _press(self, pos, buttons):
        transform = self.canvas.transform()
        if (buttons & BUTTON_LEFT and not self.touch_down and not self.stopping
                and transform and mapper.inside(pos.x(), pos.y(), transform)):
            self.touch_down = True
            self._touch(pos, 1)

    def _release(self, pos, buttons):
        if self.touch_down and not buttons & BUTTON_LEFT:
            self.touch_down = False
            self._touch(pos, 0)

    def _touch(self, pos, down):
        x, y = mapper.screen_to_guest(pos.x(), pos.y(), self.canvas.transform())
        self.process.write(f"touch {x} {y} {down}\n".encode("ascii"))
        self.poll.interact()
        if self.timer.interval() != self.poll.ACTIVE_MS:
            self.timer.setInterval(self.poll.ACTIVE_MS)

    def _finished(self, code, status):
        self._output()
        self.timer.stop()
        self.finished.emit(code if status == QProcess.NormalExit else 1, "\n".join(self.messages))

    def _error(self, error):
        if error == QProcess.FailedToStart:
            self.finished.emit(1, self.process.errorString())
