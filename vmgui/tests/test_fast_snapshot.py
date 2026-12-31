"""Exercise fast-save failures without starting QEMU or touching real state."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from vmgui.console import harness

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import fast_snapshot as fast

D = harness.DPCTL
FINAL = b"\n".join((fast._START, fast._LOGO, fast._HOME, fast._DONE))
SCREEN = b"P6\n96 48\n255\n"
CARDS = SCREEN + (b"\x20\xaa\xff" * 32 + bytes(3) + b"\x32\xe0\xaa" * 31
                  + bytes(3) + b"\x99\x55\xf1" * 31) * 48


class TestFastReadiness(unittest.TestCase):
    def test_opted_in_launchers_report_both_start_paths(self):
        enabled = set()
        for name in D.packlib.pack_names():
            p = D.packlib.load_pack(name)
            if p.adapt.get("snapshot_home") == "tiles":
                enabled.add(name)
                patches = Path(p.dir) / "patches"
                keys = (patches / "S50vm-keys").read_bytes()
                launch = (patches / "runDictPen.sh").read_bytes()
                self.assertIn(b"DICTPEN_EARLY_KEYS=0", launch)
                self.assertLess(launch.index(b"/usr/bin/vm-keys-apply"), launch.index(fast._START))
                self.assertLess(launch.index(fast._START), launch.index(b"/usr/bin/miniapp >"))
                self.assertLess(launch.index(b"/usr/bin/miniapp >"), launch.index(fast._EXIT))
                self.assertIn(b"fake-keys.fifo", keys)
                self.assertIn(b"gpio-keys", keys)
                self.assertLess(keys.index(b"/usr/bin/vm-keys-apply"), keys.index(fast._START))
                self.assertLess(keys.index(fast._START), keys.index(b"setsid /usr/bin/miniapp"))
        self.assertEqual(enabled, {"a7p", "a7pro"})

    def test_waits_for_latest_boot(self):
        self.assertFalse(fast.finished_startup(b"".join((fast._LOGO, fast._HOME, fast._DONE))))
        self.assertFalse(fast.finished_startup(FINAL + fast._START))
        self.assertFalse(fast.finished_startup(FINAL + fast._LOGO))
        self.assertFalse(fast.finished_startup(FINAL + fast._HOME))
        self.assertTrue(fast.finished_startup(FINAL + b"\n" + FINAL))
        self.assertFalse(fast.finished_startup(FINAL + fast._EXIT))
        self.assertTrue(fast.finished_startup(FINAL + fast._EXIT + FINAL))

    def test_new_app_must_settle_even_when_desktop_looks_identical(self):
        now = [0.0]
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "serial"
            log.write_bytes(FINAL)
            stamps = []

            def capture():
                stamps.append(now[0])
                if len(stamps) == 3:
                    with log.open("ab") as f:
                        f.write(fast._EXIT + FINAL)
                return CARDS

            with mock.patch.object(fast.time, "monotonic", side_effect=lambda: now[0]), \
                 mock.patch.object(fast.time, "sleep", side_effect=lambda d: now.__setitem__(0, now[0] + d)):
                self.assertTrue(fast.wait_for_desktop(log, capture, lambda: True, 96, 48,
                                                      settle=3, timeout=9))
            self.assertEqual(stamps, [0, 1, 2, 3, 4, 5, 6])

    def test_backlogged_exit_cannot_be_saved_as_a_live_desktop(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "serial"
            log.write_bytes(FINAL + bytes(280000) + fast._EXIT)
            capture = mock.Mock(return_value=CARDS)
            with mock.patch.object(fast.time, "sleep"):
                alive = mock.Mock(side_effect=[True, True, True, False])
                self.assertFalse(fast.wait_for_desktop(log, capture, alive, 96, 48, settle=0.001))
            capture.assert_not_called()

    def test_sample_requires_complete_colour_frame(self):
        self.assertTrue(fast.desktop_sample(CARDS, 96, 48))
        black = SCREEN + bytes(96 * 48 * 3)
        cropped = SCREEN + (b"\x20\xaa\xff" * 64 + bytes(32 * 3)) * 48
        joined = CARDS.replace(bytes(3), b"\x20\xaa\xff")
        wrong_theme = SCREEN + (b"\x20\xaa\xff" * 49 + bytes(3) + b"\x99\x55\xf1" * 46) * 48
        for bad in (black, cropped, joined, wrong_theme, CARDS[:-1], CARDS + b"x", CARDS.replace(b"96", b"97"),
                    CARDS.replace(b"255", b"15"), CARDS.replace(b"P6", b"P3")):
            self.assertFalse(fast.desktop_sample(bad, 96, 48))

    def test_visible_cards_can_be_letterboxed_or_touch_at_the_edge(self):
        colors = (b"\xff\x20\x20", b"\x20\xff\x20", b"\x20\x20\xff", b"\xff\xaa\x20")
        row = b"".join(rgb * 24 for rgb in colors)
        four = SCREEN + bytes(96 * 12 * 3) + row * 24 + bytes(96 * 12 * 3)
        layout = {"height": 24, "cuts": [24, 48, 72]}
        self.assertFalse(fast.desktop_sample(four, 96, 48, layout))
        layout["joined"] = True
        self.assertTrue(fast.desktop_sample(four, 96, 48, layout))
        self.assertFalse(fast.desktop_sample(four, 96, 48, dict(layout, height=48)))
        self.assertFalse(fast.desktop_sample(four.replace(colors[-1], bytes(3)), 96, 48, layout))
        self.assertFalse(fast.desktop_sample(four.replace(colors[-1], colors[-2]), 96, 48, layout))

    def test_reject_invalid_home_layout_before_starting(self):
        for layout in ({"cuts": [32, 64]}, {"height": 48}, {"height": 49, "cuts": [32, 64]},
                       {"height": 48, "cuts": [32, 30]}, {"height": 48, "cuts": [32, 91]},
                       {"height": 48, "cuts": [True, 64]}, {"height": 48, "cuts": [-20, 64]},
                       {"height": 48, "cuts": [32, 64], "joined": "no"}):
            data = {"display": {"xres": 96, "yres": 48}, "adapt": {"snapshot_home": layout}}
            with self.subTest(layout=layout), self.assertRaises(D.packlib.PackError):
                D.packlib.Pack("test", data, ".")

    def test_visual_profile_waits_for_this_boot_and_a_stable_home(self):
        now = [0.0]
        layout = {"height": 48, "cuts": [32, 64]}
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "serial"
            log.write_bytes(b"loading")
            capture = mock.Mock(side_effect=[b"", CARDS, CARDS, CARDS, CARDS])

            def tick(delay):
                if now[0] == 0:
                    capture.assert_not_called()
                    with log.open("ab") as f:
                        f.write(b"### switch_root -> /mnt")
                now[0] += delay

            with mock.patch.object(fast.time, "monotonic", side_effect=lambda: now[0]), \
                 mock.patch.object(fast.time, "sleep", side_effect=tick):
                self.assertTrue(fast.wait_for_desktop(log, capture, lambda: True, 96, 48,
                                                      10, settle=3, layout=layout))
            self.assertEqual(capture.call_count, 5)

    def test_missing_log_and_early_exit_never_capture(self):
        capture = mock.Mock()
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "missing"
            with mock.patch.object(fast.time, "sleep"):
                self.assertFalse(fast.wait_for_desktop(log, capture, mock.Mock(side_effect=[True, False]), 96, 48))
        capture.assert_not_called()

    def test_black_or_changed_frame_resets_settle_time(self):
        clock = [0.0]
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "serial"
            log.write_bytes(FINAL)
            changed = CARDS.replace(b"\x20\xaa\xff", b"\xff\xaa\x20")
            get = mock.Mock(side_effect=[CARDS, CARDS, b"", changed, FileNotFoundError("no frame"),
                                         changed, CARDS, CARDS, CARDS, CARDS])
            with mock.patch.object(fast.time, "monotonic", side_effect=lambda: clock[0]), \
                 mock.patch.object(fast.time, "sleep", side_effect=lambda d: clock.__setitem__(0, clock[0] + d)):
                self.assertTrue(fast.wait_for_desktop(log, get, lambda: True, 96, 48, 6, settle=1.5))
            self.assertEqual(get.call_count, 10)

    def test_monitor_ownership_failure_is_not_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "serial"
            log.write_bytes(FINAL)
            capture = mock.Mock(side_effect=OSError("monitor belongs to someone else"))
            with self.assertRaises(OSError):
                fast.wait_for_desktop(log, capture, lambda: True, 96, 48)
            capture.assert_called_once()

    def test_snapshot_must_include_memory(self):
        def info(size, name="ready"):
            return json.dumps({"snapshots": [{"name": name, "vm-state-size": size}]})
        for data in (b"", b"[]", b"{}", info(1, "not-ready"), info(0), info("123"), info(True)):
            self.assertFalse(fast.has_vm_state(data, "ready"))
        self.assertTrue(fast.has_vm_state(info(1234), "ready"))


class TestSetupScreen(unittest.TestCase):
    def test_detection_needs_an_exact_frame_for_the_right_pack(self):
        for name, w, h in (("a6pro", 560, 170), ("a7pro", 640, 172)):
            with self.subTest(name=name):
                raw = bytes(w * h * 3)
                image = f"P6\n{w} {h}\n255\n".encode() + raw
                self.assertFalse(fast._setup_frame(image, name))
                entry = (name, w, h, fast.hashlib.sha256(raw).hexdigest())
                with mock.patch.dict(fast._SETUP, {name: entry}):
                    self.assertTrue(fast._setup_frame(image, name))
                    for other in ("a6pro", "a7pro", "a7p", None):
                        if other != name:
                            self.assertFalse(fast._setup_frame(image, other))
                    for damaged in (image[:-1], image + b"\n", image[:-1] + b"x",
                                    image.replace(f"{w} {h}".encode(), f"{h} {w}".encode())):
                        self.assertFalse(fast._setup_frame(damaged, name))

    def wait(self, capture, *, enabled=True, timeout=27, tick=None, serial=None):
        self.now = 0
        layout = {"height": 48, "cuts": [32, 64]}

        def sleep(delay):
            self.now += delay
            if tick:
                tick()

        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "serial"
            log.write_bytes(serial if serial is not None else b"### switch_root -> /mnt")
            self.log = log
            pack = "a7pro" if serial is not None else "a6pro"
            with mock.patch.object(fast.time, "monotonic", side_effect=lambda: self.now), \
                 mock.patch.object(fast.time, "sleep", side_effect=sleep), \
                 mock.patch.object(fast, "_setup_frame", side_effect=lambda data, p: p == pack and data == b"setup"):
                return fast.wait_for_desktop(log, capture, lambda: True, 96, 48, timeout,
                                             settle=1.5, layout=layout if serial is None else None,
                                             setup_pack=pack if enabled else None)

    def test_only_development_save_can_end_early(self):
        with self.assertRaisesRegex(ValueError, "开始激活"):
            self.wait(lambda: b"setup")
        self.assertEqual(self.now, 20)
        self.assertFalse(self.wait(lambda: b"setup", enabled=False))
        self.assertEqual(self.now, 27)

    def test_a7pro_boot_complete_without_home_only_checks_for_setup(self):
        serial = FINAL.replace(fast._HOME, b"")
        with self.assertRaisesRegex(ValueError, "A7 Pro 持续显示"):
            self.wait(lambda: b"setup", serial=serial)
        self.assertEqual(self.now, 20)
        # Even a pixel-perfect set of cards cannot substitute for the home marker.
        self.assertFalse(self.wait(lambda: CARDS, serial=serial))
        capture = mock.Mock(return_value=b"setup")
        self.assertFalse(self.wait(capture, serial=serial, enabled=False))
        capture.assert_not_called()

    def test_a7pro_setup_checks_wait_for_a_live_boot(self):
        capture = mock.Mock(return_value=b"setup")
        for serial in (fast._DONE, fast._START + fast._LOGO, FINAL + fast._EXIT,
                       FINAL + fast._EXIT + fast._START + fast._LOGO):
            self.assertFalse(self.wait(capture, serial=serial))
        capture.assert_not_called()

    def test_a7pro_restart_does_not_reuse_setup_time(self):
        serial = FINAL.replace(fast._HOME, b"")

        def tick():
            if self.now == 12:
                with self.log.open("ab") as log:
                    log.write(fast._EXIT + serial)

        self.assertFalse(self.wait(lambda: b"setup", serial=serial, tick=tick))

    def test_a7pro_delayed_home_can_still_be_saved(self):
        serial = FINAL.replace(fast._HOME, b"")

        def tick():
            if self.now == 17:
                with self.log.open("ab") as log:
                    log.write(fast._HOME + fast._DONE)

        self.assertTrue(self.wait(lambda: b"setup" if self.now < 17 else CARDS,
                                  serial=serial, tick=tick))

    def test_transient_prompt_can_reach_the_desktop(self):
        self.assertTrue(self.wait(lambda: b"setup" if self.now < 19 else CARDS))

    def test_interrupted_capture_resets_the_deadline(self):
        def capture():
            if self.now == 12:
                raise FileNotFoundError
            return b"setup"

        self.assertFalse(self.wait(capture))

    def test_host_sleep_is_not_part_of_the_observation(self):
        def tick():
            if self.now == 3:
                self.now += 20

        self.assertFalse(self.wait(lambda: b"setup", tick=tick))


class TestFastPublish(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(D, "print", create=True))
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.stage = self.root / "build"
        self.stage.mkdir()
        self.state = self.root / "fast-a7p.qcow2"
        self.meta = self.root / "fast-a7p.json"
        self.state.write_bytes(b"old-snapshot")
        self.meta.write_bytes(b"old-metadata")
        (self.stage / "state.qcow2").write_bytes(b"new-snapshot")
        (self.stage / "state.json").write_bytes(b"new-metadata")

    def test_publish_when_both_ready(self):
        fast.publish(self.stage, self.state, self.meta)
        self.assertEqual(self.state.read_bytes(), b"new-snapshot")
        self.assertEqual(self.meta.read_bytes(), b"new-metadata")
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_status_checks_the_metadata_before_offering_restore(self):
        fields = dict(pack="a7p", tag="ready", memory="2G", smp=2, audio=False)
        with mock.patch.object(D, "VM", str(self.root)):
            for bad in ([], None, 2, {}, dict(fields, tag="other"), dict(fields, pack="a7pro"),
                        dict(fields, smp=True), dict(fields, memory=2), dict(fields, smp=0),
                        dict(fields, scan="false"), dict(fields, scan=1),
                        dict(fields, display_rom="false")):
                with self.subTest(bad=bad):
                    self.meta.write_text(json.dumps(bad))
                    self.assertFalse(D.fast_status("a7p")["ready"])
            self.meta.write_text(json.dumps(dict(fields, state="wrong-file")))
            status = D.fast_status("a7p")
            self.assertTrue(status["ready"])
            self.assertEqual(Path(status["state"]), self.state)
            self.assertIs(status["scan"], False)
            self.meta.write_text(json.dumps(dict(fields, scan=True)))
            self.assertIs(D.fast_status("a7p")["scan"], True)

    def test_preload_is_preserved_where_required_for_lookup(self):
        for pack, flag in (("a7p", "--no-scan"), ("s6pro", "--scan"),
                           ("x5pro", "--scan"), ("p5", "--scan")):
            with self.subTest(pack=pack), \
                 mock.patch.multiple(D, VM=str(self.root), ROOT=str(self.root), QEMU_IMG="fake"), \
                 mock.patch.object(D.subprocess, "run", side_effect=[
                     subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 1)]) as run, \
                 mock.patch.object(D, "machine_plan", return_value=("2G", 2, {}, {})):
                code, _ = D._build_fast_snapshot(pack, "unused", str(self.state), str(self.meta), self.stage)
                self.assertNotEqual(code, 0)
                args = run.call_args_list[1].args[0]
                self.assertEqual([s for s in args if s in ("--scan", "--no-scan")], [flag])
                self.assertIn("--no-audio", args)

    def test_only_two_helpers_receive_developer_scheduling(self):
        import qemu_cpu
        for dev in (False, True):
            with self.subTest(developer=dev), \
                 mock.patch.multiple(D, VM=str(self.root), ROOT=str(self.root), QEMU_IMG="img"), \
                 mock.patch.object(qemu_cpu, "run_snapshot_helper", side_effect=[
                     subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 1)]) as run, \
                 mock.patch.object(D, "machine_plan", return_value=("2G", 2, {}, {})):
                code, _ = D._build_fast_snapshot("a7p", "raw.img", str(self.state), str(self.meta),
                                                 self.stage, for_miniapp=dev)
                self.assertNotEqual(code, 0)
                a, b = run.call_args_list
                self.assertEqual(a.args[0][:2], ["img", "convert"])
                self.assertIn("up", b.args[0])
                self.assertEqual(b.kwargs["env"]["DICTPEN_STATE_IMG"], str(self.stage / "state.qcow2"))
                self.assertEqual([c.kwargs["timeout"] for c in (a, b)], [900, 180])
                self.assertEqual([c.kwargs["developer"] for c in (a, b)], [dev, dev])

    def test_another_launch_never_receives_snapshot_or_quit(self):
        for record, pid, matches in ((None, 19, False), (17, 19, True), (17, 17, False)):
            receipt = mock.Mock(pid=record) if record else None
            with self.subTest(receipt=record, current=pid, matches=matches), \
                 mock.patch.multiple(D, VM=str(self.root), ROOT=str(self.root), QEMU_IMG="fake",
                                     own_qemu_pid=lambda: pid), \
                 mock.patch.object(D, "_hmp") as monitor, \
                 mock.patch.object(D, "_hmp_quit") as quit_vm, \
                 mock.patch.object(D.procutil, "read_pid_record", return_value=receipt) as read, \
                 mock.patch.object(D.procutil, "pid_matches", return_value=matches), \
                 mock.patch.object(D.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)), \
                 mock.patch.object(D, "machine_plan", return_value=("2G", 2, {}, {})):
                rc, _ = D._build_fast_snapshot("a7p", "unused", str(self.state), str(self.meta),
                                               self.stage)
                self.assertNotEqual(rc, 0)
                read.assert_called_once_with(self.stage / "qemu.pid")
                monitor.assert_not_called()
                quit_vm.assert_not_called()
                self.assertEqual(self.state.read_bytes(), b"old-snapshot")
                self.assertEqual(self.meta.read_bytes(), b"old-metadata")

    def test_missing_metadata_preserves_previous(self):
        (self.stage / "state.json").unlink()
        with self.assertRaises(FileNotFoundError):
            fast.publish(self.stage, self.state, self.meta)
        self.assertEqual(self.state.read_bytes(), b"old-snapshot")
        self.assertEqual(self.meta.read_bytes(), b"old-metadata")

    def test_each_rename_failure_restores_both_files(self):
        replace = os.replace
        for failure in range(1, 5):
            with self.subTest(rename=failure):
                calls = []
                def move(a, b):
                    calls.append((a, b))
                    if len(calls) == failure:
                        raise PermissionError("in use")
                    replace(a, b)
                with mock.patch.object(fast.os, "replace", side_effect=move), self.assertRaises(PermissionError):
                    fast.publish(self.stage, self.state, self.meta)
                self.assertEqual(self.state.read_bytes(), b"old-snapshot")
                self.assertEqual(self.meta.read_bytes(), b"old-metadata")
                self.assertEqual(len(list(self.stage.glob("*.previous"))), 0)

    def test_force_still_preserves_previous_on_boot_failure(self):
        raw = self.root / "cold.img"
        raw.write_bytes(b"cold")
        process = subprocess.CompletedProcess([], 17, b"", b"cannot boot")
        with mock.patch.multiple(D, VM=str(self.root), ROOT=str(self.root), QEMU_IMG="fake",
                                 vm_running=lambda: False, state_img_for=lambda p: str(raw)), \
             mock.patch.object(D.subprocess, "run",
                               side_effect=[subprocess.CompletedProcess([], 0), process]) as run, \
             mock.patch.object(D, "machine_plan", return_value=("2G", 2, {}, {})):
            rc, _ = D.save_fast_snapshot("a7p", force=True)
        self.assertNotEqual(rc, 0)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(raw.read_bytes(), b"cold")
        self.assertEqual(self.state.read_bytes(), b"old-snapshot")
        self.assertEqual(self.meta.read_bytes(), b"old-metadata")
        self.assertEqual(list(self.root.glob("fast-save-*")), [])
