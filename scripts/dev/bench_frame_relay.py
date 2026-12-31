"""测量 Qt 积压帧的消化耗时。只含主线程取消息和绘制，不含 QEMU 或输入。"""
import argparse
import json
import math
import os
from pathlib import Path
import statistics
import sys
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QApplication

from vmgui.backends.base import Frame
from vmgui.view.canvas import Canvas
from vmgui.view.window import SignalBridge


class MeasuredCanvas(Canvas):
    painted = None
    received = 0

    @Slot(object)
    def accept(self, frame):
        self.received += 1
        self.set_frame(frame)

    def paintEvent(self, event):
        super().paintEvent(event)
        self.painted = self._frame


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=10, help="每组两种顺序各测一次")
    parser.add_argument("--output", type=Path, help="保存每次测量的 JSON")
    args = parser.parse_args()
    if args.rounds <= 0:
        parser.error("--rounds 必须大于 0")
    app = QApplication([])
    bridge, canvas = SignalBridge(), MeasuredCanvas({})
    canvas.resize(960, 480)
    canvas.show()
    bridge.frame.connect(canvas.accept)
    frames = [Frame(bytes([i]) * (960 * 480 * 3), 960, 480, 2880) for i in range(41)]

    def sample(relay, count):
        canvas.set_frame(frames[0])
        app.processEvents()
        canvas.received = 0
        emit = bridge.push_frame if relay else bridge.frame.emit

        def burst():
            for frame in frames[1:count + 1]:
                emit(frame)

        thread = threading.Thread(target=burst)
        thread.start()
        thread.join(10)
        if thread.is_alive() or canvas.received or canvas.painted is not frames[0]:
            raise RuntimeError("未能生成预期的待绘制队列")
        start = time.perf_counter()
        for _ in range(8):
            app.processEvents()
            if canvas.painted is frames[count]:
                break
        elapsed = (time.perf_counter() - start) * 1000
        if canvas.painted is not frames[count] or canvas.received != (1 if relay else count):
            raise RuntimeError("未绘制最后一帧，或主线程处理帧数不符")
        return dict(relay=relay, count=count, received=canvas.received, drain_ms=elapsed)

    rows = []
    for count in (1, 5, 40):
        for relay in (True, False):
            sample(relay, count)
        for _ in range(args.rounds):
            for relay in (False, True, True, False):
                rows.append(sample(relay, count))
        for relay in (False, True):
            durations = sorted(r["drain_ms"] for r in rows if r["count"] == count and r["relay"] == relay)
            p95 = durations[math.ceil(len(durations) * .95) - 1]
            mode = "relay " if relay else "direct"
            print(f"{count:2d} frames  {mode}  n={len(durations):3d}  "
                  f"median={statistics.median(durations):.3f} ms  p95={p95:.3f} ms")
    canvas.close()
    if args.output:
        args.output.write_text(json.dumps(rows, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
