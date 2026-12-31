"""Exercise Wi-Fi boot ordering with fake commands. No network access or firmware."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts import packlib
from vmgui.tests.test_initramfs_reclaim import INIT, SHELL


ROOT = INIT.parents[1]
STATIONS = ("p5", "x3s342", "x6pro")


class DesktopPacks(unittest.TestCase):
    def test_manual_mode_is_opt_in_per_pack(self):
        for key in packlib.pack_names():
            with self.subTest(pack=key):
                env = packlib.load_pack(key).env().splitlines()
                self.assertEqual(b"ADAPT_AP_MANUAL=1" in env, key in ("a6pro", "s6pro"))

    def test_x6_fresh_state_supplies_the_desktop(self):
        pack = packlib.load_pack("x6pro")
        files = pack.adapt["replace"]
        self.assertGreaterEqual(pack.state_size_mb, 1024)
        self.assertIn("weston.tar", pack.adapt["extra"])
        self.assertNotIn("weston.tar", files)
        self.assertNotIn("desktop.tar", pack.adapt["extra"])
        self.assertNotIn("desktop.tar", files)
        self.assertEqual(files["patches/S50vm-ui"], "/etc/init.d/S50vm-ui")
        self.assertEqual(files["patches/S45vm-wifi"], "/etc/init.d/S45vm-wifi")
        targets = {dst for dst, _, _ in pack.patch_sources()}
        for src in files:
            self.assertIn("/patches/" + Path(src).name, targets)
        self.assertNotIn(b"check_ota_space", pack.replace_list())
        self.assertNotIn("/patches/desktop.tar", targets)

    def test_vendor_installer_keeps_control_of_preinstalled_packages(self):
        for key in ("x6pro", "p5"):
            with self.subTest(pack=key):
                patches = ROOT / "packs" / key / "patches"
                script = (patches / "S50vm-ui").read_text(encoding="utf-8")
                self.assertNotIn("unzip ", script)
                self.assertNotIn("desktop.tar", script)
                self.assertNotIn(".pkgs-installed", script)
                self.assertNotIn("desktop.tar", (patches / "prepare.sh").read_text(encoding="utf-8"))
                self.assertIn("/usr/bin/miniapp", script)


@unittest.skipUnless(SHELL, "requires sh or Git for Windows")
class WifiBoot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.init = INIT.read_text(encoding="utf-8")

    def shell(self, script, *args):
        return subprocess.run([SHELL, "-c", script, "test", *args], check=True,
                              cwd=self.work, capture_output=True, text=True, timeout=12).stdout

    def test_desktop_archives_only_staged_when_needed(self):
        for key in STATIONS:
            contents = (ROOT / "packs" / key / "patches/prepare.sh").read_text(encoding="utf-8")
            checks = {"weston.tar": "userdata/debweston/usr/bin/weston"}
            if key != "x6pro":
                checks["weston9.tar"] = "userdata/debweston9/usr/bin/weston"
            for src, existing in checks.items():
                with self.subTest(key=key, asset=src):
                    guard = next(l for l in contents.splitlines() if "/patches/" + src + " ]" in l)
                    block = guard + contents.split(guard, 1)[1].split("\nfi", 1)[0] + "\nfi\n"
                    script = """
TARGET=.
mkdir -p userdata "$(dirname "$1")" patches
echo new > "patches/$2"
echo old > "userdata/$2"
echo '#!/bin/sh' > "$1" && chmod +x "$1"
stage() {
""" + block.replace("/patches/", "./patches/") + """
}
stage >/dev/null
cat "userdata/$2"
rm "$1"
stage >/dev/null
cat "userdata/$2"
"""
                    self.assertEqual(self.shell(script, existing, src), "old\nnew\n")

    def test_disabled_ap_only_masks_previous_framework_hooks(self):
        fragment = self.init.split('elif [ "$AP" = 0 ]; then', 1)[1].split("\nfi\n", 1)[0]
        scripts = self.work / "etc/init.d"
        scripts.mkdir(parents=True)
        old = scripts / "S00wifi-ap"
        other = scripts / "S99wifi-link"
        old.write_text("S00wifi-ap: AP 'Youdao-VM' up")
        other.write_text("echo Youdao-VM")
        before = old.read_bytes(), other.read_bytes()
        script = """
TARGET=.
mount() {
    [ "$1" = --bind ] && [ -x "$2" ] && grep -qx 'exit 0' "$2" || exit 7
    echo "$3" >> targets
}
""" + fragment.replace("/tmp/skip-ap", "./skip-ap")
        self.shell(script)
        self.assertEqual((self.work / "targets").read_text().splitlines(), ["./etc/init.d/S00wifi-ap"])
        self.assertEqual(before, (old.read_bytes(), other.read_bytes()))
        self.assertFalse(list(self.work.glob("skip-ap.*")))

    def test_no_ap_skips_every_station_before_it_starts(self):
        for key in STATIONS:
            with self.subTest(key=key):
                script = (ROOT / "packs" / key / "patches/S45vm-wifi").read_text(encoding="utf-8")
                subprocess.run([SHELL, "-n"], input=script, text=True, encoding="utf-8", check=True)
                guard = script.split("\nLOG=", 1)[0].replace("/proc/cmdline", "./cmdline")
                self.assertIn("DICTPEN_AP=0", guard)
                for arg, expected in (("0", ""), ("1", "start\n")):
                    (self.work / "cmdline").write_text("console=ttyAMA0 DICTPEN_AP=" + arg)
                    self.assertEqual(self.shell(guard + "\necho start", "start"), expected)

    def test_manual_ap_advertises_without_seeding_or_selecting_a_network(self):
        head = self.init.index("    vm_ssid=Youdao-VM")
        block = self.init[head:self.init.index("\nAPCONF", head) + 7]
        block = block.replace("$TARGET/root/.vm/ap/hostapd.conf", "hostapd.conf")
        conf = self.work / "hostapd.conf"
        self.shell("ADAPT_AP_MANUAL=1\nAP=\n" + block)
        self.assertIn("ssid=Youdao-VM-Manual", conf.read_text().splitlines())
        seed = self.init.split('if [ "$ssid" = Youdao-VM ]; then', 1)[1].split("\nfi\n", 1)[0]
        seed = seed.replace("/userdata/cfg/wpa_supplicant.conf /data/cfg/wpa_supplicant.conf",
                            "saved.conf").replace("/usr/sbin/wpa_cli", "echo")
        cfg = self.work / "saved.conf"
        cfg.write_text("# keep previous settings\n")
        self.assertFalse(self.shell('ssid=Youdao-VM-Manual\nif [ "$ssid" = Youdao-VM ]; then' +
                                    seed + "\nfi"))
        self.assertEqual(cfg.read_text(), "# keep previous settings\n")
        link = self.init.split("<<'LINKEOF'\n", 1)[1].split("\nLINKEOF", 1)[0]
        prefix = link.split("# S45vm-wifi", 1)[0].replace("/root/.vm/ap/hostapd.conf", "hostapd.conf")
        self.assertFalse(self.shell(prefix + "\necho joined", "connect"))
        self.shell("ADAPT_AP_MANUAL=1\nAP=1\n" + block)
        self.assertIn("ssid=Youdao-VM", conf.read_text().splitlines())
        self.assertEqual(self.shell(prefix + "\necho joined", "connect"), "joined\n")

    def station(self, state, name="Youdao-VM"):
        hook = self.init.split("<<'LINKEOF'\n", 1)[1].split("\nLINKEOF", 1)[0]
        subprocess.run([SHELL, "-n"], input=hook, text=True, check=True)
        hook = hook.split("# keep it alive", 1)[0]
        hook = hook.replace("/sys/class/net/wlan0", ".").replace("/dev/.vm-wifi-pending", "pending")
        hook = hook.replace("/dev/kmsg", "kmsg").replace("/root/.vm/ap/hostapd.conf", "./ap.conf")
        hook = hook[:hook.index('WPA=""')] + 'WPA=fake_wpa\n' + hook[hook.index('n=0\nwhile [ $n -lt 60 ]'):]
        # Use a fresh "lease" as soon as the slower S45 worker finishes.
        fake = r"""
mkdir pending
sleep() { echo waited; rmdir pending; }
fake_wpa() {
    case "$4" in
        status) printf 'ssid=%s\nwpa_state=%s\n' "$ssid" "$state" ;;
        list_networks) printf '3\tYoudao-VM\tany\n' ;;
        *) echo "$4" >> commands ;;
    esac
}
ip() { echo "inet 10.201.126.133/24"; }
udhcpc() { echo dhcp >> commands; }
ifconfig() { echo static >> commands; }
ssid=$2
state=$3
"""
        self.assertEqual(self.shell(fake + hook, "connect", name, state), "waited\n")
        self.assertIn("10.201.126.133", (self.work / "kmsg").read_text())
        commands = self.work / "commands"
        return commands.read_text().splitlines() if commands.exists() else []

    def test_active_station_keeps_link_and_lease(self):
        self.assertEqual(self.station("COMPLETED"), [])

    def test_idle_station_still_selects_ap(self):
        self.assertEqual(self.station("SCANNING"), ["select_network", "reassociate"])
