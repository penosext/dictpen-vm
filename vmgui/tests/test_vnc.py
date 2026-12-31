"""RFB loopback protocol tests. No QEMU, display server or local firmware required."""
from collections import deque
import socket
import struct
import threading
import time
import unittest
from unittest.mock import Mock, patch

from vmgui.backends.vnc import VncBackend, _Display, _Receiver
from vmgui.core import events
from vmgui.core.session import create_backend


def update(*rects):
    return struct.pack(">BxH", 0, len(rects)) + b"".join(rects)


def rect(x, y, w, h, data=b"", encoding=0):
    return struct.pack(">HHHHi", x, y, w, h, encoding) + data


def greeting(w=3, h=1):
    return b"RFB 003.008\n\x01\x01" + bytes(4) + struct.pack(">HH16xI", w, h, 2) + b"VM"


class Socket:
    def __init__(self, raw):
        self.buffer = deque(raw)
        self.sent = bytearray()

    def recv_into(self, out):
        # Even the fields of the protocol header may cross packet boundaries.
        if not self.buffer:
            return 0
        out[0] = self.buffer.popleft()
        return 1

    def sendall(self, data):
        self.sent.extend(data)


class Display(unittest.TestCase):
    def test_fragmented_handshake_rgb_and_requests(self):
        data = bytes(range(12))
        sock = Socket(greeting() + update(rect(0, 0, 3, 1, data)))
        stream = _Display(sock)
        stream.handshake()
        stream.request(False)
        self.assertTrue(stream.receive())
        self.assertEqual(stream.pixels, bytes([0, 1, 2, 4, 5, 6, 8, 9, 10]))
        self.assertEqual(sock.sent[:14], b"RFB 003.008\n\x01\x01")
        self.assertEqual(sock.sent[18:22], bytes([32, 24, 0, 1]))
        self.assertEqual(sock.sent[28:31], bytes([0, 8, 16]))
        self.assertEqual(sock.sent[-22:-10], struct.pack(">BxHii", 2, 2, 0, -223))
        self.assertEqual(sock.sent[-10:], struct.pack(">BBHHHH", 3, 0, 0, 0, 3, 1))
        stream.request(True)
        self.assertEqual(sock.sent[-10:], struct.pack(">BBHHHH", 3, 1, 0, 0, 3, 1))

    def test_multiple_rectangles_keep_untouched_pixels(self):
        chunks = [rect(0, 0, 3, 2, b"abcd" * 6), rect(1, 0, 1, 2, b"EFGH1234")]
        stream = _Display(Socket(greeting(3, 2) + update(*chunks)))
        stream.handshake()
        self.assertTrue(stream.receive())
        self.assertEqual(stream.pixels, b"abcEFGabcabc123abc")

    def test_resize_discards_old_image_and_requests_new_size(self):
        stream = _Display(Socket(greeting() + update(rect(0, 0, 3, 1, b"abcd" * 3),
                                                   rect(0, 0, 1, 2, encoding=-223))))
        stream.handshake()
        self.assertFalse(stream.receive())
        self.assertEqual((stream.width, stream.height, stream.pixels), (1, 2, bytes(6)))
        stream.request(False)
        self.assertEqual(stream.sock.sent[-10:], struct.pack(">BBHHHH", 3, 0, 0, 0, 1, 2))

    def test_skips_bell_and_clipboard(self):
        stream = _Display(Socket(greeting() + b"\x02\x03" + bytes(6) + b"\x03abc" + update()))
        stream.handshake()
        self.assertIsNone(stream.receive())
        self.assertIsNone(stream.receive())
        self.assertFalse(stream.receive())

    def test_requires_version_and_no_auth(self):
        for msg in (b"RFB 003.007\n", b"RFB 003.008\n\x01\x02",
                    b"RFB 003.008\n\x01\x01\x00\x00\x00\x01",
                    greeting(0, 2), greeting(65535, 65535)):
            with self.subTest(msg=msg), self.assertRaises(ValueError):
                _Display(Socket(msg)).handshake()

    def test_rejects_bad_bounds_unsupported_encoding_and_short_reads(self):
        for msg in (update(rect(2, 0, 2, 1)), update(rect(0, 0, 0, 1)),
                    update(rect(0, 0, 1, 1, encoding=10)), b"\x00\x00\xff\xff",
                    update(rect(0, 0, 1, 1, b"xx")), b"\x03" + bytes(3) + b"\xff" * 4):
            stream = _Display(Socket(greeting() + msg))
            stream.handshake()
            with self.subTest(msg=msg), self.assertRaises((EOFError, ValueError)):
                stream.receive()
            self.assertEqual(len(stream.pixels), 9)


class Backend(unittest.TestCase):
    def test_backend_uses_existing_qmp_for_input_and_reuses_static_image(self):
        cfg = {"connection.kind": "vnc"}
        backend = create_backend(cfg, events.EventBus())
        self.assertIsInstance(backend, VncBackend)
        self.assertIs(backend.sink, backend)
        backend._conn = Mock()
        backend._stream = Mock(latest=(2, 1, b"123456"), failed=False)
        backend._next_check = time.monotonic() + 5
        self.assertTrue(backend._grab_frame())
        first = backend.latest()
        self.assertEqual(first.fmt, "rgb888")
        self.assertEqual(backend.resolution(), (2, 1))
        self.assertFalse(backend._grab_frame())
        self.assertIs(first, backend.latest())
        backend.swap_rb = True
        self.assertTrue(backend._grab_frame())
        self.assertEqual(backend.latest().fmt, "bgr888")
        self.assertEqual(backend.latest().stride, 6)
        backend._conn.execute.assert_not_called()
        backend.pointer(1, 0, 1, True)
        backend._drain_input()
        self.assertEqual(backend._conn.execute.call_args.args[0], "input-send-event")
        backend.stop()

    def test_rejects_nonlocal_and_disabled_displays(self):
        backend = VncBackend({}, events.EventBus())
        base = dict(enabled=True, host="127.0.0.1", family="ipv4", service="10348", auth="none")
        backend._conn = Mock()
        with patch("vmgui.backends.vnc._Receiver") as receiver:
            for override in (dict(host="0.0.0.0"), dict(family="unix"), dict(enabled=False),
                             dict(auth="vnc"), dict(service="22"), dict(service="xyz")):
                backend._conn.execute.return_value = dict(base, **override)
                backend._open_stream()
                self.assertIsNone(backend._stream)
            backend._uri = "tcp:192.0.2.1:4446"
            backend._conn.execute.return_value = base
            backend._open_stream()
            receiver.assert_not_called()

    def test_disconnect_and_pause(self):
        backend = VncBackend({}, events.EventBus())
        backend._running = True
        stream = backend._stream = Mock(failed=False)
        backend.set_paused(True)
        backend._notify(stream)
        self.assertFalse(backend._force)
        stream.enabled.clear.assert_called_once()
        backend.set_paused(False)
        self.assertTrue(backend._force)
        stream.enabled.set.assert_called_once()
        backend._close_connection()
        stream.close.assert_called_once()
        self.assertIsNone(backend._stream)
        backend._force = False
        backend._notify(stream)
        self.assertFalse(backend._force)

    def test_idle_peer_disconnect_wakes_qmp_and_stops_using_old_pixels(self):
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen()
            server.settimeout(3)
            backend = VncBackend({}, events.EventBus())
            backend._running = True
            backend._next_check = time.monotonic() + 30
            stream = _Receiver(server.getsockname()[1], 2, backend._notify)
            backend._stream = stream
            stream.thread.start()
            try:
                conn, _ = server.accept()
                with conn:
                    conn.settimeout(3)
                    conn.sendall(greeting() + update(rect(0, 0, 3, 1, b"abcd" * 3)))
                    self.assertTrue(backend._wake.wait(3))
                    self.assertTrue(backend._grab_frame())
                    self.assertEqual(backend.latest().pixels, b"abc" * 3)
                    # Drain the handshake and both requests so closing the peer
                    # produces EOF while the receiver is waiting for a change.
                    request = struct.pack(">BBHHHH", 3, 1, 0, 0, 3, 1)
                    sent = bytearray()
                    while not sent.endswith(request):
                        part = conn.recv(256)
                        self.assertTrue(part)
                        sent.extend(part)
                    backend._wake.clear()
                    backend._force = False
                self.assertTrue(backend._wake.wait(3))
                self.assertTrue(stream.failed)
                self.assertTrue(backend._force)
                with patch("vmgui.backends.qmp.QmpBackend._grab_frame") as grab:
                    backend._grab_frame()
                    grab.assert_called_once_with()
            finally:
                backend._running = False
                backend._close_connection()
            self.assertFalse(stream.thread.is_alive())

    def test_close_interrupts_a_server_that_never_greets(self):
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen()
            server.settimeout(3)
            failed = threading.Event()
            stream = _Receiver(server.getsockname()[1], 10, lambda _: failed.set())
            stream.thread.start()
            try:
                conn, _ = server.accept()
                with conn:
                    stream.close()
                self.assertFalse(stream.thread.is_alive())
                self.assertFalse(failed.is_set())
            finally:
                stream.close()
