"""Read the fbdev shim's visible page without publishing a pending page flip."""
import re


def frame_pages(directory, size, height):
    """FBIOPAN_DISPLAY publishes a completed page. Keep both pages for writers that never pan."""
    try:
        meta = directory / "vfb0.meta"
        before = meta.read_bytes()
        # vfb.c truncates the old metadata before writing the next record.
        match = re.search(rb"\nyoffset=(\d{1,10})\nxoffset=\d{1,10}\nseq=(\d{1,10})\n\Z", before)
        if not match:
            return b"", b""
        offset, seq = map(int, match.groups())
        with (directory / "vfb0").open("rb", buffering=0) as stream:
            if seq and offset in (0, height):
                if offset:
                    stream.seek(size)
                pages = stream.read(size), b""
            else:
                pages = stream.read(size), stream.read(size)
        if before == meta.read_bytes():
            return pages
    except FileNotFoundError:
        pass  # The shim hasn't finished opening the display yet.
    return b"", b""
