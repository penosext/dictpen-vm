"""The integrated source and AMR sessions must stop without owning the VM's lifetime."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from vmgui.console import harness
import dpctl
import fast_amr
import watch_source


class SourceSession(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="工程 测试 ")
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.sdk = self.root / "sdk"
        self.sdk.mkdir()
        self.meta = self.sdk / "package.json"
        self.meta.write_text(json.dumps(dict(name="aiot-vue-cli", version="1.0.32")))
        self.project = self.root / "project"
        self.project.mkdir()
        self.args = argparse.Namespace(project=str(self.project), sdk=str(self.sdk),
                                       until_eof=False, amr=None, watch_amr_atomic=False)
        self.node = mock.patch.object(watch_source.shutil, "which", return_value="node")
        self.node.start()
        self.addCleanup(self.node.stop)

    def test_sdk_requires_exact_package(self):
        for name, version in [("wrong", "1.0.32"), ("aiot-vue-cli", "1.0.31")]:
            self.meta.write_text(json.dumps(dict(name=name, version=version)))
            with self.assertRaisesRegex(ValueError, "1.0.32"):
                watch_source.validate_inputs(self.project, self.sdk)
        self.meta.unlink()
        with self.assertRaisesRegex(ValueError, "package.json"):
            watch_source.validate_inputs(self.project, self.sdk)

    def test_first_build_error_does_not_boot(self):
        start = mock.Mock()
        with self.assertRaisesRegex(RuntimeError, "package.json"):
            watch_source.run_session(self.args, start)
        start.assert_not_called()

    def test_temporary_files_scoped_to_launch_including_failure(self):
        builds = []
        stopped = []

        def compiler(source, output, sdk, base, stop, *, scheduler, first):
            self.assertEqual(source, self.project.resolve())
            self.assertEqual(sdk, self.sdk.resolve())
            self.assertFalse(output.is_relative_to(self.root))
            self.assertEqual(output.parent, base)
            output.write_bytes(b"complete")
            builds.append(output)
            first.set_result(True)
            stopped.append(stop.wait(3))

        def launch(args, stop):
            self.assertFalse(stop.is_set())
            self.assertTrue(args.watch_amr_atomic)
            self.assertEqual(Path(args.amr).read_bytes(), b"complete")
            return 1

        with mock.patch.object(watch_source, "follow", side_effect=compiler):
            self.assertEqual(watch_source.run_session(self.args, launch), 1)
        self.assertFalse(builds[0].exists())
        self.assertEqual(stopped, [True])
        self.assertIsNone(self.args.amr)
        self.assertFalse(self.args.watch_amr_atomic)

    def test_lost_output_stops_both_halves(self):
        entered = threading.Event()

        def compiler(*args, first, **kwargs):
            first.set_result(True)
            self.assertTrue(entered.wait(3))
            raise SystemExit("external edit")

        def launch(args, stop):
            entered.set()
            self.assertTrue(stop.wait(3))

        with mock.patch.object(watch_source, "follow", side_effect=compiler):
            with self.assertRaisesRegex(RuntimeError, "external edit"):
                watch_source.run_session(self.args, launch)

    def test_closed_or_broken_stdin_sets_event(self):
        for replies in ([b"x", b""], [OSError()]):
            event = threading.Event()
            with mock.patch.object(sys, "stdin") as stdin, \
                    mock.patch.object(watch_source.os, "read", side_effect=replies) as read:
                stdin.fileno.return_value = 0
                watch_source.stop_on_eof(event)
            self.assertTrue(event.is_set())
            self.assertEqual(read.call_count, len(replies))

    def test_cancel_during_sdk_build(self):
        worker = watch_source.Worker.__new__(watch_source.Worker)
        worker.count = 0
        worker.proc = mock.Mock()
        worker.status = mock.Mock()
        event = threading.Event()
        event.set()
        with self.assertRaises(InterruptedError):
            worker.build(Path("edit-project"), event)
        worker.status.get.assert_not_called()


class CommandLine(unittest.TestCase):
    def invoke(self, *args):
        with mock.patch.object(sys, "argv", ["dpctl", "up", *args]), \
                contextlib.redirect_stderr(io.StringIO()):
            return dpctl.main()

    def test_invalid_combinations_are_rejected_before_compiling(self):
        for options in (["--project", "x"], ["--sdk", "s"], ["--until-eof"],
                        ["--project", "x", "--sdk", "s", "--amr", "z"],
                        ["--project", "x", "--sdk", "s", "--watch-amr"],
                        ["--project", "x", "--sdk", "s", "--fresh"],
                        ["--project", "x", "--sdk", "s", "--mode", "bwrap"],
                        ["--amr", "a.amr", "--until-eof"]):
            with self.subTest(options=options), mock.patch.object(dpctl, "_up") as up, \
                    mock.patch.object(watch_source, "run_session") as run:
                self.assertEqual(self.invoke("--fast", *options), 2)
                run.assert_not_called()
                up.assert_not_called()

    def test_hosted_session_dispatch(self):
        for options in (["--project", "x", "--sdk", "s"],
                        ["--amr", "a.amr", "--watch-amr"],
                        ["--amr", "a.amr", "--watch-amr-atomic"]):
            with self.subTest(options=options), \
                    mock.patch.object(watch_source, "run_session", return_value=19) as run:
                self.assertEqual(self.invoke("--fast", "--until-eof", *options), 19)
                args = run.call_args.args[0]
                self.assertTrue(args.until_eof)
                self.assertFalse(run.call_args.kwargs["interactive"])

    def test_stopped_monitor_does_not_touch_qemu(self):
        proc, watcher = mock.Mock(), mock.Mock()
        stop = threading.Event()
        stop.set()

        def follow(submit, wait, *, paused):
            self.assertTrue(wait(0))
            self.assertTrue(wait(10))

        watcher.follow.side_effect = follow
        with contextlib.redirect_stdout(io.StringIO()):
            fast_amr.watch(proc, watcher, mock.Mock(), pid_file="unused", stop=stop)
        self.assertEqual(proc.mock_calls, [])


class ConsoleProcess(unittest.TestCase):
    def test_non_destructive_save_without_force(self):
        with mock.patch.object(harness, "run_dpctl", return_value=(0, "")) as run:
            harness.save_fast("a7pro", force=False, for_miniapp=True)
            self.assertEqual(run.call_args.args[0], ["fast", "save", "--for-miniapp", "--pack", "a7pro"])
            harness.save_fast("p5")
            self.assertEqual(run.call_args.args[0], ["fast", "save", "--force", "--pack", "p5"])

    def test_cancel_pending_process(self):
        job = harness.MiniAppJob("a7pro", ["--amr", "demo.amr"])
        job.stop()
        with mock.patch.object(harness, "preflight_start", return_value=(True, "")), \
                mock.patch.object(subprocess, "Popen") as popen:
            self.assertEqual(job.run(self.fail), (0, ""))
            popen.assert_not_called()

    def test_gate_failure_no_process(self):
        job = harness.MiniAppJob("a7pro", ["--amr", "demo.amr"], vnc=True)
        with mock.patch.object(harness, "preflight_start", return_value=(False, "busy")) as guard, \
                mock.patch.object(subprocess, "Popen") as popen:
            self.assertEqual(job.run(self.fail), (1, "busy"))
            guard.assert_called_once_with(True)
            popen.assert_not_called()

    def test_cancel_closes_input_pipe_without_killing_the_process(self):
        path = "D:/src/有 空格/demo.amr"
        job = harness.MiniAppJob("a7pro", ["--amr", path, "--watch-amr", "--until-eof"])
        proc = mock.Mock(stdin=io.BytesIO(), stdout=io.BytesIO("已启动\n".encode()))
        proc.wait.return_value = 0
        with mock.patch.object(harness, "preflight_start", return_value=(True, "")), \
                mock.patch.object(subprocess, "Popen", return_value=proc) as popen:
            self.assertEqual(job.run(lambda _: job.stop()), (0, "已启动"))
            self.assertIn(path, popen.call_args.args[0])
            self.assertNotIn("shell", popen.call_args.kwargs)
        self.assertTrue(proc.stdin.closed)
        self.assertTrue(proc.stdout.closed)
        proc.kill.assert_not_called()
        proc.terminate.assert_not_called()
