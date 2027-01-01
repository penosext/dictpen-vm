"""Portable x86-64 Linux host for optional Linux-user firmware runtimes."""
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request


CONSOLE_ENV = "DICTPEN_BWRAP_CONSOLE_PIPE"
REUSE_PREFIX = "BWRAP_REUSE "
FRAME_PREFIX = "BWRAP_FRAME "
REUSE_OK = "已启动 appid="


def reuse_succeeded(message):
    return bool(re.fullmatch(re.escape(REUSE_OK) + "[0-9]+", message))


class ConsoleInput:
    """控制台只通过管道发送触摸和退出。管道关闭也结束本次会话。"""

    def __init__(self):
        self.open_amr = None
        self.closed = threading.Event()
        self.channel = None
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            with os.fdopen(os.dup(sys.stdin.fileno()), "rb") as commands:
                for line in commands:
                    line = line.strip()
                    if line == b"quit":
                        break
                    if self.open_amr and line.startswith(b"open "):
                        self.open_amr(json.loads(line[5:]))
                        continue
                    channel = self.channel
                    if channel and re.fullmatch(rb"touch [0-9]{1,5} [0-9]{1,5} [01]", line):
                        channel.sendall(line + b"\n")
        except OSError:
            pass
        finally:
            self.closed.set()


def prepare_image(cache, console=None):
    image = cache / "debian.qcow2"
    if image.is_file():
        return image
    url = "https://cloud.debian.org/images/cloud/bookworm/latest/"
    filename = "debian-12-nocloud-amd64.qcow2"
    with urllib.request.urlopen(url + "SHA512SUMS", timeout=60) as response:
        sums = dict((name.lstrip("*"), digest) for digest, name in
                    (line.split() for line in response.read().decode().splitlines() if line.strip()))
    print("正在下载并校验 bwrap 的 Debian 运行环境…", flush=True)
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as file:
        tmp = Path(file.name)
    try:
        with urllib.request.urlopen(url + filename, timeout=120) as response, tmp.open("wb") as out:
            while chunk := response.read(1024 * 1024):
                if console and console.closed.is_set():
                    return None
                out.write(chunk)
        with tmp.open("rb") as stream:
            if hashlib.file_digest(stream, "sha512").hexdigest() != sums[filename]:
                raise ValueError("Debian 镜像 SHA512 校验失败")
        tmp.replace(image)
    finally:
        tmp.unlink(missing_ok=True)
    return image


def serial_console(channel, log, direct=False):
    buf = b""
    logged_in = False
    launched = False
    while True:
        try:
            chunk = channel.recv(8192)
        except ConnectionResetError:
            return
        if not chunk:
            return
        log.write(chunk)
        if direct:
            continue
        buf = (buf + chunk)[-8192:]
        if not logged_in and b"login:" in buf:
            channel.sendall(b"root\n")
            logged_in = True
            buf = b""
        if not launched and b":~#" in buf:
            channel.sendall(b"mkdir -p /tmp/dictpen-launch && cd /tmp/dictpen-launch && "
                             b"tar xf /dev/disk/by-id/virtio-pen-code && bash boot.sh; poweroff\n")
            launched = True
            buf = b""


def direct_boot_args(directory, temp):
    # 在原 Debian initramfs 后追加一个 newc 归档，保留同版本的驱动和工具。
    kernels = list(directory.glob("vmlinuz-*"))
    if len(kernels) != 1:
        raise ValueError("直启目录须包含一份 Debian amd64 vmlinuz-*")
    kernel, = kernels
    initrd = directory / kernel.name.replace("vmlinuz-", "initrd.img-", 1)
    if not kernel.name.endswith("-amd64") or not initrd.is_file():
        raise ValueError("直启需要配套的 Debian amd64 内核及 initrd.img-*")
    init = (Path(__file__).with_name("bwrap") / "direct-init.sh").read_bytes().replace(b"\r\n", b"\n")
    output = temp / "direct.initrd"
    with initrd.open("rb") as src, output.open("wb") as f:
        shutil.copyfileobj(src, f, length=512 * 1024)
        f.write(b"\0" * (-f.tell() % 4))
        for inode, (name, payload, mode) in enumerate(
                [(b"direct-init", init, 0o100755), (b"TRAILER!!!", b"", 0)], 1):
            fields = (inode, mode, 0, 0, 1, 0, len(payload), 0, 0, 0, 0, len(name)+1, 0)
            header = b"070701" + "".join(f"{value:08x}" for value in fields).encode() + name + b"\0"
            f.write(header + b"\0" * (-len(header) % 4))
            f.write(payload + b"\0" * (-len(payload) % 4))
    return ["-kernel", str(kernel), "-initrd", str(output), "-append",
            "console=ttyS0,115200 rdinit=/direct-init"]


def panel_devices(cfg, amr, direct_init):
    """首页和小程序独立选择电池与触摸适配，保留精简直启的电池默认值。"""
    if amr:
        return {"battery": bool(direct_init or cfg.get("amr_battery")),
                "touch_fifo": cfg.get("amr_touch_fifo", False)}
    return {"battery": cfg.get("home_battery", False),
            "touch_fifo": cfg.get("home_touch_fifo", False)}


def frame_update(stream, size, previous=0):
    """Read one published frame, skipping unchanged, incomplete and torn frames."""
    stream.seek(0)
    header = stream.read(8)
    if len(header) != 8:
        return None
    sequence, = struct.unpack("<Q", header)
    if not sequence or sequence == previous:
        return None
    stream.seek(512 + (sequence % 2) * size)
    data = stream.read(size)
    stream.seek(0)
    if len(data) == size and stream.read(8) == header:
        return sequence, data
    return None


def frame_read(stream, size):
    update = frame_update(stream, size)
    return update[1] if update else None


class FramePoll:
    """Use the same interaction and idle cadence in the Qt and Tk viewers."""

    ACTIVE_MS = 16
    IDLE_MS = 80

    def __init__(self, size):
        self.size = size
        self.sequence = 0
        self.active_until = 0.0

    def interact(self):
        self.active_until = time.monotonic() + 1.0

    def interval_ms(self):
        return self.ACTIVE_MS if time.monotonic() < self.active_until else self.IDLE_MS

    def read(self, stream):
        update = frame_update(stream, self.size, self.sequence)
        if update is None:
            return None
        self.sequence, data = update
        self.active_until = max(self.active_until, time.monotonic() + .2)
        return data


def firmware_log_args(path):
    """Keep verbose firmware output off the serial console used for input."""
    escaped = str(path).replace(",", ",,")
    return ["-device", "virtio-serial-pci,id=fwbus",
            "-chardev", "file,id=fwsink,path=" + escaped,
            "-device", "virtserialport,chardev=fwsink,name=dictpen.log,bus=fwbus.0"]


def amr_failure_detail(logpath):
    # Debian 的关机日志排在固件异常后面，优先显示客机报错的位置。
    with logpath.open("rb") as source:
        source.seek(max(0, logpath.stat().st_size - 262144))
        lines = source.read().decode(errors="replace").splitlines()
    for index in range(len(lines) - 1, -1, -1):
        if re.match(r"(?:[\w.]+(?:Error|Exception):|firmware exited:)", lines[index]):
            detail = "\n".join(lines[max(0, index-10):index+1])
            if lines[index].strip() == "firmware exited: 139":
                detail += ("\nAMR: bwrap 内的固件进程异常退出（139）。"
                           "请先用整机正常启动到首页，再从「小程序开发」创建开发快照并运行 AMR。")
            return detail
    messages = [line for line in lines if "AMR:" in line]
    return "\n".join((messages or lines)[-10:])


def view(proc, stream, pack, channel):
    import tkinter as tk
    from PIL import Image, ImageTk
    w, h = pack.xres, pack.yres
    window = tk.Tk()
    window.title(f"{pack.name} · bwrap")
    label = tk.Label(window, borderwidth=0)
    label.pack()
    poll = FramePoll(w*h*4)
    timer = None

    def refresh():
        nonlocal timer
        if proc.poll() is not None:
            window.destroy()
            return
        data = poll.read(stream)
        if data:
            picture = Image.frombytes("RGB", (w,h), data, "raw", "RGBX" if pack.swap_rb else "BGRX")
            label.photo = ImageTk.PhotoImage(picture)
            label.configure(image=label.photo)
        timer = window.after(poll.interval_ms(), refresh)

    def touch(event, down):
        nonlocal timer
        x = max(0, min(w-1, event.x))
        y = max(0, min(h-1, event.y))
        channel.sendall(f"touch {x} {y} {down}\n".encode())
        if poll.interval_ms() == poll.IDLE_MS:
            window.after_cancel(timer)
            timer = window.after(poll.ACTIVE_MS, refresh)
        poll.interact()
    moved_at = 0.0

    def drag(event):
        nonlocal moved_at
        now = time.monotonic()
        if now - moved_at >= .016:
            moved_at = now
            touch(event, 1)

    label.bind("<ButtonPress-1>", lambda e: touch(e, 1))
    label.bind("<B1-Motion>", drag)
    label.bind("<ButtonRelease-1>", lambda e: touch(e, 0))
    refresh()
    window.mainloop()


class ApplianceBusy(RuntimeError):
    pass


@contextmanager
def appliance_lock(cache):
    # 各机型共用可写辅助盘，等 QEMU 完整退出后才释放系统锁。
    with (cache / "host.lock").open("a+b") as guard:
        guard.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ApplianceBusy("bwrap 辅助盘正在使用，请等待当前会话退出") from exc
        yield


DIRECT_INIT_PACKS = ("s6pro", "a6pro", "a7pro", "a7p", "p5", "x3s342", "x5pro", "x6pro", "x7", "s7pro")


def launch(dp, pack, headless, amr=None, reuse=False, direct_init=None, dev_session=False, watch_amr=False):
    if watch_amr:
        dev_session = True
    if dev_session and direct_init:
        raise ValueError("--dev-session 自动选择内核，请省略 --direct-init")
    if dev_session:
        reuse = True
    if (direct_init or dev_session) and (pack.name not in DIRECT_INIT_PACKS or not amr):
        raise ValueError("精简直启目前仅支持 S6 Pro、A6 Pro、A7 Pro、A7P、P5、X3S342、X5 Pro、X6 Pro、X7、S7 Pro 的内置 AMR 会话")
    if reuse and amr is None:
        raise ValueError("--reuse 需要 --amr FILE")
    if amr is not None:
        amr = Path(amr).expanduser().resolve()
        if not amr.is_file() or amr.suffix.lower() != ".amr":
            raise ValueError("--amr 需要一个存在的 .amr 文件")
    cfg = pack.data.get("bwrap", {})
    if not cfg.get("entry"):
        raise ValueError(f"{pack.name} 未声明 bwrap 启动适配")
    state = Path(dp.state_img_for(pack.name))
    if not Path(pack.rootfs).is_file() or not state.is_file():
        raise ValueError("需要该机型的固件镜像与已完成整机首启的状态盘")
    if dp.vm_running() and dp.current_pack_name() == pack.name:
        raise ValueError("请先关闭正在写入该机型状态盘的整机")
    qemu = dp._find_exe("DICTPEN_QEMU_X86", ["tools/msys2/ucrt64/bin/qemu-system-x86_64.exe"],
                        ["qemu-system-x86_64"])
    if not qemu or not dp.QEMU_IMG:
        raise ValueError("需要 qemu-system-x86_64 和 qemu-img")
    cache = Path(dp.VM) / "bwrap"
    cache.mkdir(exist_ok=True)
    console = ConsoleInput() if os.environ.get(CONSOLE_ENV) == "1" and not headless else None
    record = cache / "reuse.json"
    with ExitStack() as stack:
        try:
            stack.enter_context(appliance_lock(cache))
        except ApplianceBusy:
            if watch_amr:
                raise ValueError("已有会话正在运行。去掉 --watch-amr 可复用会话并加载一次") from None
            if not reuse or not record.is_file():
                raise
            from bwrap_reuse import submit
            appid = submit(record, pack.name, amr)
            print(f"已复用 {pack.name} 会话，appid={appid}", flush=True)
            return 0
        record.unlink(missing_ok=True)
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=cache)))
        direct_args = direct_boot_args(Path(direct_init).resolve(), temp) if direct_init else []
        image = prepare_image(cache, console)
        if console and console.closed.is_set():
            return 0
        system = cache / "host.qcow2"
        if not system.exists():
            candidate = temp / "host.qcow2"
            subprocess.run([dp.QEMU_IMG, "create", "-f","qcow2","-F","qcow2","-b",str(image),str(candidate)], check=True)
            try:
                os.link(candidate,system)
            except FileExistsError:
                pass
        if cfg.get("compositor_archives"):
            info = subprocess.check_output([dp.QEMU_IMG, "info", "--output=json", str(system)])
            if json.loads(info)["virtual-size"] < 8 * 1024**3:
                subprocess.run([dp.QEMU_IMG, "resize", str(system), "8G"], check=True)
        boot = None
        if dev_session:
            from bwrap_dev import DevBoot
            boot = DevBoot(temp, system, image, pack.name)
            direct_init = boot.prepare()
            if direct_init:
                print("开发会话使用已校验的 Debian 内核直启", flush=True)
                direct_args = direct_boot_args(direct_init, temp)
            else:
                print("开发会话正在常规启动并准备直启文件，首次可能需下载依赖", flush=True)
        mounts = {src: pack.adapt["replace"][src] for src in cfg.get("files", [])}
        mounts.update(cfg.get("bind", {}))
        config = temp / "config.json"
        settings = {
            "entry": cfg["entry"], "width": pack.xres, "height": pack.yres,
            "arch": cfg.get("arch", "arm"), "display": cfg.get("display", "fbdev"),
            "exec_helpers": cfg.get("exec_helpers", False),
            "board_model": cfg.get("board_model"), "pcba_version": cfg.get("pcba_version"), "env": cfg.get("env", {}),
            "legacy_weston": bool(cfg.get("compositor_archives")),
            "touch_paths": cfg.get("touch_paths", []), "preload": cfg.get("preload", []),
            "mounts": list(mounts.values()),
        }
        settings.update(panel_devices(cfg, amr, direct_init))
        if amr:
            settings.update(amr="/vfb/app.amr", miniapp_cli=cfg.get("miniapp_cli", "/usr/bin/miniapp_cli"))
            if dev_session and cfg.get("dev_phase2_ready_log"):
                settings["amr_phase2_ready_log"] = cfg["dev_phase2_ready_log"]
            if cfg.get("amr_log_port") or settings.get("amr_phase2_ready_log"):
                settings["log_port"] = "dictpen.log"
            if cfg.get("amr_key_profile"):
                settings["key_profile"] = cfg["amr_key_profile"]
                settings["board_model"] = cfg["amr_board_model"]
            if cfg.get("amr_fb_touch_path"):
                settings["amr_fb_touch_path"] = cfg["amr_fb_touch_path"]
            if cfg.get("amr_phase2_event"):
                settings["amr_phase2_event"] = cfg["amr_phase2_event"]
            if cfg.get("amr_preload"):
                settings["preload"] = cfg["amr_preload"] + settings["preload"]
            if cfg.get("amr_boot_notify"):
                settings["amr_boot_notify"] = cfg["amr_boot_notify"]
            if cfg.get("amr_home_ready_log"):
                settings["amr_home_ready_log"] = cfg["amr_home_ready_log"]
            if direct_init and cfg.get("direct_amr_home_ready_log"):
                settings["amr_home_ready_log"] = cfg["direct_amr_home_ready_log"]
            if cfg.get("amr_weston_touch"):
                settings["amr_weston_touch"] = True
            if cfg.get("amr_env"):
                settings["env"] = {**settings["env"], **cfg["amr_env"]}
        network = "user,id=net"
        if reuse:
            if direct_init:
                # 直启只需回环转发，保持客机与外网隔离。
                network += ",restrict=on"
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            key = secrets.token_hex(32)
            settings["reuse_key"] = key
            network += f",hostfwd=tcp:127.0.0.1:{port}-:18423"
        config.write_text(json.dumps(settings))
        code = temp / "code.tar"
        with tarfile.open(code, "w") as archive:
            archive.add(config, arcname=config.name)
            if reuse:
                archive.add(Path(__file__).with_name("bwrap_reuse.py"), arcname="bwrap_reuse.py")
            if amr:
                if watch_amr:
                    from amr_watch import BuildWatch
                    watcher = BuildWatch(amr)
                    with watcher.payload(initial=True) as payload:
                        info = tarfile.TarInfo("app.amr")
                        info.size = os.fstat(payload.fileno()).st_size
                        archive.addfile(info, payload)
                else:
                    archive.add(amr, arcname="app.amr")
            if cfg.get("armhf_preload_source"):
                archive.add(Path(pack.dir) / cfg["armhf_preload_source"], arcname="armhf-preload.c")
            override = pack.adapt.get("cfg_overlay")
            if override:
                archive.add(Path(pack.dir) / override, arcname="cfg.overrides")
            for rel in cfg.get("compositor_archives", []):
                archive.add(Path(pack.dir) / rel, arcname=Path(rel).name)
            for i, src in enumerate(mounts):
                source = Path(pack.dir) / src
                if source.suffix == ".sh":
                    script = temp / f"script-{i}"
                    script.write_bytes(source.read_bytes().replace(b"\r\n", b"\n"))
                    info = archive.gettarinfo(str(script), arcname=f"model/{i}")
                    info.mode = 0o755
                    with script.open("rb") as stream:
                        archive.addfile(info, stream)
                else:
                    archive.add(source, arcname=f"model/{i}")
            sources = ["boot.sh", "guest.py", "boot_state.py", "fbdev.py", "vfb.c", "kms.c", "touch_fifo.h"]
            if settings.get("amr_weston_touch"):
                sources.append("weston_touch.c")
            for src in sources:
                path = Path(__file__).with_name("bwrap") / src
                # Git for Windows may check text files out with CRLF.
                dest = temp / src
                dest.write_bytes(path.read_bytes().replace(b"\r\n",b"\n"))
                archive.add(dest,arcname=src)
        frame = temp / "frame.raw"
        with frame.open("wb") as f:
            # virtio-blk 的容量按整扇区计。末槽也要能放下完整一帧。
            f.truncate(512 + (pack.xres*pack.yres*8 + 511) // 512 * 512)
        cmd = [qemu,"-machine","q35","-accel", "whpx" if os.name=="nt" else "kvm",
               "-accel","tcg","-m","1100","-smp","2","-display","none","-monitor","none",
               "-netdev",network,"-device","virtio-net-pci,netdev=net"]
        cmd += direct_args
        disks = [
            # 缓存命中后，Debian 的临时写入随客机丢弃。异常退出也不影响其他机型。
            ("host",system,"qcow2",",snapshot=on" if boot and direct_init else ""),
            ("rom",pack.rootfs,"raw",",readonly=on"),
            ("state",state,"raw",",readonly=on"),("code",code,"raw",",readonly=on"),
            # 只有临时双缓冲帧盘不需要断电持久化。客机仍逐次同步提交像素和序号，
            # 宿主从文件缓存读取。系统盘、状态盘和固件盘的缓存策略不变。
            ("frame",frame,"raw",",cache=unsafe")]
        if boot and boot.export:
            disks.append(("boot", boot.export, "raw", ""))
        if cfg.get("resource_mount"):
            resource, = pack.extra_images
            disks.append(("resource", resource, "raw", ",readonly=on"))
        for tag, path, fmt, mode in disks:
            escaped = str(path).replace(",",",,")
            cmd += ["-drive",f"file={escaped},format={fmt},if=none,id={tag}{mode}",
                    "-device",f"virtio-blk-pci,drive={tag},serial=pen-{tag}"]
        logpath = cache / f"{pack.name}-{time.time_ns()}.log"
        if settings.get("log_port"):
            log_file = logpath.with_suffix(".firmware.log")
            cmd += firmware_log_args(log_file)
            print(f"独立固件日志 {log_file}", flush=True)
        print(f"正在启动 {pack.name} bwrap；日志 {logpath}", flush=True)
        if console and console.closed.is_set():
            return 0
        with logpath.open("wb",buffering=0) as log, frame.open("rb",buffering=0) as frames:
            with socket.socket() as listener:
                listener.bind(("127.0.0.1",0))
                listener.listen(1)
                listener.settimeout(1)
                cmd += ["-serial", f"tcp:127.0.0.1:{listener.getsockname()[1]}"]
                # Windows 的 Ctrl+C 由启动器处理，让客机先收到 quit 并关机。
                options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
                proc = subprocess.Popen(cmd, stdout=log, stderr=log, **options)
                try:
                    if os.name == "nt":
                        import qemu_cpu
                        if qemu_cpu.prefer_interactive(proc, developer=dev_session):
                            print("已为本次 QEMU 请求交互式调度", flush=True)
                    for _ in range(30):
                        try:
                            channel,_ = listener.accept()
                            channel.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                            break
                        except socket.timeout:
                            if console and console.closed.is_set():
                                if proc.poll() is None:
                                    proc.terminate()
                                proc.wait()
                                return 0
                            if proc.poll() is not None:
                                raise RuntimeError(f"QEMU 启动失败，详见 {logpath}")
                    else:
                        raise RuntimeError("QEMU 串口连接超时")
                except BaseException:
                    if proc.poll() is None:
                        proc.terminate()
                    proc.wait()
                    raise
            reader = threading.Thread(target=serial_console,args=(channel, log, True) if direct_init else (channel, log), daemon=True)
            reader.start()
            try:
                end = time.monotonic()+900
                while not frame_read(frames,pack.xres*pack.yres*4):
                    if console and console.closed.is_set():
                        return 0
                    if proc.poll() is not None or time.monotonic()>end:
                        if amr:
                            reader.join(timeout=1)
                            print(amr_failure_detail(logpath), flush=True)
                        raise RuntimeError(f"未取得固件画面，详见 {logpath}")
                    time.sleep(.15)
                print("bwrap 固件已出画",flush=True)
                if reuse:
                    pending = temp / "reuse.json"
                    pending.write_text(json.dumps(dict(pack=pack.name, port=port, key=key)), encoding="utf8")
                    pending.chmod(0o600)
                    pending.replace(record)
                    stack.callback(record.unlink, missing_ok=True)
                    if console:
                        def open_amr(path):
                            from bwrap_reuse import submit
                            try:
                                appid = submit(record, pack.name, Path(path))
                                result = REUSE_OK + appid
                            except (OSError, RuntimeError, ValueError) as exc:
                                # 固件诊断可能有多行。保持控制台每次请求只有一行回执。
                                result = "加载失败，" + " ".join(str(exc).splitlines())
                            print(REUSE_PREFIX + result, flush=True)
                        console.open_amr = lambda path: threading.Thread(
                            target=open_amr, args=(path,), daemon=True).start()
                    if watch_amr:
                        from bwrap_reuse import submit_to_session
                        stack.enter_context(watcher.running(lambda src: submit_to_session(port, key, src)))
                        print("AMR: 正在监视当前构建文件", flush=True)
                    print("同机型 AMR 会话已就绪", flush=True)
                if console:
                    console.channel = channel
                    print(FRAME_PREFIX + temp.name, flush=True)
                    while proc.poll() is None and not console.closed.wait(.1):
                        pass
                elif headless:
                    while proc.poll() is None:
                        time.sleep(.2)
                else:
                    view(proc,frames,pack,channel)
            except KeyboardInterrupt:
                print("正在关闭 bwrap 会话", flush=True)
            finally:
                if console:
                    console.channel = None
                if proc.poll() is None:
                    try:
                        channel.sendall(b"quit\n")
                        proc.wait(timeout=20)
                    except (OSError,subprocess.TimeoutExpired):
                        proc.terminate()
                        proc.wait()
                reader.join(timeout=3)
                channel.close()
            if amr:
                frames.seek(8)
                if frames.read(1) == b"F":
                    print(amr_failure_detail(logpath), flush=True)
                    raise RuntimeError(f"小程序会话异常退出，详见 {logpath}")
            if boot and proc.returncode == 0:
                try:
                    boot.finish()
                    if boot.export:
                        print("直启文件已就绪，下次同机型开发会话将自动使用", flush=True)
                except (OSError, ValueError) as exc:
                    print(f"未能缓存直启文件，下次开发会话将尝试常规启动。{exc}", flush=True)
    return 0
