"""终端模型性能基准（独立脚本，不被 discover 收集）。"""
from __future__ import annotations

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from vmgui.term import TerminalModel


def main() -> int:
    line = (b"\x1b[32m0123456789 abcdefghij \xe4\xb8\xad\xe6\x96\x87 "
            b"\x1b[1;31mRED\x1b[0m\r\n")
    data = (line * (1024 * 1024 // len(line) + 1))[:1024 * 1024]
    m = TerminalModel(120, 40, scrollback=2000)
    t0 = time.perf_counter()
    m.feed(data)
    feed_s = time.perf_counter() - t0
    count = 0
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < 0.5:
        m.snapshot()
        count += 1
    snap_s = (time.perf_counter() - t0) / count
    frame_count = 0
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < 0.5:
        m._full_frame_pending = True          # 只用于测量整帧代价
        m.take_frame()
        frame_count += 1
    frame_s = (time.perf_counter() - t0) / frame_count
    dirty = len(m.dirty_lines())
    print(f"feed_bytes={len(data)} feed_s={feed_s:.4f} "
          f"feed_MiBs={len(data)/feed_s/1024/1024:.2f}")
    print(f"snapshot_count={count} snapshot_s={snap_s:.6f} "
          f"snapshots_per_s={1/snap_s:.0f}")
    print(f"frame_count={frame_count} full_frame_s={frame_s:.6f} "
          f"frames_per_s={1/frame_s:.0f}")
    print(f"dirty_lines={dirty} scrollback={m.scrollback_len}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
