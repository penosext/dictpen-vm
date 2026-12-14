"""M2 P4：控制台截图的像素比较（HEAD 两遍做噪声基线，工作树一遍）。

render_console_shots 在 HEAD 工作树跑两次（run1/run2）、在拆分后的工作树跑一次：

    python vmgui/tests/render_console_shots.py --scale 1.0 --out vm/scratch/shots/head1
    ... 同上 -> head2 / work（分别在对应工作树里跑）

    python scripts/dev/window_render_compare.py \
        --head1 vm/scratch/shots/head1 --head2 vm/scratch/shots/head2 \
        --work vm/scratch/shots/work

比较口径：`head1 XOR head2` 里变过的字节算「活读数噪声」，工作树允许在这些
字节上不同；噪声之外必须 0 差异。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _load(path):
    from PySide6.QtGui import QImage
    image = QImage(str(path))
    if image.isNull():
        raise SystemExit(f"读不了图片：{path}")
    return image.convertToFormat(QImage.Format_RGBA8888)


def _row(image):
    width, height = image.width(), image.height()
    raw = bytes(image.constBits())
    stride = width * 4
    return width, height, stride, raw


def diff_rows(left, right):
    """逐行 XOR；返回 {行号: set(该行内不同的字节偏移)} 与不同字节总数。"""
    if (left.width(), left.height()) != (right.width(), right.height()):
        raise SystemExit(f"尺寸不同：{left.size()} vs {right.size()}")
    _, height, stride, a = _row(left)
    _, _, _, b = _row(right)
    rows, total = {}, 0
    for y in range(height):
        start, end = y * stride, (y + 1) * stride
        if a[start:end] == b[start:end]:
            continue
        row_a, row_b = a[start:end], b[start:end]
        offsets = {i for i in range(stride) if row_a[i] != row_b[i]}
        rows[y] = offsets
        total += len(offsets)
    return rows, total


def compare(head1, others, work, work_extras=(), ignore_fracs=()):
    """噪声 = HEAD 各次运行与 head1 的差异并集 + 工作树各次运行之间的差异并集。

    `ignore_fracs`：按图像宽高比例给出的矩形（x0,y0,x1,y1），矩形内的差异一律忽略
    （标签栏两侧的渐隐是动画装饰，相位不可复现；M2 P4 报告里单列）。
    """
    noise = {}
    noise_total = 0
    for other in list(others) + list(work_extras):
        base = head1 if other in others else work
        rows, total = diff_rows(base, other)
        noise_total += total
        for y, offsets in rows.items():
            noise.setdefault(y, set()).update(offsets)
    diff, diff_total = diff_rows(head1, work)
    width, height = head1.width(), head1.height()
    boxes = [(int(x0 * width), int(y0 * height), int(x1 * width), int(y1 * height))
             for x0, y0, x1, y1 in ignore_fracs]
    violations = {}
    for y, offsets in diff.items():
        bad = offsets - noise.get(y, set())
        if boxes:
            bad = {i for i in bad if not any(
                bx0 <= i // 4 <= bx1 and by0 <= y <= by1 for bx0, by0, bx1, by1 in boxes)}
        if bad:
            violations[y] = len(bad)
    return noise_total, diff_total, violations


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--head1", required=True)
    ap.add_argument("--head2", required=True)
    ap.add_argument("--head3", default=None,
                    help="可选：HEAD 的第三次运行，用来兜住两遍没撞上的抖动")
    ap.add_argument("--work", required=True)
    ap.add_argument("--work-extra", nargs="*", default=[],
                    help="工作树的额外运行：这些运行之间不稳定的像素也算噪声"
                         "（抽屉滚动条/亚像素布局在同一侧也会抖）")
    ap.add_argument("--ignore-frac", nargs="*", default=[],
                    help="忽略的矩形（相对宽高的 x0,y0,x1,y1）；标签栏渐隐是动画装饰")
    args = ap.parse_args(argv)

    # QImage 的 PNG 插件需要 QGuiApplication
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication([])      # noqa: F841

    head1, work = Path(args.head1), Path(args.work)
    others = [Path(args.head2)] + ([Path(args.head3)] if args.head3 else [])
    work_extras = [Path(path) for path in args.work_extra]
    ignore_fracs = [tuple(float(value) for value in item.split(","))
                    for item in args.ignore_frac]
    scenes = sorted(p.relative_to(head1) for p in head1.rglob("*.png"))
    bad = 0
    print(f"{'场景':46s} {'噪声字节':>10s} {'差异字节':>10s} {'噪声外差异':>10s}")
    for rel in scenes:
        missing = [str(root / rel) for root in others + work_extras + [work]
                   if not (root / rel).exists()]
        if missing:
            print(f"{str(rel):46s} 缺文件：{missing[:2]}")
            bad += 1
            continue
        noise, diff, violations = compare(
            _load(head1 / rel), [_load(root / rel) for root in others],
            _load(work / rel), [_load(root / rel) for root in work_extras],
            ignore_fracs)
        count = sum(violations.values())
        print(f"{str(rel):46s} {noise:10d} {diff:10d} {count:10d}")
        if count:
            bad += 1
            top = sorted(violations.items())[:5]
            print(f"  噪声外差异行（前 5）：{top}")
    print("PASS" if not bad else f"FAIL：{bad} 个场景有噪声外差异")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
