"""T-e GUI 心跳/绘制性能（真实平台，不用 offscreen）。

  python vmgui/tests/bench_term_gui.py --mode synthetic
  python vmgui/tests/bench_term_gui.py --mode htop
"""
from __future__ import annotations

import argparse
import gc
import os
import statistics
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("synthetic", "htop", "idle"),
                    default="synthetic")
    ap.add_argument("--seconds", type=float, default=3.0)
    ap.add_argument("--warm-full", action="store_true",
                    help="测量前先整屏喂一次，预热字形缓存（诊断首帧停顿）")
    args = ap.parse_args(argv)
    os.environ.pop("QT_QPA_PLATFORM", None)

    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from vmgui.console.term_view import TerminalView
    from vmgui.term import FakeSession

    app = QApplication([])

    class TimedView(TerminalView):
        def __init__(self):
            super().__init__()
            self.paints = []
            self.takes = []

        def paintEvent(self, event):
            t0 = time.perf_counter()
            super().paintEvent(event)
            t1 = time.perf_counter()
            self.paints.append(((t1 - t0) * 1000.0, t0, t1))

        def _pump(self):
            super()._pump()
            self.takes.append((self.last_take_frame_ms, time.perf_counter()))

    view = TimedView()
    session = FakeSession()
    view.attach_session(session)
    view.show()
    QTest.qWait(120)
    view.resize(int(120 * view._cell_w + view._sb.sizeHint().width()),
                int(40 * view._cell_h))
    QTest.qWait(200)
    session.push(b"warmup\r\n")
    QTest.qWait(1000)
    fixture = (ROOT / "vmgui" / "tests" / "fixtures" / "term" / "htop.raw").read_bytes()
    line = (b"\x1b[32m0123456789 abcdefghij \xe4\xb8\xad\xe6\x96\x87 "
            b"\x1b[1;31mRED\x1b[0m\r\n")
    chunk = (line * 40)[:4096]
    if args.warm_full:
        session.push(chunk)
        QTest.qWait(600)
    view.paints.clear()
    view.takes.clear()

    stop = threading.Event()

    def feeder():
        sent = 0
        while not stop.is_set():
            if args.mode == "idle":
                time.sleep(0.05)
            elif args.mode == "htop":
                session.push(fixture)
                time.sleep(0.05)
            else:
                session.push(chunk)
                sent += len(chunk)
                if sent >= 1024 * 1024:
                    break
                time.sleep(0.01)

    thread = threading.Thread(target=feeder, daemon=True)
    t_origin = time.perf_counter()
    thread.start()

    late = []
    late_rows = []
    gcs = []
    gc_start = {}

    def gc_cb(phase, info):
        if phase == "start":
            gc_start["t"] = time.perf_counter()
            gc_start["gen"] = info.get("generation")
        else:
            t0 = gc_start.get("t")
            if t0 is not None:
                gcs.append((gc_start.get("gen"), (time.perf_counter() - t0) * 1000.0,
                            t0))
            gc_start.clear()

    gc.collect()
    gc.callbacks.append(gc_cb)
    cpu = []
    hb = QTimer()
    hb.setInterval(10)
    beat_time = [time.perf_counter()]
    cpu_mark = [time.perf_counter(), time.process_time()]

    def beat():
        now, cpu_now = time.perf_counter(), time.process_time()
        lateness = (now - beat_time[0] - 0.010) * 1000.0
        late.append(lateness)
        late_rows.append((lateness, beat_time[0], now))
        beat_time[0] = now
        dt = now - cpu_mark[0]
        if dt >= 0.1:
            cpu.append((cpu_now - cpu_mark[1]) / dt * 100.0)
            cpu_mark[:] = [now, cpu_now]

    hb.timeout.connect(beat)
    hb.start()
    QTimer.singleShot(int(args.seconds * 1000), app.quit)
    app.exec()
    stop.set()
    thread.join(timeout=2)

    def stats(xs):
        if not xs:
            return (0.0, 0.0, 0.0)
        s = sorted(xs)
        return (statistics.median(s), s[int(len(s) * 0.99) - 1], s[-1])

    pm, pp99, pmax = stats([x[0] for x in view.paints])
    tm, tp99, tmax = stats([x[0] for x in view.takes])
    print(f"mode={args.mode} seconds={args.seconds}")
    print(f"paint_n={len(view.paints)} median={pm:.3f}ms p99={pp99:.3f}ms max={pmax:.3f}ms")
    print(f"take_n={len(view.takes)} median={tm:.3f}ms p99={tp99:.3f}ms max={tmax:.3f}ms")
    print("top_paints")
    for ms, t0, t1 in sorted(view.paints, reverse=True)[:5]:
        print(f"  paint={ms:.1f}ms at={t0 - t_origin:.3f}s")
    print("top_takes")
    for ms, t in sorted(view.takes, reverse=True)[:5]:
        print(f"  take={ms:.1f}ms at={t - t_origin:.3f}s")
    print(f"heartbeat_n={len(late)} max_late={max(late) if late else 0:.3f}ms "
          f"p99_late={sorted(late)[int(len(late)*0.99)-1] if late else 0:.3f}ms")
    print(f"cpu_peak={max(cpu) if cpu else 0:.1f}% cpu_avg={sum(cpu)/len(cpu) if cpu else 0:.1f}%")
    by_gen = {}
    for gen, ms, _t in gcs:
        by_gen.setdefault(gen, []).append(ms)
    for gen in sorted(by_gen):
        xs = sorted(by_gen[gen])
        p99 = xs[int(len(xs) * 0.99) - 1] if xs else 0.0
        print(f"gc_gen{gen}_n={len(xs)} median={statistics.median(xs):.3f}ms "
              f"p99={p99:.3f}ms max={xs[-1]:.3f}ms")
    # 每次 >50 ms 的停顿，列出重叠的 GC / paint / take，别再只看“之前最近一次”。
    pauses = [(ms, t0, t1) for ms, t0, t1 in late_rows if ms > 50.0]
    print(f"pauses_gt50_n={len(pauses)}")
    for ms, p0, p1 in pauses[:6]:
        print(f"  pause={ms:.1f}ms at={p0 - t_origin:.3f}s..{p1 - t_origin:.3f}s")
        for gen, dur, g0 in gcs:
            if p0 - 0.005 <= g0 <= p1:
                print(f"    gc gen{gen} {dur:.1f}ms at={g0 - t_origin:.3f}s")
        for pms, q0, q1 in view.paints:
            if q1 >= p0 and q0 <= p1 and pms > 20:
                print(f"    paint {pms:.1f}ms at={q0 - t_origin:.3f}s")
        for tms, qt in view.takes:
            if p0 <= qt <= p1 and tms > 10:
                print(f"    take {tms:.1f}ms at={qt - t_origin:.3f}s")
    gc.callbacks.remove(gc_cb)
    view.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
