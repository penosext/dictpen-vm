"""交互路径回归。用可控时钟和帧盘，不需要已启动的虚拟机。"""
import io
import os
import socket
import struct
import threading
import unittest
from pathlib import Path
from unittest import mock

from vmgui import __main__ as cli
from vmgui.backends import qmp
from vmgui.backends.base import Frame
from vmgui.config import Config
from vmgui.core import events as ev
from vmgui.tests.window_base import FRAME, H, R, WindowTestBase
from vmgui.view.window import SignalBridge
import bwrap_launch as bw


class QmpTiming(unittest.TestCase):
    def test_session_exports_the_live_qmp_source_and_input_sink(self):
        from vmgui.core.session import Session

        session = Session({})
        self.assertIsNone(session.source)
        self.assertIsNone(session.sink)
        session.backend = self.backend
        self.assertIs(session.source, self.backend)
        self.assertIs(session.sink, self.backend)

    def setUp(self):
        self.backend = qmp.QmpBackend({}, ev.EventBus())
        self.backend._conn = mock.Mock(connected=True)

    def test_console_preserves_poll_configuration(self):
        for params, ms in [([], 30), (["--frame-poll-ms", "47"], 47)]:
            with self.subTest(params=params):
                args = cli.build_parser().parse_args(["--console", *params])
                cfg = Config.load(cli.cli_overrides(args), profiles=[], user_path=os.devnull)
                self.assertEqual(cfg.get("display.frame_poll_ms"), ms)

    def test_handshake_has_its_own_timeout_then_restores_command_timeout(self):
        sock = mock.Mock()
        conn = qmp.QmpConnection("tcp:127.0.0.1:4446", timeout_ms=300)
        with mock.patch.object(socket, "create_connection", return_value=sock), \
             mock.patch.object(conn, "_readline", side_effect=[b'{"QMP": {}}', b'{"return": {}}']) as read:
            conn.connect()
        self.addCleanup(conn.close)
        self.assertEqual(read.call_args_list, [mock.call(10.0), mock.call(0.3)])
        conn.interrupt()
        sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)

    def test_partial_lines_and_batched_events_survive_a_single_read(self):
        conn = qmp.QmpConnection("tcp:127.0.0.1:4446")
        sock = mock.Mock()
        sock.recv.side_effect = [b'{"Q', b'MP": {}}\r\n', b'{"event":"RESET"}\n{"ret',
                                 b'urn": {}}\n{"event":"STOP"}\n{"return": 42}\n']
        with mock.patch.object(socket, "create_connection", return_value=sock), \
             mock.patch.object(qmp.select, "select", return_value=([sock], [], [])):
            conn.connect()
            self.addCleanup(conn.close)
            self.assertEqual(conn.execute("query-example"), 42)
        self.assertEqual(sock.recv.call_count, 4)

    def test_stop_can_interrupt_a_pending_greeting(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(4)
            cfg = {"connection.uri": f"127.0.0.1:{listener.getsockname()[1]}"}
            b = qmp.QmpBackend(cfg, ev.EventBus())
            reading = threading.Event()
            select = qmp.select.select

            def signal_read(*args):
                reading.set()
                return select(*args)

            with mock.patch.object(qmp.select, "select", signal_read):
                b.start()
                worker = b._thread
                try:
                    with listener.accept()[0]:
                        self.assertTrue(reading.wait(3))
                        b.stop()
                        self.assertFalse(worker.is_alive())
                finally:
                    b.stop()

    def test_stop_during_connect_does_not_wait_for_a_new_greeting(self):
        b = qmp.QmpBackend({}, ev.EventBus())
        sock = mock.Mock()
        connecting = threading.Event()

        def dial(*args, **kwargs):
            connecting.set()
            self.assertTrue(b._wake.wait(3))
            return sock

        with mock.patch.object(socket, "create_connection", side_effect=dial):
            b.start()
            worker = b._thread
            try:
                self.assertTrue(connecting.wait(3))
            finally:
                b.stop()
        self.assertFalse(worker.is_alive())
        sock.recv.assert_not_called()
        sock.close.assert_called_once()

    def test_still_screen_during_input_does_not_slow_down(self):
        b = self.backend
        with mock.patch.object(qmp.time, "monotonic", return_value=10) as now:
            b.key(30, True)
            b._drain_input()
            now.return_value += 0.5
            self.assertEqual([b._pace(False) for _ in range(5)], [0.03] * 5)
            b.key(30, False)
            b._drain_input()
            now.return_value += 0.5
            self.assertEqual(b._pace(False), 0.03)
            now.return_value += 1
            self.assertEqual(b._pace(False), 0.03)
            self.assertEqual(b._pace(False), 0.15)

    def test_input_during_second_still_dump_is_not_left_waiting(self):
        b = self.backend
        b._still = 1
        b._running = True
        captures = []

        def grab():
            captures.append(1)
            if len(captures) == 1:
                b.pointer(24, 16, 1, True)
            return False

        def sleep(timeout):
            if not b._wake.is_set():
                b._running = False
            b._wake.clear()

        with mock.patch.object(qmp.time, "monotonic", return_value=10), \
             mock.patch.object(b, "_grab_frame", grab), mock.patch.object(b, "_sleep", sleep):
            b._run()
        self.assertEqual(len(captures), 2)
        self.assertEqual(b._still, 0)

    def test_only_adjacent_absolute_motion_is_coalesced(self):
        b = self.backend
        b._size = (qmp.ABS_MAX, qmp.ABS_MAX)
        for x in range(1, 101):
            b.pointer(x, 0, 1, True)
        b.key(30, True)
        b.pointer(101, 0, 1, True)
        b.pointer(102, 0, 0, True)
        b.pointer(103, 0, 0, True)
        b.pointer(104, 0, 0, True)
        b.pointer(1, 0, 0, False)
        b.pointer(2, 0, 0, False)
        self.assertTrue(b._drain_input())
        self.assertFalse(b._drain_input())
        packets = [call.args[1]["events"] for call in b._conn.execute.call_args_list]
        self.assertEqual(len(packets), 3)
        self.assertEqual([[e["data"]["value"] for e in packet
                           if e["type"] == "abs" and e["data"]["axis"] == "x"] for packet in packets],
                         [[1], [100, 101], [102, 104]])
        events = [event for packet in packets for event in packet]
        self.assertEqual([e["data"]["value"] for e in events
                          if e["type"] == "abs" and e["data"]["axis"] == "x"],
                         [1, 100, 101, 102, 104])
        self.assertEqual([e["data"]["down"] for e in events if e["type"] == "btn"],
                         [True, False])
        self.assertEqual([e["data"]["value"] for e in events if e["type"] == "rel"], [1, 2])
        self.assertEqual([e["data"]["key"]["data"] for e in events if e["type"] == "key"],
                         [330, 30, 330])

    def test_drag_motion_is_reported_before_release(self):
        b = self.backend
        b._size = (qmp.ABS_MAX, qmp.ABS_MAX)
        b.pointer(208, 207, 1, True)
        b._drain_input()
        b._conn.execute.reset_mock()
        for i in range(206, 23, -1):
            b.pointer(208, i, 1, True)
        b.key(30, True)
        b.pointer(208, 24, 0, True)
        b._drain_input()
        first, second = b._conn.execute.call_args_list
        self.assertEqual(first.args[0], "input-send-event")
        self.assertEqual(second.args[0], "input-send-event")
        move, release = first.args[1]["events"], second.args[1]["events"]
        self.assertEqual([e["type"] for e in move], ["abs", "abs", "key"])
        self.assertEqual(move[1]["data"], {"axis": "y", "value": 24})
        self.assertEqual(release[-1]["data"], {"button": "left", "down": False})

    def test_drag_split_preserves_unsent_release_on_error(self):
        b = self.backend
        b._last_frame = Frame(bytes(100 * 50 * 3), 100, 50, 300, "rgb888")
        b._size = (100, 50)
        b.pointer(12, 12, 1, True)
        b.pointer(95, 12, 1, True)
        b.pointer(95, 12, 0, True)
        b.key(30, True)

        def fail(*_):
            b.key(30, False)
            raise OSError("interrupted")

        b._conn.execute.side_effect = fail
        with self.assertRaises(OSError):
            b._drain_input()
        b._conn.execute.side_effect = None
        b._size = None  # 重连成功，下一帧尚未到达
        self.assertTrue(b._drain_input())
        self.assertFalse(b._drain_input())
        events = b._conn.execute.call_args.args[1]["events"]
        self.assertEqual([e["data"]["value"] for e in events if e["type"] == "abs"],
                         [round(qmp.ABS_MAX * 95 / 100), round(qmp.ABS_MAX * 12 / 50)])
        self.assertEqual([e["data"]["down"] for e in events if e["type"] == "btn"], [False])
        self.assertEqual([e["data"]["down"] for e in events if e["type"] == "key"],
                         [False, True, False])

    def test_queued_taps_preserve_each_button_edge(self):
        b = self.backend
        b._size = (qmp.ABS_MAX, qmp.ABS_MAX)
        b.pointer(18, 18, 0, True)
        for x in (18, 77):
            b.pointer(x, 18, 1, True)
            b.pointer(x, 18, 0, True)
        self.assertTrue(b._drain_input())
        self.assertFalse(b._drain_input())
        packets = [call.args[1]["events"] for call in b._conn.execute.call_args_list]
        self.assertEqual([[e["data"]["down"] for e in p if e["type"] == "btn"] for p in packets],
                         [[True], [False], [True], [False]])
        self.assertEqual([[e["data"]["value"] for e in p if e["type"] == "abs"][-2:]
                          for p in packets], [[18, 18], [18, 18], [77, 18], [77, 18]])

    def test_failed_down_leaves_release_in_front_of_next_press(self):
        b = self.backend
        b.pointer(13, 42, 1, True)
        b.pointer(13, 42, 0, True)
        b._conn.execute.side_effect = OSError("断连")
        with self.assertRaises(OSError):
            b._drain_input()
        b._conn.execute.reset_mock(side_effect=True)
        b.pointer(88, 90, 1, True)
        b._drain_input()
        packets = [call.args[1]["events"] for call in b._conn.execute.call_args_list]
        self.assertEqual([[e["data"]["down"] for e in p if e["type"] == "btn"] for p in packets],
                         [[False], [True]])

    def test_release_outside_resized_image_keeps_valid_axes(self):
        b = self.backend
        b._size = (640, 172)
        b.pointer(900, -1, 0, True)
        b._drain_input()
        events = b._conn.execute.call_args.args[1]["events"]
        self.assertEqual([e["data"]["value"] for e in events], [qmp.ABS_MAX, 0])

    def test_paused_input_does_not_force_a_dump(self):
        b = self.backend
        b._still = 2
        b.set_paused(True)
        b.key(30, False)
        b.pointer(20, 30, 1, True)
        self.assertFalse(b._force)
        self.assertTrue(b._wake.is_set())
        b.force_frame()
        self.assertTrue(b._force)

    def test_dump_file_reused_and_static_frames_keep_heartbeat(self):
        paths, frames = [], []
        b = self.backend
        b.bus.on(ev.FRAME, frames.append)

        def reply(command, arguments):
            path = Path(arguments["filename"])
            paths.append(path)
            self.assertTrue(path.exists())
            path.write_bytes(b"P6\n1 1\n255\n\xff\x00\x00")

        b._conn.execute.side_effect = reply
        try:
            self.assertTrue(b._grab_frame())
            self.assertFalse(b._grab_frame())
            self.assertIs(frames[0], frames[1])
            b.swap_rb = True
            self.assertTrue(b._grab_frame())
            self.assertEqual(frames[2].fmt, "bgr888")
            self.assertEqual(len(set(paths)), 1)
        finally:
            b._run()  # 已停止的线程只执行收尾
        self.assertFalse(paths[0].exists())

    def test_ppm_reuses_only_complete_matching_pixels(self):
        pixels = bytes(range(6))
        header = b"P6\n# comment\n2 1\n255\n"
        self.assertIs(qmp.parse_ppm(header + pixels, pixels)[3], pixels)
        self.assertEqual(qmp.parse_ppm(header + pixels, pixels[:3])[3], pixels)
        self.assertEqual(qmp.parse_ppm(header + pixels, bytes(6))[3], pixels)
        for broken in (header + pixels[:-1], b"P6\n", b"P6\n0 2\n255\n", b"P6\na 2\n255\n"):
            with self.subTest(data=broken), self.assertRaises(qmp.QmpError):
                qmp.parse_ppm(broken, pixels)

    def test_same_pixels_with_new_geometry_report_resolution_change(self):
        b = self.backend
        replies = [b"P6\n1 2\n255\nabcdef", b"P6\n2 1\n255\nabcdef"]
        b._conn.execute.side_effect = lambda _, args: Path(args["filename"]).write_bytes(replies.pop(0))
        self.addCleanup(b._run)
        self.assertTrue(b._grab_frame())
        first = b.latest()
        self.assertTrue(b._grab_frame())
        self.assertEqual(b.resolution(), (2, 1))
        self.assertEqual(b.latest().stride, 6)
        self.assertIs(b.latest().pixels, first.pixels)


class BwrapFrames(unittest.TestCase):
    def test_home_devices_do_not_change_amr_defaults(self):
        home = {"home_battery": True, "home_touch_fifo": True}
        app = {"amr_battery": True, "amr_touch_fifo": True}
        both = {"battery": True, "touch_fifo": True}
        neither = {"battery": False, "touch_fifo": False}
        self.assertEqual(bw.panel_devices(home, None, None), both)
        self.assertEqual(bw.panel_devices(app, None, None), neither)
        self.assertEqual(bw.panel_devices(home, "app.amr", None), neither)
        self.assertEqual(bw.panel_devices(app, "app.amr", None), both)
        self.assertEqual(bw.panel_devices(home, "app.amr", "init"),
                         {"battery": True, "touch_fifo": False})

    @staticmethod
    def disk(sequence=1):
        return io.BytesIO(struct.pack("<Q", sequence) + bytes(504) + b"abcdwxyz")

    def test_short_or_torn_frames_are_retried(self):
        poll = bw.FramePoll(4)
        self.assertIsNone(poll.read(io.BytesIO(b"\x01")))
        self.assertIsNone(poll.read(self.disk(0)))
        self.assertIsNone(poll.read(io.BytesIO(self.disk().getvalue()[:-1])))
        torn = mock.Mock()
        torn.read.side_effect = [struct.pack("<Q", 1), b"wxyz", struct.pack("<Q", 2)]
        self.assertIsNone(poll.read(torn))
        self.assertEqual(poll.sequence, 0)
        self.assertEqual(poll.read(self.disk()), b"wxyz")
        self.assertEqual(poll.read(self.disk(2)), b"abcd")

    def test_idle_reads_header_only_and_input_extends_fast_poll(self):
        poll = bw.FramePoll(4)
        with mock.patch.object(bw.time, "monotonic", return_value=10) as now:
            self.assertEqual(poll.interval_ms(), 80)
            self.assertEqual(poll.read(self.disk()), b"wxyz")
            self.assertEqual(poll.interval_ms(), 16)
            now.return_value += 0.3
            stream = self.disk()
            self.assertIsNone(poll.read(stream))
            self.assertEqual(stream.tell(), 8)
            self.assertEqual(poll.interval_ms(), 80)
            poll.interact()
            poll.read(self.disk(2))
            now.return_value += 0.5
            self.assertEqual(poll.interval_ms(), 16)
            now.return_value += 0.6
            self.assertEqual(poll.interval_ms(), 80)


class ConsoleFrames(WindowTestBase):
    def test_pack_switch_discards_queued_frame_but_accepts_next_one(self):
        win = self.make_window(show=False)
        worker = threading.Thread(target=win.session.bus.emit, args=(ev.FRAME, FRAME))
        worker.start()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        win._apply_pack("a7p" if win.pack != "a7p" else "p5", announce=False)
        self.app.processEvents()
        self.assertFalse(win.canvas.has_frame)
        self.assertTrue(win._refit_next_frame)
        win.session.bus.emit(ev.FRAME, FRAME)
        self.app.processEvents()
        self.assertTrue(win.canvas.has_frame)
        self.assertFalse(win._refit_next_frame)

    def test_queued_frames_collapse_to_latest_in_both_windows(self):
        win = self.make_window(show=False)
        standalone = SignalBridge()
        for bridge, submit in [(win.bridge, lambda f: win.session.bus.emit(ev.FRAME, f)),
                               (standalone, standalone.push_frame)]:
            received = []
            bridge.frame.connect(received.append)
            frames = [Frame(bytes([i]) * 3, 1, 1, 3) for i in range(40)]

            def send():
                for frame in frames:
                    submit(frame)

            worker = threading.Thread(target=send)
            worker.start()
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(received, [])
            self.app.processEvents()
            self.assertEqual(received, [frames[-1]])
            submit(frames[0])
            self.app.processEvents()
            self.assertEqual(received[-1], frames[0])

    def test_layout_and_crop_follow_first_frame_switch_resize_and_external_change(self):
        win = self.make_window(show=False)
        win._decision = R.Decision(R.VIEW_NONE)
        crop = dict(enabled=True, x=0, y=0, w=100, h=80)
        with mock.patch.object(H, "current_pack", return_value="p5"), \
             mock.patch.object(H, "crop_for", return_value=crop) as check, \
             mock.patch.object(win, "_fit_window") as fit, \
             mock.patch.object(win, "_render_status") as status:
            win._on_frame(FRAME)
            win._frame_check_at = float("inf")
            for _ in range(12):
                win._on_frame(FRAME)
            self.assertEqual((check.call_count, fit.call_count, status.call_count), (1, 1, 1))
            win._frame_check_at = 0
            win._on_frame(FRAME)
            self.assertEqual((check.call_count, fit.call_count), (2, 1))
            check.return_value = dict(crop, y=10)
            win._frame_check_at = 0
            win._on_frame(FRAME)
            self.assertEqual(win.cfg.get("display.crop.y"), 10)
            win._refit_next_frame = True
            win._on_frame(FRAME)
            win._on_frame(Frame(bytes(6), 2, 1, 6))
            self.assertEqual((check.call_count, fit.call_count), (5, 4))

    def test_same_bytes_with_new_pixel_format_repaint(self):
        canvas = self.make_window(show=False).canvas
        for fmt, expect in [("rgb888", "#ff0000"), ("bgr888", "#0000ff")]:
            canvas.set_frame(Frame(b"\xff\x00\x00", 1, 1, 3, fmt))
            self.assertEqual(canvas.current_image().pixelColor(0, 0).name(), expect)
