"""Windows can supply OEM netstat output to a Python process in UTF-8 mode."""
import os
import socket
import struct
import subprocess
import unittest
from unittest import mock

from vmgui.console import harness

processes = harness.procutil


class TestWindowsListeners(unittest.TestCase):
    def test_both_address_families_and_duplicate_pids(self):
        table = {2222: set(), 4446: set()}
        row = struct.pack("<6I", 2, 0, socket.htons(2222), 0, 0, 4499)
        other = struct.pack("<6I", 2, 0, socket.htons(5555), 0, 0, 1177)
        processes._windows_table(struct.pack("<I", 3) + row + row + other, False, table)
        v6 = struct.pack("<16sII16sIIII", b"", 0, socket.htons(2222), b"", 0, 0, 2, 7788)
        processes._windows_table(struct.pack("<I", 1) + v6, True, table)
        self.assertEqual(table, {2222: {4499, 7788}, 4446: set()})

    def test_unusable_rows_are_not_a_free_port(self):
        for raw in (struct.pack("<I", 1), struct.pack("<7I", 1, 2, 0, socket.htons(2222), 0, 0, 0),
                    struct.pack("<7I", 1, 5, 0, socket.htons(2222), 0, 0, 33)):
            with self.assertRaises(ValueError):
                processes._windows_table(raw, False, {2222: set()})

    def test_native_snapshot_retries_growth_and_never_exposes_partial_results(self):
        def collect(buf, size, sort, family, level, reserved):
            self.assertEqual((level, reserved), (3, 0))
            if len(buf) < 32768:
                size._obj.value = 32768
                return 122
            if family == socket.AF_INET:
                buf[:28] = struct.pack("<7I", 1, 2, 0, socket.htons(2222), 0, 0, 7654)
            elif fail_v6:
                return 5
            else:
                buf[:4] = struct.pack("<I", 0)
            return 0

        lib = mock.Mock()
        lib.GetExtendedTcpTable.side_effect = collect
        processes._tcp_table_reader.cache_clear()
        self.addCleanup(processes._tcp_table_reader.cache_clear)
        with mock.patch("ctypes.WinDLL", return_value=lib, create=True) as load:
            fail_v6 = False
            self.assertEqual(processes._win_listener_pids([2222]), {2222: {7654}})
            self.assertEqual(lib.GetExtendedTcpTable.call_count, 4)
            fail_v6 = True
            self.assertIsNone(processes._win_listener_pids([2222]))
            load.assert_called_once_with("iphlpapi.dll", winmode=0x800)

    def test_native_snapshot_avoids_subprocess(self):
        with mock.patch.object(os, "name", "nt"), \
                mock.patch.object(processes, "_win_listener_pids", return_value={2222: {3333}}), \
                mock.patch.object(processes, "_win_process_path", return_value="qemu.exe"), \
                mock.patch.object(processes.subprocess, "run", side_effect=AssertionError):
            self.assertEqual([o.pid for o in processes.listeners([2222])[2222]], [3333])

    def test_hidden_netstat_can_use_a_different_code_page(self):
        class ChineseOEM(bytes):
            def decode(self, encoding="utf-8", errors="strict"):
                return super().decode("cp936" if encoding == "oem" else encoding, errors)

        text = ("活动连接\r\n  协议  本地地址  外部地址  状态  PID\r\n"
                "  TCP    127.0.0.1:4445    0.0.0.0:0    LISTENING    3333\r\n")
        result = subprocess.CompletedProcess([], 0, ChineseOEM(text.encode("cp936")), b"")
        with mock.patch.object(os, "name", "nt"), \
             mock.patch.object(processes, "_win_listener_pids", return_value=None), \
             mock.patch.object(processes.locale, "getpreferredencoding", return_value="utf-8"), \
             mock.patch.object(processes.subprocess, "run", return_value=result) as netstat, \
             mock.patch.object(processes, "_win_full_image_path", return_value=r"C:\tools\qemu.exe"):
            result = processes.listeners([4445, 4446])
        self.assertEqual([p.pid for p in result[4445]], [3333])
        self.assertEqual(result[4446], [])
        netstat.assert_called_once()

    def test_image_name_query_only_if_full_path_failed(self):
        for module in (processes, harness):
            with self.subTest(module=module.__name__), \
                 mock.patch.object(module, "_win_full_image_path", side_effect=["full.exe", None]), \
                 mock.patch.object(module, "_win_tasklist_image", return_value="fallback.exe") as tasklist:
                self.assertEqual(module._win_process_path(45), "full.exe")
                tasklist.assert_not_called()
                self.assertEqual(module._win_process_path(46), "fallback.exe")
                tasklist.assert_called_once_with(46)
