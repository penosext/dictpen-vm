"""控制台整机开发入口。用独立的 dpctl 子进程进行编译和 AMR 监视。"""
from __future__ import annotations

import threading
import time

from ..core import rules as R
from . import harness
from . import texts as T
from .miniapp_dialog import DevInputs, MiniAppDialog, snapshot_ready


class DeveloperMixin:
    def _init_developer(self):
        self._dev_inputs = DevInputs()
        self._dev_dialog = None
        self._dev_job = None
        self._dev_starting = False
        self._saving_snapshot = False
        self._resume_display = False

    def _developer_button(self, can_start):
        job = self._dev_job
        if job is None:
            text = "准备快照…" if self._saving_snapshot else "小程序开发"
            tip = "在整机快照中运行 AMR 或编译源码，保存后自动重载"
            enabled = can_start and not self._busy
        elif job.stopped:
            text, tip, enabled = "正在停止…", "正在结束小程序监视", False
        elif self._dev_starting:
            text, tip, enabled = "正在启动…", "等待小程序启动回执", False
        else:
            text, tip, enabled = "停止重载", "停止编译和自动重载，虚拟机继续运行", job.watching
        if text != self.act_develop.text():
            self.act_develop.setText(text)
            self._defer_overflow()
        self.act_develop.setToolTip(tip)
        self.act_develop.setEnabled(enabled)

    def _lock_start(self):
        self._busy = True
        self.btn_pack.setEnabled(False)
        for action in (self.act_start, self.act_fast, self.act_fast_save, self.btn_fresh):
            action.setEnabled(False)
        self._developer_button(False)

    def _dev_message(self, text):
        self._note(text)
        self.statusBar().showMessage(text, 7000)

    def _developer_clicked(self):
        if self._dev_job is not None:
            self._stop_developer()
            return
        if self._busy:
            return
        pack = self.pack
        if not pack:
            ready = [p["name"] for p in self._packs if p.get("ready")]
            if len(ready) != 1:
                self._note(T.status_pack_count(len(ready)))
                self.btn_pack.showMenu()
                return
            pack = ready[0]
            self._apply_pack(pack, announce=False)
        if harness.vm_running():
            self._dev_message("请先关闭当前虚拟机，再从开发快照启动。")
            return
        dialog = MiniAppDialog(self, pack, self._dev_inputs)
        dialog.prepare.connect(self._prepare_developer)
        self._dev_dialog = dialog
        try:
            accepted = dialog.exec()
            self._dev_inputs = dialog.inputs()
        finally:
            self._dev_dialog = None
            dialog.deleteLater()
        if not accepted or self._busy or self.pack != pack:
            return
        if not snapshot_ready(pack, harness.fast_status(pack)):
            self._dev_message("快照状态已改变，请重新检查开发快照。")
            return
        self._launch_developer(pack, self._dev_inputs)

    def _prepare_developer(self, replace):
        dialog = self._dev_dialog
        if self._busy or dialog is None or self.pack != dialog.pack:
            return
        if harness.vm_running():
            dialog.error("虚拟机已在运行，请先关机。")
            return
        dialog.begin_save()
        self._begin_snapshot()
        threading.Thread(target=self._fast_save_worker, args=(dialog.pack,),
                         kwargs={"for_miniapp": True, "force": replace}, daemon=True).start()

    def _begin_snapshot(self):
        # 临时 VM 使用同一 QMP 端口。暂停自动重连，避免抢走保存快照所需的连接。
        self._saving_snapshot = True
        self._lock_start()
        self._resume_display = getattr(self.session, "backend", None) is not None
        if self._resume_display:
            self.session.stop()

    def _end_snapshot(self, rc, out):
        self._saving_snapshot = False
        if self._resume_display:
            self.session.start()
            self._resume_display = False
        self.btn_pack.setEnabled(True)
        self._developer_button(True)
        if self._dev_dialog is not None:
            self._dev_dialog.end_save(rc, out)
        else:
            self.statusBar().showMessage("快照已保存" if not rc else "快照保存失败，请查看命令日志。", 8000)

    def _launch_developer(self, pack, inputs):
        job = harness.MiniAppJob(pack, inputs.options(), vnc=self._use_vnc())
        self._dev_job = job
        self._dev_starting = True
        self._lock_start()
        self._started_at = time.time()
        self._dev_message("正在编译并启动小程序…" if inputs.source else "正在从快照启动小程序…")

        def receive(line):
            if not self._closing:
                self.bridge.dev_line.emit(job, line)

        def work():
            try:
                rc, detail = job.run(receive)
            except Exception as exc:
                rc, detail = 1, str(exc)
            if not self._closing:
                self.bridge.dev_exit.emit(job, rc, detail)

        threading.Thread(target=work, name="console-miniapp", daemon=True).start()

    def _on_dev_line(self, job, line):
        if self._closing or job is not self._dev_job:
            return
        if line.startswith("AMR: 正在监视"):
            line = "自动重载已开启。工具栏「停止重载」可结束监视并保留整机。"
        elif line.startswith("已发布 ") and self._dev_inputs.source:
            line = line.rsplit("，", 1)[0]
        self._log_append(line)
        if line.startswith("VM started (pid "):
            if self._decision is not None and self._decision.view == R.VIEW_VM_DOWN:
                self.canvas.clear()
                self._decision = R.Decision(R.VIEW_BOOTING)
                self._apply_decision(self._decision)
            if not self._paused:
                self.session.force_frame()
        if line.startswith("miniapp_cli 已确认启动 appid="):
            self._dev_starting = self._busy = False
            self.btn_pack.setEnabled(True)
            self._developer_button(False)
            self._kick_probe()
        if line.startswith(("miniapp_cli ", "AMR: 自动重载", "本轮未发布")):
            self.statusBar().showMessage(line, 7000)

    def _on_dev_exit(self, job, rc, detail):
        if self._closing or job is not self._dev_job:
            return
        self._dev_job = None
        if self._dev_starting:
            self._dev_starting = self._busy = False
            self.btn_pack.setEnabled(True)
        if rc:
            self._dev_message(detail or f"小程序开发进程退出，返回码 {rc}")
        elif job.watching:
            self._dev_message("小程序监视已停止。")
        self._developer_button(False)
        self._kick_probe()

    def _stop_developer(self):
        if self._dev_job is not None:
            self._dev_job.stop()
            self._developer_button(False)
