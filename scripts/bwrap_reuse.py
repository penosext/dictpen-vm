"""同机型会话的 AMR 传输；客机端由 QEMU 用户网络转发到宿主回环端口。"""
import hashlib
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import secrets
import threading


def signature(key, challenge):
    return hmac.new(key.encode(), challenge.encode(), hashlib.sha256).hexdigest()


def serve(key, destination, start):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, message):
            data = message.encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            challenge = self.path.removeprefix("/session/")
            if len(challenge) != 32 or not all(c in "0123456789abcdef" for c in challenge):
                self.send_error(404)
                return
            self.reply(200, signature(key, challenge))

        def do_POST(self):
            if self.path != "/amr" or not hmac.compare_digest(self.headers.get("Authorization", ""), key):
                self.send_error(403)
                return
            partial = destination.with_suffix(".part")
            try:
                remaining = int(self.headers.get("Content-Length", "0"))
                if remaining <= 0:
                    raise ValueError("AMR 文件为空")
                with partial.open("wb") as out:
                    while remaining:
                        chunk = self.rfile.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            raise ValueError("AMR 传输中断")
                        out.write(chunk)
                        remaining -= len(chunk)
                partial.chmod(0o644)
                partial.replace(destination)
                appid = start()
            except (ValueError, OSError, RuntimeError) as exc:
                self.reply(422, str(exc))
            else:
                self.reply(200, appid)
            finally:
                partial.unlink(missing_ok=True)

        def setup(self):
            super().setup()
            self.connection.settimeout(60)

    server = HTTPServer(("0.0.0.0", 18423), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()


def submit(record, pack, amr):
    if not amr.is_file() or amr.suffix.lower() != ".amr":
        raise ValueError("--amr 需要一个存在的 .amr 文件")
    session = json.loads(record.read_text(encoding="utf8"))
    if session["pack"] != pack:
        raise ValueError(f"当前可复用会话的机型为 {session['pack']}")
    with amr.open("rb") as source:
        return submit_to_session(session["port"], session["key"], source)


def submit_to_session(port, key, source):
    """Use only the session the caller opened, even if another one starts later."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=360)
    try:
        challenge = secrets.token_hex(16)
        conn.request("GET", "/session/" + challenge)
        response = conn.getresponse()
        if response.status != 200 or not hmac.compare_digest(response.read(128), signature(key, challenge).encode()):
            raise RuntimeError("无法确认 bwrap 会话身份")
        conn.request("POST", "/amr", body=source, headers={
            "Authorization": key, "Content-Length": str(os.fstat(source.fileno()).st_size)})
        response = conn.getresponse()
        message = response.read(8192).decode(errors="replace")
        if response.status != 200:
            raise RuntimeError(f"热启动失败：{message}")
        return message
    except http.client.HTTPException as exc:
        raise RuntimeError(f"bwrap 会话传输失败：{exc}") from exc
    finally:
        conn.close()
