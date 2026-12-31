"""Readiness signals from the running MiniApp host inside the appliance."""
import threading


class Startup:
    def __init__(self, cfg):
        self.phase_marker = cfg.get("amr_phase2_ready_log", "").encode()
        self.home_marker = cfg.get("amr_home_ready_log", "").encode()
        self.phase_seen = threading.Event()
        self.home_seen = threading.Event()
        self.deadline = None

    def observe(self, line):
        if self.phase_marker and self.phase_marker in line:
            self.phase_seen.set()
        if self.home_marker and self.home_marker in line:
            self.home_seen.set()

    def can_notify(self, flag, now):
        # A6 Pro 和 A7P 可能在创建首页前就写入 Finish。此时通知二阶段
        # 会与桌面初始化重叠。只等待当前启动进程自己的日志。
        try:
            if not flag.is_file() or flag.read_bytes().strip() != b"Finish":
                return False
        except FileNotFoundError:
            return False
        if not self.phase_marker or self.phase_seen.is_set():
            return True
        if self.deadline is None:
            self.deadline = now + 20
        if now >= self.deadline:
            raise RuntimeError("AMR: 首阶段已完成，等待桌面图标加载超时，未发送二阶段通知")
        return False

    def home_ready(self):
        return not self.home_marker or self.home_seen.is_set()
