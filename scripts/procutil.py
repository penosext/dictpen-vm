"""T3.3：进程与端口属主工具（不依赖 vmgui，供 dpctl 与 harness 共用）。

只看监听表（Windows IP Helper 或 netstat，Linux ss 或 /proc），
不连接任何端口，也不结束任何进程。
"""
from __future__ import annotations

import csv
from functools import lru_cache
import json
import locale
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from typing import Optional

log = logging.getLogger("procutil")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VM_DIR = os.path.join(ROOT, "vm")
QEMU_PID_FILE = os.path.join(VM_DIR, "qemu.pid")

_PROCESS_TABLE = None
_WARNED_META = set()
# T3.4 C：pid_matches 的退化警告每个 (pid, 原因) 只记一次（pid 变了再记）。
_WARNED_PID_MATCH = set()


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
    # 隐藏窗口运行 netstat / tasklist 时可能使用系统 OEM 代码页。
    # Python 的 -X utf8 会让 getpreferredencoding 也报告 UTF-8。
    if os.name == "nt":
        encs.append("oem")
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
    return _win_full_image_path(pid) or _win_tasklist_image(pid)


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


def _windows_table(table, ipv6, by_port):
    """Decode one complete MIB_TCP[6]TABLE_OWNER_PID from Windows IP Helper."""
    import socket
    import struct
    # DWORD count, then fixed-size rows. The port is a network-order USHORT
    # inside a DWORD. IPv6 also stores scope IDs and puts dwState near the end.
    row = struct.Struct("<20xI24xII" if ipv6 else "<I4xI8xI")
    count, = struct.unpack_from("<I", table)
    if count > (len(table) - 4) // row.size:
        raise ValueError("short TCP listener table")
    for i in range(count):
        fields = row.unpack_from(table, 4 + i * row.size)
        if ipv6:
            raw, state, pid = fields
        else:
            state, raw, pid = fields
        if state != 2:  # MIB_TCP_STATE_LISTEN
            raise ValueError("unexpected TCP state")
        port = socket.ntohs(raw & 0xffff)
        if port in by_port:
            if not pid:
                raise ValueError("unknown listener owner")
            by_port[port].add(pid)


@lru_cache(maxsize=1)
def _tcp_table_reader():
    """Keep the Windows API binding. Never cache the listener rows."""
    import ctypes as ct
    fn = ct.WinDLL("iphlpapi.dll", winmode=0x800).GetExtendedTcpTable
    word = ct.c_uint32
    fn.argtypes = (ct.c_void_p, ct.POINTER(word), ct.c_int, word, ct.c_int, word)
    fn.restype = word
    return fn


def _win_listener_pids(wanted):
    """Read fresh IPv4 and IPv6 listener snapshots. None asks for the netstat fallback."""
    import ctypes as ct
    import socket
    import struct
    result = {port: set() for port in wanted}
    try:
        fn = _tcp_table_reader()
        word = ct.c_uint32
        for af in (socket.AF_INET, socket.AF_INET6):
            size = word(16 * 1024)
            for _ in range(3):
                if not 4 <= size.value <= 16 * 1024**2:
                    return None
                buf = ct.create_string_buffer(size.value)
                # TCP_TABLE_OWNER_PID_LISTENER = 3. Retry if a listener appeared.
                rc = fn(buf, ct.byref(size), False, af, 3, 0)
                if rc == 122:  # ERROR_INSUFFICIENT_BUFFER
                    continue
                if rc or size.value > len(buf):
                    return None
                _windows_table(buf[:size.value], af == socket.AF_INET6, result)
                break
            else:
                return None
    except (AttributeError, OSError, ValueError, struct.error):
        return None
    return result


def listeners(ports):
    """一次查询多个端口。按需回退到一次 netstat/ss 或 /proc。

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
        native = _win_listener_pids(wanted)
        if native is not None:
            return {port: _owners_from_pids(sorted(pids), _win_process_path)
                    for port, pids in native.items()}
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
    只读监听表，不连接任何端口。
    """
    try:
        port = int(port)
    except (TypeError, ValueError):
        return None
    snap = listeners([port])
    if snap is None:
        return None
    return snap.get(port, [])


# --------------------------------------------------------------------------- #
# T3.3：pid 旁路、创建时间、进程表与"本项目的 QEMU"
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class PidRecord:
    pid: int
    ctime: Optional[str] = None
    image: Optional[str] = None
    started_at: Optional[float] = None
    meta_ok: bool = False


@dataclass(frozen=True)
class ProcInfo:
    pid: int
    image: str
    path: Optional[str] = None


_WIN_API = None


def _win_api():
    global _WIN_API
    if _WIN_API is None:
        import ctypes
        from ctypes import wintypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD),
                        ("dwHighDateTime", wintypes.DWORD)]

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        P = ctypes.POINTER
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.GetExitCodeProcess.restype = wintypes.BOOL
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, P(wintypes.DWORD)]
        k.GetProcessTimes.restype = wintypes.BOOL
        k.GetProcessTimes.argtypes = [wintypes.HANDLE, P(FILETIME),
                                      P(FILETIME), P(FILETIME), P(FILETIME)]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        _WIN_API = (ctypes, wintypes, k, FILETIME)
    return _WIN_API


def pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            ctypes, wintypes, k, _ft = _win_api()
            h = k.OpenProcess(0x1000, False, pid)
            if not h:
                return ctypes.get_last_error() == 5
            try:
                code = wintypes.DWORD()
                if not k.GetExitCodeProcess(h, ctypes.byref(code)):
                    return True
                return code.value == 259
            finally:
                k.CloseHandle(h)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _win_process_ctime(pid: int) -> Optional[str]:
    try:
        ctypes, wintypes, k, FILETIME = _win_api()
        h = k.OpenProcess(0x1000, False, int(pid))
        if not h:
            return None
        try:
            c, e, kt, ut = FILETIME(), FILETIME(), FILETIME(), FILETIME()
            if not k.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e),
                                     ctypes.byref(kt), ctypes.byref(ut)):
                return None
            val = (c.dwHighDateTime << 32) | c.dwLowDateTime
            return f"win:{val}"
        finally:
            k.CloseHandle(h)
    except Exception:
        return None


def _parse_proc_stat_starttime(text: str) -> Optional[str]:
    idx = text.rfind(")")
    if idx < 0:
        return None
    rest = text[idx + 1:].split()
    if len(rest) <= 19:
        return None
    return rest[19]


def _linux_process_ctime(pid: int) -> Optional[str]:
    try:
        with open(f"/proc/{int(pid)}/stat", encoding="utf-8",
                  errors="replace") as fh:
            text = fh.read()
    except OSError:
        return None
    ticks = _parse_proc_stat_starttime(text)
    if ticks is None:
        return None
    boot = ""
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="utf-8") as fh:
            boot = fh.read().strip().replace("-", "")[:8]
    except OSError:
        pass
    return f"linux:{boot}:{ticks}" if boot else f"linux:{ticks}"


def process_ctime(pid) -> Optional[str]:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if os.name == "nt":
        return _win_process_ctime(pid)
    return _linux_process_ctime(pid)


def _linux_image_name(pid: int) -> Optional[str]:
    try:
        with open(f"/proc/{int(pid)}/cmdline", "rb") as fh:
            raw = fh.read().split(b"\0")[0].decode("utf-8", "replace")
        if raw:
            return os.path.basename(raw)
    except OSError:
        pass
    try:
        with open(f"/proc/{int(pid)}/comm", encoding="utf-8",
                  errors="replace") as fh:
            return fh.read().strip() or None
    except OSError:
        return None


def process_image(pid) -> tuple:
    """返回 (映像名, 完整路径或 None)。"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None, None
    if os.name == "nt":
        path = _win_process_path(pid)
        image = os.path.basename(path) if path else _win_tasklist_image(pid)
        return image, path
    path = _linux_process_path(pid)
    image = os.path.basename(path) if path else _linux_image_name(pid)
    return image, path


def _default_process_table():
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [("dwSize", wintypes.DWORD),
                            ("cntUsage", wintypes.DWORD),
                            ("th32ProcessID", wintypes.DWORD),
                            ("th32DefaultHeapID", ctypes.c_size_t),
                            ("th32ModuleID", wintypes.DWORD),
                            ("cntThreads", wintypes.DWORD),
                            ("th32ParentProcessID", wintypes.DWORD),
                            ("pcPriClassBase", ctypes.c_long),
                            ("dwFlags", wintypes.DWORD),
                            ("szExeFile", ctypes.c_wchar * 260)]
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
            k.Process32FirstW.restype = wintypes.BOOL
            k.Process32FirstW.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            k.Process32NextW.restype = wintypes.BOOL
            k.Process32NextW.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            invalid = ctypes.c_size_t(-1).value
            snap = k.CreateToolhelp32Snapshot(0x2, 0)
            if not snap or snap == invalid:
                return []
            out = []
            try:
                e = PROCESSENTRY32W()
                e.dwSize = ctypes.sizeof(e)
                ok = k.Process32FirstW(snap, ctypes.byref(e))
                while ok:
                    out.append((int(e.th32ProcessID), e.szExeFile))
                    ok = k.Process32NextW(snap, ctypes.byref(e))
            finally:
                k.CloseHandle(snap)
            return out
        except Exception:
            return []
    out = []
    if os.path.isdir("/proc"):
        try:
            names = os.listdir("/proc")
        except OSError:
            return []
        for name in names:
            if not name.isdigit():
                continue
            image = _linux_image_name(int(name))
            if image:
                out.append((int(name), image))
    return out


def set_process_table(table) -> None:
    """注入假进程表（测试用）；传 None 恢复真实快照。"""
    global _PROCESS_TABLE
    _PROCESS_TABLE = table


def list_processes(prefix: str = "", *, table=None) -> list:
    fn = table or _PROCESS_TABLE or _default_process_table
    try:
        rows = fn()
    except Exception:
        return []
    low = str(prefix or "").lower()
    out = []
    for row in rows:
        try:
            pid, image = row[0], row[1]
        except (TypeError, IndexError):
            continue
        if low and not str(image).lower().startswith(low):
            continue
        out.append(ProcInfo(int(pid), str(image)))
    return out


def meta_path(pid_file) -> str:
    return str(pid_file) + ".meta"


def write_pid_record(pid_file, pid, *, ctime=None, image=None,
                     started_at=None) -> None:
    """写 pid 文件（仍是一行 pid）与 <名>.meta 旁路（JSON）。"""
    pid = int(pid)
    with open(pid_file, "w") as fh:
        fh.write(str(pid))
    if ctime is None:
        ctime = process_ctime(pid)
    if image is None:
        try:
            image = process_image(pid)[0]
        except Exception:
            image = None
    if started_at is None:
        started_at = time.time()
    meta = {"pid": pid, "ctime": ctime, "image": image,
            "started_at": started_at}
    try:
        with open(meta_path(pid_file), "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False)
        _WARNED_META.discard(meta_path(pid_file))
    except OSError:
        pass


def remove_pid_record(pid_file) -> None:
    for path in (pid_file, meta_path(pid_file)):
        try:
            os.remove(path)
        except OSError:
            pass
    _WARNED_META.discard(meta_path(pid_file))


def read_pid_record(pid_file) -> Optional[PidRecord]:
    try:
        with open(pid_file) as fh:
            pid = int(fh.read().strip())
    except (OSError, ValueError):
        return None
    ctime = image = started_at = None
    meta_ok = False
    mp = meta_path(pid_file)
    try:
        with open(mp, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or int(data.get("pid")) != pid:
            raise ValueError("pid mismatch")
        ctime = data.get("ctime")
        image = data.get("image")
        started_at = data.get("started_at")
        meta_ok = True
    except (OSError, ValueError, TypeError):
        if mp not in _WARNED_META:
            _WARNED_META.add(mp)
            log.warning("pid 旁路 %s 缺失或损坏，退化为只比 pid", mp)
    return PidRecord(pid, ctime, image, started_at, meta_ok)


def _warn_pid_match_once(pid, reason, msg, *args):
    key = (int(pid), reason)
    if key in _WARNED_PID_MATCH:
        return
    _WARNED_PID_MATCH.add(key)
    log.warning(msg, *args)


def pid_matches(record) -> bool:
    if record is None:
        return False
    if not pid_alive(record.pid):
        return False
    if not record.ctime:
        _warn_pid_match_once(record.pid, "no-ctime",
                             "pid %s 没有创建时间记录，退化为只比 pid", record.pid)
        return True
    cur = process_ctime(record.pid)
    if cur is None:
        _warn_pid_match_once(record.pid, "no-ctime-read",
                             "取不到 pid %s 的创建时间，退化为只比 pid", record.pid)
        return True
    return cur == record.ctime


def own_qemu_pid(pid_file=None) -> Optional[int]:
    """本工作树 qemu.pid 记录的 pid，存活且创建时间一致；否则 None。"""
    path = pid_file or QEMU_PID_FILE
    rec = read_pid_record(path)
    if rec is None:
        return None
    return rec.pid if pid_matches(rec) else None


def foreign_qemus(pid_file=None) -> list:
    """所有映像名为 qemu-system-aarch64* 但不是本项目已验证 pid 的进程。"""
    own = own_qemu_pid(pid_file)
    out = []
    for item in list_processes("qemu-system-aarch64"):
        if item.pid == own:
            continue
        try:
            _img, path = process_image(item.pid)
        except Exception:
            path = None
        out.append(ProcInfo(item.pid, item.image, path or item.image))
    return out
