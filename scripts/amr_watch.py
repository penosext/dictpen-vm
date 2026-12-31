"""Watch one local AMR and deliver stable rebuilds to the original VM only."""
from contextlib import closing, contextmanager
import os
import stat
import tempfile
import threading
import time
import zipfile


def _identity(info):
    if (stat.S_ISREG(info.st_mode) and info.st_size
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
    return None


def _archive_ready(stream, *, verify=False):
    # A ZIP end record alone is valid for an empty archive. Wait for an
    # actual payload and a readable central directory before dispatching.
    try:
        with zipfile.ZipFile(stream) as archive:
            if not any(not item.is_dir() and item.file_size > 0 and item.header_offset >= 0
                       for item in archive.infolist()):
                return False
            if not verify:
                return True
            # testzip() reads by name. Reject duplicate names so it checks every member.
            if len(set(archive.namelist())) != len(archive.infolist()):
                return False
            import lzma
            import zlib
            try:
                return archive.testzip() is None
            except (RuntimeError, EOFError, zlib.error, lzma.LZMAError):
                return False
    except (zipfile.BadZipFile, ValueError, NotImplementedError):
        return False


class _Changes:
    """Wake on Windows directory changes. A signal never proves readiness."""

    def __init__(self, directory, enabled):
        self.handle = None
        if not enabled or os.name != "nt":
            return
        try:
            import ctypes as ct
            from ctypes import wintypes as win
            api = ct.WinDLL("kernel32", use_last_error=True)
            begin = api.FindFirstChangeNotificationW
            begin.argtypes = (win.LPCWSTR, win.BOOL, win.DWORD)
            begin.restype = win.HANDLE
            self.wait_fn = api.WaitForSingleObject
            self.wait_fn.argtypes = (win.HANDLE, win.DWORD)
            self.wait_fn.restype = win.DWORD
            self.next_fn = api.FindNextChangeNotification
            self.close_fn = api.FindCloseChangeNotification
            for fn in (self.next_fn, self.close_fn):
                fn.argtypes = (win.HANDLE,)
                fn.restype = win.BOOL
            # Names, file sizes and last writes in this directory only.
            handle = begin(str(directory), False, 0x01 | 0x08 | 0x10)
            if handle and handle != win.HANDLE(-1).value:
                self.handle = handle
                self.first = True
        except (AttributeError, ImportError, OSError):
            pass

    def close(self):
        if self.handle:
            self.close_fn(self.handle)
            self.handle = None

    def idle(self, wait):
        if not self.handle:
            return wait(.04)
        # Always re-sample on registration, on missed signals and after errors.
        if self.first:
            self.first = False
        else:
            status = self.wait_fn(self.handle, 200)
            if status != 258 and (status != 0 or not self.next_fn(self.handle)):
                self.close()
        return wait(0)


class BuildWatch:
    """Coalesce edits to a resolved AMR path. Never retry a rejected build on a timer."""

    def __init__(self, path, *, atomic=False):
        self.path = path
        self.atomic = atomic
        self.observed = self._sample()
        self.candidate = None

    def _sample(self):
        try:
            return _identity(self.path.lstat())
        except OSError:
            return None

    def _open(self):
        try:
            return self.path.open("rb")
        except PermissionError:
            if not self.atomic:
                raise
            # On Windows the rename notification can precede closing the
            # writer's handle. Retry only the local open, never a submission.
            time.sleep(.004)
            return self.path.open("rb")

    def check_initial(self):
        """Reject a missing or unfinished archive before starting a system VM."""
        if self.observed is not None:
            with self._open() as source:
                if (_identity(os.fstat(source.fileno())) == self.observed
                        and _archive_ready(source, verify=self.atomic)
                        and self._sample() == self.observed):
                    return
        raise ValueError("监视 AMR 需要包含文件的完整 ZIP 构建包")

    def changed(self):
        sample = self._sample()
        if not sample or sample == self.observed:
            self.candidate = None
        elif self.candidate != sample:
            self.candidate = sample
        else:
            # An editor can save in place or atomically replace the file. A
            # half-written archive must not interrupt the currently running app.
            try:
                with self._open() as src:
                    if _identity(os.fstat(src.fileno())) != sample:
                        self.candidate = None
                        return False
                    complete = _archive_ready(src)
            except OSError:
                if self.atomic:  # Don't spin on a locked file.
                    self.candidate = None
                return False
            if self._sample() == sample:
                self.observed = sample
                self.candidate = None
                return complete
        return False

    @contextmanager
    def payload(self, *, initial=False, require_zip=True):
        """Release the build path before starting SSH or sending the archive."""
        sample = self._sample() if initial else self.observed
        if sample is None:
            raise ValueError("找不到可读取的 AMR 构建文件")
        with tempfile.TemporaryFile() as payload:
            with self._open() as source:
                if _identity(os.fstat(source.fileno())) != sample:
                    raise ValueError("AMR 文件已被替换")
                remaining = sample[2]
                while remaining:
                    chunk = source.read(min(remaining, 512 * 1024))
                    if not chunk:
                        raise ValueError("AMR 文件被截断")
                    payload.write(chunk)
                    remaining -= len(chunk)
            if self.atomic and not _archive_ready(payload, verify=True):
                raise ValueError("AMR 归档或文件校验失败")
            if self._sample() != sample:
                raise ValueError("复制或校验时 AMR 文件发生变化")
            if initial:
                # The build can change while the VM is starting. Remember the
                # one actually copied, so the watcher won't submit it twice.
                if require_zip and not self.atomic and not _archive_ready(payload):
                    raise ValueError("监视 AMR 需要包含文件的完整 ZIP 构建包")
                self.observed = sample
                self.candidate = None
            payload.seek(0)
            yield payload

    def _delay(self):
        # Only opt-in publishers promise a closed temporary file renamed into
        # place. Still re-sample and verify our private copy before dispatch.
        if self.atomic and self.observed:
            dev, ino = self.observed[:2]
            new_dev, new_ino = self.candidate[:2]
            if dev == new_dev and ino and new_ino and ino != new_ino:
                return 0
        return .06  # In-place write, unknown file ID, or ordinary watcher.

    def follow(self, submit, wait, *, paused=None):
        with closing(_Changes(self.path.parent, self.atomic)) as changes:
            self._follow(submit, wait, paused, changes)

    def _follow(self, submit, wait, paused, changes):
        while not (wait(self._delay()) if self.candidate else changes.idle(wait)):
            if self.candidate is not None and paused is not None:
                # No SSH requests while this VM is in standby. Re-sample the
                # latest file on resume and require a fresh stability window.
                while paused():
                    self.candidate = None
                    if wait(.15):
                        return
            previous = self.observed
            if not self.changed() or wait(0):
                continue
            try:
                with self.payload() as payload:
                    if wait(0):
                        return
                    if paused is not None and paused():
                        # Standby began while copying. No request was sent.
                        self.observed = previous
                        continue
                    appid = submit(payload)
            except (OSError, ValueError, RuntimeError) as exc:
                print(f"AMR: 自动重载失败，等待下一次构建。{exc}", flush=True)
            else:
                print(f"AMR: 自动重载成功 appid={appid}", flush=True)

    @contextmanager
    def running(self, submit):
        stop = threading.Event()
        thread = threading.Thread(target=self.follow, args=(submit, stop.wait),
                                  name="amr-watch", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=2)
