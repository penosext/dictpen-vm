"""检查整机引导适配。在临时目录执行 /init 的回收段，不挂载磁盘，也不需要固件。"""
import gzip
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import packlib
from vmgui.tests.tiers import slow


def local_shell():
    if os.name != "nt":
        return shutil.which("sh")
    git = shutil.which("git")
    if git:
        bash = Path(git).resolve().parents[1] / "bin" / "bash.exe"
        if bash.exists():
            return str(bash)
    return None


SHELL = local_shell()
INIT = Path(__file__).resolve().parents[2] / "scripts" / "initramfs-init.sh"


class PackDiscovery(unittest.TestCase):
    def test_quick_scan_checks_declared_paths_without_expanding_trees(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp, "tree")
            tree.mkdir()
            (tree / "file").write_bytes(b"x")
            pack = packlib.Pack("fixture", {
                "image": {"rootfs": "system.img"},
                "adapt": {"hooks": ["helper.sh"], "extra": ["tree", "single.dat"]},
            }, tmp)
            with mock.patch.object(packlib.os, "walk", side_effect=AssertionError("recursive scan")):
                self.assertEqual([k for k, _ in pack.missing(quick=True)],
                                 ["rootfs", "helper.sh", "single.dat"])
                for path in ("system.img", "helper.sh", "single.dat"):
                    Path(tmp, path).touch()
                self.assertEqual(pack.missing(quick=True), [])
            self.assertEqual(pack.missing(), [])
            self.assertIn(("file", str(tree / "file")), pack.required_files())
            tree.rename(Path(tmp, "other"))
            self.assertEqual(pack.missing(quick=True), [("tree", str(tree))])


class InitrdCache(unittest.TestCase):
    def test_uncompressed_newc_matches_gzip_and_is_cached_separately(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = packlib.Pack("fixture", {}, tmp)
            Path(tmp, "pack.toml").write_bytes(b'name="fixture"\n')
            base = Path(tmp, "base.gz")
            base.write_bytes(gzip.compress(packlib.write_cpio([("init", 0o100755, b"old", 1)])))
            extra = [("init", 0o100755, b"new", 1), ("lib/t", 0o100644, b"x", 1)]
            zipped = Path(packlib.ensure_initrd(pack, base, extra, tmp))
            with mock.patch.object(gzip, "compress", side_effect=AssertionError("unexpected gzip")):
                raw = Path(packlib.ensure_initrd(pack, base, extra, tmp, compress=False))
            self.assertNotEqual(raw, zipped)
            self.assertEqual(raw.read_bytes(), gzip.decompress(zipped.read_bytes()))
            self.assertIn(extra[0], packlib.read_cpio(raw.read_bytes()))
            with mock.patch.object(packlib, "merge_initramfs") as build:
                for compress, path in [(False, raw), (True, zipped)]:
                    self.assertEqual(packlib.ensure_initrd(pack, base, extra, tmp, compress=compress), str(path))
                build.assert_not_called()

    def test_failed_publish_keeps_the_last_complete_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = packlib.Pack("fixture", {}, tmp)
            Path(tmp, "pack.toml").write_bytes(b'name="fixture"\n')
            base = Path(tmp, "base.gz")
            base.write_bytes(gzip.compress(packlib.write_cpio([])))

            def build(data):
                return Path(packlib.ensure_initrd(pack, base, [("init", 0o100755, data, 1)], tmp, compress=False))

            old = build(b"one")
            archive = old.read_bytes()
            with mock.patch.object(os, "replace", side_effect=OSError("busy")):
                with self.assertRaises(OSError):
                    build(b"two")
            self.assertEqual(old.read_bytes(), archive)
            self.assertEqual(list(Path(tmp).glob("initrd-*")), [old])
            self.assertNotEqual(build(b"two").read_bytes(), archive)

    def test_truncated_cache_and_runtime_permissions_force_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = packlib.Pack("fixture", {}, tmp)
            Path(tmp, "pack.toml").write_bytes(b'name="fixture"\n')
            base = Path(tmp, "base.gz")
            base.write_bytes(gzip.compress(packlib.write_cpio([])))

            def build(mode):
                extra = iter([("bin/probe", mode, b"payload", 1)])
                return Path(packlib.ensure_initrd(pack, base, extra, tmp))

            image = build(0o100644)
            image.write_bytes(image.read_bytes()[:10])
            self.assertGreater(build(0o100644).stat().st_size, 10)
            archive = build(0o100755).read_bytes()
            self.assertIn(("bin/probe", 0o100755, b"payload", 1),
                          packlib.read_cpio(gzip.decompress(archive)))
            with mock.patch.object(packlib, "merge_initramfs", side_effect=OSError("build failed")):
                with self.assertRaises(OSError):
                    build(0o100600)
            self.assertEqual(image.read_bytes(), archive)

    def test_newc_lengths_include_nul_for_utf8_name_and_trailer(self):
        entries = [("目录/文件", 0o100644, b"first", 1), ("init", 0o100755, b"boot", 1)]
        archive = packlib.write_cpio(entries)
        # 按 newc 字段独立读长度，防止生成器和解析器同时容忍错误的结束记录。
        cursor = 0
        for name, _, data, _ in entries + [("TRAILER!!!", 0, b"", 1)]:
            self.assertEqual(archive[cursor:cursor + 6], b"070701")
            length = int(archive[cursor + 94:cursor + 102], 16)
            path = name.encode() + b"\x00"
            self.assertEqual(length, len(path))
            cursor += 110
            self.assertEqual(archive[cursor:cursor + length], path)
            cursor = (cursor + length + 3) & ~3
            self.assertEqual(archive[cursor:cursor + len(data)], data)
            cursor = (cursor + len(data) + 3) & ~3
        self.assertEqual(cursor, len(archive))
        self.assertEqual(packlib.read_cpio(archive), entries)

    def test_legacy_zero_length_trailer_does_not_create_an_empty_file(self):
        entry = ("init", 0o100755, b"test", 1)
        archive = packlib.write_cpio([entry])
        end = archive.rindex(b"TRAILER!!!\x00") - 110
        legacy = archive[:end] + b"070701" + b"0" * 104 + b"TRAILER!!!\x00"
        self.assertEqual(packlib.read_cpio(legacy), [entry])

    def test_hit_skips_payloads_and_changes_rebuild_the_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = packlib.Pack("fixture", {}, tmp)
            Path(tmp, "pack.toml").write_bytes(b'name="fixture"\n')
            base = Path(tmp, "base.gz")
            base.write_bytes(gzip.compress(packlib.write_cpio([])))
            patch = Path(tmp, "boot.sh")
            patch.write_bytes(b"first")
            sources = [("/patches/boot.sh", str(patch), 0o644)]
            pack.patch_sources = mock.Mock(return_value=sources)

            def build():
                return Path(packlib.ensure_initrd(pack, base, [], tmp))

            def entry():
                files = packlib.read_cpio(gzip.decompress(build().read_bytes()))
                return next((mode, data) for name, mode, data, _ in files if name == "patches/boot.sh")

            self.assertEqual(entry(), (0o100644, b"first"))
            pack.patch_sources.reset_mock()
            with mock.patch.object(packlib, "open", wraps=open, create=True) as opened, \
                 mock.patch.object(packlib, "merge_initramfs") as merge:
                self.assertTrue(build().is_file())
                merge.assert_not_called()
                pack.patch_sources.assert_called_once_with()
                self.assertNotIn(str(patch), [call.args[0] for call in opened.call_args_list])
            patch.write_bytes(b"second")
            self.assertEqual(entry(), (0o100644, b"second"))
            sources[0] = (sources[0][0], str(patch), 0o755)
            self.assertEqual(entry(), (0o100755, b"second"))
            patch.unlink()
            with self.assertRaises(packlib.PackError):
                build()


class RuntimeStorage(unittest.TestCase):
    def test_storage_adjustments_are_limited_to_validated_firmware(self):
        for name in packlib.pack_names():
            with self.subTest(pack=name):
                env = packlib.load_pack(name).env().splitlines()
                self.assertEqual(b"ADAPT_SINGLE_SLOT=1" in env, name in ("a7p", "a7pro", "s7pro"))
                self.assertEqual(b"ADAPT_SINGLE_SLOT=launcher" in env, name in ("a6pro", "x7"))
                small = name in ("a7p", "a7pro", "x5pro", "s6pro", "a6pro")
                large = name in ("s7pro", "x7")
                self.assertEqual(b"ADAPT_FAST_SWAP=1" in env, small or large)
                self.assertEqual(b"ADAPT_SWAP_MIB=256" in env, small)
                self.assertEqual(b"ADAPT_SWAP_MIB=512" in env, large)

    def test_storage_profile_values_are_explicit(self):
        for adapt in ({"single_slot": "yes"}, {"single_slot": 1},
                      {"fast_swap": True, "swap_mib": 1024},
                      {"fast_swap": True, "swap_mib": "256"}):
            with self.subTest(adapt=adapt), self.assertRaises(ValueError):
                packlib.Pack("test", {"adapt": adapt}, ".").env()

    @unittest.skipUnless(SHELL, "requires sh or Git for Windows")
    @slow("多次运行真实 shell，核对启动器的分区查询及回退路径")
    def test_launcher_only_skips_a_recognized_slot_query(self):
        hook = (INIT.parent / "vm-storage.sh").read_text(encoding="utf-8")
        query = "/usr/bin/switchPartition > /dev/null 2>&1\n"
        mark = 'echo "before miniapp" >/dev/kmsg\n'
        known = "#!/bin/sh\n" + query + mark + "/usr/bin/miniapp\n"
        # Only record the proposed bind, without touching the real mount table.
        stub = 'TARGET=.\nmount() { [ "$1 $3" = "--bind ./usr/bin/runDictPen" ] && cp "$2" bound; }\n'
        for text, mode, active, override, bind in [
                (known, "launcher", "", "1", True), (known, "launcher", "b", "1", False),
                (known, "launcher", "", "0", False), (known, "1", "", "1", False),
                (known.replace(query, query * 2), "launcher", "", "1", False),
                (known.replace(mark, ""), "launcher", "", "1", False),
                (known.replace(mark, "echo ready\n" + mark), "launcher", "", "1", False),
                (known.replace(query, query.rstrip() + " || exit 1\n"), "launcher", "", "1", False),
                (known + "if\n", "launcher", "", "1", False)]:
            with self.subTest(text=text, mode=mode, active=active, override=override), \
                    tempfile.TemporaryDirectory() as tmp:
                entry = Path(tmp, "usr/bin/runDictPen")
                entry.parent.mkdir(parents=True)
                entry.write_bytes(text.encode())
                env = dict(os.environ, ADAPT_SINGLE_SLOT=mode, ADAPT_FAST_SWAP="0",
                           SLOT=active, DICTPEN_SINGLE_SLOT=override)
                subprocess.run([SHELL, "-c", stub + hook], cwd=tmp, env=env, check=True,
                               capture_output=True, timeout=20)
                self.assertEqual(entry.read_bytes(), text.encode())
                copy = Path(tmp, "bound")
                self.assertEqual(copy.exists(), bind)
                if bind:
                    self.assertEqual(copy.read_text(), text.replace(query, "    : # single system image\n"))

    def test_only_opted_in_packs_add_a_storage_hook(self):
        self.assertEqual(packlib.Pack("test", {}, ".").patch_sources(), [])
        for key in ("single_slot", "fast_swap"):
            pack = packlib.Pack("test", {"adapt": {key: True}}, ".")
            hook, = pack.patch_sources()
            self.assertEqual(hook[0], "/patches/hooks/vm-storage.sh")
            self.assertTrue(Path(hook[1]).is_file())
            self.assertIn(f"ADAPT_{key.upper()}=1\n".encode(), pack.env())

    @unittest.skipUnless(SHELL, "requires sh or Git for Windows")
    @slow("多种启动配置分别执行固件存储钩子并核对脚本内容")
    def test_storage_hook_targets_only_known_vendor_commands(self):
        hook = (INIT.parent / "vm-storage.sh").read_text(encoding="utf-8")
        # 只在临时目录模拟 bind 的可见效果，不执行 mount 或任何固件命令。
        setup = """
TARGET=.
mount() { [ "$1" = --bind ] && cp "$2" "$3"; }
"""
        create = "    dd if=/dev/zero of=$SWAP_PARTITION/swap.file bs=1024 count=262144\n"
        other = create.replace("262144", "524288")
        start = "    /usr/bin/switchPartition > /dev/null 2>&1\n"
        app = "    /usr/bin/guardian_run /usr/bin/runDictPen &\n"
        with tempfile.TemporaryDirectory() as tmp:
            init = Path(tmp, "etc/init.d/S01systeminit")
            swap = Path(tmp, "usr/bin/en_swap.sh")
            for path in (init, swap):
                path.parent.mkdir(parents=True)
            tail = other + "mkswap file\nswapon file\n"
            for slot, bulk, active, override in ((1, 1, "", "1"), (1, 0, "", "1"),
                                                  (0, 1, "", "1"), (0, 0, "", "1"),
                                                  (1, 1, "_a", "1"), (1, 1, "", "0")):
                with self.subTest(single_slot=slot, fast_swap=bulk, active=active, override=override):
                    init.write_bytes((start + app).encode())
                    swap.write_bytes((create * 2 + tail).encode())
                    env = dict(os.environ, ADAPT_SINGLE_SLOT=str(slot), ADAPT_FAST_SWAP=str(bulk),
                               SLOT=active, DICTPEN_SINGLE_SLOT=override)
                    subprocess.run([SHELL, "-c", setup + hook], cwd=tmp, env=env, check=True,
                                   capture_output=True, timeout=20)
                    self.assertEqual(start in init.read_text(), not (slot and not active and override == "1"))
                    self.assertIn(app, init.read_text())
                    adjusted = swap.read_text()
                    self.assertTrue(adjusted.endswith(tail))
                    self.assertEqual(adjusted.count("bs=1048576 count=256"), 2 if bulk else 0)
                    self.assertEqual(adjusted.count("bs=1024 count=262144"), 2)
                    if not bulk:
                        self.assertEqual(adjusted, create * 2 + tail)

    @unittest.skipUnless(SHELL, "requires sh or Git for Windows")
    @slow("在真实 shell 中分别执行两种容量和已启用、未启用交换文件的流程")
    def test_swap_setup_does_not_reenter_or_format_an_active_file(self):
        hook = (INIT.parent / "vm-storage.sh").read_text(encoding="utf-8")
        setup = "TARGET=.\nmount() { cp \"$2\" \"$3\"; }\n"
        vendor = """SWAP_PARTITION=/userdisk/swap/
dd if=/dev/zero of=$SWAP_PARTITION/swap.file bs=1024 count=262144
mkswap $SWAP_PARTITION/swap.file
swap_state=`swapon $SWAP_PARTITION/swap.file`
"""
        # While the first invocation is writing, run a second one in a child shell.
        stubs = """
dd() {
    echo "$3 $4" >> trace
    if [ ! -f nested ]; then touch nested; sh test-swap; fi
}
mkswap() { echo format >> trace; }
swapon() { echo enable >> trace; }
"""
        for mib in (256, 512):
            with self.subTest(mib=mib), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "usr/bin/en_swap.sh"
                source.parent.mkdir(parents=True)
                source.write_bytes(vendor.replace("262144", str(1024 * mib)).encode())
                env = dict(os.environ, ADAPT_FAST_SWAP="1", ADAPT_SWAP_MIB=str(mib),
                           ADAPT_SINGLE_SLOT="0", STATE_OK="0")
                subprocess.run([SHELL, "-c", setup + hook], cwd=tmp, env=env,
                               capture_output=True, check=True, timeout=20)
                body = source.read_text().replace("/dev/.vm-swap-busy", "./busy")
                body = body.replace("/proc/swaps", "./swaps").replace("/userdisk/", "./userdisk/")
                (root / "test-swap").write_bytes((stubs + body).encode())
                swap = root / "userdisk/swap/swap.file"
                swap.parent.mkdir(parents=True)
                swap.touch()
                (root / "swaps").touch()
                for active in (False, True):
                    if active:
                        (root / "swaps").write_bytes(b"./userdisk/swap//swap.file file 0 0 -2\n")
                    result = subprocess.run([SHELL, "test-swap"], cwd=tmp, check=True,
                                            capture_output=True, timeout=20)
                    self.assertIn(b"swap already active" if active else b"already running", result.stdout)
                    self.assertEqual((root / "trace").read_text().splitlines(),
                                     [f"bs=1048576 count={mib}", "format", "enable"])
                    self.assertFalse((root / "busy").exists())

    @unittest.skipUnless(SHELL, "requires sh or Git for Windows")
    def test_swap_activation_uses_exit_status_and_rejects_unsafe_paths(self):
        hook = (INIT.parent / "vm-storage.sh").read_text(encoding="utf-8")
        setup = """
TARGET=.
ADAPT_FAST_SWAP=1
STATE_OK=0
mount() { cp "$2" "$3"; }
"""
        vendor = """SWAP_PARTITION=/userdisk/swap/
if [ ! -f "$SWAP_PARTITION/swap.file" ]; then
    dd if=/dev/zero of=$SWAP_PARTITION/swap.file bs=1024 count=262144
fi
mkswap $SWAP_PARTITION/swap.file
swap_state=`swapon $SWAP_PARTITION/swap.file`
if [ "" != $swap_state ];then
    echo retry >> trace
    mkswap $SWAP_PARTITION/swap.file
    swap_state=`swapon $SWAP_PARTITION/swap.file`
fi
echo complete >> trace
"""
        stubs = """
dd() { echo dd >> trace; }
mkswap() { echo format >> trace; [ "$mode" != fail-mk ]; }
swapon() { echo enable >> trace; echo info; [ "$mode" != fail-on ]; }
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "usr/bin/en_swap.sh"
            path.parent.mkdir(parents=True)
            path.write_bytes(vendor.encode())
            subprocess.run([SHELL, "-c", setup + hook], cwd=tmp, capture_output=True,
                           timeout=20, check=True)
            adjusted = path.read_text().replace("/dev/.vm-swap-busy", "./busy")
            adjusted = adjusted.replace("/proc/swaps", "./swaps").replace("/userdisk", "./userdisk")
            (root / "test-swap").write_bytes((stubs + adjusted).encode())
            (root / "swaps").touch()
            (root / "userdisk/swap").mkdir(parents=True)
            for mode, expected in [
                ("ok", ["dd", "format", "enable", "complete"]),
                ("fail-mk", ["dd", "format", "retry", "format"]),
                ("fail-on", ["dd", "format", "enable", "retry", "format", "enable"]),
                ("directory", []),
            ]:
                with self.subTest(mode=mode):
                    if mode == "directory":
                        (root / "userdisk/swap/swap.file").mkdir()
                    (root / "trace").write_bytes(b"")
                    result = subprocess.run([SHELL, "test-swap"], cwd=tmp, capture_output=True,
                                            env=dict(os.environ, mode=mode), timeout=20)
                    self.assertEqual(result.returncode, 0 if mode == "ok" else 1)
                    self.assertEqual((root / "trace").read_text().splitlines(), expected)
                    self.assertFalse((root / "busy").exists())

    @unittest.skipUnless(SHELL, "requires sh or Git for Windows")
    def test_failed_bind_keeps_original_and_does_not_block_other_hook(self):
        hook = (INIT.parent / "vm-storage.sh").read_text(encoding="utf-8")
        setup = """
TARGET=.
ADAPT_FAST_SWAP=1
ADAPT_SINGLE_SLOT=1
mount() {
    case "$3" in
        */S01systeminit) return 1 ;;
        *) cp "$2" "$3" ;;
    esac
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            init = Path(tmp, "etc/init.d/S01systeminit")
            swap = Path(tmp, "usr/bin/en_swap.sh")
            for path in (init, swap):
                path.parent.mkdir(parents=True)
            original = b"/usr/bin/switchPartition > /dev/null 2>&1\n"
            init.write_bytes(original)
            swap.write_bytes(b"dd if=/dev/zero of=$SWAP_PARTITION/swap.file bs=1024 count=262144\n")
            result = subprocess.run([SHELL, "-c", setup + hook], cwd=tmp, check=True,
                                    capture_output=True, timeout=20)
            self.assertIn(b"keeping original /etc/init.d/S01systeminit", result.stderr)
            self.assertEqual(init.read_bytes(), original)
            self.assertIn(b"bs=1048576 count=256", swap.read_bytes())

    @unittest.skipUnless(SHELL, "requires sh or Git for Windows")
    def test_no_partial_swapfile_or_activation_after_both_writes_fail(self):
        hook = (INIT.parent / "vm-storage.sh").read_text(encoding="utf-8")
        setup = """
TARGET=.
ADAPT_FAST_SWAP=1
mount() { cp "$2" "$3"; }
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "usr/bin/en_swap.sh")
            path.parent.mkdir(parents=True)
            path.write_bytes(b"""SWAP_PARTITION=.
dd() { echo "$3" >> trace; echo partial > swap.file; return 1; }
dd if=/dev/zero of=$SWAP_PARTITION/swap.file bs=1024 count=262144
echo unexpected-activation >> trace
""")
            result = subprocess.run([SHELL, "-c", setup + hook + "\nsh ./usr/bin/en_swap.sh"],
                                    cwd=tmp, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"swap allocation failed", result.stderr)
            self.assertEqual(Path(tmp, "trace").read_text().split(), ["bs=1048576", "bs=1024"])
            self.assertFalse(Path(tmp, "swap.file").exists())

    @unittest.skipUnless(SHELL, "requires sh or Git for Windows")
    def test_swap_write_and_activation_failures_reach_vendor_retry(self):
        hook = (INIT.parent / "vm-storage.sh").read_text(encoding="utf-8")
        # 实际执行生成的脚本，用替身记录块大小和调用顺序。失败仅返回非零状态。
        setup = """
TARGET=.
ADAPT_FAST_SWAP=1
mount() { cp "$2" "$3"; }
"""
        run = """
dd() { echo "$3" >> trace; [ "$3" != bs=1048576 ] || [ "$fault" != dd ]; }
mkswap() { echo mk >> trace; [ "$fault" != mk ] || [ -e tried ] || { touch tried; return 1; }; }
swapon() { echo on >> trace; [ "$fault" != on ] || [ -e tried ] || { touch tried; return 1; }; }
for fault in ok dd mk on; do
    rm -f tried
    echo "$fault" >> trace
    . ./usr/bin/en_swap.sh
done
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "usr/bin/en_swap.sh")
            path.parent.mkdir(parents=True)
            path.write_bytes(b"""dd if=/dev/zero of=$SWAP_PARTITION/swap.file bs=1024 count=262144
mkswap $SWAP_PARTITION/swap.file
swap_state=`swapon $SWAP_PARTITION/swap.file`
if [ "" != $swap_state ];then
    echo retry >> trace
    mkswap $SWAP_PARTITION/swap.file
    swap_state=`swapon $SWAP_PARTITION/swap.file`
fi
""")
            result = subprocess.run([SHELL, "-c", setup + hook + run], cwd=tmp, check=True,
                                    capture_output=True, timeout=20)
            self.assertIn(b'if [ -n "$swap_state" ]; then', path.read_bytes())
            self.assertEqual(result.stderr.count(b"swap activation failed"), 2)
            self.assertEqual(Path(tmp, "trace").read_text().split(), [
                "ok", "bs=1048576", "mk", "on",
                "dd", "bs=1048576", "bs=1024", "mk", "on",
                "mk", "bs=1048576", "mk", "retry", "mk", "on",
                "on", "bs=1048576", "mk", "on", "retry", "mk", "on",
            ])


@unittest.skipUnless(SHELL, "requires sh or Git for Windows")
class GuestGatewayName(unittest.TestCase):
    def probe(self, body, *, server=True, fail=False):
        text = INIT.read_text(encoding="utf8")
        start = text.index('(\n    hosts="$TARGET/etc/hosts"')
        section = text[start:text.index("\n)", start)+2]
        self.assertIn("/tmp/vm-hosts.XXXXXX", section)
        section = section.replace("/tmp/vm-hosts.", "./vm-hosts.")
        with tempfile.TemporaryDirectory() as tmp:
            hosts = Path(tmp, "etc", "hosts")
            hosts.parent.mkdir()
            if body is not None:
                hosts.write_bytes(body)
            if server:
                daemon = Path(tmp, "usr", "sbin", "dropbear")
                daemon.parent.mkdir(parents=True)
                daemon.write_bytes(b"#!/bin/sh\nexit 0\n")
                daemon.chmod(0o755)
            fixture = """
TARGET=.
mount() {
    [ "$1 $3" = "--bind ./etc/hosts" ] || exit 1
    [ "$SHOULD_FAIL" = yes ] && return 1
    cp "$2" bound
}
"""
            subprocess.run([SHELL, "-c", fixture + section], cwd=tmp, check=True, capture_output=True,
                           env=dict(os.environ, SHOULD_FAIL="yes" if fail else "no"), timeout=15)
            self.assertEqual(hosts.read_bytes() if hosts.exists() else None, body)
            self.assertFalse(list(Path(tmp).glob("vm-hosts.*")))
            capture = Path(tmp, "bound")
            return capture.read_bytes() if capture.exists() else None

    def test_offline_dropbear_sees_a_gateway_name_without_changing_hosts(self):
        original = b"127.0.0.1 localhost\n10.0.2.20 unrelated"
        self.assertEqual(self.probe(original), original + b"\n10.0.2.2 dictpen-gateway.invalid\n")

    def test_existing_alias_missing_server_or_mount_failure_preserve_hosts(self):
        for body in (b"  10.0.2.2\tcustom-name\n", b"192.0.2.5 dictpen-gateway.invalid\n", None):
            with self.subTest(body=body):
                self.assertIsNone(self.probe(body))
        self.assertIsNone(self.probe(b"127.0.0.1 localhost\n", server=False))
        self.assertIsNone(self.probe(b"127.0.0.1 localhost\n", fail=True))


@unittest.skipUnless(SHELL, "requires sh or Git for Windows")
class StateReclaim(unittest.TestCase):
    @slow("对多组磁盘空间和交换文件条件逐轮执行 initramfs 清理脚本")
    def test_vendor_swap_reuse_and_disk_pressure(self):
        init = INIT.read_text(encoding="utf-8")
        start = init.index('if [ "$STATE_OK" = 1 ] &&')
        end = init.index("# Prefer a state-backed overlay", start)
        section = init[start:end].replace("/state", "./state")
        fixture = """
STATE_OK=1
df() { printf 'header\\ndisk 512000 100000 %s 25%% ./state\\n' "$FREE"; }
stat() {
    case "$2" in
        %s) echo "$SIZE" ;;
        %b) echo "$BLOCKS" ;;
        *) return 1 ;;
    esac
}
"""
        for overrides, keep in [
            ({}, True), ({"FREE": "65536"}, True), ({"FREE": "65535"}, False),
            ({"FREE": ""}, False), ({"SIZE": "1024"}, False), ({"BLOCKS": "4"}, False),
            ({"ADAPT_FAST_SWAP": "0"}, False),
            ({"ADAPT_SWAP_MIB": "512"}, False),
            ({"ADAPT_SWAP_MIB": "512", "SIZE": "536870912", "BLOCKS": "1048576"}, True),
            ({"ADAPT_SWAP_MIB": "512", "SIZE": "536870912", "BLOCKS": "1048575"}, False),
            ({"ADAPT_SWAP_MIB": "bad"}, False),
            ({"DICTPEN_STATE_SWAPFILE": "0"}, False),
            ({"DICTPEN_STATE_SWAPFILE": "1", "FREE": "0"}, True),
            ({"DICTPEN_STATE_TRIM": "0", "FREE": "0"}, True),
        ]:
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as tmp:
                paths = [Path(tmp, "state", folder, "swap", "swap.file")
                         for folder in ("userdisk", "userdata")]
                for path in paths:
                    path.parent.mkdir(parents=True)
                    path.touch()
                env = dict(os.environ, FREE="100000", SIZE="268435456", BLOCKS="524288",
                           ADAPT_FAST_SWAP="1", ADAPT_SWAP_MIB="256", DICTPEN_STATE_TRIM="1",
                           DICTPEN_STATE_SWAPFILE="")
                env.update(overrides)
                subprocess.run([SHELL, "-c", fixture + section], cwd=tmp, env=env,
                               check=True, capture_output=True, timeout=15)
                for path in paths:
                    self.assertEqual(path.exists(), keep)
