"""Capture date, camera and GPS of media files, using only the standard library.

Supports JPEG, HEIC/HEIF, TIFF-based raw files and MP4/MOV/3GP. Broken files give empty metadata.
"""
import datetime as dt
import hashlib
import re
import struct
from dataclasses import dataclass
from pathlib import Path

JPEG = {"jpg", "jpeg"}
HEIF = {"heic", "heif"}
RAW = {"dng", "nef", "cr2", "arw", "tif", "tiff"}
BOXED_VIDEO = {"mp4", "mov", "m4v", "3gp"}
IMAGES = JPEG | HEIF | RAW | {"png", "webp", "gif", "bmp"}
VIDEOS = BOXED_VIDEO | {"avi", "mkv", "mpg", "mpeg", "mts", "wmv"}
MAX_META = 16 << 20
MAX_TEXT = 256
MAX_ENTRIES = 1000  # of any list inside a file; real files have a few dozen

_ISO = re.compile(r"(?<!\d)(\d{4})[-_.]?(\d\d)[-_.]?(\d\d)(?:[-_ T.]*(\d\d)[-_.:]?(\d\d)[-_.:]?(\d\d)(?:\d{3})?)?(?!\d)")
_DMY = re.compile(r"(?<!\d)(\d{1,2})[-_.](\d{1,2})[-_.](\d{4})(?!\d)")


@dataclass(frozen=True)
class Meta:
    taken: dt.datetime | None = None
    make: str | None = None
    gps: tuple[float, float] | None = None
    model: str | None = None


def extension(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def plausible(when: dt.datetime) -> bool:
    return 1990 <= when.year <= dt.datetime.now().year + 1


def name_date(name: str) -> dt.datetime | None:
    """Date written in a file name, or None."""
    name = re.sub(r"\.sync-conflict-\d{8}-\d{6}(-\w+)?", "", name)  # Syncthing adds the conflict's own date
    for m in _ISO.finditer(name):
        try:
            when = dt.datetime(*(int(x or 0) for x in m.groups()))
        except ValueError:
            continue
        if plausible(when):
            return when
    for m in _DMY.finditer(name):
        try:
            when = dt.datetime(int(m[3]), int(m[2]), int(m[1]))
        except ValueError:
            continue
        if plausible(when):
            return when
    return None


def file_hash(path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _position(lat: float, lon: float) -> tuple[float, float] | None:
    """Zero-zero is what devices write when they have no fix."""
    known = abs(lat) > 0.001 or abs(lon) > 0.001
    return (lat, lon) if known and abs(lat) <= 90 and abs(lon) <= 180 else None


def _tiff(at) -> Meta:
    """at(offset, length) returns bytes, so large raw files are not read as a whole."""
    order = at(0, 2)
    if order not in (b"II", b"MM"):
        return Meta()
    e = "<" if order == b"II" else ">"

    def u16(o):
        return struct.unpack(e + "H", at(o, 2))[0]

    def u32(o):
        return struct.unpack(e + "I", at(o, 4))[0]

    def ifd(off, wanted):
        out = {}
        for i in range(min(u16(off), MAX_ENTRIES)):
            entry = at(off + 2 + i * 12, 12)
            if len(entry) < 12:
                break
            tag, typ, count, value = struct.unpack(e + "HHII", entry)
            if tag not in wanted:
                continue
            if typ == 2:
                raw = entry[8:8 + count] if count <= 4 else at(value, min(count, MAX_TEXT))
                out[tag] = raw.split(b"\0")[0].decode("ascii", "ignore").strip()
            elif typ == 4 and count == 1:
                out[tag] = value
            elif typ == 5 and count == 3:
                n = struct.unpack(e + "6I", at(value, 24))
                out[tag] = [n[k] / (n[k + 1] or 1) for k in (0, 2, 4)]
        return out

    def part(pointer, wanted):
        """A broken sub-directory must not lose what the others say."""
        try:
            return ifd(top[pointer], wanted) if isinstance(top.get(pointer), int) else {}
        except (struct.error, ValueError, OverflowError):
            return {}

    top = ifd(u32(4), {0x10F, 0x110, 0x132, 0x8769, 0x8825})
    exif = part(0x8769, {0x9003, 0x9004})
    taken = None
    for text in (exif.get(0x9003), exif.get(0x9004), top.get(0x132)):
        try:
            when = dt.datetime.strptime(str(text)[:19], "%Y:%m:%d %H:%M:%S")
        except ValueError:
            continue
        # Early 2000 is what cameras write when their clock was never set.
        if plausible(when) and not (when.year == 2000 and when.month <= 2):
            taken = when
            break
    gps = None
    g = part(0x8825, {1, 2, 3, 4})
    if isinstance(g.get(2), list) and isinstance(g.get(4), list):
        lat, lon = (v[0] + v[1] / 60 + v[2] / 3600 for v in (g[2], g[4]))
        lat, lon = (-lat if g.get(1) == "S" else lat), (-lon if g.get(3) == "W" else lon)
        gps = _position(lat, lon)
    make, model = (v if isinstance(v, str) and v else None for v in (top.get(0x10F), top.get(0x110)))
    return Meta(taken, make, gps, model)


def _tiff_bytes(b: bytes) -> Meta:
    return _tiff(lambda offset, length: b[offset:offset + length])


def _tiff_file(f) -> Meta:
    def at(offset, length):
        f.seek(offset)
        return f.read(length)
    return _tiff(at)


def _jpeg(f) -> Meta:
    f.read(2)
    for _ in range(MAX_ENTRIES):
        head = f.read(4)
        while head[:2] == b"\xff\xff" and len(head) == 4:  # padding is allowed before a marker
            head = head[1:] + f.read(1)
        if len(head) < 4 or head[0] != 0xFF or head[1] == 0xDA:
            break
        length = struct.unpack(">H", head[2:])[0] - 2
        if length < 0:
            break
        if head[1] == 0xE1:
            body = f.read(length)
            if body.startswith(b"Exif\0\0"):
                return _tiff_bytes(body[6:])
        else:
            f.seek(length, 1)
    return Meta()


def _boxes(f, start, end, budget: list[int]):
    """budget holds how many boxes may still be read, for the whole file."""
    while budget[0] > 0 and start + 8 <= end:
        budget[0] -= 1
        f.seek(start)
        head = f.read(16)
        size, kind = struct.unpack_from(">I4s", head)
        header = 8
        if size == 1:
            size, header = struct.unpack_from(">Q", head, 8)[0], 16
        elif size == 0:
            size = end - start
        if size < header:
            return
        yield kind, start + header, min(start + size, end)
        start += size


def _read(f, start, end) -> bytes:
    f.seek(start)
    return f.read(min(end - start, MAX_META))


def _exif_item_id(d: bytes) -> int | None:
    wide = d[0] != 0
    count, q = (struct.unpack_from(">I", d, 4)[0], 8) if wide else (struct.unpack_from(">H", d, 4)[0], 6)
    for _ in range(count):
        size = struct.unpack_from(">I", d, q)[0]
        if size < 8:
            break
        infe = d[q + 8:q + size]
        if infe[0] == 2 and infe[8:12] == b"Exif":
            return struct.unpack_from(">H", infe, 4)[0]
        if infe[0] == 3 and infe[10:14] == b"Exif":
            return struct.unpack_from(">I", infe, 4)[0]
        q += size
    return None


def _item_location(d: bytes, wanted: int) -> tuple[int, int] | None:
    version, q = d[0], 6
    offset_size, length_size, base_size = d[4] >> 4, d[4] & 15, d[5] >> 4
    index_size = d[5] & 15 if version in (1, 2) else 0

    def take(n):
        nonlocal q
        if q + n > len(d):
            raise ValueError("truncated iloc")
        q += n
        return int.from_bytes(d[q - n:q], "big")

    extents = 0
    for _ in range(take(2 if version < 2 else 4)):
        item = take(2 if version < 2 else 4)
        if version in (1, 2):
            take(2)
        take(2)
        base, found = take(base_size), None
        count = take(2)
        extents += count
        if extents > 100 * MAX_ENTRIES or not length_size:
            raise ValueError("implausible iloc")
        for _ in range(count):
            take(index_size)
            offset, length = take(offset_size), take(length_size)
            found = found or (base + offset, length)
        if item == wanted:
            return found
    return None


def _heif(f, size) -> Meta:
    budget = [100 * MAX_ENTRIES]
    for kind, start, end in _boxes(f, 0, size, budget):
        if kind != b"meta":
            continue
        inner = {k: _read(f, s, e) for k, s, e in _boxes(f, start + 4, end, budget) if k in (b"iinf", b"iloc")}
        if len(inner) < 2:
            break
        item = _exif_item_id(inner[b"iinf"])
        place = _item_location(inner[b"iloc"], item) if item is not None else None
        if place:
            b = _read(f, place[0], place[0] + place[1])
            return _tiff_bytes(b[4 + struct.unpack_from(">I", b)[0]:])
    return Meta()


def _video(f, size) -> Meta:
    taken = gps = None
    budget = [100 * MAX_ENTRIES]
    for kind, start, end in _boxes(f, 0, size, budget):
        if kind != b"moov":
            continue
        for k, s, e in _boxes(f, start, end, budget):
            if k == b"mvhd":
                b = _read(f, s, s + 16)
                seconds = struct.unpack_from(">Q" if b[0] else ">I", b, 4)[0]
                if seconds:
                    utc = dt.datetime(1904, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(seconds=seconds)
                    local = utc.astimezone().replace(tzinfo=None)
                    taken = local if plausible(local) else None
            elif k in (b"udta", b"meta") and not gps:
                m = re.search(rb"([+-]\d{1,2}\.\d{3,})([+-]\d{1,3}\.\d{3,})", _read(f, s, e))
                gps = _position(float(m[1]), float(m[2])) if m else None
    return Meta(taken, None, gps)


def read_meta(path) -> Meta:
    """Metadata of one file. Raises OSError if it can't be read; broken content gives Meta()."""
    path = Path(path)
    ext = extension(path.name)
    with open(path, "rb") as f:
        try:
            if ext in JPEG:
                return _jpeg(f)
            if ext in HEIF:
                return _heif(f, path.stat().st_size)
            if ext in RAW:
                return _tiff_file(f)
            if ext in BOXED_VIDEO:
                return _video(f, path.stat().st_size)
        except (struct.error, IndexError, ValueError, OverflowError):
            pass
    return Meta()