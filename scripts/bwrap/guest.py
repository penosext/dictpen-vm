"""Run the framebuffer firmware processes in the prepared Linux appliance."""
import fcntl
import json
import os
import re
import select
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import fbdev
from boot_state import Startup

cfg = json.loads(Path("config.json").read_text())
w, h = cfg["width"], cfg["height"]
size = w * h * 4
root = Path("root").resolve()
base = ["bwrap", "--die-with-parent", "--bind", str(root), "/", "--dev", "/dev",
        "--proc", "/proc", "--bind", str(Path("input").resolve()), "/dev/input",
        "--bind", str(Path("disk").resolve()), "/dev/disk",
        "--ro-bind", "/usr/bin/qemu-" + cfg.get("arch", "arm"), "/host-qemu",
        "--ro-bind", "/lib/x86_64-linux-gnu", "/host-lib"]
if cfg.get("battery"):
    # 与整机 S00battery 的电源属性一致，供固件启动时判断电量。
    supply = Path("power_supply").resolve()
    devices = {
        "battery": {"capacity": "80", "voltage_now": "4200000", "current_now": "500000",
                    "status": "Discharging", "health": "Good", "temp": "340"},
        "ac": {"online": "0"}, "usb": {"online": "0"},
        "charger": {"online": "0", "status": "Discharging"},
    }
    for device, attributes in devices.items():
        directory = supply / device
        directory.mkdir(parents=True, exist_ok=True)
        for name, value in attributes.items():
            (directory / name).write_text(value + "\n")
    base += ["--ro-bind", str(supply), "/sys/class/power_supply"]
overrides = Path("cfg.overrides")
panel = "/etc/miniapp/resources/cfg.json"
if overrides.is_file() and (root / panel[1:]).is_file():
    # Match the pack's initramfs hook: only replace existing scalar keys.
    content = (root / panel[1:]).read_text()
    for line in overrides.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        literal = json.dumps(value) if value.startswith("/") else value
        if not value.startswith("/") and not re.fullmatch(r"[0-9]+|true|false", value):
            continue
        pattern = r'("' + re.escape(key) + r'"\s*:\s*)(?:"[^"]*"|[0-9]+|true|false)'
        content = re.sub(pattern, lambda m: m[1] + literal, content)
    config_path = Path("panel.json").resolve()
    config_path.write_text(content)
    base += ["--ro-bind", str(config_path), panel]
display = cfg.get("display", "fbdev")
environment = {"LD_LIBRARY_PATH": "/oem/YoudaoDictPen/output/libs:/etc/miniapp/jsapis:/etc/miniapp/messageknife",
               "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
               "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/run/dbus/system_bus_socket"}
environment.update(cfg.get("env", {}))
preload = list(cfg.get("preload", []))
if os.environ.get("DICTPEN_MODEL_SHIM"):
    base += ["--ro-bind", os.environ["DICTPEN_MODEL_SHIM"], "/usr/lib/libvm-model.so"]
    preload.insert(0, "/usr/lib/libvm-model.so")
if display == "fbdev":
    base += ["--ro-bind", os.environ["DICTPEN_VFB_SHIM"], "/usr/lib/libvfb-armhf.so"]
    preload.insert(0, "/usr/lib/libvfb-armhf.so")
    environment.update(VFB_W=str(w), VFB_H=str(h), VFB_BPP="32")
    if cfg.get("amr_fb_touch_path"):
        # vm-tp 与机型原装输入节点共用同一个触摸事件流。
        fifo = str(Path("input/by-path/axs_ts").resolve())
        for target in cfg["touch_paths"]:
            if target != "/dev/input/by-path/axs_ts":
                base += ["--bind", fifo, target]
        environment["VM_TOUCH_FIFO"] = cfg["amr_fb_touch_path"]
elif display == "drm":
    stride = (size + 4095) & ~4095
    backing = root / "vfb/card"
    with backing.open("wb") as stream:
        stream.truncate(32 * stride)
    base += ["--bind", str(backing), "/dev/dri/card0",
             "--ro-bind", os.environ["DICTPEN_KMS_SHIM"], "/usr/lib/libvmkms.so"]
    preload.insert(0, "/usr/lib/libvmkms.so")
    environment.update(VFB_W=str(w), VFB_H=str(h))
    if cfg.get("touch_fifo"):
        environment["VM_TOUCH_FIFO"] = "/dev/input/by-path/axs_ts"
elif display == "wayland":
    environment.update(XDG_RUNTIME_DIR="/run/debweston", WAYLAND_DISPLAY="wayland-0",
                       APP_ROOT_PATH="/oem/YoudaoDictPen/output")
for i, target in enumerate(cfg.get("mounts", [])):
    base += ["--ro-bind", str(Path("model", str(i)).resolve()), target]
if cfg.get("pcba_version"):
    # Same board-reporting interface as the framebuffer packs.
    import shlex
    helper = Path("get_pcba_version").resolve()
    helper.write_text("#!/bin/sh\nprintf '%s\\n' " + shlex.quote(cfg["pcba_version"]) + "\n")
    helper.chmod(0o755)
    base += ["--ro-bind", str(helper), "/usr/bin/get_pcba_version"]
prefix = "/"
if cfg.get("board_model"):
    # linux-user redirects existing absolute paths under -L, falling back to
    # the guest root for everything else, including its ELF interpreter.
    hardware = Path("hardware").resolve()
    for name in ("proc/device-tree/model", "sys/firmware/devicetree/base/model"):
        model = hardware / name
        model.parent.mkdir(parents=True, exist_ok=True)
        model.write_bytes(cfg["board_model"].encode() + b"\0")
    prefix = "/vm-hardware"
    environment["QEMU_LD_PREFIX"] = prefix
    base += ["--ro-bind", str(hardware), prefix]
base += ["--chdir", "/oem/YoudaoDictPen/output", "--", "/host-lib/ld-linux-x86-64.so.2",
         "--library-path", "/host-lib", "/host-qemu", "-L", prefix]
for key, value in environment.items():
    base += ["-E", f"{key}={value}"]
fds = [os.open(path, os.O_RDWR | os.O_NONBLOCK) for path in ("input/by-path/axs_ts", "input/mouse0")]
# tslib queries evdev capabilities before reading BTN_TOUCH. Provide a kernel
# input device under the names declared by the pack.
touch_fd = None
if cfg.get("touch_paths") and not (cfg.get("touch_fifo") or cfg.get("amr_weston_touch")):
    subprocess.run(["modprobe", "uinput"], check=False)
    try:
        touch_fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        for request, code in [(0x40045564, 1), (0x40045564, 3), (0x40045565, 330),
                              (0x40045567, 0), (0x40045567, 1), (0x4004556e, 1)]:
            fcntl.ioctl(touch_fd, request, code)
        maxima = [w-1, h-1] + [0]*62
        os.write(touch_fd, struct.pack("80s4Hi256i", b"axs_ts", 3, 1, 1, 1, 0,
                                       *maxima, *([0]*192)))
        fcntl.ioctl(touch_fd, 0x5501)
        for _ in range(50):
            devices = [p for p in Path("/sys/class/input").glob("event*")
                       if (p/"device/name").read_text().strip()=="axs_ts"
                       and Path("/dev/input",p.name).exists()]
            if devices:
                break
            time.sleep(.05)
        if not devices:
            raise OSError("uinput event node unavailable")
        for dest in cfg["touch_paths"]:
            index = base.index("--chdir")
            base[index:index] = ["--dev-bind", "/dev/input/"+devices[0].name, dest]
    except OSError as exc:
        print(f"touch unavailable: {exc}", file=sys.stderr)
        if touch_fd is not None:
            os.close(touch_fd)
        touch_fd = None
# The button HAL opens the board-specific by-path names before entering
# select(). Supply real evdev descriptors even when no key is pressed.
key_fd = None
key_config = root / "usr/configs/hal_key_config.json"
if cfg.get("key_profile"):
    # Orange 的按键 HAL 枚举 event 节点并查询内核设备名。
    profile = json.loads(key_config.read_text())[cfg["key_profile"]]
    key_devices = {}
    for field, name in profile.items():
        if field.endswith("_key_id"):
            key_devices.setdefault(name, []).append(int(profile[field[:-2] + "code"]))
    key_devices["fake-keys"] = []
    key_fds = []
    for index, (name, codes) in enumerate(key_devices.items()):
        fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        key_fds.append(fd)
        fcntl.ioctl(fd, 0x40045564, 1)
        for code in codes or [102]:
            fcntl.ioctl(fd, 0x40045565, code)
        os.write(fd, struct.pack("80s4Hi256i", name.encode(), 3, 1, 2, 1, 0, *([0]*256)))
        fcntl.ioctl(fd, 0x5501)
        for _ in range(60):
            nodes = [p for p in Path("/sys/class/input").glob("event*")
                     if (p/"device/name").read_text().strip() == name and Path("/dev/input", p.name).exists()]
            if nodes:
                break
            time.sleep(.05)
        if not nodes:
            raise RuntimeError(f"AMR: 找不到按键设备 {name}")
        node = "/dev/input/" + nodes[0].name
        pos = base.index("--chdir")
        base[pos:pos] = ["--dev-bind", node, f"/dev/input/event{index}",
                         "--dev-bind", node, "/dev/input/by-path/" + name]
elif cfg.get("exec_helpers") and key_config.is_file():
    values = key_config.read_text(errors="replace")
    names = set(re.findall(r'"[^"]*key_id"\s*:\s*"(?:/dev/input/by-path/)?([A-Za-z0-9_.-]+-event(?:-kbd)?)"', values))
    if names:
        key_fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        fcntl.ioctl(key_fd, 0x40045564, 1)
        codes = {int(x) for x in re.findall(r'"[^"]*key_code"\s*:\s*"?(\d+)', values)}
        for code in sorted(codes | {102, 114, 115, 116}):
            if 0 < code <= 0x2ff:
                fcntl.ioctl(key_fd, 0x40045565, code)
        os.write(key_fd, struct.pack("80s4Hi256i", b"vm-panel-keys", 3, 1, 2, 1, 0, *([0]*256)))
        fcntl.ioctl(key_fd, 0x5501)
        for _ in range(50):
            nodes = [p for p in Path("/sys/class/input").glob("event*")
                     if (p/"device/name").read_text().strip() == "vm-panel-keys"
                     and Path("/dev/input", p.name).exists()]
            if nodes:
                break
            time.sleep(.05)
        if nodes:
            index = base.index("--chdir")
            for name in sorted(names):
                base[index:index] = ["--dev-bind", "/dev/input/" + nodes[0].name,
                                     "/dev/input/by-path/" + name]


def wait_for_bus(path):
    # 各固件的套接字布局可能不同。只探测固件根目录内的服务，
    # 常见路径不可用时沿用原来的一秒启动间隔。
    endpoint = (root / path).resolve()
    if not endpoint.is_relative_to(root):
        time.sleep(1)
        return
    deadline = time.monotonic() + 1
    while (remaining := deadline - time.monotonic()) > 0:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(min(.05, remaining))
            if probe.connect_ex(str(endpoint)) == 0:
                return
        time.sleep(min(.05, remaining))


def send_phase2_event():
    # 此机型的 mountall 启动分支直接发事件并创建标志文件。
    ubus = next((name for name in ("/bin/ubus", "/sbin/ubus", "/usr/bin/ubus", "/usr/sbin/ubus")
                 if (root / name[1:]).is_file()), None)
    if not ubus:
        raise RuntimeError("AMR: 固件缺少二阶段通知命令 ubus")
    subprocess.run(base + [ubus, "send", "system_boot_phase2.status", '{"status":"0"}'],
                   check=True, timeout=20, stdin=subprocess.DEVNULL)
    (root / "tmp/SecondaryStartupFlag").touch()
    print("AMR: 已发送固件二阶段启动通知", flush=True)


def start_amr():
    def invoke(command, argument, timeout):
        try:
            result = subprocess.run(base + [cfg["miniapp_cli"], command, argument],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            tail = (exc.output or b"")[-1500:].decode(errors="replace")
            raise RuntimeError(f"AMR: {command} 超时 {tail}") from exc
        output = result.stdout.decode(errors="replace")
        for line in output.splitlines()[-6:]:
            print(f"AMR: {command} {line[-1500:]}", flush=True)
        if result.returncode or re.search(r"(?im)^\s*(?:error|failed|usage:)", output):
            raise RuntimeError(f"AMR: {command} 调用失败 rc={result.returncode}")
        for line in reversed(output.splitlines()):
            try:
                reply = json.loads(line)
            except ValueError:
                continue
            if isinstance(reply, dict) and "ret" in reply:
                if reply["ret"] != 0:
                    raise RuntimeError(f"AMR: {command} 返回 {reply}")
                return reply
        raise RuntimeError(f"AMR: {command} 未收到固件确认")

    reply = invoke("install", cfg["amr"], 180)
    appid = reply.get("appid")
    if not isinstance(appid, str) or not re.fullmatch("[0-9]+", appid):
        raise RuntimeError("AMR: install 没有返回有效 appid")
    invoke("start", appid, 120)
    print(f"AMR: started appid={appid}", flush=True)
    return appid


def frame_pages():
    """只读当前显示后端。翻页后只传当前显示页。"""
    if display == "drm":
        scanout = root / "vfb/scanout"
        offset = scanout.read_bytes() if scanout.exists() else b""
        if len(offset) == 4:
            with backing.open("rb") as stream:
                stream.seek(struct.unpack("<I", offset)[0])
                return stream.read(size), b""
    elif display == "wayland":
        with (xdir / "Xvfb_screen0").open("rb") as stream:
            header = struct.unpack(">25I", stream.read(100))
            if header[12] == w * 4:
                stream.seek(header[0] + 12 * header[19])
                return stream.read(size), b""
    else:
        return fbdev.frame_pages(root / "vfb", size, h)
    return b"", b""


def firmware_log(name):
    """Use a dedicated virtio port when available. Older kernels keep the serial log."""
    if not name:
        return None
    try:
        subprocess.run(["modprobe", "virtio_console"], check=False)
        for _ in range(20):
            for port in Path("/sys/class/virtio-ports").glob("vport*p*"):
                label = port / "name"
                if label.is_file() and label.read_text().strip() == name:
                    return (Path("/dev") / port.name).open("wb", buffering=0)
            time.sleep(.025)
    except OSError:
        pass
    print("AMR: 独立日志端口不可用，保留串口日志", flush=True)
    return None


weston_input = None
log_sink = None
children = []
log_thread = None
try:
    if display == "wayland":
        runtime = root / "run/debweston"
        runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
        for socket_name in ("wayland-0", "wayland-0.lock"):
            (runtime / socket_name).unlink(missing_ok=True)
        xdir = Path("xframes").resolve()
        xdir.mkdir(exist_ok=True)
        children.append(subprocess.Popen(["Xvfb", ":9", "-screen", "0", f"{w}x{h}x24",
                                          "-fbdir", str(xdir), "-nolisten", "tcp", "-nocursor"]))
        for _ in range(100):
            if Path("/tmp/.X11-unix/X9").exists():
                break
            time.sleep(.05)
        args = ["--backend=x11-backend.so", "--use-pixman", "--shell=kiosk-shell.so",
                "--socket=wayland-0", f"--width={w}", f"--height={h}", "--no-config"]
        def start_weston(command, env):
            global weston_input
            if cfg.get("amr_weston_touch") and command[0] == "weston":
                weston_input, peer = socket.socketpair(type=socket.SOCK_DGRAM)
                with peer:
                    env["DICTPEN_TOUCH_FD"] = str(peer.fileno())
                    command.append("--modules=" + os.environ["DICTPEN_WESTON_TOUCH"])
                    children.append(subprocess.Popen(command, env=env, pass_fds=(peer.fileno(),)))
            else:
                children.append(subprocess.Popen(command, env=env))

        if cfg.get("legacy_weston"):
            guest_lib = "/usr/lib/aarch64-linux-gnu"
            weston9 = "/userdata/debweston9"
            weston = "/userdata/debweston"
            parent_args = ["--socket=parent" if arg == "--socket=wayland-0" else arg for arg in args]
            (runtime / "parent").unlink(missing_ok=True)
            env = dict(os.environ, DISPLAY=":9", XDG_RUNTIME_DIR=str(runtime))
            start_weston(["weston"] + parent_args, env)
            for _ in range(100):
                if (runtime / "parent").is_socket():
                    break
                time.sleep(.05)
            args[0] = "--backend=wayland-backend.so"
            args.append("--fullscreen")
            cmd = base[:base.index("--chdir")]
            cmd += ["--ro-bind", "/usr/lib/aarch64-linux-gnu", "/compositor-lib"]
            for subdir in ("libweston-9", "weston"):
                dest = guest_lib + "/" + subdir
                cmd += ["--ro-bind", str(root) + weston9 + dest, dest]
            cmd += base[base.index("--chdir"):]
            cmd += ["-E", "WAYLAND_DISPLAY=parent", weston + "/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1", "--library-path",
                    ":".join([weston9+guest_lib+"/weston", weston9+guest_lib,
                              weston+guest_lib, weston+"/lib/aarch64-linux-gnu", "/compositor-lib"]),
                    weston9 + "/usr/bin/weston"]
        else:
            cmd = ["weston"]
        start_weston(cmd + args, dict(os.environ, DISPLAY=":9", XDG_RUNTIME_DIR=str(runtime)))
        for _ in range(100):
            if (runtime / "wayland-0").is_socket():
                break
            time.sleep(.05)
        else:
            raise RuntimeError("Wayland compositor socket unavailable")
    entry = cfg["entry"]
    for candidate in (entry, "/usr/bin/miniapp.real", "/usr/bin/miniapp"):
        binary = root / candidate.lstrip("/")
        if binary.is_file():
            with binary.open("rb") as stream:
                if stream.read(4) == b"\x7fELF":
                    entry = candidate
                    break
    services = [
        (["/usr/sbin/ubusd"], "var/run/ubus/ubus.sock"),
        (["/usr/bin/dbus-daemon", "--system", "--nofork"], "run/dbus/system_bus_socket"),
        (["/usr/bin/dbus-daemon", "--session", "--nofork", "--address=unix:path=/run/user/1000/bus"],
         "run/user/1000/bus"),
        (["/usr/bin/sysconfig-manager"], None),
        ([entry], None),
    ]
    startup = Startup(cfg)
    log_sink = firmware_log(cfg.get("log_port"))

    def forward_host_log(stream):
        # 观察本次宿主的桌面就绪事件，同时保留完整固件输出。
        with stream:
            for line in stream:
                dest = log_sink or sys.stdout.buffer
                dest.write(line)
                dest.flush()
                startup.observe(line)

    for argv, bus in services:
        model_env = ["-E", "LD_PRELOAD=" + ":".join(preload)] if argv == [entry] and preload else []
        if (startup.home_marker or startup.phase_marker) and argv == [entry]:
            child = subprocess.Popen(base + model_env + argv, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            children.append(child)
            log_thread = threading.Thread(target=forward_host_log, args=(child.stdout,), daemon=True)
            log_thread.start()
        else:
            children.append(subprocess.Popen(base + model_env + argv, stdin=subprocess.DEVNULL,
                                             stdout=log_sink, stderr=subprocess.STDOUT if log_sink else None))
        if cfg.get("amr") and bus:
            wait_for_bus(bus)
        else:
            time.sleep(1)
    phase2_event = cfg.get("amr_phase2_event")
    if phase2_event == "startup":
        send_phase2_event()
        phase2_event = None
    prev = (None, None)
    seq = 0
    amr_pending = bool(cfg.get("amr"))
    debug_socket = root / "var/run/miniapp-dbg.socket"
    boot_notify = cfg.get("amr_boot_notify")
    first_stage = root / "tmp/MiniappCreateFinishFlag"
    # 过去先等首页 90 秒，再等调试服务 90 秒。安装只需要调试服务。
    deadline = time.monotonic() + (180 if amr_pending else 90)
    # 首页和 AMR 都先提交像素、再提交序号，避免让宿主等待 Linux 脏页回写。
    frame_fd = os.open("/dev/disk/by-id/virtio-pen-frame", os.O_RDWR | os.O_DSYNC)
    active_until = 0.0
    touching = False
    pending = b""
    with os.fdopen(frame_fd, "r+b", buffering=0) as output:
        while children[-1].poll() is None:
            tick = time.monotonic()
            if not seq and time.monotonic() >= deadline:
                if boot_notify or phase2_event:
                    raise RuntimeError("AMR: 等待固件首阶段 MiniappCreateFinishFlag 超时")
                if amr_pending and debug_socket.is_socket() and not startup.home_ready():
                    raise RuntimeError("AMR: 调试服务已就绪，等待桌面完成启动跳转超时")
                if amr_pending:
                    raise RuntimeError("AMR: 等待 miniapp-dbg.socket 超时")
                raise RuntimeError("no firmware frame in 90 seconds")
            first_stage_ready = (boot_notify or phase2_event) and startup.can_notify(first_stage, tick)
            if phase2_event and first_stage_ready:
                send_phase2_event()
                phase2_event = None
            if boot_notify and first_stage_ready:
                # 模拟 S21mountall 的调用顺序，由固件脚本发 ubus 通知并标记二阶段就绪。
                print(f"AMR: 首阶段就绪，执行 {boot_notify}", flush=True)
                try:
                    notify = subprocess.run(base + ["/bin/sh", boot_notify],
                                            stdin=subprocess.DEVNULL, timeout=20)
                except subprocess.TimeoutExpired as exc:
                    raise RuntimeError(f"AMR: 二阶段通知超时 {boot_notify}") from exc
                if notify.returncode:
                    raise RuntimeError(f"AMR: 二阶段通知失败 rc={notify.returncode} {boot_notify}")
                boot_notify = None
            if amr_pending and not boot_notify and not phase2_event and debug_socket.is_socket() and startup.home_ready():
                if startup.home_marker:
                    print("AMR: 桌面启动跳转完成", flush=True)
                # 启动前只取一次桌面作对照，避免等待调试服务期间反复复制整屏。
                prev = frame_pages()
                start_amr()
                if cfg.get("reuse_key"):
                    from bwrap_reuse import serve
                    serve(cfg["reuse_key"], root / cfg["amr"].lstrip("/"), start_amr)
                amr_pending = False
                deadline = time.monotonic() + 90
                continue
            pages = (b"", b"") if amr_pending else frame_pages()
            changed = [i for i in range(2) if len(pages[i]) == size and pages[i] != prev[i]]
            if changed:
                shown = changed[-1]
                if len(changed)==2:
                    meta = (root/"vfb/vfb0.meta").read_text()
                    shown = int(f"yoffset={h}\n" in meta)
                if seq or len(set(pages[shown][::64])) > 12:
                    seq += 1
                    output.seek(512 + (seq % 2)*size)
                    if output.write(pages[shown]) != size:
                        raise OSError("short frame write")
                    output.seek(0)
                    if output.write(struct.pack("<Q", seq)) != 8:
                        raise OSError("short frame header write")
                    active_until = max(active_until, time.monotonic() + .2)
                prev = pages
            # 交互时从采样开始计时。静止后回到原来的 50 ms，输入随时唤醒。
            interval = .016 if tick < active_until else .05
            if select.select([sys.stdin], [], [], max(.001, tick + interval - time.monotonic()))[0]:
                # 一次 read 可能带来移动和松手。不要把松手留在 Python
                # 的行缓冲里等待下一次串口可读。
                chunk = os.read(sys.stdin.fileno(), 4096)
                if not chunk:
                    break
                *commands, pending = (pending + chunk).split(b"\n")
                if len(pending) > 128:
                    raise ValueError("invalid input command")
                for command in commands:
                    fields = command.split()
                    if fields == [b"quit"]:
                        break
                    if len(fields) != 4 or fields[0] != b"touch":
                        continue
                    active_until = time.monotonic() + 1.0
                    x, y, down = map(int, fields[1:])
                    if weston_input is not None:
                        weston_input.send(struct.pack("=iii", x, y, down))
                        continue
                    events = [(3, 0, x), (3, 1, y)]
                    if bool(down) != touching:
                        events.append((1, 330, down))
                        touching = bool(down)
                    events.append((0, 0, 0))
                    fd = fds[0] if touch_fd is None else touch_fd
                    fmt = "<IIHHi" if touch_fd is None else "<qqHHi"
                    os.write(fd, b"".join(struct.pack(fmt, 0, 0, *ev) for ev in events))
                else:
                    continue
                break
        if children[-1].poll() is not None:
            raise SystemExit(f"firmware exited: {children[-1].returncode}")
finally:
    for child in reversed(children):
        if child.poll() is None:
            child.terminate()
    if weston_input is not None:
        weston_input.close()
    if log_thread is not None:
        log_thread.join(timeout=2)
    if log_sink is not None:
        log_sink.close()
