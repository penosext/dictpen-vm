"""Receive changed pixels from a local QEMU. Input and explicit screenshots use QMP."""
from __future__ import annotations

import socket
import struct
import threading
import time

from .qmp import QmpBackend, QmpError, parse_uri
from ..core import logging as vlog

log = vlog.get("backend.vnc")

_VERSION = b"RFB 003.008\n"
# RFB 3.8. Ask for raw RGBX and desktop resize only. Never send VNC input.
_FORMAT = struct.pack(">B3xBBBBHHHBBB3x", 0, 32, 24, 0, 1, 255, 255, 255, 0, 8, 16)
_ENCODINGS = struct.pack(">BxHii", 2, 2, 0, -223)
_MAX_PIXELS = 4096 * 2160
_RECT = struct.Struct(">HHHHi")


class _Display:
    def __init__(self, sock):
        self.sock = sock
        self.width = self.height = 0
        self.pixels = bytearray()

    def _read(self, size):
        data = bytearray(size)
        view = memoryview(data)
        while view:
            count = self.sock.recv_into(view)
            if not count:
                raise EOFError("VNC connection closed")
            view = view[count:]
        return data

    def _resize(self, width, height):
        if not width or not height or width * height > _MAX_PIXELS:
            raise ValueError("invalid VNC framebuffer size")
        self.width, self.height = width, height
        self.pixels = bytearray(width * height * 3)

    def handshake(self):
        if self._read(12) != _VERSION:
            raise ValueError("expected QEMU RFB 3.8")
        self.sock.sendall(_VERSION)
        if 1 not in self._read(self._read(1)[0]):
            raise ValueError("VNC requires authentication")
        self.sock.sendall(b"\x01")
        if self._read(4) != bytes(4):
            raise ValueError("VNC connection refused")
        self.sock.sendall(b"\x01")  # shared session
        w, h, size = struct.unpack(">HH16xI", self._read(24))
        if size > 4096:
            raise ValueError("invalid VNC server name")
        self._read(size)
        self._resize(w, h)
        self.sock.sendall(_FORMAT + _ENCODINGS)

    def request(self, incremental):
        self.sock.sendall(struct.pack(">BBHHHH", 3, incremental, 0, 0, self.width, self.height))

    def _draw(self, x, y, w, h):
        if not w or not h or x + w > self.width or y + h > self.height:
            raise ValueError("VNC update outside the framebuffer")
        data = self._read(w * h * 4)
        del data[3::4]  # RGBX to the same packed RGB as QMP
        stride, row = self.width * 3, w * 3
        start = y * stride + x * 3
        if row == stride:
            self.pixels[start:start + len(data)] = data
        else:
            for pos in range(0, len(data), row):
                self.pixels[start:start + row] = data[pos:pos + row]
                start += stride

    def receive(self, timeout=None):
        kind = self._read(1)[0]
        if timeout is not None:
            self.sock.settimeout(timeout)
        if kind == 2:  # Bell
            return None
        if kind == 3:  # Ignore server clipboard data.
            size, = struct.unpack(">3xI", self._read(7))
            if size > 1024 * 1024:
                raise ValueError("oversized VNC clipboard")
            self._read(size)
            return None
        if kind != 0:
            raise ValueError("unexpected VNC message")
        count, = struct.unpack(">xH", self._read(3))
        if count > 4096:
            raise ValueError("too many VNC rectangles")
        for i in range(count):
            x, y, w, h, enc = _RECT.unpack(self._read(_RECT.size))
            if enc == -223 and i + 1 == count:
                self._resize(w, h)
                return False
            if enc != 0:
                raise ValueError("unexpected VNC encoding")
            self._draw(x, y, w, h)
        return bool(count)


class _Receiver:
    """One outstanding update request. The QMP thread never waits for a frame."""

    def __init__(self, port, timeout, notify):
        self.port = port
        self.timeout = timeout
        self.notify = notify
        self.latest = None
        self.failed = False
        self.closed = threading.Event()
        self.enabled = threading.Event()
        self.enabled.set()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.thread = threading.Thread(target=self._run, name="vmgui-vnc", daemon=True)

    def close(self):
        self.closed.set()
        self.enabled.set()
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()
        if self.thread.is_alive() and self.thread is not threading.current_thread():
            self.thread.join(timeout=0.5)

    def _run(self):
        try:
            with self.sock as sock:
                sock.settimeout(self.timeout)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.connect(("127.0.0.1", self.port))
                stream = _Display(sock)
                stream.handshake()
                incremental = False
                while not self.closed.is_set():
                    self.enabled.wait()
                    if self.closed.is_set():
                        break
                    stream.request(incremental)
                    updated = None
                    while updated is None:
                        if incremental:
                            # A still desktop can wait indefinitely for a change. Once the
                            # server starts a message, bound every read of its contents.
                            sock.settimeout(None)
                        updated = stream.receive(self.timeout)
                    incremental = updated
                    if updated:
                        self.latest = (stream.width, stream.height, bytes(stream.pixels))
                        self.notify(self)
        except (EOFError, OSError, ValueError) as exc:
            if not self.closed.is_set():
                self.failed = True
                log.warning("VNC 中断，改用 QMP 取帧 (%s)", exc)
                self.notify(self)


class VncBackend(QmpBackend):
    """Use the current local QMP session to discover its own VNC display."""

    def __init__(self, cfg, bus):
        super().__init__(cfg, bus)
        self._stream = None
        self._next_check = 0.0

    def _open_stream(self):
        kind, address = parse_uri(self._uri)
        if kind != "tcp" or address[0] != "127.0.0.1":
            return
        try:
            info = self._conn.execute("query-vnc")
            if (not isinstance(info, dict) or not info.get("enabled")
                    or info.get("host") != "127.0.0.1" or info.get("auth") != "none"
                    or info.get("family") != "ipv4"):
                return
            port = int(info["service"])
            if 5900 <= port <= 65535 and port != address[1]:
                self._stream = _Receiver(port, max(1., self._timeout_ms / 1000), self._notify)
                self._stream.thread.start()
                self._next_check = time.monotonic() + 2
        except (OSError, TypeError, ValueError, KeyError, QmpError) as exc:
            log.warning("VNC 不可用，改用 QMP 取帧 (%s)", exc)

    def _notify(self, stream):
        with self._lock:
            if stream is not self._stream or self._paused or not self._running:
                return
            self._force = True
        self._wake.set()

    def set_paused(self, paused):
        super().set_paused(paused)
        stream = self._stream
        if stream is not None:
            if paused:
                stream.enabled.clear()
            else:
                stream.enabled.set()

    def _close_connection(self):
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.close()
        super()._close_connection()

    def _grab_frame(self):
        if self._size is None and self._stream is None and not self._paused:
            self._open_stream()
        stream = self._stream
        if stream is None or stream.failed or self._paused:
            return super()._grab_frame()
        latest = stream.latest
        if latest is None:
            return super()._grab_frame()
        if time.monotonic() >= self._next_check:
            self._conn.execute("query-status")
            self._next_check = time.monotonic() + 2
        w, h, rgb = latest
        return self._publish_frame(w, h, w * 3, rgb)

    def _pace(self, changed):
        stream = self._stream
        if stream is not None and stream.latest and not stream.failed:
            return self._idle_poll_s
        return super()._pace(changed)
