"""Check the latest complete desktop, including after a supervised restart."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import time


_START = b"vm-keys: starting final miniapp"
_EXIT = b"vm-keys: final miniapp exited"
_LOGO = b"[test_start_up_time] show logo start"
_HOME = b"[test_start_up_time] startup==home==finish"
_DONE = b"[test_start_up_time] bootComplete"

# Exact unmodified QEMU rasters of the static “开始激活” screen.
# Unknown firmware, partial frames and the vendor logo must keep waiting.
_SETUP = {
    "a6pro": ("A6 Pro", 560, 170, "66319bee77a2dfa6ff1547457b04bfe8cec6a2a4aeb09e05aeef50d87c423361"),
    "a7pro": ("A7 Pro", 640, 172, "d8c5581237870a8f94d9f269688ff1ed841578203ee0963bc3b2eb33af074eeb"),
}


def _setup_frame(ppm, pack):
    if pack not in _SETUP:
        return False
    _, width, height, digest = _SETUP[pack]
    header = f"P6\n{width} {height}\n255\n".encode("ascii")
    return (len(ppm) == len(header) + width * height * 3 and ppm.startswith(header)
            and hashlib.sha256(memoryview(ppm)[len(header):]).hexdigest() == digest)


def finished_startup(serial: bytes) -> bool:
    """A completed frame belongs to the current app only until that app exits."""
    return (serial.rfind(_EXIT) < serial.rfind(_START) < serial.rfind(_LOGO)
            < serial.rfind(_HOME) < serial.rfind(_DONE))


def desktop_sample(ppm: bytes, width: int, height: int, layout=None) -> bytes:
    """Reject blank, incomplete or wrong-sized screens. Channel order is immaterial."""
    if width < 24 or height < 16:
        return b""
    header = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255\r?\n", ppm)
    if (not header or header.groups() != (str(width).encode(), str(height).encode())
            or len(ppm) - header.end() != width * height * 3):
        return b""
    # Some panels have black or grey letterboxing. Inspect the centered UI only.
    if layout is None:
        h = height
        cuts = [width // 3, 2 * width // 3]
    else:
        h, cuts = layout["height"], layout["cuts"]
    first = header.end() + 3 * width * ((height - h) // 2)

    def pixel(x, row):
        start = first + 3 * ((h * row // 16) * width + x)
        return ppm[start:start + 3]

    joined = layout and layout.get("joined")

    def separator(x):
        dark = sum(max(pixel(x, row)) < (40 if joined else 24) for row in range(2, 15))
        if dark >= 11:
            return True
        if not joined:
            return False
        # On a curved four-card layout, the last two boundaries are abrupt
        # colour changes rather than black lines.
        return sum(max(abs(a - b) for a, b in zip(pixel(x - 2, row), pixel(x + 2, row))) >= 52
                   for row in range(2, 15)) >= 11

    radius = 3 if layout else width // 24
    for center in cuts:
        if not any(separator(x) for x in range(center - radius, center + radius + 1)):
            return b""
    sample = bytearray()
    bounds = [0, *cuts, width]
    for left, right in zip(bounds, bounds[1:]):
        vivid = 0
        for row in range(1, 15):
            for col in range(16):
                rgb = pixel(left + (right - left) * (2 * col + 1) // 32, row)
                sample.extend(rgb)
                if max(rgb) >= 110 and max(rgb) - min(rgb) >= 28:
                    vivid += 1
        if vivid < 16 * 14 // 2:
            return b""
    return bytes(sample)


def wait_for_desktop(log, capture, alive, width, height, timeout=540, settle=15.0, *,
                     layout=None, setup_pack=None):
    """Read only this boot's private log. Require a settled, fully drawn desktop."""
    end = time.monotonic() + timeout
    data = b""
    offset = 0
    previous = b""
    generation = None
    since = None
    setup_since = last_setup = None
    while time.monotonic() < end and alive():
        try:
            with open(log, "rb") as f:
                if os.fstat(f.fileno()).st_size < offset:
                    offset, data, since = 0, b"", None
                f.seek(offset)
                data = (data + f.read(256 * 1024))[-1024 * 1024:]
                offset = f.tell()
                caught_up = offset >= os.fstat(f.fileno()).st_size
        except OSError:
            data, offset, caught_up = b"", 0, False
        current = frame = b""
        ready = (finished_startup(data) if layout is None
                 else b"### switch_root -> /mnt" in data and b"Kernel panic" not in data)
        # A7 Pro also logs bootComplete on its setup page, without the home
        # marker. Inspect that frame only to explain why saving cannot proceed.
        inspect_setup = (not ready and setup_pack in _SETUP and layout is None
                         and data.rfind(_EXIT) < data.rfind(_START) < data.rfind(_LOGO)
                         < data.rfind(_DONE))
        if caught_up and (ready or inspect_setup):
            # An entire supervised restart can fit between two samples. Identical
            # pixels cannot carry the previous app's settle time into a new one.
            start = _START if layout is None else b"### switch_root -> /mnt"
            marker = offset - len(data) + data.rfind(start)
            if marker != generation:
                generation, since = marker, None
                setup_since = None
            try:
                frame = capture()
                if ready:
                    current = desktop_sample(frame, width, height, layout)
            except FileNotFoundError:
                pass
        if setup_pack in _SETUP and not current and _setup_frame(frame, setup_pack):
            # A transient prompt can disappear during a normal boot. Don't
            # count missing samples or host sleep towards the 20 seconds.
            now = time.monotonic()
            if setup_since is None or now - last_setup > 3:
                setup_since = now
            elif now - setup_since >= 20:
                raise ValueError(f"{_SETUP[setup_pack][0]} 持续显示“开始激活”，未进入 MiniApp 桌面。"
                                 "请先正常冷启动并完成初始化，关机后再制作开发快照。")
            last_setup = now
        else:
            setup_since = None
        if not current:
            since = None
        elif since is None or sum(abs(a - b) > 16 for a, b in zip(current, previous)) > len(current) // 40:
            previous = current
            since = time.monotonic()
        elif time.monotonic() - since >= settle:
            return True
        # Let background startup finish before freezing it into every future
        # restore. Check less often once all cards are visible.
        time.sleep(0.5 if since is None else min(2.0, settle / 3))
    return False


def has_vm_state(info, tag):
    try:
        snapshots = json.loads(info)["snapshots"]
    except (ValueError, KeyError, TypeError):
        return False
    return isinstance(snapshots, list) and any(
        isinstance(s, dict) and s.get("name") == tag
        and type(s.get("vm-state-size")) is int and s["vm-state-size"] > 0
        for s in snapshots)


def publish(work, state, meta):
    """Only replace a previous ready snapshot once both new files are complete.

    Keep the metadata absent while switching disks. If a rename fails, roll
    back in reverse order. The caller must preserve any remaining backups.
    """
    work = Path(work)
    state, meta = Path(state), Path(meta)
    pending = work / "state.qcow2"
    info = work / "state.json"
    if not pending.is_file() or not info.is_file():
        raise FileNotFoundError("incomplete snapshot")
    saved = []
    try:
        for old in (meta, state):
            if old.exists():
                backup = work / (old.name + ".previous")
                os.replace(old, backup)
                saved.append((backup, old))
        os.replace(pending, state)
        try:
            os.replace(info, meta)
        except OSError:
            os.replace(state, pending)
            raise
    except OSError:
        for backup, old in reversed(saved):
            os.replace(backup, old)
        raise
    for backup, _ in saved:
        backup.unlink()
