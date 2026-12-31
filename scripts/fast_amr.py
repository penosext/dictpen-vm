"""Install a local AMR in the specific system VM just restored by dpctl."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time


def prepare_touch(dp, pid, alive, capture, pack, layout):
    """Only on an opted-in, disposable snapshot before publishing it."""
    import fast_snapshot

    width, height = pack.xres, pack.yres
    if (pack.name == "s6pro" and (width, height) == (640, 260)
            and layout == {"height": 260, "cuts": [202, 387]}):
        point = (205, 246)
        bands = [(198, 207, 30, 252, 12), (195, 216, 243, 252, 12)]
    elif (pack.name == "x7" and (width, height) == (960, 266)
            and layout == {"height": 266, "cuts": [401, 600, 780], "joined": True}):
        # X7 两张卡之间是有渐变的窄缝。触点两侧还必须确有卡片。
        point = (402, 188)
        bands = [(394, 407, 82, 235, 66), (397, 407, 178, 202, 50)]
    else:
        raise ValueError("该固件未验证开发快照的触摸区域")

    def sample():
        frame = capture()
        value = fast_snapshot.desktop_sample(frame, width, height, layout)
        pixels = frame[-width * height * 3:]

        def bright(x, y):
            start = (y * width + x) * 3
            return max(pixels[start:start + 3])

        if (not value
                or any(bright(x, y) > limit for left, right, top, bottom, limit in bands
                       for y in range(top, bottom) for x in range(left, right))
                or (pack.name == "x7" and any(bright(x, y) < 130
                                              for x in (387, 418) for y in range(174, 208)))):
            raise ValueError("未确认开发快照的首页空白区域")
        return value

    def send(down):
        if not alive() or not dp._port_owned_by(dp.QMP_PORT, pid, "snapshot"):
            raise OSError("快照用的 QMP 端口归属已改变")
        events = [{"type": "abs", "data": {"axis": axis, "value": round(n * 32767 / length)}}
                  for axis, n, length in (("x", point[0], width), ("y", point[1], height))]
        events.append({"type": "btn", "data": {"button": "left", "down": down}})
        try:
            reply = dp.qmp_send([{"execute": "input-send-event", "arguments": {"events": events}}])
        except RuntimeError as exc:
            raise OSError("开发快照触摸初始化失败") from exc
        if len(reply) != 1 or "return" not in reply[0]:
            raise OSError("开发快照触摸未获确认")

    previous = sample()
    send(True)
    time.sleep(.13)
    send(False)
    for _ in range(3):
        time.sleep(.33)
        current = sample()
        if sum(abs(a - b) > 16 for a, b in zip(previous, current)) > len(previous) // 40:
            raise ValueError("开发快照初始化后首页已变化，未保存")


def local_file(dp, filename):
    path = Path(filename).expanduser().resolve()
    if path.suffix.lower() != ".amr" or not path.is_file() or not path.stat().st_size:
        raise ValueError("--amr 需要一个存在的非空 .amr 文件")
    check_tools(dp)
    return path


def check_tools(dp):
    if not shutil.which("ssh") or not any(Path(k).is_file() for k in (dp.KEY, dp.KEY_ECDSA)):
        raise ValueError("在快照中启动小程序需要本机 ssh 和项目的客机密钥")


def _wait_ssh(dp, pid, timeout=30):
    """No transfer when the current PID, listener or its owner is uncertain."""
    deadline = time.monotonic() + timeout
    while True:
        if dp.own_qemu_pid() != pid:
            raise RuntimeError("刚恢复的整机已退出或切换")
        snapshot = dp.procutil.listeners([dp.SSH_PORT])
        if snapshot is None:
            raise RuntimeError("无法核实本次整机的 SSH 端口")
        owners = snapshot.get(dp.SSH_PORT, [])
        if owners:
            if any(o.pid != pid for o in owners):
                raise RuntimeError("SSH 端口不属于刚恢复的整机")
            dp.guest_endpoint_check("ssh")
            return
        if time.monotonic() >= deadline:
            raise RuntimeError("等待快照的 SSH 端口超时")
        time.sleep(.05)


def _reply(output, action):
    for line in reversed(output.splitlines()):
        if not line.lstrip().startswith(b"{"):
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and type(value.get("ret")) is int:
            if value["ret"] != 0:
                raise RuntimeError(f"miniapp_cli {action} 失败，ret={value['ret']}")
            return value
    raise RuntimeError(f"miniapp_cli {action} 没有返回有效回执")


def _ssh_args(dp, command):
    # A busy host can take >8 s to restore RAM after binding the port.
    ssh = ["ConnectTimeout=25" if arg == "ConnectTimeout=8" else arg for arg in dp.ssh_base()]
    # 禁用个人配置和 agent。只向本次整机的回环端口传输文件。
    return [ssh[0], "-F", "none", "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
            *ssh[1:], command]


def _check_error(code, errors, action):
    # QEMU 已转发端口不代表快照内的 SSH 服务已启动。只报告识别出的
    # 状态，不把密钥路径、客机日志或命令行原样写入控制台。
    if code == 255:
        error = (errors or b"").lower()
        if b"permission denied" in error:
            raise RuntimeError("SSH 身份验证失败，请检查快照与项目密钥是否配套")
        if b"timed out during banner" in error:
            raise RuntimeError("SSH 握手超时，请检查快照内的 Dropbear 服务，或改用 bwrap 快速开发")
        if b"banner exchange" in error:
            raise RuntimeError("SSH 握手失败，请检查快照内的 Dropbear 服务")
    if code == 41:
        raise RuntimeError("MiniApp 调试服务不可用，未安装应用。请检查固件启动状态并重建开发快照")
    if code == 43:
        raise RuntimeError("快照内找不到 miniapp_cli")
    if code:
        raise RuntimeError(f"传输或执行 {action} 失败，rc={code}")


def _call(dp, pid, action, command, source=subprocess.DEVNULL, *, timeout=200):
    _wait_ssh(dp, pid)
    try:
        result = subprocess.run(_ssh_args(dp, command), stdin=source, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"等待 {action} 回执超时，未确认执行结果") from None
    _check_error(result.returncode, result.stderr, action)
    return result.stdout


def ready(dp, pid):
    """Check the disposable VM before replacing an older developer snapshot."""
    command = ('command -v miniapp_cli >/dev/null || exit 43; '
               'i=0; while ! test -S /var/run/miniapp-dbg.socket; do '
               '[ "$i" -lt 45 ] || exit 41; sleep 1; i=$((i+1)); done; '
               'echo dp-amr-ready')
    if b"dp-amr-ready" not in _call(dp, pid, "检查调试服务", command, timeout=90).splitlines():
        raise RuntimeError("快照内的 MiniApp 调试服务没有确认就绪")


def _appid(reply):
    appid = reply.get("appid")
    if not isinstance(appid, str) or not re.fullmatch(r"[0-9]{1,32}", appid):
        raise RuntimeError("miniapp_cli install 没有返回有效 appid")
    return appid


def _launch_open(dp, pid, source):
    """Compatibility mode for guests without a length-limited reader."""
    size = os.fstat(source.fileno()).st_size
    if not size:
        raise ValueError("AMR 文件为空")
    # 不把本地文件名拼入命令。只用 mktemp 生成的目录，长度一致才安装。
    install = ('umask 077; dir=$(mktemp -d /tmp/dp-app.XXXXXX) || exit 40; '
               'file="$dir/code.amr"; trap \'rm -f "$file"; rmdir "$dir"\' EXIT; '
               'test -S /var/run/miniapp-dbg.socket || exit 41; '
               f'cat >"$file" && [ "$(wc -c < "$file")" -eq {size} ] || exit 42; '
               'miniapp_cli install "$file" </dev/null')
    appid = _appid(_reply(_call(dp, pid, "install", install, source), "install"))
    _reply(_call(dp, pid, "start", "miniapp_cli start " + appid), "start")
    return appid


def launch(dp, proc, path, watcher=None, *, stop=None):
    """Use one host-verified SSH connection for install and start."""
    from amr_watch import BuildWatch
    from fast_ssh import Session
    session = Session(dp, proc.pid)
    try:
        build = watcher if watcher is not None else BuildWatch(path)
        # A one-off upload may use a firmware-specific archive format.
        with build.payload(initial=True, require_zip=watcher is not None) as source:
            if stop is not None and stop.is_set():
                return None
            appid = session.submit(source)
        print(f"miniapp_cli 已确认启动 appid={appid}", flush=True)
        if watcher is not None:
            watch(proc, watcher, session.submit, pid_file=dp.PID_FILE, stop=stop)
        return appid
    finally:
        session.close()


def watch(proc, watcher, submit, *, pid_file, stop=None):
    """The original QEMU process handle bounds the lifetime of this CLI watcher."""
    import vm_standby

    def wait(seconds):
        if stop is not None:
            if stop.wait(seconds):
                return True
        elif seconds:
            time.sleep(seconds)
        return proc.poll() is not None

    print("AMR: 正在监视当前构建文件，Ctrl+C 停止监视，整机会继续运行", flush=True)
    try:
        watcher.follow(submit, wait, paused=lambda: vm_standby.marked(pid_file, proc.pid))
    except KeyboardInterrupt:
        print("AMR: 已停止监视", flush=True)
