"""终端核心的公共异常。

依赖缺失时模块仍可导入；真正使用终端能力时才抛这个异常。
"""
from __future__ import annotations


class TerminalUnavailable(RuntimeError):
    """缺少 paramiko/pyte，或当前环境无法建立终端会话。"""

    def __init__(self, message: str = "") -> None:
        super().__init__(
            (message + "；" if message else "")
            + "请先安装终端依赖：pip install -r requirements.txt")


class SessionError(RuntimeError):
    """建立 SSH 会话失败；kind 供界面决定提示文案。

    kind:
      not_running   虚拟机没运行或 2222 端口不通
      timeout       连接/banner 超时
      auth          所有私钥都认证失败
      host_key      主机密钥不兼容（旧 dropbear 只支持 ssh-rsa）
      port_conflict SSH 端口被其他进程占用（不是本项目的 QEMU）
      other         其它错误
    """

    KINDS = ("not_running", "timeout", "auth", "host_key", "port_conflict",
             "other")

    def __init__(self, kind: str, message: str) -> None:
        if kind not in self.KINDS:
            raise ValueError(f"未知的 SessionError kind: {kind!r}")
        super().__init__(message)
        self.kind = kind
        self.message = message
