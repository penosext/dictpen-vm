#!/usr/bin/env python3
"""把当前 HEAD 快进推送到远端 main（不 checkout、不 reset、不改本地分支）。

流程：fetch → 工作树干净 → origin/main 是 HEAD 的祖先 → 列出待推送提交 →
键入「推送 <短哈希>」确认 → `git push origin HEAD:main`（不加 --force）→
用 `git ls-remote` 复核远端 main 等于 HEAD。
"""
from __future__ import annotations

import argparse
import subprocess
import sys


def _git(args, cwd=None):
    return subprocess.run(
        ["git"] + list(args), cwd=cwd, capture_output=True, text=True,
        encoding="utf-8", errors="replace")


def _say(*args, **kwargs):
    kwargs.setdefault("flush", True)
    print(*args, **kwargs)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--remote", default="origin")
    ap.add_argument("--branch", default="main")
    ap.add_argument("--dry-run", action="store_true",
                    help="只检查并列出待推送提交，不推送、不要求确认")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    remote, branch = args.remote, args.branch
    tracking = f"{remote}/{branch}"

    fetched = _git(["fetch", remote])
    if fetched.returncode != 0:
        _say("git fetch 失败：")
        _say((fetched.stderr or fetched.stdout).strip())
        return 1

    status = _git(["status", "--porcelain"])
    if status.returncode != 0:
        _say("git status 失败：", (status.stderr or "").strip())
        return 1
    if status.stdout.strip():
        _say("工作树不干净，请先提交或清理后再执行：")
        _say(status.stdout.rstrip())
        return 1

    anc = _git(["merge-base", "--is-ancestor", tracking, "HEAD"])
    if anc.returncode != 0:
        _say(f"需要先合并 {tracking}（它不是 HEAD 的祖先）")
        return 1

    log = _git(["log", "--oneline", f"{tracking}..HEAD"])
    if log.returncode != 0:
        _say("git log 失败：", (log.stderr or "").strip())
        return 1
    commits = [line for line in log.stdout.splitlines() if line.strip()]
    if not commits:
        _say(f"没有需要推送的提交（HEAD 已与 {tracking} 一致）")
        return 0

    _say("将要推送的提交：")
    for line in commits:
        _say("  " + line)

    if args.dry_run:
        _say(f"dry-run：不推送（将执行 git push {remote} HEAD:{branch}）")
        return 0

    head = _git(["rev-parse", "HEAD"])
    if head.returncode != 0:
        _say("git rev-parse HEAD 失败：", (head.stderr or "").strip())
        return 1
    head_full = head.stdout.strip()
    short = _git(["rev-parse", "--short", "HEAD"]).stdout.strip()
    expected = f"推送 {short}"

    _say(f"请输入「{expected}」确认：", end="", flush=True)
    try:
        line = sys.stdin.buffer.readline().decode("utf-8", "replace").strip()
    except Exception:
        line = ""
    if line != expected:
        _say("")
        _say("确认串不匹配，已取消（未推送）")
        return 1

    pushed = _git(["push", remote, f"HEAD:{branch}"])
    if pushed.stdout.strip():
        _say(pushed.stdout.strip())
    if pushed.stderr.strip():
        _say(pushed.stderr.strip())
    if pushed.returncode != 0:
        _say("推送失败")
        return 1

    remote_ref = _git(["ls-remote", remote, f"refs/heads/{branch}"])
    if remote_ref.returncode != 0:
        _say("ls-remote 复核失败：", (remote_ref.stderr or "").strip())
        return 1
    remote_sha = ""
    for line in remote_ref.stdout.splitlines():
        parts = line.split()
        if parts:
            remote_sha = parts[0]
            break
    if remote_sha != head_full:
        _say(f"复核失败：远端 {branch} 为 {remote_sha or '（空）'}，HEAD 为 {head_full}")
        return 1

    _say(f"已推送到 {remote}/{branch}：{head_full[:7]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
