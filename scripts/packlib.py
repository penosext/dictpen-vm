#!/usr/bin/env python3
"""固件包（`packs/<name>/`）—— 发现、校验、导入导出，以及"包 -> initramfs"的合并。

设计原则（见 `.trae/documents/firmware-packs-design.md`）：

  * **框架不含任何机型**：dpctl / vmgui / initramfs 里不出现具体机器的镜像名、
    面板分辨率、HAL 补丁或平台假设；一台机器的全部会变的东西都放进包里。
  * **包 = 一个目录** `packs/<name>/`：`pack.toml` + `images/` + `patches/`（+ `README.md`）。
  * **启动时选包**：`dpctl up --pack <name>`；本模块把 `patches/**` 与生成的
    `pack.env` 并进这一次启动用的 initrd（框架通用 cpio + 包内容，按哈希缓存）。

包不依赖框架的具体实现：`[platform].runtime` 只是选框架里哪个 boot backend，
框架反过来也不认识任何包。
"""
from __future__ import annotations

import gzip
import hashlib
import io
import itertools
import json
import os
import shutil
import struct
import tarfile
import tempfile
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKS_DIR = os.path.join(ROOT, "packs")

# 包目录里"可传播"（对外分发）的描述性文件。默认这四项 —— 其余的是固件派生物，
# 版权归有道，不外传。包可以用 `pack.toml` 的 `[dist].include` **追加**自己要外传的
# 解释性文件（路径相对包目录），这样就不必回来改 `scripts/package.py`。
# 顺序纪律：`*.img` / `*.so` / `*.pem` / `id_*` 的硬拦截**优先于声明**（见 package.py）。
DIST_DEFAULT = ("pack.toml", "README.md", "cfg.json.overrides", "touchbridge.pl")


class PackError(Exception):
    """包缺失 / 解析失败 / 校验不过。"""


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
# md5 按 (路径, 大小, mtime) 记忆 —— 同一份镜像在一轮体检里要被问好几次
# （pack_report 的 [checks] + ensure_initrd 的指纹），重算一次就是读一遍 GB。
_MD5_CACHE: dict = {}


def _md5_key(path):
    st = os.stat(path)
    return os.path.abspath(path), st.st_size, st.st_mtime_ns


def md5_of(path, chunk=1 << 20):
    key = _md5_key(path)
    hit = _MD5_CACHE.get(key)
    if hit is not None:
        return hit
    h = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    digest = h.hexdigest()
    _MD5_CACHE[key] = digest
    return digest


def image_parts(path, size):
    """每个分段覆盖 [size*i//4, size*(i+1)//4)，不省略尾部字节。"""
    from concurrent.futures import ThreadPoolExecutor

    def part(index):
        start = size * index // 4
        remaining = size * (index + 1) // 4 - start
        digest = hashlib.sha256()
        buf = memoryview(bytearray(1 << 20))
        with open(path, "rb", buffering=0) as source:
            source.seek(start)
            while remaining:
                n = source.readinto(buf[:remaining])
                if not n:
                    raise OSError("镜像校验时长度发生变化")
                digest.update(buf[:n])
                remaining -= n
        return digest.hexdigest()

    with ThreadPoolExecutor(max_workers=4) as threads:
        return list(threads.map(part, range(4)))


def _match_parts(path, entry):
    if not isinstance(entry, dict):
        return False
    expected = entry.get("sha256")
    if not isinstance(expected, list) or len(expected) != 4:
        return False

    def identity():
        stat = os.stat(path)
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns

    try:
        before = identity()
        size = before[2]
        return (size > 0 and size == entry.get("bytes")
                and image_parts(path, size) == expected and identity() == before)
    except (OSError, RuntimeError):
        return False


def _resolve(path, base):
    """相对路径相对 base 解析；绝对路径直接用。"""
    if not path:
        return ""
    return os.path.normpath(path if os.path.isabs(path) else os.path.join(base, path))


# --------------------------------------------------------------------------- #
# 包
# --------------------------------------------------------------------------- #
class Pack:
    """一份 `packs/<name>/pack.toml` 解析后的实际路径与开关。"""

    def __init__(self, name, data, directory):
        self.name = name
        self.dir = directory
        self.data = data
        plat = data.get("platform", {})
        img = data.get("image", {})
        disp = data.get("display", {})
        self.note = data.get("note", "")
        self.version = str(data.get("version", ""))
        self.soc = plat.get("soc", "")
        self.runtime = plat.get("runtime", "")
        self.rootfs = _resolve(img.get("rootfs"), self.dir)
        self.boot = _resolve(img.get("boot"), self.dir)
        # 额外只读镜像（例如厂商的 uresource 分区）：按声明顺序作为 /dev/vdc、vdd…
        # 挂给 guest，具体挂到哪由包自己的钩子决定。
        extra = img.get("extra") or []
        if isinstance(extra, str):
            extra = [extra]
        self.extra_images = [_resolve(x, self.dir) for x in extra]
        # 留空 = 用 runtime 的默认内核 / 框架通用 initramfs
        self.kernel = _resolve(plat.get("kernel"), self.dir)
        self.initrd = _resolve(plat.get("initrd"), self.dir)
        self.xres = int(disp.get("xres") or 0)
        self.yres = int(disp.get("yres") or 0)
        # ⚠ `[display].rotation` **仅作记录，客户端不读**（实测：帧本来就是面板方向，
        # 见 `vm/ui-council/90-decisions.md` #56 与 `37-verify-findings.md` V1）。
        # 保留是因为它是设备侧历史事实；但**别以为它会生效** —— 客户的 rotation 来自
        # vmgui 的 DEFAULTS 与 profile。声明本身还同族不自洽（rv1106 三兄弟 0/270/270）。
        self.rotation = int(disp.get("rotation") or 0)
        self.bpp = int(disp.get("bpp") or 0)
        # G1：界面区域（客机帧坐标，未旋转）。缺省 0 = 不裁剪。
        self.ui_x = int(disp.get("ui_x") or 0)
        self.ui_y = int(disp.get("ui_y") or 0)
        self.ui_w = int(disp.get("ui_w") or 0)
        self.ui_h = int(disp.get("ui_h") or 0)
        # RV1106 的 falcon 输出通道序与 bochs 扫描线相反（实测 a6/a7 红蓝颠倒）。
        # 只影响宿主呈现；包内用这一位告诉 vmgui/dpctl 在帧上做 R/B 交换。
        self.swap_rb = bool(disp.get("swap_rb", False))
        # 声卡数量：厂商播放链路按 card 序号打开设备，真机通常不止一块（codec +
        # USB/数字耳机）。VM 默认只挂一块；应用放音需要第二块时由包声明。
        self.audio_cards = max(1, int((data.get("audio", {}) or {}).get("cards") or 1))
        self.adapt = data.get("adapt", {})
        home = self.adapt.get("snapshot_home")
        if isinstance(home, dict):
            h, cuts = home.get("height"), home.get("cuts")
            if (type(h) is not int or not 16 <= h <= self.yres
                    or not isinstance(cuts, list) or len(cuts) not in (2, 3)
                    or any(type(x) is not int for x in cuts)
                    or any(b - a < 8 for a, b in zip([0] + cuts, cuts + [self.xres]))
                    or type(home.get("joined", False)) is not bool):
                raise PackError("snapshot_home 的可见高度或卡片分隔位置无效")
        self.client_profile = (data.get("client", {}) or {}).get("profile", "")
        self.checks = data.get("checks", {}) or {}
        # 状态盘大小（MiB）。留空 = 框架默认。声明存在的理由：overlay 的 upper 层就住在
        # 这块盘上，盘满时 overlay 会退化成只读、所有 guest 适配全部失败。各机器的
        # /userdata 占用差别很大，所以大小该由包自己说。
        self.state_size_mb = int((data.get("state", {}) or {}).get("size_mb") or 0)
        # 可传播清单：包自己声明"允许外传"的**包内相对路径**（见 [dist].include）。
        # 只用于 `scripts/package.py`（打可传播代码包），不影响启动。
        self.dist_include = [str(x).replace("\\", "/")
                             for x in ((data.get("dist", {}) or {}).get("include") or [])]

    # ---- 供 dpctl 使用的派生信息 --------------------------------------- #
    def _fixed_patches(self):
        """包要放进 initrd `/patches/` 的文件：[(guest 路径, 宿主路径, 权限)]。

        只放包**声明了**的东西 —— 没声明的键不会碰 guest 的任何文件。
        框架认识的只是几种"语义"（logo / touchbridge / cfg 覆盖表 / 凭证脚本 /
        覆盖 guest 文件 / 自带钩子），具体内容与目标路径全部由包给出。
        """
        out = []
        for key, dst, mode in (("logo", "logo.fb.gz", 0o644),
                               ("touchbridge", "touchbridge.pl", 0o644),
                               ("cfg_overlay", "cfg.json.overrides", 0o644)):
            rel = self.adapt.get(key)
            if rel:
                out.append(("/patches/" + dst, _resolve(rel, self.dir), mode))
        # 通用"覆盖 guest 文件"：键 = 包内路径，值 = guest 绝对路径。文件在 initrd
        # 里按 basename 平铺（replace.list 也用 basename 指它）。
        for rel in (self.adapt.get("replace") or {}):
            src = _resolve(rel, self.dir)
            out.append(("/patches/" + os.path.basename(src), src, 0o755))
        # 激活凭证脚本是框架自带的通用脚本（所有有道设备共用一份），包只声明开关
        if self.adapt.get("license"):
            out.append(("/patches/restore_license.sh",
                        os.path.join(ROOT, "scripts", "restore_license.sh"), 0o755))
            # SN/UUID 写入器：同样通用，跟 license 挂钩一起装
            out.append(("/patches/write_system_info.sh",
                        os.path.join(ROOT, "scripts", "write_system_info.sh"), 0o755))
        if self.adapt.get("single_slot") or self.adapt.get("fast_swap"):
            out.append(("/patches/hooks/vm-storage.sh",
                        os.path.join(ROOT, "scripts", "vm-storage.sh"), 0o755))
        for rel in self.adapt.get("hooks", []) or []:
            src = _resolve(rel, self.dir)
            out.append(("/patches/hooks/" + os.path.basename(src), src, 0o755))
        return out

    def _extras(self):
        for rel in self.adapt.get("extra", []) or []:
            yield _resolve(rel, self.dir)

    def patch_sources(self):
        """完整的 initrd 输入，保持声明次序、目录内排序和每个文件的权限。"""
        out = self._fixed_patches()
        # 包自带的额外文件树：原样进 /patches/<相对路径>。给 hooks 当"素材"用
        # （如 s6pro 的 dropbear-tree：fixup 钩子把整棵树拷进 guest）。目录递归
        # 展开，树内保持相对结构；单文件按包内文件名平铺（与 replace 的键一致）。
        # 声明式：没写 extra 的包不受影响，框架依旧不含任何机型内容。
        for base in self._extras():
            parent = os.path.dirname(base)
            if os.path.isdir(base):
                for root, dirs, files in os.walk(base):
                    dirs.sort()
                    for fn in sorted(files):
                        p = os.path.join(root, fn)
                        relp = os.path.relpath(p, parent).replace("\\", "/")
                        mode = os.stat(p).st_mode & 0o7777
                        out.append(("/patches/" + relp, p, mode))
            else:
                mode = os.stat(base).st_mode & 0o7777
                out.append(("/patches/" + os.path.basename(base), base, mode))
        return out

    def replace_list(self):
        """`[adapt].replace` -> "patches 下的文件名 guest 绝对路径" 的文本。

        guest 侧通用 init 只按这份表搬运，不关心文件是什么。
        """
        lines = []
        for rel, dest in (self.adapt.get("replace") or {}).items():
            lines.append(f"{os.path.basename(_resolve(rel, self.dir))} {dest}")
        return ("\n".join(lines) + "\n").encode() if lines else b""

    def env(self):
        """guest 侧通用 init 读的 `/pack/pack.env`（键=值）。"""
        lines = [f"PACK={self.name}",
                 f"RUNTIME={self.runtime}",
                 f"VERSION={self.version}",
                 f"PANEL={self.xres}x{self.yres}"]
        for key in ("battery", "license", "ap"):
            if self.adapt.get(key):
                lines.append(f"ADAPT_{key.upper()}=1")
        if self.adapt.get("ap") and self.adapt.get("ap_autoconnect") is False:
            lines.append("ADAPT_AP_MANUAL=1")
        slot = self.adapt.get("single_slot", False)
        if slot is True:
            lines.append("ADAPT_SINGLE_SLOT=1")
        elif slot == "launcher":
            lines.append("ADAPT_SINGLE_SLOT=launcher")
        elif slot is not False:
            raise ValueError("single_slot must be true, false or 'launcher'")
        if self.adapt.get("fast_swap") is True:
            size = self.adapt.get("swap_mib", 256)
            if type(size) is not int or size not in (256, 512):
                raise ValueError("swap_mib must be 256 or 512")
            lines.extend(("ADAPT_FAST_SWAP=1", f"ADAPT_SWAP_MIB={size}"))
        return ("\n".join(lines) + "\n").encode()

    def required_files(self):
        """启动必需、且必须存在的文件：[(用途, 路径)]。

        内核 / initramfs 留空时由 runtime 兜底，这里不算缺失。
        """
        req = [("rootfs", self.rootfs)]
        for dst, src, _ in self.patch_sources():
            req.append((os.path.basename(dst), src))
        return req

    def missing(self, *, quick=False):
        if quick:
            # 控制台首轮只检查已声明的路径。S6/S7 等机型自带数百个文件，
            # Windows 刚解压时递归查询每个权限会让启动按钮灰上几十秒。
            paths = [("rootfs", self.rootfs)]
            paths.extend((os.path.basename(dst), src) for dst, src, _ in self._fixed_patches())
            paths.extend((os.path.basename(src), src) for src in self._extras())
        else:
            paths = self.required_files()
        return [(what, p) for what, p in paths if not p or not os.path.exists(p)]

    def verify_md5(self):
        """体检和打包工具仍按 [checks] 计算整文件 MD5。"""
        return self._verify({})

    def verify_boot(self):
        """仅启动时优先并行校验整份镜像。无配套数据或校验不符时按原 MD5 核对。"""
        table = self.data.get("boot_checks")
        return self._verify(table if isinstance(table, dict) else {})

    def _verify(self, table):
        bad = []
        for rel, spec in self.checks.items():
            want = spec.get("md5") if isinstance(spec, dict) else spec
            if not want:
                continue
            path = _resolve(rel, self.dir)
            if not os.path.exists(path):
                bad.append((rel, want, "(缺文件)"))
            elif not (isinstance(want, str) and _match_parts(path, table.get(want))):
                if isinstance(want, str) and want in table:
                    # 分段不匹配时重新读取，不使用进程内基于时间戳的缓存。
                    with open(path, "rb") as file:
                        got = hashlib.file_digest(file, "md5").hexdigest()
                else:
                    got = md5_of(path)
                if got != want:
                    bad.append((rel, want, got))
        return bad

    def summary(self):
        imgroot = os.path.basename(self.rootfs) or "-"
        panel = f"{self.xres}x{self.yres}" if self.xres and self.yres else "-"
        return (f"{self.name:<12} {self.runtime or '-':<20} {self.soc or '-':<8}"
                f" {panel:<9} {imgroot}")


def pack_names():
    """`packs/` 下的包名（= 含 pack.toml 的目录名）。"""
    if not os.path.isdir(PACKS_DIR):
        return []
    return sorted(d for d in os.listdir(PACKS_DIR)
                  if os.path.isfile(os.path.join(PACKS_DIR, d, "pack.toml")))


def load_pack(name):
    path = os.path.join(PACKS_DIR, name, "pack.toml")
    try:
        with open(path, "rb") as f:
            data = tomllib.loads(f.read().decode("utf-8-sig"))
    except FileNotFoundError:
        raise PackError(f"没有固件包 {name!r}：{path} 不存在")
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise PackError(f"固件包 {name} 的 pack.toml 读取失败: {e}")
    return Pack(name, data, os.path.dirname(path))


EMPTY_ADVICE = ("没有固件包。放一个到 packs/<名字>/（含 pack.toml + images/ + patches/），"
                "或用 `dpctl pack import <文件>` 导入；\n"
                "也可以复制一个现成的 pack.toml 改路径自建一个。")


def pick_pack(name=None):
    """按名字选包；不指定时：只有一个包就用它，否则要求显式指定。"""
    names = pack_names()
    if not names:
        raise PackError(EMPTY_ADVICE)
    if name:
        if name not in names:
            raise PackError(f"未知固件包 {name!r}；可选：{', '.join(names)}")
        return load_pack(name)
    if len(names) == 1:
        return load_pack(names[0])
    raise PackError(f"有多个固件包，请用 --pack 指定：{', '.join(names)}")


def dist_plan():
    """`packs/` 下每个包的"可传播"规则：{包名: {"default": {文件名}, "paths": {包内相对路径}}}。

    `scripts/package.py` 用它决定可传播代码包里带哪些包内文件：

    * `default` —— 历史默认四项，按 **basename** 匹配（任意深度）；
    * `paths`   —— 该包 `[dist].include` 声明的**包内相对路径**。

    包没写 `[dist]` 时只有默认项，产物与引入本机制之前逐项一致；包读不出来
    （pack.toml 缺失/坏掉）时也只给默认项，不额外放行任何文件。
    """
    plan = {}
    for name in pack_names():
        paths = set()
        try:
            paths = set(load_pack(name).dist_include)
        except PackError:
            pass
        plan[name] = {"default": set(DIST_DEFAULT), "paths": paths}
    return plan


# --------------------------------------------------------------------------- #
# 导入 / 导出（单文件 .dpm = tar.gz）
# --------------------------------------------------------------------------- #
def _shared_files(pack):
    """只导出本包实际使用的共享文件。竖屏启动图无需附带 Weston。"""
    try:
        sources = pack.patch_sources()
    except OSError:                              # 缺文件不该拦住整包导出
        return []
    files = set()
    for _dst, src, _mode in sources:
        try:
            rel = os.path.relpath(src, PACKS_DIR)
        except ValueError:                       # 不同盘符
            continue
        if rel.startswith("_shared" + os.sep) and os.path.isfile(src):
            files.add(rel)
    return sorted(files)


def export_pack(name, out):
    pack = load_pack(name)
    out = out if os.path.isabs(out) else os.path.join(ROOT, out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with tarfile.open(out, "w:gz") as tf:
        tf.add(pack.dir, arcname=pack.name)
        for rel in _shared_files(pack):
            tf.add(os.path.join(PACKS_DIR, rel), arcname=rel, recursive=False)
    return out


def import_pack(archive, force=False):
    archive = archive if os.path.isabs(archive) else os.path.join(ROOT, archive)
    if not os.path.exists(archive):
        raise PackError(f"没有这个包文件：{archive}")
    os.makedirs(PACKS_DIR, exist_ok=True)
    with tarfile.open(archive, "r:*") as tf:
        tops = {m.name.split("/")[0] for m in tf.getmembers() if m.name.strip("/")}
        packs = tops - {"_shared"}               # 共享素材可以和包一起导出
        if len(packs) != 1:
            raise PackError(f"{os.path.basename(archive)} 顶层不是单独一个包目录：{sorted(tops)}")
        name = packs.pop()
        dest = os.path.join(PACKS_DIR, name)
        if os.path.exists(dest) and not force:
            raise PackError(f"包 {name} 已存在（加 --force 覆盖）")
        tf.extractall(PACKS_DIR, filter="data")
    return name


# --------------------------------------------------------------------------- #
# 面板 EDID（由包的面板参数生成，框架里没有分辨率常量）
# --------------------------------------------------------------------------- #
def _dtd(ha, va, vb=None):
    """一个 ~60Hz 的 18 字节 detailed timing descriptor。"""
    hb, hf, hs = 100, 16, 40
    if vb is None:
        vb = max(10, va // 6)
    vf, vs = 3, 2
    clock = max(1, (ha + hb) * (va + vb) * 60 // 10000)
    return bytes([
        clock & 0xFF, clock >> 8,
        ha & 0xFF, hb & 0xFF, ((ha >> 8) << 4) | (hb >> 8),
        va & 0xFF, vb & 0xFF, ((va >> 8) << 4) | (vb >> 8),
        hf & 0xFF, hs & 0xFF,
        ((vf & 0xF) << 4) | (vs & 0xF), 0,
        90, 27, 0,                         # 显示尺寸（mm）
        0, 0, 0x1E,                        # digital separate sync, +H +V
    ])


def build_edid(w, h):
    """EDID 1.4，首选模式 = 包声明的面板尺寸。

    guest 的 DRM 只提供通用模式表，falcon 会按 640x480 建 fb（UI 缩在角落、
    窗口尺寸也不对），所以要把面板尺寸喂给内核。异形尺寸的单个 timing 会被内核
    当 BAD 剔除，于是给三个 vblank 不同的等价 timing，让其中一个活下来。
    """
    modes = ((w, h, 40), (w, h, 56), (w, h, 72))
    edid = bytearray(b"\x00\xff\xff\xff\xff\xff\xff\x00")
    edid += bytes([0x64, 0x8F])           # manufacturer
    edid += (1).to_bytes(2, "little")
    edid += (1).to_bytes(4, "little")
    edid += bytes([1, 2021 - 1990, 1, 4])  # week, year, EDID 1.4
    edid += bytes([0xA0, 9, 3, 0x78, 0x0A])
    edid += bytes([0xEE, 0x91, 0xA3, 0x54, 0x4C, 0x99, 0x26, 0x0F, 0x50, 0x54])
    edid += bytes(3)
    edid += bytes([0x01, 0x01] * 8)
    n = 0
    for mode in modes[:3]:
        edid += _dtd(*mode)
        n += 1
    edid += bytes([0x00, 0x00, 0x00, 0xFD, 0x00, 50, 75, 30, 80, 8,
                   0x00, 0x0A] + [0x20] * 6)
    n += 1
    edid += bytes([0, 0, 0, 0x10] + [0] * 14) * (4 - n)
    edid += bytes([0])
    edid += bytes([(-sum(edid)) & 0xFF])
    assert len(edid) == 128, len(edid)
    return bytes(edid)


# --------------------------------------------------------------------------- #
# cpio（newc）：读、写、合并 —— 把包并进框架的通用 initramfs
# --------------------------------------------------------------------------- #
def read_cpio(raw):
    """newc cpio -> [(name, mode, data, nlink)]（到 TRAILER 为止）。"""
    entries, i, n = [], 0, len(raw)
    while i + 110 <= n:
        if raw[i:i + 6] != b"070701":
            break
        f = [int(raw[i + 6 + 8 * k:i + 14 + 8 * k], 16) for k in range(13)]
        (_, mode, _, _, nlink, _, size, _, _, _, _, namelen, _) = f
        i += 110
        # 旧版框架给 TRAILER!!! 写了全零字段。读取旧包时不把它当作空路径文件。
        if namelen == 0:
            break
        name = raw[i:i + namelen - 1].decode("utf-8", "replace")
        i += namelen
        i += (4 - i % 4) % 4
        data = raw[i:i + size]
        i += size
        i += (4 - i % 4) % 4
        if name == "TRAILER!!!":
            break
        entries.append((name, mode, data, nlink))
    return entries


def write_cpio(entries):
    out = bytearray()
    # newc 的 c_namesize 包括结尾的 NUL，结束条目也一样。按 UTF-8 字节计数。
    records = itertools.chain(entries, [("TRAILER!!!", 0, b"", 1)])
    for ino, (name, mode, data, nlink) in enumerate(records, 101):
        path = name.encode("utf-8") + b"\0"
        fields = (ino, mode, 0, 0, nlink, 0, len(data), 0, 0, 0, 0, len(path), 0)
        out += b"070701" + "".join(f"{v:08X}" for v in fields).encode()
        out += path
        out += b"\0" * (-len(out) % 4)
        out += data
        out += b"\0" * (-len(data) % 4)
    return bytes(out)


def _merge_entries(base, extra):
    """extra 覆盖 base 里的同名项，并自动补齐父目录。"""
    out = {name: (mode, data, nlink) for name, mode, data, nlink in base}
    for name, mode, data, nlink in extra:
        parts = name.split("/")
        for k in range(1, len(parts)):
            parent = "/".join(parts[:k])
            if parent and parent not in out:
                out[parent] = (0o40755, b"", 2)
        out[name] = (mode, data, nlink)
    return [(name, mode, data, nlink) for name, (mode, data, nlink) in out.items()]


def merge_initramfs(base_gz_path, extra_entries, *, compress=True):
    """合入包条目。整机内核可以直接读取 newc，保留 gzip 以兼容已有工具。"""
    with open(base_gz_path, "rb") as f:
        raw = gzip.decompress(f.read())
    merged = _merge_entries(read_cpio(raw), extra_entries)
    cpio = write_cpio(merged)
    return gzip.compress(cpio, 6) if compress else cpio


def _patch_digests(sources):
    """Only start readers for large Windows payloads with many cache misses."""
    if os.name != "nt" or not isinstance(sources, (list, tuple)) or len(sources) < 128:
        return {}
    known = {src: _MD5_CACHE.get(_md5_key(src)) for _, src, _ in sources}
    missing = [src for src, digest in known.items() if digest is None]
    if len(missing) >= 128:
        from concurrent.futures import ThreadPoolExecutor
        try:
            with ThreadPoolExecutor(max_workers=4) as readers:
                known.update(zip(missing, readers.map(md5_of, missing)))
        except RuntimeError:
            pass  # If workers are unavailable the caller reads remaining files serially.
    return known


def pack_signature(pack, sources=None):
    """包内容的指纹（换包/改包就该重建 initrd）。"""
    h = hashlib.sha256()
    with open(os.path.join(pack.dir, "pack.toml"), "rb") as f:
        h.update(f.read())
    sources = pack.patch_sources() if sources is None else sources
    try:
        known = _patch_digests(sources)
        # Always preserve the original order, modes and repeated destinations.
        for dst, src, mode in sources:
            h.update(dst.encode())
            h.update(struct.pack("<I", mode))
            h.update((known.get(src) or md5_of(src)).encode())
    except FileNotFoundError as exc:
        raise PackError(f"包 {pack.name} 缺文件：{exc.filename}") from exc
    return h.hexdigest()


def ensure_initrd(pack, base_initrd, runtime_extra, vm_dir, *, compress=True):
    """组装并缓存整机启动镜像。两种编码使用独立的缓存和元数据。"""
    os.makedirs(vm_dir, exist_ok=True)
    suffix = ".cpio.gz" if compress else ".cpio"
    out = os.path.join(vm_dir, f"initrd-{pack.name}{suffix}")
    meta_path = out + ".meta.json"

    # 哈希命中时不把整个补丁树、预设 AMR 再读进内存。复用同一份文件清单。
    sources = pack.patch_sources()
    runtime_extra = tuple(runtime_extra or ())
    sig = {"format": 2, "base": md5_of(base_initrd), "pack": pack_signature(pack, sources),
           # 附加项的内容和元数据都影响生成的 newc 记录。
           "extra": hashlib.sha256(b"".join(
               name.encode() + b"\0" + struct.pack("<II", mode, nlink) + hashlib.sha256(data).digest()
               for name, mode, data, nlink in runtime_extra)).hexdigest()}
    if os.path.exists(out) and os.path.exists(meta_path):
        try:
            with open(meta_path, encoding="utf-8") as f:
                if json.load(f) == {**sig, "size": os.path.getsize(out)}:
                    return out
        except (OSError, ValueError):
            pass
    extra = []
    for dst, src, mode in sources:
        with open(src, "rb") as f:
            extra.append((dst.lstrip("/"), mode | 0o100000, f.read(), 1))
    if pack.xres and pack.yres:
        extra.append(("lib/firmware/edid/pen.bin", 0o100644, build_edid(pack.xres, pack.yres), 1))
    extra.append(("pack/pack.env", 0o100644, pack.env(), 1))
    rl = pack.replace_list()
    if rl:
        extra.append(("patches/replace.list", 0o100644, rl, 1))
    extra.extend(runtime_extra)

    # 组装失败不能截断上次可用的镜像。命中时还要排除中断写入留下的短文件。
    payload = merge_initramfs(base_initrd, extra, compress=compress)
    tmp = tempfile.NamedTemporaryFile(dir=vm_dir, prefix="initrd-", delete=False)
    try:
        with tmp:
            tmp.write(payload)
        # 即使新旧镜像大小相同，也不能让旧签名误认新文件。
        try:
            os.remove(meta_path)
        except FileNotFoundError:
            pass
        os.replace(tmp.name, out)
    finally:
        try:
            os.remove(tmp.name)
        except FileNotFoundError:
            pass
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump({**sig, "size": len(payload)}, f)
    return out


def copy_into_pack(name, src, dest_rel):
    """把宿主文件放进包里（自建包/迁移时用）。"""
    dest = os.path.join(PACKS_DIR, name, dest_rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copy2(src, dest)
    return dest


def open_archive(path):
    """给调用方按需读取包文件（导出校验等）。"""
    return io.open(path, "rb")
