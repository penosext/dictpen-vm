"""U4e C：可横向滚动的标签栏（QTabBar + 自绘 chevron/渐隐 + QStackedWidget）。

为什么不用 QTabWidget 自带的滚动按钮：那是 Qt 私有的 `QTabBarPrivate` 行为，
外观是两个小方块，既不能做渐隐/脉冲，也无法定制命中区域（C2/C3）。这里用
QTabBar（保留它的选择/悬停/焦点语义）+ 一个裁剪容器，滚动是**移动 QTabBar**。

对外接口与 `QTabWidget` 的常用子集一致（window.py 与测试实际用到的）：
`addTab / count / widget / tabText / setTabToolTip / currentIndex / setCurrentIndex /
currentWidget / setCurrentWidget / tabBar / currentChanged`。

动画一律可注入：`TabStrip.step(ms)` 手动推一帧（测试用），生产由 QTimer 驱动；
`reduce_motion=True` 时既不做缓动也不放脉冲（C3）。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QHBoxLayout, QStackedWidget, QTabBar, QVBoxLayout,
                               QWidget)

from . import texts as T
from . import theme

CHEVRON_W = 20                 # 渐隐/cheveron 宽度（逻辑像素）
DRAG_THRESHOLD = 6             # 超过它才算拖动（C2）
WHEEL_STEP = 48               # 一格滚轮滚多少（逻辑像素）
CHEVRON_RATIO = 0.6           # 点 chevron 滚视口宽度的 60%
EASE_MS = 120                 # 缓动时长（C2）
PULSE_CYCLES = 3
PULSE_PERIOD_MS = 1200
PULSE_LOW = 0.4
PULSE_HIGH = 1.0
PULSE_REST = 0.6


def _c(name: str) -> QColor:
    return QColor(theme.TOKENS[name])


class TabFade(QWidget):
    """一侧的渐隐 + chevron。半透明绘制，盖在 QTabBar 之上。"""

    def __init__(self, strip: "TabStrip", side: str, parent=None):
        super().__init__(parent)
        self.strip = strip
        self.side = side                       # "left" | "right"
        self.setObjectName(f"tabFade{side.title()}")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.setCursor(Qt.ArrowCursor)
        self.opacity = 1.0
        tip = (T.TIP_TAB_SCROLL_LEFT_TIP if side == "left"
               else T.TIP_TAB_SCROLL_RIGHT_TIP)
        self.setToolTip(tip)

    def paintEvent(self, event) -> None:       # noqa: N802
        p = QPainter(self)
        p.setOpacity(self.strip.fade_opacity())
        rect = QRect(0, 0, self.width(), self.height())
        grad = QLinearGradient(rect.topLeft(), rect.topRight())
        panel = _c("bg_panel")
        if self.side == "left":
            grad.setColorAt(0.0, panel)
            grad.setColorAt(1.0, QColor(panel.red(), panel.green(), panel.blue(), 0))
        else:
            grad.setColorAt(0.0, QColor(panel.red(), panel.green(), panel.blue(), 0))
            grad.setColorAt(1.0, panel)
        p.fillRect(rect, grad)
        color = _c("text") if self.underMouse() else _c("text_faint")
        pen = QPen(color, 1.5)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        cx, cy = rect.center().x(), rect.center().y()
        path = QPainterPath()
        if self.side == "left":
            path.moveTo(cx + 2, cy - 3.5)
            path.lineTo(cx - 2, cy)
            path.lineTo(cx + 2, cy + 3.5)
        else:
            path.moveTo(cx - 2, cy - 3.5)
            path.lineTo(cx + 2, cy)
            path.lineTo(cx - 2, cy + 3.5)
        p.drawPath(path)
        p.end()

    def enterEvent(self, event) -> None:       # noqa: N802
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:       # noqa: N802
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            step = CHEVRON_RATIO * self.strip.width()
            self.strip.scroll_by(-step if self.side == "left" else step)
            event.accept()
            return
        super().mousePressEvent(event)


class TabStrip(QWidget):
    """QTabBar 的裁剪容器：滚动、拖动、滚轮、chevron、脉冲都在这里。"""

    def __init__(self, bar: QTabBar, parent=None):
        super().__init__(parent)
        self.bar = bar
        bar.setParent(self)
        self.offset = 0.0
        self.reduce_motion = False
        self._drag_start: QPoint | None = None
        self._drag_index = -1
        self._dragging = False
        self._hover_base = 1.0
        self._pulse_t = None                 # 毫秒；None = 不在脉冲
        self._target = 0.0
        self._from = 0.0
        self._elapsed = 0.0
        self._animating = False
        self.fade_left = TabFade(self, "left", self)
        self.fade_right = TabFade(self, "right", self)
        self.fade_left.hide()
        self.fade_right.hide()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(lambda: self.step(16))
        self._active = True
        bar.installEventFilter(self)
        bar.currentChanged.connect(lambda _i: self._on_tab_changed())

    # ---- 几何 ---------------------------------------------------------- #
    def bar_width(self) -> int:
        return max(self.width(), self.bar.sizeHint().width())

    def max_offset(self) -> float:
        return float(max(0, self.bar.sizeHint().width() - self.width()))

    def sync(self) -> None:
        # 标签条高度只由 QTabBar 的 sizeHint 定（一行标签），不许被下面的页区抢走。
        hint = self.bar.sizeHint().height()
        if hint > 0 and self.height() != hint:
            self.setFixedHeight(hint)
        self.bar.resize(self.bar_width(), self.height())
        self.offset = min(self.offset, self.max_offset())
        self._layout_children()
        self.update()
        overflow = self.max_offset() > 0
        if overflow != getattr(self, "_was_overflow", None):
            self._was_overflow = overflow
            if overflow:
                self.pulse()

    def _layout_children(self) -> None:
        self.bar.move(int(-self.offset), 0)
        self.bar.resize(self.bar_width(), self.height())
        for fade, side in ((self.fade_left, "left"), (self.fade_right, "right")):
            fade.setGeometry(0 if side == "left" else self.width() - CHEVRON_W,
                             0, CHEVRON_W, self.height())
            fade.raise_()
        left = self.offset > 0.5
        right = self.offset < self.max_offset() - 0.5
        self.fade_left.setVisible(left and self.width() > 0)
        self.fade_right.setVisible(right and self.width() > 0)
        self._apply_fade_opacity()

    def resizeEvent(self, event) -> None:      # noqa: N802
        self.sync()
        super().resizeEvent(event)

    def eventFilter(self, obj, event):         # noqa: N802
        if obj is not self.bar:
            return False
        kind = event.type()
        if kind == QEvent.KeyPress:
            if self._handle_key(event):
                return True
            return False
        if kind == QEvent.Wheel:
            self._handle_wheel(event)
            return True
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            if self._in_chevron(pos):
                return True                    # chevron 由 TabFade 自己处理
            self._drag_start = pos
            self._drag_index = self.bar.currentIndex()   # 按下**之前**的选中项
            self._dragging = False
            return False
        if kind == QEvent.MouseMove and self._drag_start is not None:
            pos = event.position().toPoint()
            dx = pos.x() - self._drag_start.x()
            if not self._dragging and abs(dx) >= DRAG_THRESHOLD:
                self._dragging = True
                self.bar.setCursor(Qt.ClosedHandCursor)
            if self._dragging:
                self.set_offset(self.offset - dx, animate=False)
                self._drag_start = pos
                return True
            return False
        if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            was_drag = self._dragging
            index = self._drag_index
            self._drag_start = None
            self._dragging = False
            self.bar.unsetCursor()
            if was_drag:
                # 拖动结束不许顺手切标签（C2）：把选择放回按下之前那一个。
                # 恢复选择会发 currentChanged —— 那时**不要**把它当成"键盘切换"去做
                # ensure_visible，否则刚拖出来的位移被一把拉回原处。
                if index >= 0 and index != self.bar.currentIndex():
                    self._restoring = True
                    self.bar.setCurrentIndex(index)
                    self._restoring = False
                return True
            return False
        return False

    def _handle_key(self, event) -> bool:
        """标签栏聚焦时：左右切标签、Ctrl+PgUp/PgDn 循环（C2）。"""
        count = self.bar.count()
        if count == 0:
            return False
        ctrl = bool(event.modifiers() & Qt.ControlModifier)
        key = event.key()
        if ctrl and key in (Qt.Key_PageUp, Qt.Key_PageDown):
            step = -1 if key == Qt.Key_PageUp else 1
            self.bar.setCurrentIndex((self.bar.currentIndex() + step) % count)
            event.accept()
            return True
        if not ctrl and key in (Qt.Key_Left, Qt.Key_Right):
            step = -1 if key == Qt.Key_Left else 1
            index = max(0, min(count - 1, self.bar.currentIndex() + step))
            self.bar.setCurrentIndex(index)
            self.ensure_visible(index)
            event.accept()
            return True
        return False

    def _in_chevron(self, pos: QPoint) -> bool:
        return pos.x() < CHEVRON_W or pos.x() >= self.width() - CHEVRON_W

    # ---- 滚动 ---------------------------------------------------------- #
    def set_offset(self, value: float, animate: bool = True) -> None:
        value = max(0.0, min(float(value), self.max_offset()))
        if self.reduce_motion or not animate:
            self.offset = value
            self._animating = False
            self._layout_children()
            return
        if abs(value - self.offset) < 0.5:
            self.offset = value
            self._layout_children()
            return
        self._from = self.offset
        self._target = value
        self._elapsed = 0.0
        self._animating = True
        if not self._timer.isActive():
            self._timer.start()

    def scroll_by(self, delta: float) -> None:
        self.set_offset(self.offset + delta)

    def step(self, ms: int) -> None:
        """推一帧（测试直接调它；生产由 16 ms 定时器调）。"""
        if not self._active:
            return
        busy = False
        if self._animating:
            self._elapsed += ms
            k = min(1.0, self._elapsed / EASE_MS)
            ease = k * k * (3 - 2 * k)                     # smoothstep
            self.offset = self._from + (self._target - self._from) * ease
            self._layout_children()
            if k >= 1.0:
                self._animating = False
                self.offset = self._target
            else:
                busy = True
        if self._pulse_t is not None:
            self._pulse_t += ms
            cycles = self._pulse_t / PULSE_PERIOD_MS
            if cycles >= PULSE_CYCLES:
                self._pulse_t = None
                self._apply_fade_opacity(rest=True)
            else:
                phase = cycles - int(cycles)
                wave = abs(1 - 2 * phase)                  # 0..1..0
                self._apply_fade_opacity(pulse=PULSE_LOW + (PULSE_HIGH - PULSE_LOW) * wave)
                busy = True
        if not busy and self._timer.isActive():
            self._timer.stop()

    def _apply_fade_opacity(self, pulse: float | None = None,
                            rest: bool = False) -> None:
        if self.reduce_motion:
            value = 1.0
        elif pulse is not None:
            value = pulse
        elif rest:
            value = PULSE_REST
        else:
            value = getattr(self, "_pulse_value", PULSE_REST)
        self._pulse_value = value
        self.fade_left.opacity = value
        self.fade_right.opacity = value
        self.fade_left.update()
        self.fade_right.update()

    def fade_opacity(self) -> float:
        return 1.0 if self.reduce_motion else self._pulse_value

    def pulse(self) -> None:
        if self.reduce_motion:
            self._pulse_t = None
            self._apply_fade_opacity(rest=True)
            return
        self._pulse_t = 0.0
        self._apply_fade_opacity(pulse=PULSE_LOW)
        if not self._timer.isActive():
            self._timer.start()

    def pulse_active(self) -> bool:
        return self._pulse_t is not None

    def set_active(self, active: bool) -> None:
        """窗口失活/隐藏时暂停动画（C3）；回来时接着走。"""
        self._active = bool(active)
        if not self._active:
            self._timer.stop()
        elif (self._animating or self._pulse_t is not None) \
                and not self._timer.isActive():
            self._timer.start()

    def _on_tab_changed(self) -> None:
        if getattr(self, "_restoring", False):
            return
        self.ensure_visible(self.bar.currentIndex())
        if self.max_offset() > 0:
            self.pulse()

    def ensure_visible(self, index: int) -> None:
        if index < 0:
            return
        rect = self.bar.tabRect(index)
        if rect.isNull():
            return
        left, right = rect.left(), rect.right()
        if left < self.offset:
            self.set_offset(left)
        elif right > self.offset + self.width():
            self.set_offset(right - self.width())

    def _handle_wheel(self, event) -> None:
        delta = event.angleDelta().y() or event.angleDelta().x()
        self._wheel_acc = getattr(self, "_wheel_acc", 0.0) + delta / 120.0 * WHEEL_STEP
        step = int(self._wheel_acc)
        if step:
            self._wheel_acc -= step
            self.scroll_by(step)
        event.accept()

    def wheelEvent(self, event) -> None:       # noqa: N802
        self._handle_wheel(event)

    def keyPressEvent(self, event) -> None:    # noqa: N802
        if event.key() in (Qt.Key_Left, Qt.Key_Right):
            step = -1 if event.key() == Qt.Key_Left else 1
            self.bar.setCurrentIndex(max(0, min(self.bar.count() - 1,
                                                self.bar.currentIndex() + step)))
            event.accept()
            return
        super().keyPressEvent(event)


class ScrollableTabs(QWidget):
    """`QTabWidget` 的等价物：TabStrip（标签）+ QStackedWidget（页面）。"""

    currentChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("scrollableTabs")
        self.bar = QTabBar(self)
        self.bar.setObjectName("tabBar")
        self.bar.setExpanding(False)
        self.bar.setDrawBase(False)
        self.bar.setUsesScrollButtons(False)          # C2：Qt 的滚动按钮永不出现
        self.bar.setFocusPolicy(Qt.StrongFocus)
        self.bar.setMovable(False)
        self.strip = TabStrip(self.bar, self)
        self.stack = QStackedWidget(self)
        self.stack.setObjectName("tabStack")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.strip, 0)
        lay.addWidget(self.stack, 1)
        self.bar.currentChanged.connect(self.stack.setCurrentIndex)
        self.bar.currentChanged.connect(self.currentChanged.emit)

    # ---- QTabWidget 常用子集 ------------------------------------------- #
    def addTab(self, widget, text: str) -> int:       # noqa: N802
        index = self.stack.addWidget(widget)
        self.bar.addTab(text)
        self.strip.sync()
        if self.bar.currentIndex() < 0:
            self.bar.setCurrentIndex(0)
        return index

    def insertTab(self, index: int, widget, text: str) -> int:   # noqa: N802
        raise NotImplementedError("控制台没有用到 insertTab")

    def removeTab(self, index: int) -> None:          # noqa: N802
        self.stack.removeWidget(self.stack.widget(index))
        self.bar.removeTab(index)

    def count(self) -> int:
        return self.bar.count()

    def widget(self, index: int):
        return self.stack.widget(index)

    def tabText(self, index: int) -> str:              # noqa: N802
        return self.bar.tabText(index)

    def setTabText(self, index: int, text: str) -> None:   # noqa: N802
        self.bar.setTabText(index, text)
        self.strip.sync()

    def setTabToolTip(self, index: int, text: str) -> None:  # noqa: N802
        self.bar.setTabToolTip(index, text)

    def tabToolTip(self, index: int) -> str:           # noqa: N802
        return self.bar.tabToolTip(index)

    def tabBar(self) -> QTabBar:                       # noqa: N802
        return self.bar

    def currentIndex(self) -> int:                     # noqa: N802
        return self.bar.currentIndex()

    def setCurrentIndex(self, index: int) -> None:     # noqa: N802
        self.bar.setCurrentIndex(index)

    def currentWidget(self):                           # noqa: N802
        return self.stack.currentWidget()

    def setCurrentWidget(self, widget) -> None:        # noqa: N802
        index = self.stack.indexOf(widget)
        if index >= 0:
            self.bar.setCurrentIndex(index)

    def indexOf(self, widget) -> int:                  # noqa: N802
        return self.stack.indexOf(widget)

    def set_drawer_width_hint(self) -> int:
        return self.bar.sizeHint().width()
