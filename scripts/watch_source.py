"""监视本地 MiniApp 工程，通过本机 SDK 在私有副本编译，交给 dpctl --watch-amr-atomic。"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

HERE = Path(__file__).resolve().parent


def snapshot(source):
    """编辑器保存时，枚举和读取之间可能发生改名。短暂冲突时重读完整清单。"""
    for attempt in range(3):
        try:
            return scan(source)
        except (FileNotFoundError, NotADirectoryError, PermissionError, ValueError):
            if attempt == 2:
                raise
            time.sleep(.015)


def scan(source):
    """项目中不跟随链接，也不把输出再作为输入。"""
    found = {}

    def collect(path):
        info = path.lstat()
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError(f"输入不能是链接，{path.name}")
        if stat.S_ISDIR(info.st_mode):
            for child in path.iterdir():
                collect(child)
        elif stat.S_ISREG(info.st_mode):
            found[path.relative_to(source)] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        else:
            raise ValueError(f"不支持的文件类型，{path.name}")

    for item in ("package.json", "src", "assets", "libs", "jsworkers"):
        path = source / item
        if item in ("package.json", "src") or os.path.lexists(path):
            collect(path)
    if not all(Path(name) in found for name in ("package.json", "src/app.js", "src/app.json")):
        raise ValueError("需要 package.json、src/app.js 和 src/app.json")
    return found


def output_id(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("只接受普通 AMR 文件")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def manifest(folder):
    pkg = json.loads((folder / "package.json").read_bytes())
    if (not isinstance(pkg, dict) or not isinstance(pkg.get("appid"), str)
            or not re.fullmatch("[0-9]{1,32}", pkg["appid"])
            or not isinstance(pkg.get("version"), str)
            or not re.fullmatch("[a-zA-Z0-9_.+-]{1,80}", pkg["version"])):
        raise ValueError("需要数字字符串 appid 和有效版本号")
    return pkg


def check_result(archive, package):
    with zipfile.ZipFile(archive) as amr:
        names = amr.namelist()
        if (len(names) != len(set(names)) or "manifest.json" not in names
                or "app.js" not in names or not amr.getinfo("app.js").file_size
                or amr.testzip() is not None):
            raise ValueError("SDK 给出的包不完整")
        value = json.loads(amr.read("manifest.json"))
        if not isinstance(value, dict) or any(value.get(k) != package[k] for k in ("appid", "version")):
            raise ValueError("应用号或版本与本次工程不一致")


class Worker:
    def __init__(self, base, sdk, scheduler=None):
        self.proc = subprocess.Popen(
            ["node", str(HERE / "miniapp_build.cjs"), str(sdk)], cwd=base, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.scheduling = ""
        if scheduler is not None:
            active = scheduler.prefer_interactive(self.proc, developer=True)
            self.scheduling = "，Node 交互调度已启用" if active else "，Node 保留系统调度"
        self.status = queue.SimpleQueue()
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()
        self.count = 0

    def read(self):
        last = b""
        try:
            for line in self.proc.stdout:
                line = line.strip()
                if line.startswith(b"@@VM_COMPILED "):
                    self.status.put(line)
                elif line:
                    last = line[-300:]
        finally:
            self.status.put(last)

    def build(self, root, stopped):
        key = root.name.encode("ascii")
        self.proc.stdin.write(key + b"\n")
        self.proc.stdin.flush()
        self.count += 1
        deadline = time.monotonic() + 120
        while not stopped.is_set():
            try:
                reply = self.status.get(timeout=.15)
                break
            except queue.Empty:
                if time.monotonic() >= deadline:
                    raise ValueError("SDK 构建超时") from None
        else:
            raise InterruptedError("已停止构建")
        if reply != b"@@VM_COMPILED " + key:
            raise ValueError("SDK 构建失败，" + reply.decode("utf-8", "replace"))

    def close(self):
        with contextlib.suppress(OSError):
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.reader.join(timeout=2)
        self.proc.stdout.close()


def stage(source, root, inputs):
    """复制时仍须是同一文件。源文件已换代时让下一轮收集最新输入。"""
    for rel, expected in inputs.items():
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        src = source / rel
        for attempt in range(3):
            try:
                if output_id(src) != expected:
                    return False
                with src.open("rb") as fp:
                    stat_in = os.fstat(fp.fileno())
                    if (stat_in.st_dev, stat_in.st_ino, stat_in.st_size, stat_in.st_mtime_ns) != expected:
                        return False
                    with dst.open("wb") as target:
                        shutil.copyfileobj(fp, target)
                break
            except (FileNotFoundError, PermissionError, NotADirectoryError):
                if snapshot(source) != inputs:
                    return False
                if attempt == 2:
                    raise
                time.sleep(.015)
    return snapshot(source) == inputs


def publish(source, output, expected, inputs, archive, *, wait=time.sleep):
    """返回实际发布的文件标识。冲突时不把别人的文件当作自己的下一版。"""
    check_result(archive, manifest(archive.parent))
    if snapshot(source) != inputs:
        return None
    with tempfile.NamedTemporaryFile(dir=output.parent, prefix=".amr-", suffix=".tmp", delete=False) as fp:
        tmp = Path(fp.name)
    try:
        shutil.copyfile(archive, tmp)
        outgoing = output_id(tmp)
        # Windows 的监视器可能仍持有上版文件。只重试同一份临时包的本地替换。
        delays = (0, .004, .012, .036, .108)
        for attempt, delay in enumerate(delays):
            if wait(delay) or snapshot(source) != inputs:
                return None
            if output_id(output) != expected:
                raise SystemExit("输出已由其他程序更新，停止监视以保留它")
            try:
                if expected is not None:
                    os.replace(tmp, output)
                elif os.name == "nt":
                    os.rename(tmp, output)
                else:
                    os.link(tmp, output)
            except PermissionError:
                if attempt == len(delays) - 1:
                    raise
                continue
            if output_id(output) != outgoing:
                raise SystemExit("输出在发布后被其他程序替换，已停止监视")
            return outgoing
    finally:
        tmp.unlink(missing_ok=True)


class Changes:
    """文件通知只唤醒检查。无通知、目录移动或通知丢失时定期重读。"""
    def __init__(self, source, polling=False):
        self.handle = None
        if polling or os.name != "nt":
            return
        import ctypes as ct
        from ctypes import wintypes as win
        try:
            api = ct.WinDLL("kernel32", use_last_error=True)
            begin = api.FindFirstChangeNotificationW
            begin.argtypes = (win.LPCWSTR, win.BOOL, win.DWORD)
            begin.restype = win.HANDLE
            self.wait_fn = api.WaitForSingleObject
            self.wait_fn.argtypes = (win.HANDLE, win.DWORD)
            self.wait_fn.restype = win.DWORD
            self.next_fn = api.FindNextChangeNotification
            self.close_fn = api.FindCloseChangeNotification
            for func in (self.next_fn, self.close_fn):
                func.argtypes = (win.HANDLE,)
                func.restype = win.BOOL
            # 名称、子目录、文件长度和最后写入时间。
            handle = begin(str(source), True, 0x01 | 0x02 | 0x08 | 0x10)
            if handle and handle != win.HANDLE(-1).value:
                self.handle = handle
        except (AttributeError, OSError):
            pass

    def close(self):
        if self.handle:
            self.close_fn(self.handle)
            self.handle = None

    def wait(self, stopped):
        if not self.handle:
            stopped.wait(.06)
            return
        status = self.wait_fn(self.handle, 450)
        if status == 258:  # WAIT_TIMEOUT
            return
        if status != 0 or not self.next_fn(self.handle):
            self.close()
            return
        # 在编辑器连续改写多个文件时合并通知，也限制无关改动的扫描频率。
        stopped.wait(.008)


def follow(source, output, sdk, base, stopped, *, poll=False, scheduler=None, first=None):
    changes = Changes(source, polling=poll)
    current = None
    expected = None
    worker = None
    problem = ""
    try:
        while not stopped.is_set():
            try:
                inputs = snapshot(source)
                if current == inputs:
                    changes.wait(stopped)
                    continue
                if stopped.wait(.05 if not changes.handle else .025):
                    return
                if snapshot(source) != inputs:
                    continue
                current = inputs
                started = time.perf_counter()
                with tempfile.TemporaryDirectory(dir=base, prefix="edit-") as sub:
                    root = Path(sub)
                    if not stage(source, root, inputs):
                        current = None
                        continue
                    package = manifest(root)
                    if worker is None:
                        worker = Worker(base, sdk, scheduler)
                    try:
                        worker.build(root, stopped)
                    except BaseException:
                        worker.close()
                        worker = None
                        raise
                    sent = publish(source, output, expected, inputs, root / "result.amr", wait=stopped.wait)
                    if sent is None:
                        current = None
                        continue
                    expected = sent
                    if first is not None and not first.done():
                        first.set_result(True)
                    problem = ""
                    ms = (time.perf_counter() - started) * 1000
                    print(f"已发布 {package['appid']}，本轮构建及校验 {ms:.1f} ms{worker.scheduling}，{output}", flush=True)
                if worker.count >= 64:
                    worker.close()
                    worker = None
            except (ValueError, OSError, RuntimeError, zipfile.BadZipFile) as exc:
                if stopped.is_set():
                    return
                if first is not None and not first.done():
                    raise
                if str(exc) != problem:
                    problem = str(exc)
                    print(f"本轮未发布，{problem}。修正工程后保存以继续。", file=sys.stderr, flush=True)
                time.sleep(.15)
    finally:
        changes.close()
        if worker is not None:
            worker.close()


def validate_inputs(project, sdk):
    source, sdk = Path(project).expanduser().resolve(), Path(sdk).expanduser().resolve()
    if not source.is_dir():
        raise ValueError("请选择包含 package.json 和 src 的小程序工程目录")
    if not shutil.which("node"):
        raise ValueError("源码编译需要 Node.js，请先将 node 加入 PATH")
    try:
        pkg = json.loads((sdk / "package.json").read_bytes())
    except (OSError, ValueError) as exc:
        raise ValueError("请选择 aiot-vue-cli 包目录，里面应有 package.json") from exc
    if not isinstance(pkg, dict) or (pkg.get("name"), pkg.get("version")) != ("aiot-vue-cli", "1.0.32"):
        raise ValueError("此工具使用 aiot-vue-cli 1.0.32 的内部构建接口")
    return source, sdk


def stop_on_eof(stopped):
    """只供父进程通过管道控制。关掉写端时停止编译和监视，整机独立运行。"""
    try:
        while os.read(sys.stdin.fileno(), 100):
            pass
    except (OSError, ValueError, AttributeError):
        pass
    finally:
        stopped.set()


def run_session(args, start, *, interactive=False):
    """串起首次编译和整机启动。失败时清理本次临时工程，不向已有 VM 投递。"""
    from concurrent.futures import Future
    from copy import copy

    stopped = threading.Event()
    if args.until_eof:
        threading.Thread(target=stop_on_eof, args=(stopped,), daemon=True).start()
    if not args.project:
        return start(args, stopped)
    source, sdk = validate_inputs(args.project, args.sdk)
    scheduler = None
    if interactive and os.name == "nt":
        import qemu_cpu as scheduler

    with tempfile.TemporaryDirectory(prefix="dp-project-") as temp:
        base = Path(temp).resolve()
        output = base / "current.amr"
        first = Future()
        failures = []

        def compile_project():
            try:
                follow(source, output, sdk, base, stopped, scheduler=scheduler, first=first)
            except (Exception, SystemExit) as exc:
                if not stopped.is_set():
                    failures.append(str(exc))
            finally:
                stopped.set()
                if not first.done():
                    first.set_result(False)

        worker = threading.Thread(target=compile_project, name="miniapp-build")
        worker.start()
        rc = 0
        try:
            if first.result() and not stopped.is_set():
                launch = copy(args)
                launch.amr = str(output)
                launch.watch_amr_atomic = True
                rc = start(launch, stopped)
        finally:
            stopped.set()
            worker.join()
        if failures:
            raise RuntimeError(f"工程监视已停止，{failures[0]}")
        return rc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="可信任的源工程目录")
    parser.add_argument("target", type=Path, help="新的 .amr 路径，第一次发布前应不存在")
    parser.add_argument("sdk", type=Path, help="本机 aiot-vue-cli 1.0.32 目录")
    parser.add_argument("--until-eof", action="store_true", help="由父进程管理，标准输入关闭后退出")
    parser.add_argument("--poll", action="store_true", help="关闭 Windows 文件通知，定时检查工程")
    parser.add_argument("--interactive", action="store_true",
                        help="Windows 接电时，给本次监视进程及其新建的 Node 请求交互式调度")
    args = parser.parse_args()
    try:
        source, sdk = validate_inputs(args.project, args.sdk)
        output = args.target.parent.resolve(strict=True) / args.target.name
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if (output.suffix.lower() != ".amr" or os.path.lexists(output) or
            any(output.is_relative_to(p) for p in (source, sdk, HERE))):
        parser.error("请在脚本、工程和 SDK 目录之外指定一个尚不存在的 .amr 文件")
    stopped = threading.Event()
    if args.until_eof:
        threading.Thread(target=stop_on_eof, args=(stopped,), daemon=True).start()
    scheduler = None
    if args.interactive and os.name == "nt":
        import qemu_cpu as scheduler
    try:
        scope = scheduler.interactive_boot_work() if scheduler else contextlib.nullcontext()
        with scope, tempfile.TemporaryDirectory(prefix="dp-compile-") as temp:
            follow(source, output, sdk, Path(temp).resolve(), stopped, poll=args.poll, scheduler=scheduler)
    except KeyboardInterrupt:
        print("已停止构建，保留最后一次完整 AMR。")


if __name__ == "__main__":
    main()
