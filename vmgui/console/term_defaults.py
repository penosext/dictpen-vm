"""界面层使用的 SSH 默认参数。

放在 console 侧，让 `vmgui.term` 保持对 console/dpctl 零依赖：
终端核心只接收显式的 port/keys，默认值由界面在这里取。
"""
from __future__ import annotations


def default_ssh_params() -> dict:
    """懒加载 dpctl 配置，返回 SshPtySession 需要的 port 与 keys。"""
    from vmgui.console import harness

    d = harness.DPCTL
    return {"port": int(d.SSH_PORT), "keys": [d.KEY_ECDSA, d.KEY]}
