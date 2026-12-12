"""G1 F1：从一张整帧 PNG 里找出界面区域的外接矩形。

只做检测，不启动虚拟机：
    python scripts/ui_rect.py vm/shots/frame.png
    python scripts/ui_rect.py frame.png --tol 12 --json

判定（G1 F1 修订）：**带外颜色取「帧边缘那几行的主色」**，不是固定的灰/黑名单 ——
p5 的界面本身是黑底（黑框铺满整个宽），把黑色一律当背景会把界面削成"彩色卡片的外接框"
（实测 p5 真帧得到 6,111,932,242，而正确值是 0,107,960,266）。

1. 第一行的主色当上带色，自上而下数"整行都是这个颜色（≥99% 采样点，容差 tol）"的
   连续行数，得到上带高 `t`；下带同理（最后一行主色）得 `b`。
2. `t + b >= 帧高`（整帧纯色或没有带）→ 返回整帧。
3. 在 `[t, 帧高-b)` 里再按列做一次：左/右连续"整列单色"的列剥掉；剥完没宽度就保留整宽。
"""
from __future__ import annotations

import argparse
import json
import sys

SAMPLE_STEP = 4
UNIFORM_RATIO = 0.99


def _near(color, target, tol: int) -> bool:
    return (abs(color.red() - target[0]) <= tol
            and abs(color.green() - target[1]) <= tol
            and abs(color.blue() - target[2]) <= tol)


def _samples(length: int, step: int = SAMPLE_STEP):
    return list(range(0, length, step)) or [0]


def _dominant(image, points):
    """采样点的众数颜色（容差内归并）。"""
    counts: dict[tuple[int, int, int], int] = {}
    for x, y in points:
        c = image.pixelColor(x, y)
        key = (c.red(), c.green(), c.blue())
        counts[key] = counts.get(key, 0) + 1
    return max(counts.items(), key=lambda kv: kv[1])[0]


def _row_uniform(image, y: int, color, tol: int, xs) -> bool:
    hits = sum(1 for x in xs if _near(image.pixelColor(x, y), color, tol))
    return hits >= UNIFORM_RATIO * len(xs)


def _col_uniform(image, x: int, color, tol: int, ys) -> bool:
    hits = sum(1 for y in ys if _near(image.pixelColor(x, y), color, tol))
    return hits >= UNIFORM_RATIO * len(ys)


def detect_ui_rect(image, tol: int = 10) -> tuple[int, int, int, int]:
    """返回 ``(x, y, w, h)``；整帧没有带时返回整帧。"""
    width, height = image.width(), image.height()
    if width <= 0 or height <= 0:
        return 0, 0, width, height
    xs = _samples(width)

    top_color = _dominant(image, [(x, 0) for x in xs])
    bottom_color = _dominant(image, [(x, height - 1) for x in xs])
    t = 0
    while t < height and _row_uniform(image, t, top_color, tol, xs):
        t += 1
    b = 0
    while b < height - t and _row_uniform(image, height - 1 - b, bottom_color,
                                          tol, xs):
        b += 1
    if t + b >= height:
        return 0, 0, width, height

    y0, y1 = t, height - b
    ys = _samples(y1 - y0)
    left_color = _dominant(image, [(0, y) for y in ys])
    right_color = _dominant(image, [(width - 1, y) for y in ys])
    left = 0
    while left < width and _col_uniform(image, left, left_color, tol, ys):
        left += 1
    right = 0
    while right < width - left and _col_uniform(image, width - 1 - right,
                                                right_color, tol, ys):
        right += 1
    if left + right >= width:
        return 0, y0, width, y1 - y0
    return left, y0, width - left - right, y1 - y0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image", help="整帧 PNG（QMP/HMP screendump）")
    ap.add_argument("--tol", type=int, default=10, help="纯色容差（0–255）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)
    from PySide6.QtGui import QImage

    image = QImage(args.image)
    if image.isNull():
        print(f"读不了图片：{args.image}", file=sys.stderr)
        return 1
    x, y, w, h = detect_ui_rect(image, args.tol)
    if args.json:
        print(json.dumps({"x": x, "y": y, "w": w, "h": h,
                          "frame_w": image.width(), "frame_h": image.height()}))
    else:
        print(f"{x},{y},{w},{h}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
