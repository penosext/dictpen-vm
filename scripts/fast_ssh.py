"""Use one foreground SSH process for a development AMR or a series of rebuilds."""
import os
import re
import secrets
import subprocess
import threading

import fast_amr


# The remote command is constant apart from a random record delimiter. No
# filename, source text or command supplied by an application reaches the shell.
# The host sends a second request only after validating the first reply.
_COMMAND = r"""
umask 077
ack() { printf '\n@@ %s\n' "$1"; }
if [ "$(printf ab | head -c 1 2>/dev/null)" != a ]; then ack 44; exit; fi
test -S /var/run/miniapp-dbg.socket || { ack 41; exit; }
dir=$(mktemp -d /tmp/dp-watch.XXXXXX) || { ack 40; exit; }
file="$dir/code.amr"
trap 'rm -f "$file"; rmdir "$dir"' EXIT
ack 0
while IFS= read -r size; do
    case "$size" in ''|*[!0-9]*|0) ack 42; exit;; esac
    head -c "$size" >"$file" && [ "$(wc -c < "$file")" -eq "$size" ] || { ack 42; exit; }
    miniapp_cli install "$file" </dev/null
    rc=$?
    rm -f "$file"
    ack "$rc"
    [ "$rc" = 0 ] || exit
    IFS= read -r appid || exit
    case "$appid" in ''|*[!0-9]*) ack 45; exit;; esac
    miniapp_cli start "$appid" </dev/null
    ack "$?"
done
"""


class _BannerTimeout(RuntimeError):
    """A new connection failed before the first request was sent."""


class Session:
    def __init__(self, dp, pid):
        self.dp = dp
        self.pid = pid
        self.proc = None
        self.compat = False

    def close(self):
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()

    def _response(self, action):
        # Discard diagnostic lines after checking for known SSH failures. Do not
        # repeat arbitrary guest output or details of the user's key directory.
        output = bytearray()
        while len(output) <= 256 * 1024:
            line = self.proc.stdout.readline(65536)
            if not line:
                if action == "prepare":
                    # Only retry a known OpenSSH timeout on our loopback port.
                    # Unknown diagnostics and guest replies are never retryable.
                    banner = b"connection timed out during banner exchange"
                    detail = b"connection to 127.0.0.1 port %d timed out" % self.dp.SSH_PORT
                    if (output.lower().strip().splitlines() in ([banner], [banner, detail])
                            and self.proc.wait() == 255):
                        raise _BannerTimeout("SSH 握手超时，尚未发送 AMR，请检查快照内的 Dropbear 服务")
                fast_amr._check_error(255, output, action)
            if line.startswith(self.marker):
                code = line[len(self.marker):].strip()
                if not re.fullmatch(rb"\d{1,3}", code):
                    raise RuntimeError("AMR: SSH 会话回执格式错误")
                if action == "prepare" and code == b"44":
                    self.compat = True
                    return None
                fast_amr._check_error(int(code), output, action)
                return fast_amr._reply(bytes(output), action) if action != "prepare" else None
            output.extend(line)
        raise RuntimeError("AMR: SSH 会话回执超长")

    def _transfer(self, source, size, fresh):
        if fresh:
            self._response("prepare")
            if self.compat:
                return None
        out = self.proc.stdin
        out.write(b"%d\n" % size)
        while size:
            data = source.read(min(512 * 1024, size))
            if not data:
                raise ValueError("构建文件在读取时被截断")
            out.write(data)
            size -= len(data)
        out.flush()
        appid = fast_amr._appid(self._response("install"))
        fast_amr._wait_ssh(self.dp, self.pid)
        out.write(appid.encode("ascii") + b"\n")
        out.flush()
        self._response("start")
        return appid

    def submit(self, source):
        try:
            return self._submit_once(source)
        except _BannerTimeout:
            # The failed client has been closed. Recheck the VM and listener
            # before opening one new connection with the still-unread file.
            return self._submit_once(source)

    def _submit_once(self, source):
        size = os.fstat(source.fileno()).st_size
        if not size:
            raise ValueError("AMR 文件为空")
        if self.compat:
            return fast_amr._launch_open(self.dp, self.pid, source)
        if self.proc is not None and self.proc.poll() is not None:
            self.close()
        fast_amr._wait_ssh(self.dp, self.pid)
        fresh = self.proc is None
        if fresh:
            token = "DP" + secrets.token_hex(12)
            self.marker = token.encode("ascii") + b" "
            args = fast_amr._ssh_args(self.dp, _COMMAND.replace("@@", token))
            self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT)
        expired = threading.Event()
        proc = self.proc

        def expire():
            expired.set()
            proc.kill()

        timer = threading.Timer(200, expire)
        timer.daemon = True
        timer.start()
        try:
            appid = self._transfer(source, size, fresh)
        except BaseException:
            self.close()
            if expired.is_set():
                raise RuntimeError("等待小程序回执超时，未重发此构建") from None
            raise
        finally:
            timer.cancel()
            timer.join()
        if self.compat:
            # Compatibility is negotiated before the first byte of the AMR is
            # sent. Never repeat an install that may already have taken effect.
            self.close()
            return fast_amr._launch_open(self.dp, self.pid, source)
        return appid
