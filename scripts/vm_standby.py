"""Pause and continue one running, project-owned system VM through its HMP socket."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import socket
import tempfile
import time

import procutil


def _flag(pid_file):
    return Path(str(pid_file) + ".standby")


def requested_pid(pid_file):
    """Read the marker first so normal GUI refreshes need no extra process lookup."""
    try:
        with _flag(pid_file).open(encoding="utf-8") as fp:
            mark = json.load(fp)
    except (OSError, ValueError, RecursionError):
        return None
    rec = procutil.read_pid_record(pid_file)
    if (rec and rec.meta_ok and rec.ctime and rec.pid > 0 and
            mark == [rec.pid, rec.ctime] and procutil.process_ctime(rec.pid) == rec.ctime):
        return rec.pid
    return None


def marked(pid_file, pid):
    """Only match the original process. Stale files after a forced exit are harmless."""
    return bool(pid and requested_pid(pid_file) == pid)


def _remember(pid_file, rec):
    flag = _flag(pid_file)
    fp = tempfile.NamedTemporaryFile(mode="w", dir=flag.parent, delete=False, encoding="utf-8")
    tmp = Path(fp.name)
    try:
        with fp:
            json.dump([rec.pid, rec.ctime], fp)
        os.replace(tmp, flag)
    finally:
        tmp.unlink(missing_ok=True)


def _check(pid_file, rec, port):
    if (not rec or not rec.meta_ok or not rec.ctime or rec.pid <= 0
            or procutil.read_pid_record(pid_file) != rec
            or procutil.process_ctime(rec.pid) != rec.ctime):
        raise OSError("未找到可确认的本项目虚拟机，或进程已更换")
    image, _ = procutil.process_image(rec.pid)
    if not (image or "").lower().startswith("qemu-system-aarch64"):
        raise OSError("进程不是本项目的整机 QEMU")
    listeners = procutil.listeners([port])
    if not listeners or {item.pid for item in listeners.get(port, ())} != {rec.pid}:
        raise OSError("无法确认监视器端口只属于这台虚拟机")
    for folder in Path(pid_file).parent.glob("fast-save-*"):
        saving = procutil.read_pid_record(folder / "qemu.pid")
        if saving and saving.pid == rec.pid and saving.ctime == rec.ctime:
            raise OSError("正在建立快速启动快照，无法待机或唤醒")


def _read_prompt(sock, deadline):
    buf = bytearray()
    while not buf.endswith(b"(qemu) "):
        left = deadline - time.monotonic()
        if left <= 0 or len(buf) >= 65536:
            raise OSError("未收到完整的 QEMU 监视器应答")
        sock.settimeout(left)
        part = sock.recv(4096)
        if not part:
            raise OSError("QEMU 监视器连接已断开")
        buf.extend(part)
    return bytes(buf)


def _state(sock, deadline):
    sock.sendall(b"info status\n")
    reply = _read_prompt(sock, deadline)
    # Reject io-error, prelaunch, save-vm, migration and other special pause states.
    status = re.findall(rb"(?m)^VM status: ([^\r\n]+)\r?$", reply)
    if status == [b"running"]:
        return "running"
    if status in ([b"paused"], [b"paused (paused)"]):
        return "paused"
    raise OSError("QEMU 状态不允许待机或唤醒，请检查监视器中的 info status")


def control(pid_file, port, *, resume, expected_pid=None, timeout=4):
    """Use one HMP connection so an active QMP viewer can stay connected."""
    rec = procutil.read_pid_record(pid_file)
    if expected_pid is not None and (not rec or rec.pid != expected_pid):
        raise OSError("虚拟机已更换")
    _check(pid_file, rec, port)
    target = "running" if resume else "paused"
    deadline = time.monotonic() + timeout
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        if not _read_prompt(sock, deadline).startswith(b"QEMU "):
            raise OSError("未识别 QEMU 监视器")
        _check(pid_file, rec, port)
        current = _state(sock, deadline)
        if current == "paused" and not marked(pid_file, rec.pid):
            raise OSError("客机由其他操作暂停，请在原监视器中确认")
        if current != target:
            if not resume:
                # Retain the marker on a lost acknowledgement so resume can recover.
                _remember(pid_file, rec)
            sock.sendall(b"cont\n" if resume else b"stop\n")
            _read_prompt(sock, deadline)
            if _state(sock, deadline) != target:
                # An explicit 'running' after stop is different from a lost reply.
                if not resume and marked(pid_file, rec.pid):
                    _flag(pid_file).unlink(missing_ok=True)
                raise OSError("QEMU 未完成状态切换，请检查监视器")
        if resume and marked(pid_file, rec.pid):
            _flag(pid_file).unlink(missing_ok=True)
    return rec.pid
