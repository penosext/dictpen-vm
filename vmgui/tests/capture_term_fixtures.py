"""一次性抓取 p5 的终端夹具（live，不被 discover 收集）。

用法：VM 起来后 `python vmgui/tests/capture_term_fixtures.py`。
输出到 vmgui/tests/fixtures/term/，总量控制在 50 KB 内。
"""
from __future__ import annotations

import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from vmgui.console.term_defaults import default_ssh_params
from vmgui.term import SshPtySession

OUT = os.path.join(ROOT, "vmgui", "tests", "fixtures", "term")
os.makedirs(OUT, exist_ok=True)

IPV4 = re.compile(rb"\b(?:\d{1,3}\.){3}\d{1,3}\b")
MAC = re.compile(rb"\b(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}\b")


def clean(data: bytes) -> bytes:
    data = MAC.sub(b"xx:xx:xx:xx:xx:xx", data)
    data = IPV4.sub(b"x.x.x.x", data)
    return data


def trim(data: bytes, limit=9000) -> bytes:
    if len(data) <= limit:
        return data
    head = 1800
    return data[:head] + b"\r\n...[trimmed]...\r\n" + data[-(limit - head):]


def main() -> int:
    raw = bytearray()

    def on_data(data):
        raw.extend(data)

    params = default_ssh_params()
    s = SshPtySession(params["port"], params["keys"], on_data=on_data)
    try:
        s.start(80, 24)
    except Exception as exc:
        print("连接失败（VM 是否在跑？）：", exc)
        return 1

    def pump(seconds):
        time.sleep(seconds)

    def send(text):
        s.write(text.encode() if isinstance(text, str) else text)

    files = {}
    pump(1.0)
    send("echo BEFORE_TERM; echo BEFORE_2\n")
    pump(0.6)

    start = len(raw)
    send("vi /etc/hostname\n")
    pump(2.0)
    vi_enter = bytes(raw[start:])
    mark = len(raw)
    send(":q!\n")
    pump(1.0)
    vi_exit = bytes(raw[mark:])
    files["vi_enter.raw"] = vi_enter
    files["vi_exit.raw"] = vi_exit

    for name, cmd, wait, quit_key in (
            ("top.raw", "top\n", 2.0, b"q"),
            ("htop.raw", "htop\n", 2.0, b"q"),
            ("less.raw", "less /etc/hostname\n", 1.5, b"q"),
            ("watch.raw", "watch -n1 date\n", 3.0, b"\x03")):
        send(cmd)
        pump(wait)
        files[name] = bytes(raw[-9000:])
        send(quit_key)
        pump(1.0)

    s.close()
    total = 0
    for name, data in files.items():
        data = trim(clean(data))
        path = os.path.join(OUT, name)
        open(path, "wb").write(data)
        total += len(data)
        print(name, len(data))
    print("TOTAL", total)
    return 0 if total <= 50 * 1024 else 1


if __name__ == "__main__":
    raise SystemExit(main())
