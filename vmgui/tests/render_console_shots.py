"""U3 E：真实平台（非 offscreen）控制台截图。

  python vmgui/tests/render_console_shots.py --scale 1.0
  python vmgui/tests/render_console_shots.py --scale 1.5
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "vm" / "scratch" / "ui-audit" / "screens" / "u3"

FONT_FILES = (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc",
              r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\consola.ttf")


def _load_render_fonts(app, err) -> None:
    """U4c H3.1：离屏渲染前注册中文字体；缺字直接失败，别再输出一屏方框。"""
    from PySide6.QtGui import QFontDatabase, QFontMetrics

    for path in FONT_FILES:
        if os.path.exists(path):
            QFontDatabase.addApplicationFont(path)
    if not QFontMetrics(app.font()).inFontUcs4(ord("中")):
        print("渲染字体不可用：中文会变成方框，请检查 msyh.ttc 是否注册成功",
              file=err)
        raise SystemExit(2)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", default="1.0")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--geometry", default=None,
                    help="把每个场景的可见控件几何写到这个文件")
    args = ap.parse_args(argv)
    os.environ.pop("QT_QPA_PLATFORM", None)
    os.environ["QT_SCALE_FACTOR"] = args.scale
    sys.path.insert(0, str(ROOT))

    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (QApplication, QGridLayout, QLabel,
                                   QMessageBox, QPushButton, QVBoxLayout,
                                   QWidget)

    from vmgui.backends.base import Frame
    from vmgui.config import Config
    from vmgui.console import harness as H
    from vmgui.console import texts as T
    from vmgui.console import theme
    from vmgui.console import window as W
    from vmgui.core import probe as P
    from vmgui.core import rules as R
    from vmgui.core.session import Session

    H.packs_state = lambda: "fresh"
    H.panel = lambda pack: (960, 480)
    H.vm_running = lambda: True
    H.serial_tail = lambda *a, **k: "Booting Linux...\nminiapp start finished!\n"
    H.state_image = lambda pack: (str(ROOT / "vm" / "state-p5.img"), 2 * 1024 ** 3)

    app = QApplication([])
    _load_render_fonts(app, sys.stderr)
    theme.apply(app)
    out = Path(args.out) / f"dpr{args.scale.replace('.', '')}"
    out.mkdir(parents=True, exist_ok=True)
    geom_file = open(args.geometry, "w", encoding="utf-8") if args.geometry else None

    cfg = Config.load(cli_overrides={
        "connection": {"uri": "tcp:127.0.0.1:9", "timeout_ms": 200,
                       "reconnect": {"enabled": False}},
        "display": {"frame_poll_ms": 200, "initial_zoom": 0.9,
                    "reduce_motion": True}},
        profiles=[], user_path=os.devnull)
    win = W.ConsoleWindow(cfg, Session(cfg), "p5")
    for timer in (win._probe_timer, win._serial_timer, win._rate_timer):
        timer.stop()
    win._packs = [{"name": "p5", "runtime": "rockchip-linux-ext4", "ready": True,
                   "panel": [960, 480]}]
    win.resize(1280, 860)
    win.show()
    QTest.qWait(200)

    def save(widget, name):
        path = out / name
        QWidget.grab(widget).save(str(path))
        print("saved", path)
        if geom_file is not None:
            for child in [widget] + widget.findChildren(QWidget):
                if not child.isVisible():
                    continue
                pos = child.mapTo(widget, QPoint(0, 0))
                label = child.objectName()
                if not label and hasattr(child, "text"):
                    try:
                        label = child.text().replace("\n", " ")[:40]
                    except TypeError:
                        label = ""
                geom_file.write(
                    f"{name}\t{type(child).__name__}\t{label}\t"
                    f"{pos.x()},{pos.y()},{child.width()},{child.height()}\n")

    def set_tab(index, name):
        win.tabs.blockSignals(True)
        win.tabs.setCurrentIndex(index)
        win.tabs.blockSignals(False)
        QTest.qWait(120)
        save(win, name)

    # 1) 运行中
    pixels = bytes((40, 60, 90)) * (960 * 480)
    win.canvas.set_frame(Frame(pixels=pixels, width=960, height=480,
                               stride=960 * 3, fmt="rgb888"))
    win._probe = P.Probe(values={
        "holder": "1068:ld-linux-aarch6",
        "readers": "ld-linux-aarch6 touchbridge.bin",
        "bridge": "down", "uptime": "1883.98", "state": "20%"},
        channel="ssh")
    win._apply_decision(R.Decision(R.VIEW_NONE))
    win.lbl_status.setText(win._status_text(R.Decision()))
    QTest.qWait(120)
    save(win, "01-running.png")

    # 2) 停止（空态）
    H.vm_running = lambda: False
    win._apply_decision(R.Decision(R.VIEW_VM_DOWN))
    QTest.qWait(120)
    save(win, "02-stopped.png")

    # 3-7) 各页
    win._drawer_open = True
    win.drawer.setVisible(True)
    win.cmdlog.setPlainText("$ uptime\n 12:00:00 up 31 min\n[rc=0]")
    win._bt_show("客机虚拟控制器 hci0 · 已开 · 配对库 2 台")
    win.lst_bt.clear()
    win.lst_bt.addItem("AA:BB:CC:DD:EE:01  模拟设备")
    win.lst_bt.addItem("AA:BB:CC:DD:EE:02  模拟设备")
    win.lbl_snd.setText("声卡 card0（USB Audio）· 音量 70%")
    win.sld_vol.setEnabled(False)
    set_tab(4, "03-config.png")
    set_tab(5, "04-bluetooth.png")
    set_tab(6, "05-sound-disabled.png")
    set_tab(2, "06-command.png")
    set_tab(3, "07-files.png")

    # 8) 确认对话框
    box = QMessageBox(win)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle(T.DLG_FRESH_TITLE)
    box.setText(T.dlg_fresh_question("p5"))
    box.setInformativeText(W.fresh_warning_text(
        "p5", str(ROOT / "vm" / "state-p5.img"), 2 * 1024 ** 3))
    ok = box.addButton(W.FRESH_CONFIRM_CHOICES[0], QMessageBox.DestructiveRole)
    W.set_kind(ok, "danger")
    cancel = box.addButton(W.FRESH_CONFIRM_CHOICES[1], QMessageBox.RejectRole)
    box.setDefaultButton(cancel)
    box.show()
    QTest.qWait(200)
    save(box, "08-confirm-dialog.png")
    box.close()

    # 9) 按钮样例板：四档 × 正常/悬停/按下/焦点/禁用
    board = QWidget()
    board.setWindowTitle("按钮样例板")
    lay = QVBoxLayout(board)
    lay.setContentsMargins(16, 16, 16, 16)
    lay.setSpacing(8)
    title = QLabel("按钮四档：正常 / 悬停 / 按下 / 焦点 / 禁用")
    title.setFont(QFont(theme.TOKENS["ui"].split(",")[0].strip("'"),
                        int(theme.FONT_SIZES[1])))
    lay.addWidget(title)
    grid = QGridLayout()
    grid.setSpacing(8)
    lay.addLayout(grid)
    states = ("正常", "悬停", "按下", "焦点", "禁用")
    for col, state in enumerate(states):
        head = QLabel(state)
        head.setAlignment(Qt.AlignCenter)
        grid.addWidget(head, 0, col + 1)
    hover_css = {
        "primary": (theme.TOKENS["accent_hover"], theme.TOKENS["accent_hover"]),
        "secondary": (theme.TOKENS["bg_press"], theme.TOKENS["hairline_hi"]),
        "text": (theme.TOKENS["bg_raised"], theme.TOKENS["hairline"]),
        "danger": (theme.TOKENS["danger_bg_hover"], theme.TOKENS["danger_border"]),
    }
    rows = (("primary", "主要"), ("secondary", "次要"),
            ("text", "文字"), ("danger", "危险"))
    for row, (kind, label) in enumerate(rows, 1):
        grid.addWidget(QLabel(kind), row, 0)
        for col, state in enumerate(states, 1):
            button = QPushButton(label)
            W.set_kind(button, kind)
            if state == "按下":
                button.setDown(True)
            elif state == "焦点":
                # 样例板要同时展示四档的焦点态；真实窗口里同一时刻只有一个焦点。
                button.setStyleSheet(
                    f"border: 2px solid {theme.TOKENS['focus']};")
            elif state == "禁用":
                button.setEnabled(False)
            elif state == "悬停":
                bg, border = hover_css[kind]
                button.setStyleSheet(f"background: {bg}; border-color: {border};")
            grid.addWidget(button, row, col)
    board.resize(760, 300)
    board.show()
    board.activateWindow()
    QTest.qWait(150)
    # 0.5：样例板渲染前清焦点 ——「正常」列不得带焦点环（焦点列用样式自己画）。
    board.setFocusPolicy(Qt.NoFocus)
    for child in board.findChildren(QPushButton):
        child.setFocusPolicy(Qt.NoFocus)
        child.clearFocus()
    QApplication.processEvents()
    QTest.qWait(50)
    save(board, "09-button-board.png")
    board.close()

    win.close()
    if geom_file is not None:
        geom_file.close()
    print("platform", app.platformName(), "scale", args.scale)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
