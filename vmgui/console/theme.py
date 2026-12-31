"""控制台的视觉令牌 + QSS 皮肤（`38-modern-ui.md` §2(a)，决策 #65）。

**这里只有样式，没有任何逻辑** —— QSS 就是 CSS 语法（选择器 / 盒模型 / `border-radius` /
伪态 `:hover`/`:checked`/`:disabled`），改一个文件就能改全局。三条纪律照 `16` 抄：

* 无发光、无彩色块、无渐变卡片；分隔靠 **hairline**（1 px 线），不靠投影；
* **单一强调色**（`accent`），只给"当前选中 / 焦点"用；
* 语义色（`danger`/`warn`）只留给**真状态**（故障/降级），不做装饰。

用法：`theme.apply(app)` —— 只在控制台模式调（`__main__.py`），
**不碰** vmgui CLI 那侧的窗口手感（同决策 #29 的理由：那是别人的入口）。

Qt 的 QSS **没有** flex/grid、`:has()`、`transition`、`box-shadow` —— 这里也一个都没用；
排版仍由 Qt 布局器拼，本文件只管"长什么样"。间距只走 4 px 栅格，字号只走 12/13/15。
"""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette

# U3 D1：间距只走 4 px 栅格，字号只走 12/13/15，控件最小高度 28。
SPACING = (4, 8, 12, 16, 24)
FONT_SIZES = (12, 13, 15)
MIN_CONTROL_HEIGHT = 28

# --------------------------------------------------------------------------- #
# 令牌：颜色 / 间距 / 圆角 / 字号。想调皮肤只改这一块。
# --------------------------------------------------------------------------- #
TOKENS = {
    "bg":         "#1b1d20",     # 窗口底
    "bg_panel":   "#202327",     # 状态栏 / 抽屉
    "bg_raised":  "#26292e",     # 悬停 / 次按钮
    "bg_sunken":  "#141619",     # 日志格（比窗口更沉，让文字浮出来）
    "bg_press":   "#2d3137",
    "bg_press_secondary": "#22262b",
    "bg_tooltip": "#2b2f35",
    "hairline":   "#34383e",     # 唯一的分隔手段
    "hairline_hi": "#4a5057",    # 悬停时才提亮的那条线
    "hairline_off": "#2f343a",   # 禁用件的线（比 hairline 更沉，但仍看得见）
    "text":       "#e8eaed",
    "text_muted": "#9aa0a6",
    "text_faint": "#868c93",     # 弱化（信息位、说明文字）
    "text_code":  "#c9ced4",     # 日志/命令格的等宽正文
    # 禁用件的字色单独一枚：深色底上只降不透明度会让「启动」几乎看不见。
    # 对 @bg_raised / @bg_panel 为 3.0–3.6:1，且比 @text_faint 低至少 1.0。
    "text_disabled": "#6c727a",
    "accent":     "#5b8def",     # 单一强调：选中 / 焦点
    "accent_hover": "#6f9bf2",
    "accent_press": "#4f7fd8",
    "primary_text": "#0d1117",
    "danger":     "#e5484d",     # 真故障（不进装饰）
    "danger_text": "#ff7a7f",
    "danger_border": "#e5484d",
    "danger_bg_hover": "#3a2326",
    "danger_bg_press": "#452a2d",
    "warn":       "#d7a13b",     # 降级
    "success":    "#4ec07a",
    "focus":      "#ffffff",
    "border_control": "#6b727c",  # 输入框/复选框/滑杆槽
    "selection_bg": "#2f5fbf",
    "selection_text": "#ffffff",
    "term_cursor": "#5b8def",      # 终端光标（对 bg_sunken 5.9:1）
    "term_selection": "#2f5fbf",   # 终端选区底（text 叠在其上 5.0:1）
    "scrollbar":  "#3a3f46",
    "mono":       "'Cascadia Mono', Consolas, 'DejaVu Sans Mono', monospace",
    "ui":         "'Segoe UI', 'Microsoft YaHei UI', 'PingFang SC', sans-serif",
    "fs":         f"{FONT_SIZES[1]}px",
    "fs_small":   f"{FONT_SIZES[0]}px",
    "fs_title":   f"{FONT_SIZES[2]}px",
    "sp_4":       f"{SPACING[0]}px",
    "sp_8":       f"{SPACING[1]}px",
    "sp_12":      f"{SPACING[2]}px",
    "sp_16":      f"{SPACING[3]}px",
    "sp_24":      f"{SPACING[4]}px",
    "control_min": f"{MIN_CONTROL_HEIGHT}px",
}

# --------------------------------------------------------------------------- #
# QSS 本体。`@name` 是令牌占位符，`stylesheet()` 里替换（用 `.format()` 要转义
# QSS 的每一对花括号，用 replace 更清楚）。
# --------------------------------------------------------------------------- #
_QSS = """
QMainWindow, QDialog { background: @bg; }
QWidget { color: @text; font-family: @ui; font-size: @fs; }

/* ---- 工具条：动词都在这里，收敛成一行 ---- */
QToolBar { background: @bg; border: 0; border-bottom: 1px solid @hairline;
           padding: @sp_4 @sp_4; spacing: 0; }
QToolBar::separator { background: @hairline; width: 1px; margin: @sp_4 @sp_4; }
QToolBar QToolButton { color: @text; background: transparent;
                       border: 1px solid transparent; border-radius: 6px;
                       padding: @sp_4 @sp_4; min-height: @control_min; }
QToolBar QToolButton:hover { background: @bg_raised; border-color: @hairline; }
QToolBar QToolButton:pressed { background: @bg_press; }
QToolBar QToolButton:checked { color: @text; background: @bg_raised;
                               border-color: @hairline_hi; }
QToolBar QToolButton:disabled { color: @text_disabled; background: transparent;
                                border-color: transparent; }
QToolBar QToolButton:checked:disabled { color: @text_disabled;
                                        border-color: @hairline_off; }

/* ---- 状态栏：一行读数，形状（前缀/尾注）比颜色重要 ---- */
QStatusBar { background: @bg_panel; border-top: 1px solid @hairline; }
QStatusBar::item { border: 0; }
QStatusBar QLabel { color: @text_muted; font-size: @fs_small; padding-left: @sp_8; }

/* `39` §2 #3：我们自己量的取帧读数 —— 弱化到不抢动词（U4b 起在状态栏右侧） */
QLabel#rate { color: @text_faint; font-size: @fs_small; padding-right: @sp_12; }
/* U4b 1.3：状态栏徽标 = 圆点 + 文字；圆点不吃 QLabel 的左内边距。 */
QStatusBar QLabel#statusDot { padding: 0; }
QStatusBar QLabel#statusBadgeText { padding-left: 0; }
QStatusBar QWidget#statusBadges { background: transparent; }

/* ---- 右抽屉：标签页当"分段控件"用 ---- */
QWidget#drawer { background: @bg_panel; border-left: 1px solid @hairline; }
/* 抽屉顶上的「暂停画面」开关：选中用**中性灰**填充，不引颜色（#16 / `39` §5 #10） */
QCheckBox { color: @text_muted; font-size: @fs_small; min-height: @control_min; }
QCheckBox::indicator { width: @sp_12; height: @sp_12; background: @bg_sunken;
                       border: 1px solid @border_control; border-radius: 3px; }
QCheckBox::indicator:checked { background: @text_muted; border-color: @text_muted; }
QCheckBox::indicator:disabled { background: transparent; border-color: @hairline_off; }
QTabWidget::pane { border: 0; border-top: 1px solid @hairline; background: @bg_panel; }
/* U4e C：标签页不再用 QTabWidget（换成 ScrollableTabs），页区自己画那条 hairline */
QWidget#tabStack { background: @bg_panel; border-top: 1px solid @hairline; }
/* U4e C1：横向内边距 12 → 8（仍在 4 px 栅格上）。七个标签 376 → 320 逻辑像素，
   默认侧栏 347 宽下放得下 —— 默认不出现滚动；窄侧栏仍有滚动能力（见 tabs.py）。 */
QTabBar::tab { background: transparent; color: @text_muted; padding: @sp_8 @sp_8;
               border: 0; border-bottom: 2px solid transparent; min-height: @control_min; }
QTabBar::tab:hover { color: @text; }
QTabBar::tab:selected { color: @text; border-bottom-color: @accent; }

/* ---- 日志格 / 命令行：等宽、沉底、无边框 ---- */
QPlainTextEdit { background: @bg_sunken; color: @text_code; border: 0;
                 font-family: @mono; font-size: @fs_small; padding: @sp_8;
                 selection-background-color: @selection_bg;
                 selection-color: @selection_text; min-height: @control_min; }
/* U4a.1 B2：日志页的最小可读区；QSS 的 min-height 优先于 setMinimumHeight */
QPlainTextEdit#pageLog { min-height: 120px; }
QLineEdit { background: @bg_sunken; color: @text; border: 2px solid @border_control;
            border-radius: 6px; padding: @sp_8 @sp_12; font-family: @mono;
            font-size: @fs_small; margin: @sp_8; min-height: @control_min; }
QLineEdit:disabled { color: @text_disabled; border-color: @hairline_off; }
QDialog#miniappDevelopment QLineEdit { margin: 0; padding: @sp_4 @sp_8; }
QDialog#miniappDevelopment QPushButton { padding: @sp_4 @sp_12; }
QDialog#miniappDevelopment QCheckBox::indicator:checked {
    background: @accent; border-color: @accent; }

/* ---- 列表 / 滑杆：深色底上的默认件也要跟着皮肤走 ---- */
QListWidget { background: @bg_sunken; color: @text; border: 1px solid @hairline;
              border-radius: 6px; min-height: @control_min; }
QListWidget { background: @bg_sunken; selection-background-color: @bg_raised;
              selection-color: @text; }
QListWidget::item { padding: @sp_4 @sp_8; border-radius: 4px; }
QListWidget::item:hover { background: @bg_panel; }
QListWidget::item:selected { background: @bg_raised; color: @text; }
QSlider { min-height: @control_min; border: 2px solid transparent; }
QSlider::groove:horizontal { height: 4px; background: @bg_sunken;
                             border: 1px solid @border_control; border-radius: 2px; }
QSlider::sub-page:horizontal { background: @accent; border-radius: 2px; }
QSlider::add-page:horizontal { background: @bg_sunken; border-radius: 2px; }
QSlider::handle:horizontal { width: @sp_12; margin: -@sp_4 0; background: @text_muted;
                             border: 1px solid @border_control; border-radius: 6px; }
QSlider::handle:horizontal:hover { background: @text; }
QSlider:disabled { color: @text_disabled; }

/* ---- 按钮四档：secondary 默认，其余由 kind 属性提权 ---- */
QPushButton { background: @bg_raised; color: @text; border: 1px solid @hairline;
              border-radius: 6px; padding: @sp_8 @sp_16; min-height: @control_min; }
QPushButton:hover { background: @bg_press; border-color: @hairline_hi; }
QPushButton:pressed { background: @bg_press_secondary; }
QPushButton:disabled, QPushButton:disabled:hover { color: @text_disabled;
              border-color: @hairline_off; background: transparent; }

QPushButton[kind="text"] { background: transparent; border-color: transparent; }
QPushButton[kind="text"]:hover { background: @bg_raised; border-color: @hairline; }
QPushButton[kind="text"]:pressed { background: @bg_press; }
QPushButton[kind="text"]:disabled,
QPushButton[kind="text"]:disabled:hover { background: transparent;
              border-color: transparent; color: @text_disabled; }

QPushButton[kind="primary"] { background: @accent;
              color: @primary_text; border-color: @accent; font-weight: 600; }
QPushButton#primary { background: @accent; color: @primary_text;
              border-color: @accent; font-weight: 600; }
QPushButton[kind="primary"]:hover { background: @accent_hover;
              border-color: @accent_hover; }
QPushButton#primary:hover { background: @accent_hover;
              border-color: @accent_hover; }
QPushButton[kind="primary"]:pressed { background: @accent_press;
              border-color: @accent_press; }
QPushButton#primary:pressed { background: @accent_press;
              border-color: @accent_press; }
QPushButton[kind="primary"]:disabled,
QPushButton[kind="primary"]:disabled:hover { background: transparent;
              color: @text_disabled; border-color: @hairline_off; }
QPushButton#primary:disabled, QPushButton#primary:disabled:hover {
              background: transparent; color: @text_disabled;
              border-color: @hairline_off; }

QPushButton[kind="danger"] { background: transparent; color: @danger_text;
              border-color: @danger_border; }
QPushButton[kind="danger"]:hover { background: @danger_bg_hover;
              border-color: @danger_border; }
QPushButton[kind="danger"]:pressed { background: @danger_bg_press;
              border-color: @danger_border; }
QPushButton[kind="danger"]:disabled,
QPushButton[kind="danger"]:disabled:hover { background: transparent;
              color: @text_disabled; border-color: @hairline_off; }

QToolButton[kind="secondary"] { background: @bg_raised; color: @text;
              border: 1px solid @hairline; border-radius: 6px;
              padding: @sp_4 @sp_12; min-height: @control_min; }
QToolButton[kind="text"] { background: transparent; border-color: transparent; }
QToolButton[kind="text"]:hover { background: @bg_raised; border-color: @hairline; }
QToolButton[kind="primary"] { background: @accent; color: @primary_text;
              border: 1px solid @accent; border-radius: 6px;
              padding: @sp_4 @sp_12; min-height: @control_min; }
QToolButton[kind="primary"]:hover { background: @accent_hover;
              border-color: @accent_hover; }
QToolButton[kind="danger"] { background: transparent; color: @danger_text;
              border: 1px solid @danger_border; border-radius: 6px;
              padding: @sp_4 @sp_12; min-height: @control_min; }
QToolButton[kind="danger"]:hover { background: @danger_bg_hover; }
QToolButton[kind="primary"]:disabled, QToolButton[kind="danger"]:disabled,
QToolButton[kind="secondary"]:disabled, QToolButton[kind="text"]:disabled {
              background: transparent; color: @text_disabled;
              border-color: @hairline_off; }

/* 工具条里的 QToolButton 还叠着 `QToolBar QToolButton`；这里用同等前缀把档位提上来 */
QToolBar QToolButton[kind="secondary"] { background: @bg_raised; color: @text;
              border-color: @hairline; }
QToolBar QToolButton[kind="secondary"]:hover { background: @bg_press;
              border-color: @hairline_hi; }
QToolBar QToolButton[kind="secondary"]:pressed { background: @bg_press_secondary; }
QToolBar QToolButton[kind="text"] { background: transparent;
              border-color: transparent; }
QToolBar QToolButton[kind="text"]:hover { background: @bg_raised;
              border-color: @hairline; }
QToolBar QToolButton[kind="primary"] { background: @accent; color: @primary_text;
              border-color: @accent; }
QToolBar QToolButton[kind="primary"]:hover { background: @accent_hover;
              border-color: @accent_hover; }
QToolBar QToolButton[kind="primary"]:pressed { background: @accent_press;
              border-color: @accent_press; }
QToolBar QToolButton[kind="danger"] { background: transparent;
              color: @danger_text; border-color: @danger_border; }
QToolBar QToolButton[kind="danger"]:hover { background: @danger_bg_hover; }
QToolBar QToolButton[kind="danger"]:pressed { background: @danger_bg_press; }
QToolBar QToolButton[kind="primary"]:disabled,
QToolBar QToolButton[kind="danger"]:disabled,
QToolBar QToolButton[kind="secondary"]:disabled,
QToolBar QToolButton[kind="text"]:disabled { background: transparent;
              color: @text_disabled; border-color: @hairline_off; }
QToolBar QToolButton:focus { border: 2px solid @focus; }
/* U4a 1.7：「⋯」只有文字，不要 Qt 再画一颗菜单箭头（真窗里会叠成两行）。 */
QToolButton#overflowBtn::menu-indicator { image: none; }

/* ---- 焦点环：QSS 没有 outline，统一用 2px 实线 ---- */
QPushButton:focus, QToolButton:focus, QLineEdit:focus, QPlainTextEdit:focus,
QListWidget:focus, QCheckBox:focus, QSlider:focus, QTabBar:focus {
              border: 2px solid @focus; }

/* ---- 空态正文：标题重、正文轻（`31-console-copy.md` §3 的排版） ---- */
QLabel#emptyTitle { font-size: @fs_title; font-weight: 600; color: @text; }
QLabel#emptyBody { color: @text_muted; font-size: @fs_small; }
/* 抽屉「guest 应用」页的首行（决策 #75）：身份/热点是**信息位**，弱化但不隐身 */
QLabel#identityNote { color: @text_muted; font-size: @fs_small;
                      padding: @sp_8 @sp_12; border-bottom: 1px solid @hairline; }
/* 「文件」页（`42` §2）：小节标题用弱化大写感，剩余空间那行单独提一档（它不是装饰） */
QLabel#fileSection { color: @text_faint; font-size: @fs_small; padding-top: @sp_8; }
QLabel#spaceNote { color: @text_muted; font-size: @fs_small;
                   padding: 0 0 @sp_8 0; border-bottom: 1px solid @hairline; }

/* ---- 滚动条 / 提示 / 菜单 ---- */
/* U4c H1：QScrollArea 的容器与视口必须有令牌底色 —— 离屏/真实平台默认调色板的
   Window 是浅灰，页面底部会露出一条浅灰横带。 */
QScrollArea#pageScroll { background: @bg_panel; border: 0; }
QScrollArea#pageScroll > QWidget#qt_scrollarea_viewport { background: @bg_panel; }
QWidget[pageSurface="panel"] { background: @bg_panel; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: @scrollbar; border-radius: 5px;
                              min-height: @sp_24; }
QScrollBar::handle:vertical:hover { background: @hairline_hi; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: @bg_panel; }
/* U4a.1 B2：横向滚动条也用同一套令牌，别让 QScrollArea 露出白色默认条 */
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0; }
QScrollBar::handle:horizontal { background: @scrollbar; border-radius: 5px;
                                min-width: @sp_24; }
QScrollBar::handle:horizontal:hover { background: @hairline_hi; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: @bg_panel; }
QToolTip { background: @bg_tooltip; color: @text; border: 1px solid @hairline;
           padding: @sp_4 @sp_8; }
QMenu { background: @bg_panel; color: @text; border: 1px solid @hairline;
        padding: @sp_4; }
QMenu::item { padding: @sp_4 @sp_16; border-radius: 4px; }
QMenu::item:selected { background: @bg_raised; }
QMenu::separator { height: 1px; background: @hairline; margin: @sp_4 @sp_8; }
QWidget#terminalPanel { background: @bg_panel; border-top: 1px solid @hairline; }
QFrame#termBanner { background: @bg_raised; border: 1px solid @hairline;
                    border-radius: 4px; }
QLabel#termStatusDot { min-width: 8px; max-width: 8px; min-height: 8px;
                       max-height: 8px; border-radius: 4px; background: @text_faint; }
QLabel#termStatusDot[state="connected"] { background: @success; }
QLabel#termStatusDot[state="connecting"] { background: @warn; }
QLabel#termStatusDot[state="failed"] { background: @danger; }
QLabel#termHint { color: @text_faint; }
"""


def tokens() -> dict:
    return dict(TOKENS)


def stylesheet() -> str:
    """令牌替换后的 QSS 串。纯函数，可直接单测。

    **按名字长度倒序替换** —— 令牌名互为前缀（`fs` / `fs_small`、`bg` / `bg_panel`、
    `text` / `text_muted`），正序替换会让 `@fs` 先吃掉 `@fs_small` 的开头，变成
    `13px_small` 这种非法值 → 那条声明被 Qt 静默丢掉（离屏实测：日志格因此仍是白底）。
    """
    out = _QSS
    for key in sorted(TOKENS, key=len, reverse=True):
        out = out.replace("@" + key, TOKENS[key])
    return out


def palette() -> QPalette:
    """U4d B1：完整调色板。浅色系统主题下也按令牌兜底。

    QSS 只覆盖写了背景的控件；QScrollArea 之类会 `autoFillBackground` 的
    容器、以及以后新增的控件，最终都会落到这里取 Window / Base。
    """
    pal = QPalette()
    pairs = (
        (QPalette.Window, "bg"),
        (QPalette.WindowText, "text"),
        (QPalette.Base, "bg_sunken"),
        (QPalette.AlternateBase, "bg_panel"),
        (QPalette.Text, "text"),
        (QPalette.Button, "bg_raised"),
        (QPalette.ButtonText, "text"),
        (QPalette.BrightText, "text"),
        (QPalette.Highlight, "accent"),
        (QPalette.HighlightedText, "primary_text"),
        (QPalette.ToolTipBase, "bg_tooltip"),
        (QPalette.ToolTipText, "text"),
        (QPalette.PlaceholderText, "text_faint"),
        (QPalette.Link, "accent"),
    )
    for role, token in pairs:
        pal.setColor(role, QColor(TOKENS[token]))
    disabled = (
        (QPalette.Window, "bg"),
        (QPalette.WindowText, "text_disabled"),
        (QPalette.Base, "bg_sunken"),
        (QPalette.Text, "text_disabled"),
        (QPalette.Button, "bg_raised"),
        (QPalette.ButtonText, "text_disabled"),
        (QPalette.Highlight, "bg_raised"),
        (QPalette.HighlightedText, "text_disabled"),
        (QPalette.ToolTipText, "text_disabled"),
        (QPalette.PlaceholderText, "text_disabled"),
    )
    for role, token in disabled:
        pal.setColor(QPalette.Disabled, role, QColor(TOKENS[token]))
    return pal


def apply(app) -> None:
    """把皮肤套到 `QApplication` 上（控制台模式下整进程只有这一个窗口）。"""
    # U4d B1：Fusion + 令牌调色板 + QSS。前两者兜住“没写 QSS 的控件”。
    app.setStyle("Fusion")
    app.setPalette(palette())
    app.setStyleSheet(stylesheet())
