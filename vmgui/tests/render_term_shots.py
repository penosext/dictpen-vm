"""真实平台截图脚本（不要设 QT_QPA_PLATFORM=offscreen）。

  python vmgui/tests/render_term_shots.py
  python vmgui/tests/render_term_shots.py --scale 1.25
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "vmgui" / "tests" / "fixtures" / "term"
# T2.1 E1：截图是渲染产物，不进仓库；vm/ 已被 .gitignore 覆盖。
OUT = ROOT / "vm" / "scratch" / "term-shots"

FONT_FILES = (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc",
              r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\consola.ttf")


def _load_render_fonts(app, err) -> None:
    """U4c H3.1：渲染前注册中文字体；缺字直接失败，别再输出一屏方框。"""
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
    ap.add_argument("--scale", type=float, default=None)
    ap.add_argument("--nohint", action="store_true")
    ap.add_argument("--dump-cols", action="store_true",
                    help="D1：逐列打印 | 的墨迹重心偏差")
    ap.add_argument("--anchor", type=int, default=None,
                    help="T2.5：每 N 格重新锚定")
    ap.add_argument("--only-centroid", action="store_true",
                    help="只跑列重心测量")
    args = ap.parse_args(argv)
    if args.scale:
        os.environ["QT_SCALE_FACTOR"] = str(args.scale)
    os.environ.pop("QT_QPA_PLATFORM", None)

    sys.path.insert(0, str(ROOT))
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from vmgui.console.term_view import TerminalView
    from vmgui.term import FakeSession

    if args.anchor:
        TerminalView.ANCHOR_CELLS = args.anchor

    app = QApplication([])
    _load_render_fonts(app, sys.stderr)
    OUT.mkdir(parents=True, exist_ok=True)
    scale = args.scale or 1.0

    def make_view(cols=80, rows=24):
        v = TerminalView()
        # T3 0.3：渲染确定性 —— 关掉光标闪烁（reduce_motion），两次运行逐像素一致。
        v.reduce_motion = True
        v._cursor_blink = False
        v._blink.stop()
        v._blink_on = True
        if args.nohint:
            from PySide6.QtGui import QFont
            v._base_font.setHintingPreference(QFont.PreferNoHinting)
            v._recompute_metrics()
        s = FakeSession()
        v.attach_session(s)
        v.show()
        QTest.qWait(120)
        w = int(cols * v._cell_w + v._sb.sizeHint().width() + 2)
        h = int(rows * v._cell_h + 2)
        v.resize(w, h)
        QTest.qWait(200)
        return v, s

    def save(view, name):
        path = OUT / name
        view.grab().save(str(path))
        print("saved", path)

    # 1) 五个夹具
    if not args.only_centroid:
        for name, raw_name in (("vi", "vi_enter.raw"), ("top", "top.raw"),
                               ("htop", "htop.raw"), ("less", "less.raw"),
                               ("watch", "watch.raw")):
            v, s = make_view()
            s.push((FIX / raw_name).read_bytes())
            QTest.qWait(250)
            save(v, f"fixture_{name}_{int(scale*100)}.png")
            v.close()

    # 2) 列线 / 数字
    v, s = make_view()
    line = "|" * 80
    data = "\x1b[H" + "\r\n".join([line] * 23 + [line])
    s.push(data.encode())
    QTest.qWait(250)
    save(v, f"columns_{int(scale*100)}.png")
    # T2.3 B10'：真实光栅化下量 | 的墨迹重心，与格子中心比较。
    img = v.grab().toImage()
    # 期望坐标必须用真实 DPR；img.width()/v.width() 在 1.25 档会被
    # 设备像素取整拉低约 0.001，80 列累积出 0.5px 的假斜率。
    ratio = v.devicePixelRatioF()
    cw, ch = v._cell_w, v._cell_h
    devs = []
    for col in range(0, 80):
        xs = []
        x0 = int(col * cw * ratio)
        x1 = int((col + 1) * cw * ratio)
        for x in range(x0, min(x1, img.width())):
            for y in range(0, int(ch * ratio)):
                c = img.pixelColor(x, y)
                if c.red() + c.green() + c.blue() > 180:
                    xs.append(x)
        if not xs:
            print(f"centroid scale={scale} col={col} NO_INK")
            continue
        cx = sum(xs) / len(xs)
        want = (col + 0.5) * cw * ratio
        devs.append(cx - want)
        if args.dump_cols:
            print(f"col={col:02d} dev={cx - want:+.2f}px")
    if devs:
        n = len(devs)
        mean = sum(devs) / n
        slope = (sum((i - (n - 1) / 2) * d for i, d in enumerate(devs))
                 / sum((i - (n - 1) / 2) ** 2 for i in range(n)))
        print(f"centroid scale={scale} dpr={v.devicePixelRatioF():.3f} "
              f"nohint={int(args.nohint)} cell_w={cw:.4f} n={n} "
              f"min={min(devs):.2f} max={max(devs):.2f} "
              f"mean={mean:.2f} slope={slope:.4f}px/col")
        if args.dump_cols:
            print("all_devs=" + ",".join(f"{d:+.2f}" for d in devs))
    v.close()

    if args.only_centroid:
        print("scale", scale, "anchor", args.anchor, "done")
        return 0

    # 3) 属性 / 中文 / 16 色 / 256 色
    v, s = make_view()
    lines = [
        "中文宽字符：词典笔终端",
        "\x1b[1mBOLD 粗体\x1b[0m  \x1b[4mUNDER 下划线\x1b[0m  \x1b[7mREVERSE 反显\x1b[0m",
        "\x1b[31mred\x1b[32mgreen\x1b[33myellow\x1b[34mblue\x1b[35mmagenta\x1b[36mcyan\x1b[37mwhite\x1b[0m",
        "\x1b[90mgray\x1b[91mbright-red\x1b[92mbright-green\x1b[93mbright-yellow\x1b[0m",
        "\x1b[38;5;196m256-196\x1b[38;5;46m256-46\x1b[38;5;21m256-21\x1b[0m",
        "\x1b[48;5;21m\x1b[38;5;226mBG21 FG226\x1b[0m",
        "\x1b[1;4;31mBOLD+UNDER+RED\x1b[0m",
    ]
    s.push(("\x1b[H" + "\r\n".join(lines)).encode())
    QTest.qWait(250)
    save(v, f"attrs_{int(scale*100)}.png")
    v.close()

    # 4) 三种窗口大小
    for size in ((700, 400), (1000, 620), (1300, 760)):
        v, s = make_view()
        s.push(("\x1b[H" + "\r\n".join(lines)).encode())
        QTest.qWait(150)
        v.resize(*size)
        QTest.qWait(250)
        save(v, f"size_{size[0]}x{size[1]}.png")
        v.close()

    # 5) 聚焦 / 失焦
    v, s = make_view()
    s.push(b"\x1b[Hfocused cursor")
    QTest.qWait(200)
    v.setFocus()
    v._blink_on = True
    v._blink.stop()
    v.update()
    QTest.qWait(50)
    save(v, "focus.png")
    v.clearFocus()
    QTest.qWait(300)
    save(v, "unfocus.png")
    v.close()
    print("scale", scale, "done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
