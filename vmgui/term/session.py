"""终端会话：SSH+PTY 的真实实现，以及测试用的 FakeSession。

端口与私钥由调用方显式传入；界面层的默认值放在
`vmgui.console.term_defaults`，所以 `vmgui.term` 不依赖 `vmgui.console`，
也不依赖 Qt。
"""
from __future__ import annotations

import errno
import os
import queue
import socket
import threading
from abc import ABC, abstractmethod
from typing import Callable, Optional

from .errors import SessionError, TerminalUnavailable

try:  # 缺 paramiko 时模块仍可导入
    import paramiko

    _PARAMIKO_OK = True
except Exception:  # pragma: no cover
    paramiko = None  # type: ignore[assignment]
    _PARAMIKO_OK = False

LOOPBACK = "127.0.0.1"
READ_CHUNK = 4096
KEEPALIVE_S = 30
WRITE_QUEUE_LIMIT = 1024 * 1024  # 1 MiB：UI 线程只入队，不碰网络


def _require_paramiko() -> None:
    if not _PARAMIKO_OK:
        raise TerminalUnavailable("缺少 paramiko SSH 库")


def _classify(exc: BaseException) -> SessionError:
    """把连接阶段的异常归到 SessionError.kind，并附上下一步建议。"""
    if isinstance(exc, SessionError):
        return exc
    if _PARAMIKO_OK:
        if isinstance(exc, paramiko.AuthenticationException):
            return SessionError(
                "auth",
                f"SSH 私钥认证失败（{exc}）：确认虚拟机内 root 的 "
                "authorized_keys 与 tools/ssh 下的公钥一致")
        if isinstance(exc, (paramiko.BadHostKeyException,
                            paramiko.ssh_exception.IncompatiblePeer)):
            return SessionError(
                "host_key",
                "SSH 主机密钥不兼容（p5 的旧 dropbear 只支持 ssh-rsa）："
                "重建虚拟机或换用兼容的客户端密钥后重试")
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return SessionError(
            "timeout",
            "连接 SSH 超时：虚拟机可能仍在启动；稍后重试，或先看 dpctl status")
    if isinstance(exc, (ConnectionRefusedError, ConnectionResetError,
                        ConnectionAbortedError, socket.gaierror)):
        return SessionError(
            "not_running",
            "虚拟机没有运行或 2222 端口不通：先启动虚拟机（dpctl up），再重试终端")
    if isinstance(exc, OSError) and exc.errno in (
            errno.ECONNREFUSED, errno.ECONNRESET, errno.EHOSTUNREACH,
            errno.ENETUNREACH, errno.EADDRNOTAVAIL):
        return SessionError(
            "not_running",
            "虚拟机没有运行或 2222 端口不通：先启动虚拟机（dpctl up），再重试终端")
    if _PARAMIKO_OK and isinstance(exc, paramiko.ssh_exception.SSHException):
        text = str(exc).lower()
        if "banner" in text or "timed out" in text or "timeout" in text:
            return SessionError(
                "timeout",
                "SSH banner 读取超时：虚拟机可能卡在启动；稍后重试或重启虚拟机")
        if "host key" in text:
            return SessionError(
                "host_key",
                f"SSH 主机密钥被拒绝（{exc}）：重建虚拟机或换用兼容密钥后重试")
    return SessionError(
        "other",
        f"{type(exc).__name__}: {exc}；建议重试，或运行 dpctl status 查看虚拟机状态")


class TerminalSession(ABC):
    """会话接口；回调都在读线程里触发，视图负责切回 UI 线程。"""

    def __init__(self, on_data: Optional[Callable[[bytes], None]] = None,
                 on_close: Optional[Callable[[str], None]] = None) -> None:
        self.on_data = on_data
        self.on_close = on_close

    @abstractmethod
    def start(self, cols: int, rows: int) -> None:
        ...

    @abstractmethod
    def write(self, data: bytes) -> bool:
        ...

    @abstractmethod
    def resize(self, cols: int, rows: int) -> None:
        ...

    @abstractmethod
    def close(self) -> None:
        ...


class SshPtySession(TerminalSession):
    """paramiko 的 SSH PTY 会话；只允许回环地址。"""

    def __init__(self, port: int, keys: list, host: str = LOOPBACK,
                 connect: Optional[Callable[[int, int], tuple]] = None,
                 on_data: Optional[Callable[[bytes], None]] = None,
                 on_close: Optional[Callable[[str], None]] = None) -> None:
        if host != LOOPBACK:
            raise ValueError("终端只允许连接 127.0.0.1")
        super().__init__(on_data, on_close)
        self._host = host
        self._port = int(port)
        self._keys = list(keys)
        self._connect_override = connect
        self._client = None
        self._channel = None
        self._reader: Optional[threading.Thread] = None
        self._writer: Optional[threading.Thread] = None
        self._size = (0, 0)
        self._requested_size = (0, 0)
        self._closed = False
        self._finished = False
        self._lock = threading.Lock()
        self._write_queue: "queue.Queue[Optional[bytes]]" = queue.Queue()
        self._write_lock = threading.Lock()
        self._write_bytes = 0
        self.last_callback_error = None

    # ---- 连接 ------------------------------------------------------ #
    @property
    def key_paths(self) -> list:
        return list(self._keys)

    @property
    def size(self) -> tuple:
        return self._size

    @staticmethod
    def try_keys(keys, attempt):
        """按顺序尝试私钥：只有认证失败才换下一把，其它错误立即抛出。

        所有私钥都认证失败时抛 SessionError(kind="auth")。
        """
        tried, errors = [], []
        for path in keys:
            tried.append(os.path.basename(path))
            try:
                return attempt(path)
            except SessionError:
                raise
            except Exception as exc:
                classified = _classify(exc)
                if classified.kind != "auth":
                    raise classified from exc
                errors.append(f"{os.path.basename(path)}: {exc}")
        if not tried:
            raise SessionError(
                "auth", "没有可用的 SSH 私钥：检查 tools/ssh 下的密钥文件是否存在")
        raise SessionError(
            "auth",
            "SSH 私钥认证失败；已尝试：" + "、".join(tried)
            + f"（最后一个错误：{errors[-1]}）。确认虚拟机内 root 的 "
            "authorized_keys 与 tools/ssh 下的公钥一致")

    def _load_key(self, path):
        for cls in (paramiko.ECDSAKey, paramiko.Ed25519Key, paramiko.RSAKey):
            try:
                return cls.from_private_key_file(path)
            except Exception:
                continue
        raise RuntimeError(f"无法读取私钥 {path}")

    def _connect_paramiko(self, cols: int, rows: int):
        _require_paramiko()

        def attempt(path):
            key = self._load_key(path)
            client = paramiko.SSHClient()
            try:
                # 不加载 known_hosts，接受任意主机密钥：重建状态盘会换主机密钥，
                # 且这里只连 127.0.0.1（QEMU 的用户态端口转发），没有中间人面。
                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                client.connect(
                    self._host, self._port, username="root", pkey=key,
                    timeout=8, banner_timeout=8, auth_timeout=8,
                    look_for_keys=False, allow_agent=False)
                channel = client.invoke_shell(term="xterm-256color",
                                              width=cols, height=rows)
            except Exception:
                try:
                    client.close()
                except Exception:
                    pass
                raise
            return client, channel

        return self.try_keys(self._keys, attempt)

    def _open(self, cols: int, rows: int):
        if self._connect_override is not None:
            return self._connect_override(cols, rows)
        return self._connect_paramiko(cols, rows)

    def start(self, cols: int, rows: int) -> None:
        """连接并启动读写线程。

        必须**在后台线程调用**：连接最长会阻塞约 24 秒（8 秒 timeout +
        8 秒 banner + 8 秒 auth，多把私钥时还会更久），在 UI 线程直接调用
        会冻结界面。界面请用 `start_async()`。
        """
        if self._closed:
            raise SessionError("other", "会话已关闭：请新建 SshPtySession")
        if self._client is not None:
            raise SessionError("other", "会话已启动：不要重复调用 start()")
        client, channel = self._open(int(cols), int(rows))
        # 连接期间不能持锁。若面板已关闭，_finish 已经返回，迟到的句柄由本线程释放。
        with self._lock:
            cancelled = self._closed
            if not cancelled:
                self._client, self._channel = client, channel
        if cancelled:
            self._close_handles(client, channel)
            raise SessionError("other", "连接完成前会话已关闭")
        self._size = (int(cols), int(rows))
        if self._requested_size and self._requested_size != self._size:
            self.resize(*self._requested_size)
        transport = getattr(self._client, "get_transport", lambda: None)()
        if transport is not None:
            transport.set_keepalive(KEEPALIVE_S)
        with self._lock:
            if self._closed:
                raise SessionError("other", "连接完成前会话已关闭")
            self._writer = threading.Thread(target=self._write_loop,
                                            name="term-ssh-writer", daemon=True)
            self._writer.start()
            self._reader = threading.Thread(target=self._read_loop,
                                            name="term-ssh-reader", daemon=True)
            self._reader.start()

    def start_async(self, cols: int, rows: int,
                    on_ready: Optional[Callable[[], None]] = None,
                    on_error: Optional[Callable[[BaseException], None]] = None,
                    ) -> threading.Thread:
        """在后台线程里跑 `start()`；回调也在该线程触发。"""
        def run() -> None:
            try:
                self.start(cols, rows)
            except BaseException as exc:
                if on_error is not None:
                    on_error(exc)
                return
            if on_ready is not None:
                on_ready()

        thread = threading.Thread(target=run, name="term-ssh-start", daemon=True)
        thread.start()
        return thread

    # ---- 读写 ------------------------------------------------------ #
    def _read_loop(self) -> None:
        reason = "eof"
        callback_errors = 0
        try:
            while not self._closed:
                data = self._channel.recv(READ_CHUNK)
                if not data:
                    break
                if self.on_data is None:
                    continue
                try:
                    self.on_data(data)
                except Exception as exc:
                    # 回调异常不等于连接结束；连续 50 次以上才主动收摊。
                    self.last_callback_error = exc
                    callback_errors += 1
                    if callback_errors > 50:
                        reason = "callback error"
                        break
                else:
                    callback_errors = 0
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"
        finally:
            self._finish(reason)

    def _write_loop(self) -> None:
        while True:
            data = self._write_queue.get()
            if data is None:
                return
            try:
                self._channel.sendall(data)
            except Exception as exc:
                self._finish(f"{type(exc).__name__}: {exc}")
                return
            finally:
                with self._write_lock:
                    self._write_bytes = max(0, self._write_bytes - len(data))

    def write(self, data: bytes) -> bool:
        """把数据放进发送队列；队列超过 1 MiB 时返回 False，不阻塞 UI。"""
        if self._closed or self._channel is None:
            return False
        data = bytes(data)
        if not data:
            return True
        with self._write_lock:
            if self._write_bytes + len(data) > WRITE_QUEUE_LIMIT:
                return False
            self._write_bytes += len(data)
        self._write_queue.put(data)
        return True

    def resize(self, cols: int, rows: int) -> None:
        cols, rows = int(cols), int(rows)
        if cols <= 0 or rows <= 0:
            return
        # 连接完成前也要记住最后一次请求；start() 连上后会补发 resize_pty。
        self._requested_size = (cols, rows)
        if self._size == (cols, rows):
            return
        if self._channel is None or self._closed:
            return
        try:
            self._channel.resize_pty(width=cols, height=rows)
            self._size = (cols, rows)
        except Exception:
            return

    def _finish(self, reason: str) -> None:
        with self._lock:
            if self._finished:
                return
            self._finished = True
            self._closed = True
        self._write_queue.put(None)
        self._close_handles(self._client, self._channel)
        on_close = self.on_close
        if on_close is not None:
            on_close(reason)

    @staticmethod
    def _close_handles(client, channel) -> None:
        for handle in (channel, client):
            if handle is not None:
                try:
                    handle.close()
                except Exception:
                    pass

    def close(self) -> None:
        self._finish("closed")
        for thread in (self._reader, self._writer):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=2.0)


class FakeSession(TerminalSession):
    """测试用：不碰网络，可手动 push 数据。"""

    def __init__(self, on_data=None, on_close=None) -> None:
        super().__init__(on_data, on_close)
        self.started = False
        self.closed = False
        self.writes: list[bytes] = []
        self.resizes: list[tuple[int, int]] = []
        self.close_calls = 0

    def start(self, cols: int, rows: int) -> None:
        self.started = True
        self.resizes.append((cols, rows))

    def write(self, data: bytes) -> bool:
        self.writes.append(bytes(data))
        return True

    def resize(self, cols: int, rows: int) -> None:
        self.resizes.append((cols, rows))

    def push(self, data: bytes) -> None:
        if not self.closed and self.on_data is not None:
            self.on_data(data)

    def simulate_close(self, reason: str = "eof") -> None:
        if self.closed:
            return
        self.closed = True
        if self.on_close is not None:
            self.on_close(reason)

    def close(self) -> None:
        self.close_calls += 1
        self.simulate_close("closed")
