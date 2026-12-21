"""T3.3：进程与端口属主工具（不依赖 vmgui，供 dpctl 与 harness 共用）。

只看监听表（Windows `netstat -ano -p tcp` / Linux `ss -ltnp` 或 /proc），
不连接任何端口，也不结束任何进程。
"""
from __future__ import annotations

import csv
import locale
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class PortOwner:
    pid: int
    path: Optional[str] = None

    @property
    def program(self) -> str:
        if self.path:
            return os.path.basename(self.path.replace("\\", "/"))
        return "未知程序"


def _decode_text(raw: bytes) -> str:
    if not raw:
        return ""
    encs = ["utf-8"]
    try:
        encs.append(locale.getpreferredencoding(False) or "")
    except Exception:
        pass
    for enc in encs:
        if not enc:
            continue
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def _is_netstat_header(line: str) -> bool:
    low = line.lower()
    if low.startswith("active connections") or line.startswith("活动连接"):
        return True
    for needle in ("local address", "foreign address", "本地地址", "外部地址"):
        if needle in low or needle in line:
            return True
    return line.startswith("协议") or low.startswith("proto")


def _split_ep(ep: str):
    if not ep or ":" not in ep:
        return None, None
    if ep.startswith("["):
        idx = ep.rfind("]:")
        if idx < 0:
            return None, None
        return ep[:idx + 1], ep[idx + 2:]
    host, _, port = ep.rpartition(":")
    return host, port


def _win_endpoint_is_listen(local: str, foreign: str, port: int) -> bool:
    lh, lp = _split_ep(local)
    fh, fp = _split_ep(foreign)
    if lh not in ("127.0.0.1", "0.0.0.0", "[::]"):
        return False
    if lp != str(port):
        return False
    if fh not in ("0.0.0.0", "[::]"):
        return False
    return fp == "0"


def parse_netstat(text: str, port: int):
    """解析 Windows `netstat -ano -p tcp` 输出。

    语言无关：只看本地/外部地址与 pid，不依赖 "LISTENING" 字样。
    返回 pid 列表；[] = 无监听者；None = 无法判断（乱码/格式不认识）。
    """
    if text is None:
        return None
    lines = [ln.strip() for ln in str(text).splitlines() if ln.strip()]
    if not lines:
        return []
    pids = []
    for line in lines:
        if line.upper().startswith("TCP"):
            parts = line.split()
            if len(parts) < 4:
                return None
            local, foreign = parts[1], parts[2]
            try:
                pid = int(parts[-1])
            except ValueError:
                return None
            if _win_endpoint_is_listen(local, foreign, port):
                pids.append(pid)
            continue
        if _is_netstat_header(line):
            continue
        return None
    return sorted(set(pids))


def _ss_endpoint_is_listen(local: str, peer: str, port: int) -> bool:
    lh, lp = _split_ep(local)
    ph, pp = _split_ep(peer)
    if lh not in ("127.0.0.1", "0.0.0.0", "[::]", "::", "*"):
        return False
    if lp != str(port):
        return False
    if ph not in ("0.0.0.0", "[::]", "::", "*"):
        return False
    return pp in ("*", "0")


def parse_ss(text: str, port: int):
    """解析 Linux `ss -ltnp` 输出；返回 pid 列表 / [] / None。"""
    if text is None:
        return None
    lines = [ln.strip() for ln in str(text).splitlines() if ln.strip()]
    if not lines:
        return []
    pids = []
    saw_data = False
    for line in lines:
        low = line.lower()
        if (low.startswith("state") or low.startswith("netid")
                or "local address:port" in low or "recv-q" in low):
            continue
        parts = line.split()
        if len(parts) < 4:
            return None
        local, peer = parts[3], parts[4] if len(parts) > 4 else ""
        if _split_ep(local)[0] is None or _split_ep(peer)[0] is None:
            return None
        saw_data = True
        if not _ss_endpoint_is_listen(local, peer, port):
            continue
        matches = re.findall(r"pid=(\d+)", line)
        if not matches:
            return None                     # 有监听者但拿不到属主
        pids.extend(int(x) for x in matches)
    if not saw_data and lines:
        return []
    return sorted(set(pids))


def parse_proc_net_tcp(text: str, port: int):
    """解析 `/proc/net/tcp(6)` 文本，返回监听该端口的 socket inode 列表 / [] / None。"""
    if text is None:
        return None
    lines = [ln.strip() for ln in str(text).splitlines() if ln.strip()]
    if not lines:
        return []
    if not lines[0].lower().startswith("sl"):
        return None
    inodes = []
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 10:
            return None
        local, rem, state = parts[1], parts[2], parts[3].upper()
        if ":" not in local or ":" not in rem:
            return None
        try:
            lhex, lport = local.rsplit(":", 1)
            rhex, rport = rem.rsplit(":", 1)
            lport_i = int(lport, 16)
            rport_i = int(rport, 16)
        except ValueError:
            return None
        if state != "0A" or lport_i != port:
            continue
        allowed = ("0100007F", "00000000") if len(lhex) == 8 else (
            "0" * 32, "00000000000000000000000001000000")
        if lhex.upper() not in allowed:
            continue
        if rport_i != 0 or any(c != "0" for c in rhex):
            continue
        inodes.append(parts[9])
    return sorted(set(inodes))


def _win_tasklist_image(pid: int) -> Optional[str]:
    try:
        p = subprocess.run(
            ["tasklist", "/fi", f"PID eq {int(pid)}", "/fo", "csv", "/nh"],
            capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    for line in _decode_text(p.stdout).splitlines():
        line = line.strip()
        if not line or not line.startswith('"'):
            continue
        try:
            row = next(csv.reader([line]))
        except Exception:
            continue
        if row and row[0].strip():
            return row[0].strip()
    return None


def _win_full_image_path(pid: int) -> Optional[str]:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k.OpenProcess(0x1000, False, int(pid))
        if not h:
            return None
        try:
            buf = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buf))
            if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return buf.value or None
            return None
        finally:
            k.CloseHandle(h)
    except Exception:
        return None


def _win_process_path(pid: int) -> Optional[str]:
    image = _win_tasklist_image(pid)
    full = _win_full_image_path(pid)
    return full or image


def _linux_process_path(pid: int) -> Optional[str]:
    try:
        return os.readlink(f"/proc/{int(pid)}/exe")
    except OSError:
        return None


def _linux_pids_for_inodes(inodes):
    wanted = set(str(x) for x in inodes)
    found = {}
    try:
        entries = os.listdir("/proc")
    except OSError:
        return None
    for name in entries:
        if not name.isdigit():
            continue
        fd_dir = f"/proc/{name}/fd"
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(os.path.join(fd_dir, fd))
            except OSError:
                continue
            if target.startswith("socket:[") and target.endswith("]"):
                ino = target[len("socket:["):-1]
                if ino in wanted:
                    found.setdefault(ino, set()).add(int(name))
    if any(ino not in found for ino in wanted):
        return None
    return sorted({pid for pids in found.values() for pid in pids})


def _linux_port_owner(port: int):
    ss = shutil.which("ss")
    if ss:
        try:
            p = subprocess.run([ss, "-ltnp"], capture_output=True, timeout=10)
            if p.returncode == 0:
                pids = parse_ss(_decode_text(p.stdout), port)
                if pids is None:
                    return None
                return [PortOwner(pid, _linux_process_path(pid)) for pid in pids]
        except (OSError, subprocess.TimeoutExpired):
            pass
    inodes = []
    any_file = False
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        any_file = True
        got = parse_proc_net_tcp(text, port)
        if got is None:
            return None
        inodes.extend(got)
    if not any_file:
        return None
    inodes = sorted(set(inodes))
    if not inodes:
        return []
    pids = _linux_pids_for_inodes(inodes)
    if pids is None:
        return None
    return [PortOwner(pid, _linux_process_path(pid)) for pid in pids]


def _owners_from_pids(pids, path_of):
    out = []
    cache = {}
    for pid in pids:
        if pid not in cache:
            cache[pid] = path_of(pid)
        out.append(PortOwner(pid, cache[pid]))
    return out


def _linux_listeners(wanted):
    if len(wanted) == 1:
        owners = _linux_port_owner(wanted[0])
        if owners is None:
            return None
        return {wanted[0]: owners}
    ss = shutil.which("ss")
    if ss:
        try:
            p = subprocess.run([ss, "-ltnp"], capture_output=True, timeout=10)
            if p.returncode == 0:
                text = _decode_text(p.stdout)
                out = {}
                for port in wanted:
                    pids = parse_ss(text, port)
                    if pids is None:
                        return None
                    out[port] = _owners_from_pids(pids, _linux_process_path)
                return out
        except (OSError, subprocess.TimeoutExpired):
            pass
    texts = []
    any_file = False
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                texts.append(fh.read())
                any_file = True
        except OSError:
            continue
    if not any_file:
        return None
    out = {}
    for port in wanted:
        inodes = []
        for text in texts:
            got = parse_proc_net_tcp(text, port)
            if got is None:
                return None
            inodes.extend(got)
        inodes = sorted(set(inodes))
        if not inodes:
            out[port] = []
            continue
        pids = _linux_pids_for_inodes(inodes)
        if pids is None:
            return None
        out[port] = _owners_from_pids(pids, _linux_process_path)
    return out


def listeners(ports):
    """一次取监听快照：只跑一次 netstat/ss（或读一次 /proc），按端口过滤。

    返回 {port: [PortOwner, ...]}；无法判断返回 None。
    """
    wanted = []
    for p in ports:
        try:
            wanted.append(int(p))
        except (TypeError, ValueError):
            continue
    if not wanted:
        return {}
    if os.name == "nt":
        try:
            p = subprocess.run(["netstat", "-ano", "-p", "tcp"],
                               capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if p.returncode != 0:
            return None
        text = _decode_text(p.stdout)
        out = {}
        for port in wanted:
            pids = parse_netstat(text, port)
            if pids is None:
                return None
            out[port] = _owners_from_pids(pids, _win_process_path)
        return out
    return _linux_listeners(wanted)


def port_owner(port: int):
    """返回监听该端口的属主列表。

    [] = 无监听者；None = 无法判断；列表 = 属主（pid, 程序路径或 None）。
    只读监听表（Windows netstat / Linux ss 或 /proc），不连接任何端口。
    """
    try:
        port = int(port)
    except (TypeError, ValueError):
        return None
    snap = listeners([port])
    if snap is None:
        return None
    return snap.get(port, [])
