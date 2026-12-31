"""Cache the Debian appliance's own kernel after a successful developer session."""
import hashlib
import json
import re
import stat


# Only the temporary export disk is guest writable. Never use guest filenames.
LIMIT = 128 * 1024 * 1024
FILES = ("vmlinuz-dev-amd64", "initrd.img-dev-amd64")


def _identity(path):
    info = path.stat()
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def _read_export(path, temp):
    with path.open("rb") as src:
        header = src.readline(256)
        match = re.fullmatch(rb"(\d{1,9}) (\d{1,9}) ([0-9a-f]{64}) ([0-9a-f]{64})\n", header)
        if not match:
            raise ValueError("未取得 Debian 启动文件")
        sizes = [int(x) for x in match.groups()[:2]]
        hashes = [x.decode("ascii") for x in match.groups()[2:]]
        if not all(sizes) or sum(sizes) + len(header) > LIMIT:
            raise ValueError("Debian 启动文件大小异常")
        for name, size, digest in zip(FILES, sizes, hashes):
            # 逐块校验并暂存两个文件。整对通过后才会替换缓存。
            check = hashlib.sha256()
            with (temp / name).open("xb") as out:
                while size:
                    chunk = src.read(min(size, 512 * 1024))
                    if not chunk:
                        raise ValueError("Debian 启动文件不完整")
                    check.update(chunk)
                    out.write(chunk)
                    size -= len(chunk)
            if check.hexdigest() != digest:
                raise ValueError("Debian 启动文件校验失败")
    return hashes


class DevBoot:
    """Only reuse pairs from this appliance and packs whose dependencies were prepared."""

    def __init__(self, temp, system, image, pack):
        self.temp = temp
        self.system = system
        self.image = image
        self.pack = pack
        self.folder = system.parent / "dev-boot"
        self.stamp = self.folder / "ready.json"
        self.export = None
        self.previous = {}

    def _source(self):
        return [_identity(self.system), _identity(self.image)]

    def _check_paths(self):
        # 拒绝符号链接、目录联接和设备文件，防止把缓存写到其它目录。
        for item in (self.folder, self.stamp, *(self.folder / name for name in FILES)):
            try:
                info = item.lstat()
            except FileNotFoundError:
                continue
            expected = stat.S_ISDIR if item == self.folder else stat.S_ISREG
            if (not expected(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError(f"直启缓存路径异常，已跳过 {item.name}")

    def _valid(self):
        try:
            self._check_paths()
            if self.stamp.stat().st_size > 8192:
                return False
            metadata = json.loads(self.stamp.read_bytes())
            if not isinstance(metadata, dict) or metadata.get("source") != self._source():
                return False
            packs = metadata.get("packs")
            if not isinstance(packs, list) or not all(isinstance(p, str) for p in packs):
                return False
            hashes = []
            for name in FILES:
                path = self.folder / name
                if not 0 < path.stat().st_size <= LIMIT:
                    return False
                with path.open("rb") as file:
                    hashes.append(hashlib.file_digest(file, "sha256").hexdigest())
            if hashes != metadata.get("hashes"):
                return False
            self.previous = metadata
            return self.pack in packs
        except (OSError, ValueError, RecursionError):
            return False

    def prepare(self):
        if self._valid():
            return self.folder
        self.export = self.temp / "boot.raw"
        with self.export.open("xb") as file:
            file.truncate(LIMIT)
        return None

    def finish(self):
        # Called under the appliance lock only after a frame and clean QEMU exit.
        # Interrupted updates and non-developer boots invalidate the stamp.
        self._check_paths()
        packs = self.previous.get("packs", [])
        if self.export is None:
            # 缓存直启只写临时快照。此时更新来源指纹会错误地认可外部换盘。
            return
        hashes = _read_export(self.export, self.temp)
        if hashes != self.previous.get("hashes"):
            packs = []
        self.folder.mkdir(exist_ok=True)
        for name in FILES:
            (self.temp / name).replace(self.folder / name)
        stamp = self.temp / "ready.json"
        stamp.write_text(json.dumps({"source": self._source(), "hashes": hashes,
                                     "packs": sorted(set(packs + [self.pack]))}), encoding="utf8")
        stamp.replace(self.stamp)
