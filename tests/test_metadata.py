import datetime as dt

import pytest
from helpers import heic, jpeg, mp4

from spo.metadata import name_date, read_meta

T = dt.datetime(2024, 7, 5, 14, 30, 1)


def test_jpeg_date_make_and_gps(tmp_path):
    meta = read_meta(jpeg(tmp_path / "a.jpg", T, "Canon", (-33.5, 18.25)))
    assert (meta.taken, meta.make) == (T, "Canon")
    assert meta.gps == pytest.approx((-33.5, 18.25), abs=1e-4)


def test_heic_date(tmp_path):
    assert read_meta(heic(tmp_path / "a.heic", T)).taken == T


def test_mp4_time_is_converted_from_utc_to_local(tmp_path, monkeypatch):
    import time
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    try:
        meta = read_meta(mp4(tmp_path / "a.mp4", T, b"+45.7000+004.8000/"))
        assert meta.taken == T + dt.timedelta(hours=2)
        assert meta.gps == pytest.approx((45.7, 4.8))
    finally:
        monkeypatch.undo()
        time.tzset()


def test_unset_camera_clock_is_not_a_date(tmp_path):
    assert read_meta(jpeg(tmp_path / "a.jpg", dt.datetime(2000, 1, 1, 0, 3))).taken is None


@pytest.mark.parametrize("data", [b"", b"\xff\xd8", b"\xff\xd8\xff\xe1\x00", b"junk" * 50,
                                  b"\xff\xd8\xff\xe1\x00\x20Exif\0\0II*\0\xff\xff\xff\x7f"])
@pytest.mark.parametrize("ext", ["jpg", "heic", "mp4", "nef"])
def test_corrupt_files_give_empty_metadata(tmp_path, data, ext):
    path = tmp_path / f"a.{ext}"
    path.write_bytes(data)
    assert read_meta(path).taken is None


@pytest.mark.parametrize("name,expected", [
    ("20240705_143001.jpg", T),
    ("20240705_143001(0).heic", T),
    ("PXL_20240705_143001123.jpg", T),
    ("IMG-20240705-WA0001.jpg", dt.datetime(2024, 7, 5)),
    ("photo 05.07.2024.jpg", dt.datetime(2024, 7, 5)),
    ("IMG_1234.jpg", None),
    ("17247_1188884637671_1094997716_30478569_547338_n.jpg", None),
    ("20249999_000000.jpg", None),
])
def test_name_date(name, expected):
    assert name_date(name) == expected
