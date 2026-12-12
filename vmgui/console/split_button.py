"""U4e B：分裂按钮（主段 + 箭头段，一个控件两个分段）。

为什么不用 QSS：Qt 的 `QToolButton::menu-button` 只能整块上色，
`:hover/:pressed` 是**整个控件**的伪态 —— 分不出"鼠标在主段"还是"在箭头段"，
更做不到 B1 的"主段禁用、箭头段仍可按"。所以自绘（`paintEvent` + 命中测试），
`defaultAction` / `menu` 的接口保持不变，调用方（`window.py`）不用改。

规格（U4e B1）：箭头段固定 20 逻辑像素（4 px 栅格）；主段与箭头段之间 1 px hairline；
两段同高且与相邻按钮一致（≥28）；外侧圆角 6，内侧不圆；箭头是 painter 画的 chevron
（1.5 px 描边，不依赖字体）；两段各自 hover/pressed；主段禁用时文字用 text_disabled、
箭头与分隔线保持正常；焦点环围绕整个控件；Alt+Down 开菜单。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QToolButton

from . import theme

ARROW_W = 20            # 箭头段宽度（逻辑像素，4 px 栅格）
RADIUS = 6              # 外侧圆角
PAD_X = 8               # 主段左右内边距（4 px 栅格）
PAD_Y = 4
CHEVRON_W = 3.5         # chevron 半宽
CHEVRON_H = 2.5         # chevron 半高
CHEVRON_PEN = 1.5

SEG_NONE, SEG_MAIN, SEG_ARROW = 0, 1, 2


def _c(name: str) -> QColor:
    return QColor(theme.TOKENS[name])


class SplitToolButton(QToolButton):
    """主段跑 default action，箭头段开 menu —— 一个控件、两个分段。"""

    ARROW_W = ARROW_W

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("splitButton")
        self.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.setPopupMode(QToolButton.MenuButtonPopup)
        self.setFocusPolicy(Qt.TabFocus)
        self.setMouseTracking(True)
        self.setText("")
        self._action = None
        self._main_enabled = True
        self._hover = SEG_NONE
        self._pressed = SEG_NONE

    # ---- 接口（与 QToolButton 一致） ---------------------------------- #
    def setDefaultAction(self, action) -> None:      # noqa: N802 (Qt 命名)
        if self._action is not None:
            try:
                self._action.changed.disconnect(self._sync_from_action)
            except (RuntimeError, TypeError):
                pass
        super().setDefaultAction(action)
        self._action = action
        if action is not None:
            action.changed.connect(self._sync_from_action)
        self._sync_from_action()

    def _sync_from_action(self) -> None:
        if self._action is not None:
            self._main_enabled = bool(self._action.isEnabled())
            self.setText(self._action.text())
            self.setToolTip(self._action.toolTip())
        else:
            self._main_enabled = True
        # Qt 的 setDefaultAction 会把 action 的 enabled 直接传给整个按钮，
        # 那会把箭头段一起禁掉（B1 明确要求「文字不可点、菜单可点」）。
        # 连接顺序保证本槽在 Qt 自己的槽之后跑，所以这一句是最终值。
        self.setEnabled(True)
        self.update()

    def main_enabled(self) -> bool:
        return self._main_enabled

    def arrow_rect(self) -> QRectF:
        """箭头段（整块高度，宽度固定 ARROW_W，贴右边缘）。"""
        return QRectF(self.width() - self.ARROW_W, 0,
                      self.ARROW_W, self.height())

    def main_rect(self) -> QRectF:
        """主段（箭头段左边的全部）。"""
        return QRectF(0, 0, max(0, self.width() - self.ARROW_W), self.height())

    def segment_at(self, pos) -> int:
        return SEG_ARROW if pos.x() >= self.width() - self.ARROW_W else SEG_MAIN

    def sizeHint(self) -> QSize:                      # noqa: N802
        fm = QFontMetrics(self.font())
        width = fm.horizontalAdvance(self.text()) + 2 * PAD_X + self.ARROW_W
        height = max(theme.MIN_CONTROL_HEIGHT, fm.height() + 2 * PAD_Y)
        return QSize(width, height)

    def minimumSizeHint(self) -> QSize:               # noqa: N802
        return self.sizeHint()

    # ---- 配色 ---------------------------------------------------------- #
    def _colors(self):
        kind = self.property("kind") or "text"
        if kind == "primary":
            return (_c("accent"), _c("accent_hover"), _c("accent_press"),
                    _c("primary_text"), _c("accent"))
        if kind == "secondary":
            return (_c("bg_raised"), _c("bg_raised"), _c("bg_press_secondary"),
                    _c("text"), _c("hairline"))
        if kind == "danger":
            return (QColor(0, 0, 0, 0), _c("danger_bg_hover"),
                    _c("danger_bg_press"), _c("danger_text"),
                    _c("danger_border"))
        return (QColor(0, 0, 0, 0), _c("bg_raised"), _c("bg_press"),
                _c("text"), _c("hairline"))

    # ---- 绘制 ---------------------------------------------------------- #
    def paintEvent(self, event) -> None:              # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if r.width() <= 0 or r.height() <= 0:
            p.end()
            return
        base, hover, press, text, border = self._colors()
        arrow = self.arrow_rect()
        main = self.main_rect()

        outer = QPainterPath()
        outer.addRoundedRect(r, RADIUS, RADIUS)

        # 1) 整块底（只有外侧圆角）
        p.setPen(Qt.NoPen)
        p.setBrush(base)
        p.drawPath(outer)

        # 2) 分段 hover / pressed：各自裁剪到整块形状里，内侧不会露圆角
        p.save()
        p.setClipPath(outer)
        if self._main_enabled and self._pressed == SEG_MAIN:
            p.fillRect(main, press)
        elif self._main_enabled and self._hover == SEG_MAIN:
            p.fillRect(main, hover)
        elif not self._main_enabled and base.alpha() == 0:
            p.fillRect(main, QColor(0, 0, 0, 0))
        if self._pressed == SEG_ARROW:
            p.fillRect(arrow, press)
        elif self._hover == SEG_ARROW:
            p.fillRect(arrow, hover)
        p.restore()

        # 3) 1 px 分隔线（整高，H 上下各留 1 px 让圆角干净）。
        #    用 fillRect 而不是 drawLine：1 px 线落在小数坐标上会被抗锯齿摊成两列半透明，
        #    B3 的像素断言就找不到"整高连续的一条线"。
        sep_color = _c("hairline_hi") if self._hover == SEG_ARROW else _c("hairline")
        p.fillRect(QRectF(arrow.left(), r.top() + 1, 1, self.height() - 2),
                   sep_color)

        # 4) 外框：**按分段画**。悬停主段时箭头段的边缘像素必须一个都不变（B3），
        #    所以两个分段各自裁剪后画整块轮廓 —— 而不是整块一起提亮。
        kind = self.property("kind") or "text"
        solid = kind in ("primary", "danger")
        main_show = solid or (self._main_enabled
                              and (self._hover == SEG_MAIN
                                   or self._pressed == SEG_MAIN))
        arrow_show = solid or self._hover == SEG_ARROW or self._pressed == SEG_ARROW
        for rect, show in ((main, main_show), (arrow, arrow_show)):
            if not show:
                continue
            p.save()
            p.setClipRect(rect)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(border, 1))
            p.drawPath(outer)
            p.restore()

        # 5) 文字（主段禁用 → text_disabled）
        p.setPen(self._main_enabled and text or _c("text_disabled"))
        p.drawText(main.adjusted(PAD_X, 0, -PAD_X, 0),
                   Qt.AlignCenter, self.text())

        # 6) chevron（永远用正常字色，不随主段禁用）
        pen = QPen(text, CHEVRON_PEN)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        cx, cy = arrow.center().x(), arrow.center().y()
        path = QPainterPath(QPointF(cx - CHEVRON_W, cy - CHEVRON_H))
        path.lineTo(QPointF(cx, cy + CHEVRON_H - 0.5))
        path.lineTo(QPointF(cx + CHEVRON_W, cy - CHEVRON_H))
        p.drawPath(path)

        # 7) 焦点环：围绕整个控件
        if self.hasFocus():
            p.setPen(QPen(_c("focus"), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), RADIUS - 1, RADIUS - 1)
        p.end()

    # ---- 交互 ---------------------------------------------------------- #
    def enterEvent(self, event) -> None:              # noqa: N802
        self._hover = SEG_MAIN
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:              # noqa: N802
        self._hover = SEG_NONE
        self._pressed = SEG_NONE
        self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event) -> None:          # noqa: N802
        seg = self.segment_at(event.position().toPoint())
        if seg != self._hover:
            self._hover = seg
            self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event) -> None:         # noqa: N802
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        self._pressed = self.segment_at(event.position().toPoint())
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:       # noqa: N802
        if event.button() != Qt.LeftButton:
            super().mouseReleaseEvent(event)
            return
        seg = self.segment_at(event.position().toPoint())
        pressed, self._pressed = self._pressed, SEG_NONE
        self.update()
        if seg != pressed:
            event.accept()
            return
        if seg == SEG_ARROW:
            self.showMenu()
        elif self._main_enabled and self._action is not None:
            self._action.trigger()
        event.accept()

    def keyPressEvent(self, event) -> None:           # noqa: N802
        if event.key() == Qt.Key_Down and event.modifiers() & Qt.AltModifier:
            self.showMenu()
            event.accept()
            return
        super().keyPressEvent(event)

    def showMenu(self) -> None:                       # noqa: N802
        if self.menu() is not None:
            self.menu().popup(self.mapToGlobal(
                self.rect().bottomLeft()))
