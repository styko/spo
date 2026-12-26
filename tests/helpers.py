"""Build tiny but valid media files, so tests need no imaging library."""
import datetime as dt
import json
import os
import struct
from pathlib import Path


def _ifd(entries, start):
    """entries: (tag, type, count, payload bytes). Returns the IFD plus its overflow data."""
    head = struct.pack("<H", len(entries))
    data_at = start + 2 + 12 * len(entries) + 4
    extra = b""
    for tag, typ, count, raw in entries:
        if len(raw) <= 4:
            value = raw.ljust(4, b"\0")
        else:
            value = struct.pack("<I", data_at + len(extra))
            extra += raw
        head += struct.pack("<HHI", tag, typ, count) + value
    return head + b"\0\0\0\0" + extra


def _dms(value):
    value = abs(value)
    deg = int(value)
    minutes = int((value - deg) * 60)
    seconds = round(((value - deg) * 60 - minutes) * 60 * 1000)
    return struct.pack("<6I", deg, 1, minutes, 1, seconds, 1000)


def tiff(taken=None, make=None, gps=None, model=None):
    def build(exif_at, gps_at):
        entries = []
        if make:
            raw = make.encode() + b"\0"
            entries.append((0x10F, 2, len(raw), raw))
        if model:
            raw = model.encode() + b"\0"
            entries.append((0x110, 2, len(raw), raw))
        if taken:
            entries.append((0x8769, 4, 1, struct.pack("<I", exif_at)))
        if gps:
            entries.append((0x8825, 4, 1, struct.pack("<I", gps_at)))
        return _ifd(entries, 8)

    exif_at = 8 + len(build(0, 0))
    exif = b""
    if taken:
        raw = taken.strftime("%Y:%m:%d %H:%M:%S").encode() + b"\0"
        exif = _ifd([(0x9003, 2, len(raw), raw)], exif_at)
    gps_at = exif_at + len(exif)
    gps_ifd = b""
    if gps:
        gps_ifd = _ifd([
            (1, 2, 2, b"S\0" if gps[0] < 0 else b"N\0"), (2, 5, 3, _dms(gps[0])),
            (3, 2, 2, b"W\0" if gps[1] < 0 else b"E\0"), (4, 5, 3, _dms(gps[1])),
        ], gps_at)
    return b"II*\0" + struct.pack("<I", 8) + build(exif_at, gps_at) + exif + gps_ifd


def jpeg(path, taken=None, make="TestCam", gps=None, salt=None, pad=0, model=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = b"Exif\0\0" + tiff(taken, make, gps, model)
    salt = str(path) if salt is None else salt
    path.write_bytes(b"\xff\xd8\xff\xe1" + struct.pack(">H", len(body) + 2) + body
                     + b"\xff\xda" + salt.encode() + b"x" * pad + b"\xff\xd9")
    return path


def box(kind, payload):
    return struct.pack(">I", len(payload) + 8) + kind + payload


def mp4(path, taken_utc, location=b""):
    seconds = int((taken_utc - dt.datetime(1904, 1, 1)).total_seconds())
    moov = box(b"mvhd", struct.pack(">II", 0, seconds) + b"\0" * 90)
    if location:
        moov += box(b"udta", location)
    Path(path).write_bytes(box(b"ftyp", b"isom") + box(b"mdat", b"v" * 50) + box(b"moov", moov))
    return path


def heic(path, taken, make="Apple"):
    exif = struct.pack(">I", 0) + tiff(taken, make)
    infe = box(b"infe", b"\2\0\0\0" + struct.pack(">HH", 7, 0) + b"Exif\0")
    iinf = box(b"iinf", b"\0\0\0\0" + struct.pack(">H", 1) + infe)

    def meta(offset):
        iloc = box(b"iloc", b"\0\0\0\0\x44\0" + struct.pack(">HHHHII", 1, 7, 0, 1, offset, len(exif)))
        return box(b"meta", b"\0\0\0\0" + iinf + iloc)

    ftyp = box(b"ftyp", b"heic")
    offset = len(ftyp) + len(meta(0)) + 8
    Path(path).write_bytes(ftyp + meta(offset) + box(b"mdat", exif))
    return path


def set_mtime(path, when):
    os.utime(path, (when.timestamp(), when.timestamp()))


def to_toml(config: dict) -> str:
    """Enough TOML for a settings file."""
    def value(v):
        if isinstance(v, dict):
            return "{ " + ", ".join(f"{k} = {value(x)}" for k, x in v.items()) + " }"
        return "[" + ", ".join(map(value, v)) + "]" if isinstance(v, list) else json.dumps(v, ensure_ascii=False)
    lines = [f"{k} = {value(v)}" for k, v in config.items() if k != "job"]
    for job in config["job"]:
        lines += ["[[job]]", *(f"{k} = {value(v)}" for k, v in job.items())]
    return "\n".join(lines) + "\n"
