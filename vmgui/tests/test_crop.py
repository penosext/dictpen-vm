"""G1：display.crop 支持非零原点（裁剪、映射、绝对轴、画布、截图、优先级）。"""
from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from vmgui.backends import qmp  # noqa: E402
from vmgui.backends.base import Frame, content_rect, crop_rect  # noqa: E402
from vmgui.config import Config  # noqa: E402
from vmgui.console import harness as H  # noqa: E402
from vmgui.console import texts as T  # noqa: E402
from vmgui.console import window as W  # noqa: E402
from vmgui.core import events as ev  # noqa: E402
from vmgui.core import rules as R  # noqa: E402
from vmgui.input import mapper  # noqa: E402
from vmgui.tests.window_base import WindowTestBase  # noqa: E402
from vmgui.view.canvas import Canvas  # noqa: E402

P5_CROP = {"enabled": True, "x": 0, "y": 107, "w": 960, "h": 266}


def _cfg(crop=None) -> Config:
    overrides = {"display": {"crop": crop}} if crop else {}
    return Config.load(cli_overrides=overrides, profiles=[], user_path=os.devnull)


class TestCropRect(unittest.TestCase):
    def test_nonzero_origin(self):
        result = crop_rect(P5_CROP, 960, 480)
        self.assertTrue(result.valid)
        self.assertEqual(result.rect, (960, 266, 0, 107))
        self.assertEqual(content_rect(P5_CROP, 960, 480), (960, 266, 0, 107))

    def test_disabled_is_whole_frame(self):
        self.assertEqual(content_rect({"enabled": False, "w": 10, "h": 10}, 960, 480),
                         (960, 480, 0, 0))

    def test_negative_origin_is_clamped(self):
        result = crop_rect({"enabled": True, "x": -5, "y": -9, "w": 100, "h": 50},
                           960, 480)
        self.assertTrue(result.valid)
        self.assertEqual(result.rect, (100, 50, 0, 0))

    def test_size_zero_falls_back(self):
        result = crop_rect({"enabled": True, "x": 0, "y": 107, "w": 0, "h": 266},
                           960, 480)
        self.assertFalse(result.valid)
        self.assertEqual(result.reason, "size")
        self.assertEqual(result.rect, (960, 480, 0, 0))

    def test_overflow_falls_back(self):
        result = crop_rect({"enabled": True, "x": 10, "y": 300, "w": 960, "h": 266},
                           960, 480)
        self.assertFalse(result.valid)
        self.assertEqual(result.reason, "out")
        self.assertEqual(result.rect, (960, 480, 0, 0))


class TestPackDeclaration(unittest.TestCase):
    def test_p5_declares_ui_band(self):
        self.assertEqual(H.ui_rect("p5"), {"x": 0, "y": 107, "w": 960, "h": 266})
        self.assertEqual(H.crop_for("p5"), P5_CROP)

    def test_measured_desktop_and_miniapp_bands(self):
        for pack, width, y, height in (("x6pro", 960, 107, 266), ("x3s342", 800, 113, 254)):
            with self.subTest(pack=pack):
                self.assertEqual(H.crop_for(pack), {
                    "enabled": True, "x": 0, "y": y, "w": width, "h": height})
                self.assertEqual(2 * y + height, 480)

    def test_missing_pack_means_no_crop(self):
        self.assertIsNone(H.ui_rect("no-such-pack"))
        self.assertFalse(H.crop_for("no-such-pack")["enabled"])


class TestConfigPriority(unittest.TestCase):
    def test_pack_layer_is_between_defaults_and_user(self):
        pack = {"display": {"crop": {"enabled": True, "x": 0, "y": 107,
                                     "w": 960, "h": 266}}}
        user = _cfg()
        user.user_layer = {"display": {"crop": {"enabled": True, "x": 1,
                                                "y": 2, "w": 100, "h": 50}}}
        user.pack_layer = pack
        user._rebuild()
        self.assertEqual(user.get("display.crop.y"), 2)     # 用户显式设置赢
        self.assertEqual(user.source_of("display.crop.enabled"), "user")

    def test_cli_beats_pack(self):
        cfg = Config.load(cli_overrides={"display": {"crop": {"enabled": True,
                                                              "x": 5, "y": 6,
                                                              "w": 70, "h": 80}}},
                          profiles=[], user_path=os.devnull,
                          pack_defaults={"display": {"crop": P5_CROP}})
        self.assertEqual(cfg.get("display.crop.x"), 5)

    def test_invalid_crop_warns_and_falls_back(self):
        cfg = _cfg({"enabled": True, "x": 0, "y": 107, "w": 0, "h": 266})
        self.assertFalse(cfg.get("display.crop.enabled"))
        self.assertTrue(any("display.crop" in w for w in cfg.warnings))


class TestMapping(unittest.TestCase):
    def test_round_trip_with_offsets(self):
        for zoom, dpr in ((None, 1.0), (None, 1.5), (1.0, 1.0), (1.5, 1.5),
                          (2.0, 1.0), (3.0, 1.5)):
            mode = "fit" if zoom is None else "free"
            t = mapper.build_transform(1200, 700, 960, 480, mode=mode,
                                       rotation=0, crop=P5_CROP, zoom=zoom or 1.0,
                                       dpi_scale=dpr)
            for gx, gy in ((0, 107), (120, 163), (959, 372)):
                point = mapper.guest_to_screen(gx, gy, t)
                self.assertIsNotNone(point, f"zoom={zoom} dpr={dpr} ({gx},{gy})")
                back = mapper.screen_to_guest(point[0], point[1], t)
                self.assertLessEqual(abs(back[0] - gx), 0.5, (zoom, dpr, gx, gy))
                self.assertLessEqual(abs(back[1] - gy), 0.5, (zoom, dpr, gx, gy))

    def test_outside_visible_area(self):
        t = mapper.build_transform(1200, 700, 960, 480, mode="fit", crop=P5_CROP)
        # 带外：canvas 不转发（inside=False）；即便调用坐标也被钳进帧内。
        self.assertFalse(mapper.inside(10, 10, t))
        self.assertFalse(mapper.inside(600, 690, t))
        self.assertIsNone(mapper.guest_to_screen(480, 50, t))
        self.assertIsNone(mapper.guest_to_screen(480, 400, t))
        gx, gy = mapper.screen_to_guest(10, 10, t)
        self.assertTrue(0 <= gx < 960 and 0 <= gy < 480)

    def test_rotation_after_crop(self):
        for rotation in (0, 90, 180, 270):
            t = mapper.build_transform(1200, 700, 960, 480, mode="fit",
                                       rotation=rotation, crop=P5_CROP)
            for gx, gy in ((0, 107), (120, 163), (959, 372)):
                point = mapper.guest_to_screen(gx, gy, t)
                self.assertIsNotNone(point)
                back = mapper.screen_to_guest(point[0], point[1], t)
                self.assertLessEqual(abs(back[0] - gx), 0.5, (rotation, gx, gy))
                self.assertLessEqual(abs(back[1] - gy), 0.5, (rotation, gx, gy))


class _FakeConn:
    def __init__(self):
        self.calls = []

    def execute(self, name, args):
        self.calls.append((name, args))
        return {}


class TestQmpAbsoluteAxis(unittest.TestCase):
    def _capture(self, crop, x, y, size=(960, 480)):
        backend = qmp.QmpBackend(_cfg(crop), ev.EventBus())
        backend._conn = _FakeConn()
        backend._size = size
        backend._queue = [("pointer", (x, y, 1, True))]
        backend._drain_input()
        name, args = backend._conn.calls[-1]
        self.assertEqual(name, "input-send-event")
        values = {event["data"]["axis"]: event["data"]["value"]
                  for event in args["events"] if event["type"] == "abs"}
        return values["x"], values["y"]

    def test_p5_band(self):
        # 点击整帧坐标 (120, 107+163)：绝对轴按整帧 960×480 归一化。
        ax, ay = self._capture(P5_CROP, 120, 270)
        self.assertEqual(ax, round(120 / 960 * 32767))
        self.assertEqual(ay, round(270 / 480 * 32767))

    def test_x_offset(self):
        crop = {"enabled": True, "x": 50, "y": 100, "w": 300, "h": 200}
        ax, ay = self._capture(crop, 170, 263, size=(400, 400))
        self.assertEqual(ax, round(170 / 400 * 32767))
        self.assertEqual(ay, round(263 / 400 * 32767))


def _band_frame() -> Frame:
    row_red = bytes((255, 0, 0)) * 960
    row_green = bytes((0, 255, 0)) * 960
    row_blue = bytes((0, 0, 255)) * 960
    pixels = row_red * 107 + row_green * 266 + row_blue * 107
    return Frame(pixels=pixels, width=960, height=480, stride=960 * 3,
                 fmt="rgb888")


class TestCanvasCrop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_only_green_band_is_drawn(self):
        canvas = Canvas(_cfg(P5_CROP))
        canvas.resize(960, 266)
        canvas.set_frame(_band_frame())
        QTest.qWait(30)
        image = canvas.grab().toImage()
        for x, y in ((5, 5), (480, 133), (955, 260)):
            color = QColor(image.pixel(x, y))
            self.assertGreater(color.green(), 180, (x, y, color.name()))
            self.assertLess(color.red(), 60, (x, y, color.name()))
            self.assertLess(color.blue(), 60, (x, y, color.name()))


class TestScreenshotCrop(unittest.TestCase):
    def test_crop_file_to_visible_area(self):
        image = QImage(960, 480, QImage.Format_RGB32)
        image.fill(QColor("red"))
        for y in range(107, 373):
            for x in range(960):
                image.setPixelColor(x, y, QColor(0, 255, 0))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "shot.png")
            image.save(path)
            W._crop_image_file(path, (960, 266, 0, 107))
            cropped = QImage(path)
            self.assertEqual((cropped.width(), cropped.height()), (960, 266))
            self.assertEqual(QColor(cropped.pixel(10, 10)).green(), 255)


class TestStatusTooltip(unittest.TestCase):
    def _input(self, **extra):
        base = dict(pack="p5", runtime="", pstate="fresh", vm_running=True,
                    view=R.VIEW_NONE, has_frame=True, frame_w=960, frame_h=266,
                    panel_w=960, panel_h=480, zoom="0.9×", uptime_token="4 分",
                    probe_ok="ok", probe_values={}, ui_starting=False,
                    waited_text="", rate_text="画面间隔 200 ms")
        base.update(extra)
        return W.StatusInput(**base)

    def test_crop_tooltip(self):
        items = W.status_items(self._input(crop=P5_CROP, full_w=960, full_h=480))
        size = next(i for i in items if i.kind == "frame_size")
        self.assertEqual(size.text, "画面 960×266")
        self.assertEqual(size.tooltip, T.status_crop_tip(960, 480, 0, 107))

    def test_invalid_crop_tooltip(self):
        items = W.status_items(self._input(crop=P5_CROP, full_w=960, full_h=480,
                                           crop_valid=False, crop_reason="out"))
        size = next(i for i in items if i.kind == "frame_size")
        self.assertEqual(size.tooltip, T.STATUS_CROP_INVALID_OUT_STATE)


class TestWindowCropPriority(WindowTestBase):
    def test_user_crop_wins_over_pack(self):
        win = self.make_window(running=True, width=1280, height=820)
        user = {"enabled": True, "x": 1, "y": 2, "w": 100, "h": 50}
        win.cfg.set("display.crop", user)
        win._apply_crop_from_frame()
        self.assertEqual(win.cfg.get("display.crop"), user)

    def test_pack_crop_applied_and_rechecked(self):
        win = self.make_window(running=True, width=1280, height=820)
        win.cfg.set_pack_default("display.crop",
                                 {"enabled": True, "x": 0, "y": 0,
                                  "w": 960, "h": 266})
        win._apply_crop_from_frame()
        self.assertEqual(win.cfg.get("display.crop"),
                         {"enabled": True, "x": 0, "y": 107,
                          "w": 960, "h": 266})
        self.assertEqual(win.canvas.oriented_size(), (960, 266))

    def test_full_frame_toggle_is_runtime_only(self):
        win = self.make_window(running=True, width=1280, height=820)
        win.cfg.set("display.crop", P5_CROP)
        self.assertEqual(win._visible_crop(), (960, 266, 0, 107))
        win._toggle_full_frame(True)
        self.assertFalse(win.cfg.get("display.crop")["enabled"])
        self.assertIsNone(win._visible_crop())
        self.assertEqual(win.canvas.oriented_size(), (960, 480))
        win._toggle_full_frame(False)
        self.assertEqual(win.cfg.get("display.crop"), P5_CROP)
        self.assertEqual(win._visible_crop(), (960, 266, 0, 107))


if __name__ == "__main__":
    unittest.main()
