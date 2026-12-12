"""适配层接口：与协议无关的帧 / 能力 / 源与汇。

新增一种显示协议 = 实现一个 Backend；新增一种机型 = 加一个配置 profile，
核心逻辑（缩放 / 坐标变换 / 输入映射）不动。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple, Optional, Protocol, runtime_checkable


@dataclass(frozen=True)
class Frame:
    """与协议无关的一帧。pixels 为该 fmt 下的紧凑像素数据。"""
    pixels: bytes
    width: int
    height: int
    stride: int                  # 一行的字节数（>= width * 每像素字节数）
    fmt: str = "rgb888"          # "rgb888" | "xrgb8888" | "rgb565" | ...

    @property
    def bytes_per_pixel(self) -> int:
        return {"rgb888": 3, "bgr888": 3, "xrgb8888": 4, "rgb565": 2}.get(self.fmt, 0)


class Capabilities(NamedTuple):
    absolute_pointer: bool = False
    send_keys: bool = False
    resolution_events: bool = False    # VNC=True（有 resize 事件），QMP=False（轮询）
    clipboard: bool = False
    audio: bool = False
    hotplug: bool = False


@runtime_checkable
class FrameSource(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def latest(self) -> Optional[Frame]: ...
    def resolution(self) -> Optional[tuple[int, int]]: ...
    def capabilities(self) -> Capabilities: ...


@runtime_checkable
class InputSink(Protocol):
    def pointer(self, x: int, y: int, buttons: int, absolute: bool) -> None: ...
    def key(self, code: int, down: bool, mods: int) -> None: ...
    def capabilities(self) -> Capabilities: ...


class Backend(Protocol):
    """组合；允许只读（source 有效）或只发（sink 有效）。"""
    source: Optional[FrameSource]
    sink: Optional[InputSink]


# 指针按键位（与 Qt::MouseButton 的常见取值解耦，用自有位定义）
BUTTON_LEFT = 1
BUTTON_MIDDLE = 2
BUTTON_RIGHT = 4


class PointerMode:
    AUTO = "auto"
    ABSOLUTE = "absolute"
    RELATIVE = "relative"

    @staticmethod
    def resolve(configured: str, caps: Capabilities) -> str:
        """按配置 + 后端能力确定真正生效的模式（不假设设备名）。"""
        if configured == PointerMode.RELATIVE:
            return PointerMode.RELATIVE
        if configured == PointerMode.ABSOLUTE and caps.absolute_pointer:
            return PointerMode.ABSOLUTE
        if configured == PointerMode.ABSOLUTE and not caps.absolute_pointer:
            return PointerMode.RELATIVE
        # auto
        return PointerMode.ABSOLUTE if caps.absolute_pointer else PointerMode.RELATIVE


@dataclass(frozen=True)
class CropRect:
    """G1：裁剪矩形的结果。坐标是客机帧（未旋转）坐标。"""
    x: int
    y: int
    w: int
    h: int
    valid: bool = True
    reason: str = ""

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return self.w, self.h, self.x, self.y


def crop_rect(crop, fw: int, fh: int) -> "CropRect":
    """裁剪声明 -> 带有效性的矩形（G1 A1/D4）。

    * 声明缺省/禁用：整帧，valid=True；
    * x/y 钳到 ``[0, 帧宽/高-1]``；
    * w/h ≤ 0、或 ``x+w > 帧宽``、``y+h > 帧高``：本帧回退整帧，
      ``valid=False`` 并把原因写进 ``reason``（不得抛异常）。
    """
    fw, fh = max(1, int(fw)), max(1, int(fh))
    if not crop or not crop.get("enabled"):
        return CropRect(0, 0, fw, fh, True, "")
    try:
        x = int(crop.get("x") or 0)
        y = int(crop.get("y") or 0)
        w = int(crop.get("w") or 0)
        h = int(crop.get("h") or 0)
    except (TypeError, ValueError):
        return CropRect(0, 0, fw, fh, False, "nonint")
    if w <= 0 or h <= 0:
        return CropRect(0, 0, fw, fh, False, "size")
    x = max(0, min(x, fw - 1))
    y = max(0, min(y, fh - 1))
    if x + w > fw or y + h > fh:
        return CropRect(0, 0, fw, fh, False, "out")
    return CropRect(x, y, w, h, True, "")


def content_rect(crop, fw: int, fh: int) -> tuple[int, int, int, int]:
    """裁剪声明 -> 内容矩形 ``(cw, ch, x0, y0)``。**唯一的实现**（决策 #35 / `33-…` §0.2）。

    视图（`view/canvas.py` 的尺寸、`input/mapper.py` 的坐标变换）与后端
    （`backends/qmp.py` 的绝对轴换算）都调这一个函数 —— 两处各写一遍公式就会在
    ``crop.x/y > 0`` 时分叉（一边 ``max(1,…)``、一边 ``cw<=0`` 回落整帧），
    而分叉的表现正是"点了没反应 / 右半屏失灵"。

    原点可以非 0（G1）：p5 的界面带在整帧里从 y=107 开始。有效性/回退规则
    见 `crop_rect`；无效声明在这里统一返回整帧，调用方需要原因时直接调
    `crop_rect`。
    """
    return crop_rect(crop, fw, fh).rect