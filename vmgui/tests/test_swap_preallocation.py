"""Exercise the actual startup hook with a fake state bind and no privileged operations."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from vmgui.tests.test_initramfs_reclaim import INIT, SHELL
from vmgui.tests.tiers import slow


_ACTIVATE = """mkswap $SWAP_PARTITION/swap.file
swap_state=`swapon $SWAP_PARTITION/swap.file`
"""
_VENDOR = (
    'SWAP_PARTITION=/userdisk/swap/\n'
    'dd if=/dev/zero of=$SWAP_PARTITION/swap.file bs=1024 count=262144\n'
    + _ACTIVATE
    + 'if [ "" != $swap_state ];then\n'
    + 'dd if=/dev/zero of=$SWAP_PARTITION/swap.file bs=1024 count=262144\n'
    + _ACTIVATE + 'fi\n'
)
_STUBS = """
mount() { [ "$BIND" = yes ]; }
df() { printf 'device blocks used free pct path\\nstate 999999 0 %s 0 /state\\n' "$FREE"; }
stat() {
    case "$2" in
        '%s %b') echo "$SIZE $BLOCKS";;
        *) return 1;;
    esac
}
fake_busybox() {
    [ "$1 $2 $3 $4" = "fallocate -l $EXPECTED_BYTES ./state/userdisk/swap/swap.file" ] || return 1
    echo allocating >attempt
    echo placeholder >"$4"
    [ "$ALLOCATE" = yes ]
}
"""


@unittest.skipUnless(SHELL, "requires sh or Git for Windows")
class PreallocateSwap(unittest.TestCase):
    def run_hook(self, vendor=_VENDOR, existing=None, **options):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = dict(os.environ, ADAPT_FAST_SWAP="1", ADAPT_SINGLE_SLOT="0", STATE_OK="1",
                       ADAPT_SWAP_MIB="256", EXPECTED_BYTES="268435456",
                       DICTPEN_STATE_TRIM="1", DICTPEN_STATE_SWAPFILE="auto", TARGET="./state",
                       FREE="327680", BIND="yes", SIZE="268435456", BLOCKS="524288", ALLOCATE="yes")
            env.update(options)
            dst = root / env["TARGET"] / "usr/bin/en_swap.sh"
            dst.parent.mkdir(parents=True)
            dst.write_bytes(vendor.encode())
            disk = root / "state/userdisk"
            disk.mkdir(parents=True)
            (root / env["TARGET"] / "userdisk").mkdir(exist_ok=True)
            swap = disk / "swap/swap.file"
            if existing is not None:
                swap.parent.mkdir()
                swap.write_bytes(existing)
            hook = (INIT.parent / "vm-storage.sh").read_text(encoding="utf-8")
            hook = hook.replace('/state/userdisk', './state/userdisk')
            hook = hook.replace('/bin/busybox fallocate', 'fake_busybox fallocate')
            subprocess.run([SHELL, "-c", _STUBS + hook], cwd=root, env=env,
                           check=True, capture_output=True, timeout=30)
            self.assertEqual(dst.read_bytes(), vendor.encode())
            return (root / "attempt").exists(), swap.read_bytes() if swap.exists() else None

    @slow("在独立目录执行预分配成功、命令失败、长度错误和块数不足四种场景")
    def test_only_complete_allocation_is_kept(self):
        self.assertEqual(self.run_hook(), (True, b"placeholder\n"))
        for options in (dict(ALLOCATE="no"), dict(SIZE="4096"), dict(BLOCKS="8")):
            with self.subTest(options=options):
                self.assertEqual(self.run_hook(**options), (True, None))

    def test_preserves_existing_file(self):
        self.assertEqual(self.run_hook(existing=b"original"), (False, b"original"))

    @slow("逐次执行 512 MiB 预分配脚本，核对配方、剩余空间和块数边界")
    def test_512_mib_needs_matching_recipe_and_64_mib_reserve(self):
        vendor = _VENDOR.replace("count=262144", "count=524288")
        args = dict(ADAPT_SWAP_MIB="512", EXPECTED_BYTES="536870912", FREE="589824",
                    SIZE="536870912", BLOCKS="1048576")
        self.assertEqual(self.run_hook(vendor, **args), (True, b"placeholder\n"))
        self.assertEqual(self.run_hook(_VENDOR, **args), (False, None))
        self.assertEqual(self.run_hook(vendor), (False, None))
        self.assertEqual(self.run_hook(vendor, **dict(args, FREE="589823")), (False, None))
        self.assertEqual(self.run_hook(vendor, **dict(args, BLOCKS="524288")), (True, None))
        self.assertEqual(self.run_hook(vendor, **dict(args, ADAPT_SWAP_MIB="123")), (False, None))

    @slow("在九种持久化、绑定及空间条件下逐一启动 shell 验证回退")
    def test_requires_enabled_persistent_bind_and_space(self):
        for options in (dict(STATE_OK="0"), dict(TARGET="./other"), dict(BIND="no"),
                        dict(ADAPT_FAST_SWAP="0"), dict(FREE="327679"), dict(FREE="unknown"),
                        dict(DICTPEN_STATE_TRIM="0"), dict(DICTPEN_STATE_SWAPFILE="0"),
                        dict(DICTPEN_STATE_SWAPFILE="1")):
            with self.subTest(options=options):
                self.assertEqual(self.run_hook(**options), (False, None))

    @slow("在三个独立 shell 中验证拒绝未知交换路径、启用命令及重试条件")
    def test_requires_recognized_path_and_retry(self):
        for script in (_VENDOR.replace("/userdisk/", "/other/"),
                       _VENDOR.replace(_ACTIVATE, "true\n", 1),
                       _VENDOR.replace('"" != $swap_state', '-n "$other"')):
            with self.subTest(script=script):
                self.assertEqual(self.run_hook(vendor=script), (False, None))
