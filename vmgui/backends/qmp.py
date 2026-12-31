"""QMP 显示 / 输入后端（参考实现）。

QEMU 的 QMP 通道同时提供两件事：

* ``screendump`` —— 把当前 scanout 落到 PPM / PNG 文件。文件尺寸即 guest 当前
  console 分辨率，所以**分辨率靠取帧本身获得**，不需要任何假设。
* ``input-send-event`` —— 发送绝对坐标 / 相对增量 / 按键 / 按钮。笔屏 UI 要的是
  ABS_X/ABS_Y + BTN_TOUCH（不是 BTN_LEFT），这两者 virtio-tablet 都宣告了，可以
  手工按需组合。

一个后台线程包办取帧与输入发送。线程等到下一帧截止时间，输入会立即唤醒它。
交互后短时间保持正常节奏，避免客机还在处理点击时过早退回静止节奏。
"""
from __future__ import annotations

import os
import select
import socket
import tempfile
import threading
import time
from collections import deque
from typing import Any, Callable, Optional

from ..core import events as ev
from ..core import logging as vlog
from .base import (BUTTON_LEFT, BUTTON_MIDDLE, BUTTON_RIGHT, Capabilities, Frame)

log = vlog.get("backend.qmp")

ABS_MAX = 32767           # QEMU 绝对轴满量程
FAIL_THRESHOLD = 3        # 连续失败多少次判定为断线
INPUT_POLL_S = 0.75       # 慢机型切页前可能有数百毫秒画面不变


class QmpError(Exception):
    pass


def parse_uri(uri: str) -> tuple[str, Any]:
    """'tcp:host:port' / 'host:port' / 'unix:/path' -> (kind, target)."""
    if uri.startswith("unix:"):
        return "unix", uri[len("unix:"):]
    body = uri[len("tcp:"):] if uri.startswith("tcp:") else uri
    if ":" not in body:
        raise QmpError(f"无法解析 QMP 地址: {uri!r}（形如 tcp:127.0.0.1:4446）")
    host, _, port = body.rpartition(":")
    try:
        return "tcp", (host or "127.0.0.1", int(port))
    except ValueError as e:
        raise QmpError(f"端口无效: {uri!r}") from e


class QmpConnection:
    """一条 QMP 连接的握手 / 命令 / 关闭。非线程安全，由持有线程独占。"""

    def __init__(self, uri: str, timeout_ms: int = 3000) -> None:
        self.uri = uri
        self.timeout = max(0.1, timeout_ms / 1000.0)
        self._sock: Optional[socket.socket] = None
        self._received = bytearray()
        self._interrupted = False

    @property
    def connected(self) -> bool:
        return self._sock is not None

    def connect(self, *, cancelled: Optional[Callable[[], bool]] = None) -> None:
        """建连 + 握手。任何失败都归一成 QmpError，交给上层退避重连。

        注意握手要"等到问候语为止"而不是超时就弃连：QEMU 的 socket chardev 只服务
        一个客户端，被半开即弃的连接会一直占着它，之后所有连接都被拒（实测：
        vmgui 比 QEMU 早就绪时会把 4446 卡死到重启 QEMU 为止）。
        """
        self.close()
        self._interrupted = False
        kind, target = parse_uri(self.uri)
        try:
            if kind == "unix":
                self._sock = s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(self.timeout)
                s.connect(target)
            else:
                self._sock = s = socket.create_connection(target, timeout=self.timeout)
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            # stop() 可能发生在 DNS / TCP 建连期间，当时还没有可中断的 socket。
            if cancelled and cancelled():
                raise QmpError("QMP 连接已取消")
            self._readline(max(10.0, self.timeout))
            self.execute("qmp_capabilities")
        except QmpError:
            self.close()
            raise
        except OSError as e:                          # 含 TimeoutError
            self.close()
            raise QmpError(f"连接 {self.uri} 失败: {e}") from e

    def interrupt(self) -> None:
        """让停止中的工作线程立即退出握手或应答等待，由它自己关闭文件。"""
        self._interrupted = True
        sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _readline(self, timeout: float) -> bytes:
        # Windows 上 shutdown 不一定能唤醒等待中的 recv。定期检查停止标记，
        # 保留未收完的行和同一批收到的后续事件，握手及命令各有完整超时预算。
        sock = self._sock
        deadline = time.monotonic() + timeout
        while sock and not self._interrupted:
            end = self._received.find(b"\n")
            if end >= 0:
                line = bytes(self._received[:end])
                del self._received[:end + 1]
                return line
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("等待 QMP 应答超时")
            if not select.select([sock], [], [], min(left, 0.1))[0]:
                continue
            chunk = sock.recv(65536)
            if not chunk:
                raise QmpError("QMP 连接被关闭")
            self._received.extend(chunk)
        raise QmpError("QMP 连接已取消")

    def execute(self, command: str, arguments: dict | None = None) -> dict:
        if not self._sock:
            raise QmpError("QMP 未连接")
        cmd: dict[str, Any] = {"execute": command}
        if arguments:
            cmd["arguments"] = arguments
        try:
            self._sock.sendall((_json(cmd) + "\n").encode())
            while True:
                obj = _loads(self._readline(self.timeout))
                if "error" in obj:
                    err = obj["error"]
                    raise QmpError(f"{command}: {err.get('desc', err)}")
                if "return" in obj:
                    return obj["return"]
                # 否则是异步事件，忽略（本后端只关心命令应答）
        except (OSError, ValueError) as e:
            self.close()
            raise QmpError(f"{command} 发送失败: {e}") from e

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        self._received.clear()


def _json(obj: Any) -> str:
    import json
    return json.dumps(obj)


def _loads(b: bytes) -> dict:
    import json
    try:
        return json.loads(b.decode("utf-8", "replace"))
    except ValueError as e:
        raise QmpError(f"QMP 应答不是 JSON: {b[:80]!r}") from e


def parse_ppm(raw: bytes, previous: Optional[bytes] = None) -> tuple[int, int, int, bytes]:
    """解析 P6。像素未变时复用上一帧的 bytes，省去整屏切片拷贝。"""
    if not raw.startswith(b"P6"):
        raise QmpError("不是 P6 PPM 数据")
    i, fields = 2, []
    while len(fields) < 3:
        while i < len(raw) and raw[i:i + 1].isspace():
            i += 1
        if raw[i:i + 1] == b"#":
            while i < len(raw) and raw[i:i + 1] != b"\n":
                i += 1
            continue
        j = i
        while j < len(raw) and not raw[j:j + 1].isspace():
            j += 1
        try:
            fields.append(int(raw[i:j]))
        except ValueError as e:
            raise QmpError("PPM 文件头不完整或无效") from e
        i = j
    i += 1                                    # 跳掉 maxval 后那一个空白
    w, h, maxval = fields
    if w <= 0 or h <= 0:
        raise QmpError(f"PPM 尺寸无效: {w}x{h}")
    if maxval != 255:
        raise QmpError(f"暂不支持的 PPM maxval={maxval}")
    need = w * h * 3
    if len(raw) - i < need:
        raise QmpError(f"PPM 数据不完整: 期望 {need} 字节，实际 {len(raw) - i}")
    if previous is not None and len(previous) == need and raw.startswith(previous, i):
        return w, h, w * 3, previous
    return w, h, w * 3, raw[i:i + need]


class QmpBackend:
    """FrameSource + InputSink 的 QMP 实现。"""

    def __init__(self, cfg, bus: ev.EventBus) -> None:
        self.cfg = cfg
        self.bus = bus
        self._uri = cfg.get("connection.uri", "tcp:127.0.0.1:4446")
        self._timeout_ms = int(cfg.get("connection.timeout_ms", 3000))
        self._poll_s = max(0.005, int(cfg.get("display.frame_poll_ms", 30)) / 1000.0)
        # 画面不变时放慢取帧（静态页面下 screendump 仍要 ~15 ms 且写 800 KB）。
        # 一旦有输入或画面变化立刻回到 frame_poll_ms。
        self._idle_poll_s = max(self._poll_s,
                                int(cfg.get("display.idle_poll_ms", 150)) / 1000.0)
        self._still = 0
        self._active_until = 0.0
        self._touch_button = int(cfg.get("input.touch_button", 330))
        self._click_with_touch = bool(cfg.get("input.send_click_with_touch", True))
        self._backoff_ms = int(cfg.get("connection.reconnect.backoff_ms", 500))
        self._backoff_max_ms = int(cfg.get("connection.reconnect.max_backoff_ms", 5000))
        self._reconnect = bool(cfg.get("connection.reconnect.enabled", True))

        self._conn = QmpConnection(self._uri, self._timeout_ms)
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._paused = False                             # `39` §2 #7：暂停取帧
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._queue: deque[tuple[str, tuple]] = deque()
        self._queued_buttons = 0
        self._shots: deque[tuple[str, str]] = deque()   # 存图请求（dest, fmt）
        self._force = False                             # 手动刷新：立刻抓一帧
        self._last_frame: Optional[Frame] = None
        self._size: Optional[tuple[int, int]] = None
        self._buttons = 0
        self._state = "disconnected"
        self._fails = 0
        self._dump: Optional[str] = None
        # 某些固件（RV1106 falcon）输出 R/B 与扫描线相反；由会话按包置位。
        self.swap_rb = False

    # ---- 生命周期 ------------------------------------------------------ #
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, name="qmp", daemon=True)
        self._thread.start()
        log.debug("QMP 后端线程已启动 uri=%s poll=%.0fms", self._uri, self._poll_s * 1000)

    def stop(self) -> None:
        self._running = False
        self._wake.set()
        t = self._thread
        if t and t.is_alive():
            self._conn.interrupt()
            t.join(timeout=2.0)
        # 建连可能仍在等待系统返回。后台线程在 finally 中自行关闭连接。
        if not t or not t.is_alive():
            self._thread = None
            self._close_connection()
        with self._lock:
            self._queue.clear()
            self._shots.clear()
            self._queued_buttons = self._buttons = 0
        self._set_state("disconnected", "已停止")

    # ---- FrameSource --------------------------------------------------- #
    @property
    def source(self):
        return self

    @property
    def sink(self):
        return self

    def latest(self) -> Optional[Frame]:
        with self._lock:
            return self._last_frame

    def resolution(self) -> Optional[tuple[int, int]]:
        with self._lock:
            return self._size

    def capabilities(self) -> Capabilities:
        return Capabilities(absolute_pointer=True, send_keys=True,
                            resolution_events=False)

    # ---- InputSink ----------------------------------------------------- #
    def pointer(self, x: int, y: int, buttons: int, absolute: bool) -> None:
        """absolute=True 时 x,y 为 guest 像素；否则为相对增量。"""
        args = (int(x), int(y), int(buttons), bool(absolute))
        with self._lock:
            # 只合并连续的绝对移动。按下位置、释放位置、键盘和相对增量都要保留。
            motion = absolute and buttons == self._queued_buttons
            self._queued_buttons = buttons
            if motion and self._queue and self._queue[-1][0] == "motion":
                self._queue.pop()
            self._queue.append(("motion" if motion else "pointer", args))
            if self._still >= 2 and not self._paused:
                self._force = True
        self._wake.set()

    def key(self, code: int, down: bool, mods: int = 0) -> None:
        with self._lock:
            self._queue.append(("key", (int(code), bool(down), int(mods))))
            if self._still >= 2 and not self._paused:
                self._force = True
        self._wake.set()

    def screenshot(self, dest: str, fmt: str = "png") -> None:
        """把当前 scanout 落成文件。PNG 走 **QMP 侧**编码（实测 160 699 B，PPM 是它的
        8.6 倍），而 PPM 是裸 RGB —— 帧循环用 PPM、存图用 PNG（决策 #17）。

        必须排进后端线程的队列：QMP 连接归那个线程独有（单客户端 chardev）。
        结果通过 ``ev.SHOT`` 广播。
        """
        with self._lock:
            self._shots.append((os.path.abspath(dest), fmt))
        self._wake.set()

    def force_frame(self) -> None:
        """手动刷新钮：**绕开** frame_poll_ms 的节奏，立刻抓一帧（决策 #29 / Q19）。

        不改变用户配置的常规和静止取帧间隔。
        """
        with self._lock:
            self._force = True
        self._wake.set()

    def set_paused(self, paused: bool) -> None:
        """暂停 / 继续按节奏取帧（`39` §2 #7）。

        **暂停时仍然认 `force_frame`** —— 存图与"继续时补一帧"都靠它；恢复时补一帧，
        免得人对着旧画面等下一帧。
        """
        with self._lock:
            self._paused = bool(paused)
            if not self._paused:
                self._force = True
        self._wake.set()

    # ---- 线程主体 ------------------------------------------------------ #
    def _close_connection(self) -> None:
        self._conn.close()

    def _run(self) -> None:
        try:
            self._loop()
        finally:
            self._close_connection()
            if self._dump:
                try:
                    os.remove(self._dump)
                except OSError:
                    pass
                self._dump = None

    def _loop(self) -> None:
        backoff = self._backoff_ms / 1000.0
        next_frame = 0.0
        while self._running:
            try:
                if not self._conn.connected:
                    self._set_state("connecting", self._uri)
                    self._conn.connect(cancelled=lambda: not self._running)
                    if not self._running:
                        break
                    self._set_state("connected", self._uri)
                    self._fails = 0
                    backoff = self._backoff_ms / 1000.0
                    self._size = None
                    next_frame = 0.0
                    self._still = 0
                with self._lock:
                    force, self._force = self._force, False
                # 输入也可能在第二次静止抓帧进行中到达，此时入队时还看不到降频。
                if self._drain_input() and self._still >= 2:
                    next_frame = 0.0
                self._drain_shots()
                now = time.monotonic()
                # `39` §2 #7：暂停时不按节奏取帧，但**仍然认 force**（继续/存图要用）。
                if force or (now >= next_frame and not self._paused):
                    # 节奏从**抓帧开始**算，不是抓完再等一个 poll：screendump 本身要
                    # ~15 ms（813 KB），从结束后再等 30 ms 等于 45 ms 一帧（22 fps），
                    # 应用画得再快也被这一层压住。
                    t_grab = time.monotonic()
                    changed = self._grab_frame()
                    next_frame = t_grab + self._pace(changed)
            except (QmpError, OSError) as e:
                if not self._running:
                    break
                self._fails += 1
                # 过阈值之后分母不再有意义（旧写法会一路打 `4/3 … 11/3`，千问 Q48 顺带报的）：
                # 头两次是"失败 n/3"，之后是"重连第 n 次"。
                if self._fails <= FAIL_THRESHOLD:
                    log.warning("QMP 失败(%d/%d): %s", self._fails, FAIL_THRESHOLD, e)
                else:
                    log.warning("QMP 重连第 %d 次: %s", self._fails - FAIL_THRESHOLD, e)
                # `ev.ERROR` **只在首次**失败时发：否则重连期每次失败都发一条一模一样的字，
                # UI 一旦把它写进提示行就是刷屏（同 Q48 顺带报的那半条）。
                if self._fails == 1:
                    self.bus.emit(ev.ERROR, str(e))
                self._close_connection()
                if self._fails >= FAIL_THRESHOLD:
                    self._set_state("disconnected", str(e))
                    if not self._reconnect:
                        self._running = False
                        break
                    self._sleep(backoff)
                    backoff = min(self._backoff_max_ms / 1000.0, max(backoff, 0.2) * 2)
                else:
                    self._sleep(0.05)
                continue
            self._sleep(None if self._paused else max(0.0, next_frame - time.monotonic()))

    def _sleep(self, seconds: Optional[float]) -> None:
        self._wake.wait(seconds)
        self._wake.clear()

    def _set_state(self, state: str, detail: str = "") -> None:
        if state != self._state or detail:
            self._state = state
            self.bus.emit(ev.STATE, state, detail)

    def _pace(self, changed: bool) -> float:
        """下一帧的等待：画面变了回到正常节奏，连续两帧没变就放慢。"""
        if changed or time.monotonic() < self._active_until:
            self._still = 0
            return self._poll_s
        self._still += 1
        return self._idle_poll_s if self._still >= 2 else self._poll_s

    def _grab_frame(self) -> bool:
        # screendump 会截断目标文件。每个后端复用自己的路径，避免每帧
        # 删除再新建，也避免两份控制台争用同一个临时文件。
        if self._dump is None:
            fd, self._dump = tempfile.mkstemp(prefix="vmgui-", suffix=".ppm")
            os.close(fd)
        self._conn.execute("screendump", {"filename": self._dump, "format": "ppm"})
        with open(self._dump, "rb") as f:
            raw = f.read()
        previous = self._last_frame
        w, h, stride, rgb = parse_ppm(raw, previous.pixels if previous else None)
        return self._publish_frame(w, h, stride, rgb)

    def _publish_frame(self, w: int, h: int, stride: int, rgb: bytes) -> bool:
        previous = self._last_frame
        fmt = "bgr888" if self.swap_rb else "rgb888"
        changed = (previous is None or rgb is not previous.pixels or previous.fmt != fmt
                   or (w, h) != (previous.width, previous.height))
        # 保留重复帧心跳，画布可按对象身份直接跳过像素比较。
        frame = Frame(rgb, w, h, stride, fmt) if changed else previous
        with self._lock:
            self._last_frame = frame
            new_size = (w, h) != self._size
            self._size = (w, h)
        if new_size:
            log.info("guest 分辨率 %dx%d", w, h)
            self.bus.emit(ev.RESOLUTION, w, h)
        self.bus.emit(ev.FRAME, frame)
        return changed

    # ---- 存图 ---------------------------------------------------------- #
    def _drain_shots(self) -> None:
        """处理排队的存图请求。单个失败只广播错误，不拖垮连接。"""
        with self._lock:
            if not self._shots:
                return
            pending = list(self._shots)
            self._shots.clear()
        for dest, fmt in pending:
            try:
                try:
                    if os.path.exists(dest):
                        os.remove(dest)
                except OSError:
                    pass
                if self.swap_rb and fmt == "png":
                    # QMP 的 PNG 是解码后的宿主图像，不能再靠 Frame.fmt 纠正；
                    # 先落 PPM，再用 QImage 交换 R/B 并存 PNG。
                    tmp = dest + ".ppm"
                    try:
                        self._conn.execute("screendump", {"filename": tmp, "format": "ppm"})
                        from PySide6.QtGui import QImage
                        img = QImage(tmp)
                        if img.isNull():
                            raise RuntimeError("PPM 解码失败")
                        img.rgbSwapped().save(dest, "PNG")
                    finally:
                        try:
                            os.remove(tmp)
                        except OSError:
                            pass
                else:
                    self._conn.execute("screendump", {"filename": dest, "format": fmt})
            except (QmpError, OSError, RuntimeError) as e:
                log.warning("存图失败 %s: %s", dest, e)
                self.bus.emit(ev.SHOT, dest, False, str(e))
            else:
                self.bus.emit(ev.SHOT, dest, True, "")

    # ---- 输入 ---------------------------------------------------------- #
    def _drain_input(self) -> bool:
        with self._lock:
            if not self._queue:
                return False
            pending = list(self._queue)
            self._queue.clear()
        events: list[dict] = []
        size = self._size
        # 重连会清空 _size，在首帧到达前，积压的松手仍对应窗口上次显示的画面。
        if size is None and self._last_frame is not None:
            size = (self._last_frame.width, self._last_frame.height)
        left_edge = drag = False
        for i, (kind, args) in enumerate(pending):
            if kind == "key":
                code, down, _mods = args
                events.append({"type": "key",
                               "data": {"down": down,
                                        "key": {"type": "number", "data": code}}})
            else:
                x, y, buttons, absolute = args
                # 每条 input-send-event 末尾才有 SYN_REPORT，触摸桥只看这一刻
                # 的按钮和坐标。即使抓帧期间积压了整个手势，也要分开发按下、
                # 拖动、松手；连点时还要在下次按下前单独上报松手。
                held = bool(buttons & BUTTON_LEFT)
                edge = held != bool(self._buttons & BUTTON_LEFT)
                if (left_edge and (held or edge)) or (drag and edge):
                    try:
                        self._conn.execute("input-send-event", {"events": events})
                    except (QmpError, OSError):
                        # 已发出的部分不能重放，未发出的松手仍需排在后续事件前。
                        with self._lock:
                            self._queue.extendleft(reversed(pending[i:]))
                        raise
                    events = []
                    left_edge = drag = False
                left_edge |= edge
                drag |= held and not edge
                events.extend(self._pointer_events(x, y, buttons, absolute, size))
        if events:
            self._conn.execute("input-send-event", {"events": events})
            self._active_until = time.monotonic() + INPUT_POLL_S
        return bool(events)

    def _pointer_events(self, x: int, y: int, buttons: int, absolute: bool,
                        size: Optional[tuple[int, int]]) -> list[dict]:
        out: list[dict] = []
        if absolute:
            # G1：QEMU 的绝对轴按**整帧**归一化；裁剪只影响显示的哪一块，
            # 不改变客机扫描线的坐标空间（p5：y=107+163 -> 270/480）。
            w, h = size or (1, 1)
            ax = max(0, min(ABS_MAX, round(x * ABS_MAX / max(1, w))))
            ay = max(0, min(ABS_MAX, round(y * ABS_MAX / max(1, h))))
            out.append({"type": "abs", "data": {"axis": "x", "value": ax}})
            out.append({"type": "abs", "data": {"axis": "y", "value": ay}})
        else:
            if x:
                out.append({"type": "rel", "data": {"axis": "x", "value": int(x)}})
            if y:
                out.append({"type": "rel", "data": {"axis": "y", "value": int(y)}})

        changed = buttons ^ self._buttons
        if changed & BUTTON_LEFT:
            down = bool(buttons & BUTTON_LEFT)
            if self._click_with_touch:
                out.append(_key_event(self._touch_button, down))
            out.append({"type": "btn", "data": {"down": down, "button": "left"}})
        if changed & BUTTON_RIGHT:
            out.append({"type": "btn",
                        "data": {"down": bool(buttons & BUTTON_RIGHT), "button": "right"}})
        if changed & BUTTON_MIDDLE:
            out.append({"type": "btn",
                        "data": {"down": bool(buttons & BUTTON_MIDDLE), "button": "middle"}})
        self._buttons = buttons
        return out


def _key_event(code: int, down: bool) -> dict:
    return {"type": "key", "data": {"down": down, "key": {"type": "number", "data": code}}}
