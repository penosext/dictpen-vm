"""Optional Windows scheduling hints for QEMU and its snapshot helpers."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes as ct
import os
import struct
import subprocess


# Prefix of SYSTEM_CPU_SET_INFORMATION through CpuSet.AllFlags, little endian.
# https://learn.microsoft.com/windows/win32/api/winnt/ns-winnt-system_cpu_set_information
_CPU = struct.Struct("<IIIH6B")
_SIZE_T = ct.c_size_t
_DWORD = ct.c_uint32


# PROCESS_INFORMATION_CLASS.ProcessPowerThrottling and PROCESS_POWER_THROTTLING_STATE v1.
_POWER_THROTTLING = 4
_EXECUTION_SPEED = 1
_API_ERRORS = (AttributeError, OSError, ValueError, TypeError, OverflowError, ct.ArgumentError)


class _PowerStatus(ct.Structure):
    _fields_ = [("ac", ct.c_ubyte), ("flags", ct.c_ubyte), ("level", ct.c_ubyte),
                ("saver", ct.c_ubyte), ("seconds", _DWORD), ("full", _DWORD)]


class _Throttling(ct.Structure):
    _fields_ = [("version", _DWORD), ("control", _DWORD), ("state", _DWORD)]


def _enabled(developer: bool) -> bool:
    return os.name == "nt" and os.environ.get("DICTPEN_QEMU_HIGH_QOS", "1" if developer else "0") == "1"


def _high_qos(kernel, handle: int, *, previous=None) -> bool:
    """Request interactive scheduling on AC, preserving an explicit execution-speed policy."""
    power = _PowerStatus()
    if not kernel.GetSystemPowerStatus(ct.byref(power)) or power.ac != 1 or power.saver:
        return False
    child = ct.c_void_p(handle)
    state = _Throttling(1, 0, 0)
    if not kernel.GetProcessInformation(child, _POWER_THROTTLING, ct.byref(state), ct.sizeof(state)):
        return False
    if state.version != 1 or state.control & _EXECUTION_SPEED:
        return False
    if previous is not None:
        previous.control, previous.state = state.control, state.state
    # HighQoS opts out of execution-speed throttling on the new child only.
    # https://learn.microsoft.com/windows/win32/api/processthreadsapi/nf-processthreadsapi-setprocessinformation
    state.control |= _EXECUTION_SPEED
    state.state &= ~_EXECUTION_SPEED
    return bool(kernel.SetProcessInformation(child, _POWER_THROTTLING, ct.byref(state), ct.sizeof(state)))


def prefer_interactive(proc, *, developer: bool) -> bool:
    """A headless QEMU may be rendering the window the user is interacting with."""
    if not _enabled(developer):
        return False
    try:
        handle = int(proc._handle)
        if handle <= 0 or proc.poll() is not None:
            return False
        return _high_qos(ct.WinDLL("kernel32", use_last_error=True), handle)
    except _API_ERRORS:
        return False


@contextmanager
def interactive_boot_work():
    """Temporarily request HighQoS for one local check in the standalone CLI."""
    changed = False
    if _enabled(True):
        try:
            kernel = ct.WinDLL("kernel32", use_last_error=True)
            handle = kernel.GetCurrentProcess()
            previous = _Throttling(1, 0, 0)
            changed = _high_qos(kernel, handle, previous=previous)
        except _API_ERRORS:
            pass
    try:
        yield
    finally:
        if changed:
            try:
                kernel.SetProcessInformation(ct.c_void_p(handle), _POWER_THROTTLING,
                                             ct.byref(previous), ct.sizeof(previous))
            except _API_ERRORS:
                pass


def run_snapshot_helper(args, *, developer: bool, timeout: int, **options):
    """Apply the VM's AC scheduling hint only to our short-lived development helpers."""
    if not developer or not _enabled(True):
        return subprocess.run(args, timeout=timeout, **options)
    # subprocess.run doesn't expose the handle while the child is running.
    # Use that handle directly, never an independently looked-up process ID.
    with subprocess.Popen(args, **options) as child:
        try:
            prefer_interactive(child, developer=True)
            out, err = child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            child.kill()
            # On Windows the pipe readers need to finish after termination.
            exc.output, exc.stderr = child.communicate()
            raise
        except BaseException:
            child.kill()
            raise
        return subprocess.CompletedProcess(args, child.returncode, out, err)


def _performance_mask(data: bytes, allowed: int, smp: int) -> int:
    """Choose only the fastest class within the inherited mask, or zero to opt out."""
    offset = seen = 0
    classes = {}
    while offset < len(data):
        if len(data) - offset < _CPU.size:
            return 0
        size, kind, _, group, index, core, _, _, speed, flags = _CPU.unpack_from(data, offset)
        if size < 32 or size > len(data) - offset or kind or group or index >= 64:
            return 0
        offset += size
        bit = 1 << index
        if seen & bit:
            return 0
        seen |= bit
        if allowed & bit:
            # Do not override reservations, real-time CPU sets or unknown flags.
            if flags & ~1:
                return 0
            classes.setdefault(speed, []).append((bit, core))
    if allowed & ~seen or len(classes) < 2 or smp < 1:
        return 0
    fastest = classes[max(classes)]
    # Leave room for QEMU's main loop in addition to one core per guest vCPU.
    if len({core for _, core in fastest}) <= smp:
        return 0
    return sum(bit for bit, _ in fastest)


def _apply(kernel, handle: int, smp: int) -> int:
    """Use the Popen handle directly so a recycled PID can never be targeted."""
    child = ct.c_void_p(handle)
    allowed, system = _SIZE_T(), _SIZE_T()
    if not kernel.GetProcessAffinityMask(child, ct.byref(allowed), ct.byref(system)):
        return 0
    if not allowed.value or allowed.value & ~system.value:
        return 0
    count = _DWORD()
    if not kernel.GetProcessDefaultCpuSets(child, None, 0, ct.byref(count)) or count.value:
        return 0
    length = _DWORD()
    info = kernel.GetSystemCpuSetInformation
    info(None, 0, ct.byref(length), child, 0)
    if not 0 < length.value <= 1024 * 1024:
        return 0
    data = ct.create_string_buffer(length.value)
    if not info(data, len(data), ct.byref(length), child, 0) or length.value > len(data):
        return 0
    selected = _performance_mask(data.raw[:length.value], allowed.value, smp)
    if selected and kernel.SetProcessAffinityMask(child, _SIZE_T(selected)):
        return selected.bit_count()
    return 0


def prefer_performance_cores(proc, smp: int) -> int:
    """Best effort only. Missing APIs or rejected changes must not interrupt VM startup."""
    if os.name != "nt" or ct.sizeof(_SIZE_T) != 8:
        return 0
    try:
        handle = int(proc._handle)
        if handle <= 0 or proc.poll() is not None:
            return 0
        return _apply(ct.WinDLL("kernel32", use_last_error=True), handle, smp)
    except _API_ERRORS:
        return 0
