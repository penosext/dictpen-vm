"""H：scripts/dev/merge_to_main.py 的临时仓库测试（裸远端 + 两个克隆）。"""
from __future__ import annotations

import os
import io
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPT = (Path(__file__).resolve().parents[2]
          / "scripts" / "dev" / "merge_to_main.py")
if str(SCRIPT.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT.parent))

from vmgui.tests.tiers import slow  # noqa: E402


def _env():
    env = os.environ.copy()
    env.update({
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        "GIT_TERMINAL_PROMPT": "0",
    })
    return env


def git(cwd, *args, check=True):
    p = subprocess.run(["git"] + list(args), cwd=str(cwd), capture_output=True,
                       text=True, encoding="utf-8", errors="replace",
                       env=_env())
    if check and p.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed rc={p.returncode}\n"
            f"{p.stdout}\n{p.stderr}")
    return p


class MergeHelperBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.remote = base / "remote.git"
        git(base, "init", "--bare", str(self.remote))
        git(self.remote, "symbolic-ref", "HEAD", "refs/heads/main")

        self.a = base / "a"
        git(base, "clone", str(self.remote), str(self.a))
        head = git(self.a, "symbolic-ref", "--short", "HEAD").stdout.strip()
        if head != "main":
            git(self.a, "checkout", "-b", "main")
        (self.a / "file.txt").write_text("base\n", encoding="utf-8")
        git(self.a, "add", "file.txt")
        git(self.a, "commit", "-m", "base")
        git(self.a, "push", "-u", "origin", "main")

        self.b = base / "b"
        git(base, "clone", str(self.remote), str(self.b))

    def commit(self, repo, name, message):
        (Path(repo) / name).write_text(message + "\n", encoding="utf-8")
        git(repo, "add", name)
        git(repo, "commit", "-m", message)
        return git(repo, "rev-parse", "HEAD").stdout.strip()

    def short(self, repo):
        return git(repo, "rev-parse", "--short", "HEAD").stdout.strip()

    def remote_main(self):
        out = git(self.remote, "rev-parse", "refs/heads/main").stdout.strip()
        return out

    def run_script(self, repo, stdin=b"", args=()):
        p = subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args), cwd=str(repo),
            input=stdin, capture_output=True, env=_env())
        out = (p.stdout + p.stderr).decode("utf-8", "replace")
        return p.returncode, out


@slow("整类：每条都起真实临时 git 仓库并跑 fetch/push 子进程（6–8.5 s）")
class TestMergeToMain(MergeHelperBase):
    def test_fast_forward_success(self):
        head = self.commit(self.a, "c1.txt", "c1")
        rc, out = self.run_script(
            self.a, f"推送 {self.short(self.a)}\n".encode("utf-8"))
        self.assertEqual(rc, 0, out)
        self.assertIn("将要推送的提交", out)
        self.assertIn("c1", out)
        self.assertIn("已推送", out)
        self.assertEqual(self.remote_main(), head)

    def test_remote_ahead_rejected(self):
        self.commit(self.a, "c1.txt", "c1")
        b_head = self.commit(self.b, "b1.txt", "b1")
        git(self.b, "push", "origin", "main")
        rc, out = self.run_script(
            self.a, f"推送 {self.short(self.a)}\n".encode("utf-8"))
        self.assertNotEqual(rc, 0)
        self.assertIn("需要先合并 origin/main", out)
        self.assertEqual(self.remote_main(), b_head)

    def test_dirty_worktree_rejected(self):
        self.commit(self.a, "c1.txt", "c1")
        (self.a / "file.txt").write_text("dirty\n", encoding="utf-8")
        rc, out = self.run_script(
            self.a, f"推送 {self.short(self.a)}\n".encode("utf-8"))
        self.assertNotEqual(rc, 0)
        self.assertIn("工作树不干净", out)
        self.assertNotEqual(self.remote_main(), self.short(self.a))

    def test_wrong_confirmation_does_not_push(self):
        self.commit(self.a, "c1.txt", "c1")
        before = self.remote_main()
        rc, out = self.run_script(self.a, "推送 deadbeef\n".encode("utf-8"))
        self.assertNotEqual(rc, 0)
        self.assertIn("确认串不匹配", out)
        self.assertEqual(self.remote_main(), before)

    def test_dry_run_does_not_push(self):
        self.commit(self.a, "c1.txt", "c1")
        before = self.remote_main()
        rc, out = self.run_script(self.a, args=["--dry-run"])
        self.assertEqual(rc, 0, out)
        self.assertIn("dry-run", out)
        self.assertIn("c1", out)
        self.assertEqual(self.remote_main(), before)


class TestConfirmationWithoutRealGit(unittest.TestCase):
    """T4.1/T4.2：不碰真 git —— 假 `_git` 覆盖确认串、推送参数与 merge-base 分类。"""

    @staticmethod
    def _fake_git(calls, head="a" * 40, merge_base_rc=0,
                  merge_base_stderr=""):
        def fake(args, cwd=None):
            calls.append(list(args))
            out, err, rc = "", "", 0
            if list(args) == ["rev-parse", "HEAD"]:
                out = head + "\n"
            elif args[:1] == ["log"]:
                out = head[:7] + " fake commit\n"
            elif args[:1] == ["ls-remote"]:
                out = f"{head}\trefs/heads/main\n"
            elif args[:2] == ["merge-base", "--is-ancestor"]:
                rc, err = merge_base_rc, merge_base_stderr
            return subprocess.CompletedProcess(["git"] + list(args), rc, out, err)
        return fake

    def _main(self, typed, calls, **kwargs):
        import merge_to_main
        stdin = types.SimpleNamespace(buffer=io.BytesIO(typed.encode("utf-8")))
        with mock.patch.object(merge_to_main, "_git",
                               self._fake_git(calls, **kwargs)), \
                mock.patch.object(merge_to_main.sys, "stdin", stdin), \
                redirect_stdout(io.StringIO()) as out:
            rc = merge_to_main.main([])
        return rc, out.getvalue()

    def test_wrong_confirmation_never_calls_push(self):
        calls = []
        rc, out = self._main("推送 deadbee\n", calls)
        self.assertEqual(rc, 1, out)
        self.assertIn("确认串不匹配", out)
        self.assertFalse([c for c in calls if c[:1] == ["push"]], calls)

    def test_right_confirmation_pushes_once(self):
        calls = []
        rc, out = self._main("推送 aaaaaaa\n", calls)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len([c for c in calls if c[:1] == ["push"]]), 1)
        self.assertIn("已推送", out)

    def test_every_step_uses_the_resolved_hash(self):
        """T4.2：祖先检查/提交列表/推送/复核都用同一个完整哈希，不是 HEAD。"""
        head = "b" * 40
        calls = []
        rc, out = self._main(f"推送 {head[:7]}\n", calls, head=head)
        self.assertEqual(rc, 0, out)
        self.assertIn(["merge-base", "--is-ancestor", "origin/main", head], calls)
        self.assertIn(["log", "--oneline", f"origin/main..{head}"], calls)
        pushes = [c for c in calls if c[:1] == ["push"]]
        self.assertEqual(pushes, [["push", "origin", f"{head}:refs/heads/main"]], calls)
        # 只允许解析一次 HEAD；之后任何步骤都不许再出现 HEAD
        rev_at = calls.index(["rev-parse", "HEAD"])
        after = calls[rev_at + 1:]
        self.assertFalse([c for c in after if any("HEAD" in a for a in c)], after)
        self.assertEqual(len([c for c in calls if c == ["rev-parse", "HEAD"]]), 1, calls)

    def test_not_ancestor_is_reported_separately(self):
        calls = []
        rc, out = self._main("推送 aaaaaaa\n", calls, merge_base_rc=1)
        self.assertEqual(rc, 1, out)
        self.assertIn("需要先合并 origin/main", out)
        self.assertNotIn("执行失败", out)
        self.assertFalse([c for c in calls if c[:1] == ["push"]], calls)

    def test_merge_base_error_is_not_mistaken_for_not_ancestor(self):
        calls = []
        rc, out = self._main("推送 aaaaaaa\n", calls, merge_base_rc=128,
                             merge_base_stderr="fatal: bad revision")
        self.assertEqual(rc, 1, out)
        self.assertIn("git merge-base 执行失败", out)
        self.assertIn("bad revision", out)
        self.assertNotIn("需要先合并", out)
        self.assertFalse([c for c in calls if c[:1] == ["push"]], calls)


@slow("真实临时仓库 + 脚本子进程（fetch/push 各一次，约 9 s）")
class TestPushesConfirmedCommit(unittest.TestCase):
    """T4.2：确认期间 HEAD 前进，推上去的仍是**确认过**的那一个提交。

    自己起一套最小仓库（bare + 一个 clone），比 MergeHelperBase 少一次 clone。
    """

    class _AdvancingStdin:
        """readline() 时先在仓库里补一个提交，再返回确认串。"""

        def __init__(self, repo, line):
            self.repo, self.line = repo, line
            self.buffer = self          # 脚本读 sys.stdin.buffer.readline()

        def readline(self):
            git(self.repo, "commit", "--allow-empty", "-m", "advance")
            return (self.line + "\n").encode("utf-8")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.remote = base / "remote.git"
        git(base, "init", "--bare", str(self.remote))
        git(self.remote, "symbolic-ref", "HEAD", "refs/heads/main")
        self.a = base / "a"
        git(base, "clone", str(self.remote), str(self.a))
        (self.a / "file.txt").write_text("base\n", encoding="utf-8")
        git(self.a, "add", "file.txt")
        git(self.a, "commit", "-m", "base")
        git(self.a, "push", "-u", "origin", "main")   # 建出 origin/main

    def _commit(self, name, message):
        (self.a / name).write_text(message + "\n", encoding="utf-8")
        git(self.a, "add", name)
        git(self.a, "commit", "-m", message)
        return git(self.a, "rev-parse", "HEAD").stdout.strip()

    def test_head_advancing_during_confirmation_pushes_confirmed_commit(self):
        import merge_to_main
        confirmed = self._commit("c1.txt", "c1")
        short = confirmed[:7]
        cwd = os.getcwd()
        os.chdir(self.a)
        try:
            with mock.patch.object(
                    merge_to_main.sys, "stdin",
                    self._AdvancingStdin(self.a, f"推送 {short}")), \
                    redirect_stdout(io.StringIO()) as out:
                rc = merge_to_main.main([])
        finally:
            os.chdir(cwd)
        text = out.getvalue()
        self.assertEqual(rc, 0, text)
        new_head = git(self.a, "rev-parse", "HEAD").stdout.strip()
        self.assertNotEqual(new_head, confirmed, "测试前提：HEAD 应该已经前进")
        remote_main = git(self.remote, "rev-parse", "refs/heads/main").stdout.strip()
        self.assertEqual(remote_main, confirmed,
                         f"远端应是确认过的 {short}，HEAD 已前进到 {new_head[:7]}")


if __name__ == "__main__":
    unittest.main()
