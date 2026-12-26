"""One test per way a photo could get lost, misfiled or stuck, found in the first code review."""
import datetime as dt
import errno
import io
import os
import struct
import time
import unicodedata
from pathlib import Path

import pytest
from helpers import box, jpeg, mp4, set_mtime, tiff

from spo import apply as ap
from spo import metadata, planner
from spo.metadata import name_date, read_meta

D = dt.datetime
DAY = D(2024, 2, 5)
OUT = "2024/Misc-01.02-29.02/IMG_1.jpg"


@pytest.fixture
def mover(world):
    world.config["mode"] = "move"
    return world


def execute(world, plan, mode="move"):
    with ap.State(world.settings.state_dir) as state:
        return ap.apply_plan(plan, mode, state)


def undo(world, journal):
    with ap.State(world.settings.state_dir) as state:
        return ap.undo(journal, state)


# --- losing or overwriting photos

@pytest.mark.parametrize("mode", ["copy", "move"])
def test_file_that_appears_at_the_last_moment_is_not_overwritten(world, monkeypatch, mode):
    world.config["mode"] = mode
    jpeg(world.src / "IMG_1.jpg", DAY)
    real = ap._native_rename

    def late(a, b):
        if str(b).endswith("IMG_1.jpg"):
            open(b, "w").write("from another device")
        return real(a, b)
    monkeypatch.setattr(ap, "_native_rename", late)
    assert world.run().failed == 1
    assert (world.dst / OUT).read_text() == "from another device"
    assert (world.src / "IMG_1.jpg").exists()


def fail_with(code):
    def call(*args, **kw):
        raise OSError(code, "injected")
    return call


def test_native_rename_never_replaces(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text("a")
    b.write_text("b")
    with pytest.raises(FileExistsError):
        ap._rename_new(a, b)
    assert (a.read_text(), b.read_text()) == ("a", "b")


def test_without_native_rename_hard_links_are_used(mover, monkeypatch):
    jpeg(mover.src / "IMG_1.jpg", DAY)
    monkeypatch.setattr(ap, "_native_rename", fail_with(errno.EINVAL))
    assert mover.run().done == 1
    assert (mover.tree(), mover.tree(mover.src)) == ([OUT], [])


def test_without_any_safe_rename_the_photo_stays(mover, monkeypatch):
    jpeg(mover.src / "IMG_1.jpg", DAY)
    monkeypatch.setattr(ap, "_native_rename", fail_with(errno.EINVAL))
    monkeypatch.setattr(ap.os, "link", fail_with(errno.EPERM))
    with pytest.raises(OSError):
        mover.run()
    assert (mover.tree(), mover.tree(mover.src)) == ([], ["IMG_1.jpg"])


def test_source_deleted_between_link_and_unlink_leaves_the_target(mover, monkeypatch):
    jpeg(mover.src / "IMG_1.jpg", DAY)
    real = os.link

    def link(a, b, **kw):
        real(a, b, **kw)
        os.unlink(a)
    monkeypatch.setattr(ap, "_native_rename", fail_with(errno.EINVAL))
    monkeypatch.setattr(ap.os, "link", link)
    assert mover.run().done == 1
    assert mover.tree() == [OUT]


def test_source_replaced_between_link_and_unlink_is_kept(mover, monkeypatch):
    src = jpeg(mover.src / "IMG_1.jpg", DAY)
    real = os.link

    def link(a, b, **kw):
        real(a, b, **kw)
        if Path(a) == src:
            os.unlink(a)
            Path(a).write_text("new version")
    monkeypatch.setattr(ap, "_native_rename", fail_with(errno.EINVAL))
    monkeypatch.setattr(ap.os, "link", link)
    mover.run()
    assert src.read_text() == "new version"
    assert mover.tree() == [OUT]


@pytest.mark.parametrize("victim", ["keeper", "source"])
def test_duplicate_stays_when_either_file_changes_while_hashing(mover, monkeypatch, victim):
    keeper = jpeg(mover.dst / "2024/Any-05.02/a.jpg", DAY, salt="same")
    src = jpeg(mover.src / "IMG_1.jpg", DAY, salt="same")
    plan = mover.plan()
    real, seen = ap.file_hash, []

    def slow(path):
        digest = real(path)
        seen.append(path)
        if len(seen) == 1 and victim == "keeper":
            keeper.unlink()
        if len(seen) == 2 and victim == "source":
            src.write_text("edited")
        return digest
    monkeypatch.setattr(ap, "file_hash", slow)
    assert execute(mover, plan).failed == 1
    assert src.exists() and not (mover.dst / "to-sort/duplicates/2024-02-05/IMG_1.jpg").exists()


def test_duplicate_stays_when_the_kept_twin_could_not_be_moved(mover):
    for folder in ("Camera", "DCIM"):
        jpeg(mover.src / folder / "IMG_1.jpg", DAY, salt="same")
    plan = mover.plan()
    kept = next(a for a in plan.actions if a.kind == "photo")
    kept.source.unlink()
    assert execute(mover, plan).failed == 2
    assert len(mover.tree(mover.src)) == 1 and mover.tree() == []


def test_duplicate_stays_when_the_copy_in_the_target_is_gone_or_changed(mover):
    for name in ("a", "b"):
        jpeg(mover.dst / f"2024/Any-05.02/{name}.jpg", DAY, salt=name)
        jpeg(mover.src / f"IMG_{name}.jpg", DAY, salt=name)
    plan = mover.plan()
    (mover.dst / "2024/Any-05.02/a.jpg").unlink()
    (mover.dst / "2024/Any-05.02/b.jpg").write_text("changed")
    assert execute(mover, plan).failed == 2
    assert len(mover.tree(mover.src)) == 2


def test_copy_mode_does_not_tick_off_a_duplicate_whose_twin_failed(world):
    for folder in ("Camera", "DCIM"):
        jpeg(world.src / folder / "IMG_1.jpg", DAY, salt="same")
    plan = world.plan()
    next(a for a in plan.actions if a.kind == "photo").source.unlink()
    execute(world, plan, "copy")
    assert len(world.plan().actions) == 1


def test_twin_waits_when_the_kept_file_is_too_new(mover):
    set_mtime(jpeg(mover.src / "Camera/IMG_1.jpg", salt="same"), D(2026, 12, 20))
    set_mtime(jpeg(mover.src / "DCIM/IMG_1.jpg", salt="same"), D(2015, 3, 1))
    plan = mover.plan()
    assert (plan.actions, plan.held) == ([], 2)


def test_the_best_named_twin_is_the_one_that_is_kept(mover):
    jpeg(mover.src / "Download/x.jpg", None, None, salt="same")
    jpeg(mover.src / "Wedding/IMG-20240705-WA0001.jpg", None, None, salt="same")
    assert mover.placed() == {"Wedding/IMG-20240705-WA0001.jpg": "2024/Wedding-05.07/IMG-20240705-WA0001.jpg",
                              "Download/x.jpg": "to-sort/duplicates/2024-07-05/x.jpg"}


def test_twin_of_a_review_file_goes_to_the_same_review_folder(mover):
    old = D(2024, 1, 1)
    for name in ("a.jpg", "b.jpg"):
        set_mtime(jpeg(mover.src / name, None, None, salt="same"), old)
    assert set(mover.placed().values()) == {"to-sort/unsure/undated/a.jpg", "to-sort/unsure/undated/b.jpg"}


def test_changed_source_is_not_moved(mover):
    src = jpeg(mover.src / "IMG_1.jpg", DAY)
    plan = mover.plan()
    src.write_text("edited")
    assert execute(mover, plan).failed == 1
    assert src.read_text() == "edited"


# --- journal and undo

def test_journal_is_on_disk_before_the_first_move(mover, monkeypatch):
    jpeg(mover.src / "IMG_1.jpg", DAY)
    events = []
    real_sync, real_rename = os.fsync, ap._native_rename
    monkeypatch.setattr(ap.os, "fsync", lambda fd: (events.append("sync"), real_sync(fd))[1])
    monkeypatch.setattr(ap, "_native_rename", lambda a, b: (events.append("move"), real_rename(a, b))[1])
    mover.run()
    assert events[:3] == ["sync", "sync", "move"]


def test_cross_disk_move_syncs_the_folder_before_deleting_the_source(mover, monkeypatch):
    src = jpeg(mover.src / "IMG_1.jpg", DAY)
    synced = []
    real = ap._sync_folder
    monkeypatch.setattr(ap, "_sync_folder", lambda p: (synced.append((p, src.exists())), real(p))[1])
    real_rename = ap._native_rename

    def rename(a, b):
        if str(a) == str(src):
            raise OSError(errno.EXDEV, "x")
        return real_rename(a, b)
    monkeypatch.setattr(ap, "_native_rename", rename)
    assert mover.run().done == 1
    assert ((mover.dst / OUT).parent, True) in synced
    assert not src.exists()


def test_undo_of_a_copy_keeps_it_when_the_source_was_edited(world):
    src = jpeg(world.src / "IMG_1.jpg", DAY)
    result = world.run()
    src.write_text("edited")
    assert undo(world, result.journal) == (0, 1)
    assert (world.dst / OUT).exists()


@pytest.mark.parametrize("mode", ["copy", "move"])
def test_undo_reports_files_that_are_no_longer_there(world, mode):
    world.config["mode"] = mode
    jpeg(world.src / "IMG_1.jpg", DAY)
    result = world.run()
    (world.dst / OUT).parent.rename(world.dst / "2024/Winter-05.02")
    assert undo(world, result.journal) == (0, 1)


def test_undo_continues_past_a_broken_line(world):
    jpeg(world.src / "IMG_1.jpg", DAY)
    result = world.run()
    result.journal.write_text('{"mode": "co\n' + result.journal.read_text())
    assert undo(world, result.journal) == (1, 1)


# --- one bad file must not stop the job

def test_files_that_vanish_or_cannot_be_read_do_not_stop_the_job(world, monkeypatch):
    jpeg(world.dst / "2024/Any-01.01/locked.jpg", D(2024, 1, 1), salt="aaaa")
    for name in ("gone", "ok"):
        jpeg(world.src / f"IMG_{name}.jpg", DAY, salt="aaaa")
    real_meta, real_hash = planner.read_meta, planner.file_hash

    def meta(path):
        if "gone" in path.name:
            path.unlink()
        return real_meta(path)

    def file_hash(path):
        if path.name == "locked.jpg":
            raise PermissionError(errno.EACCES, "no")
        return real_hash(path)
    monkeypatch.setattr(planner, "read_meta", meta)
    monkeypatch.setattr(planner, "file_hash", file_hash)
    assert list(world.placed()) == ["IMG_ok.jpg"]


# --- photos that would wait for ever, or land in the wrong place

def test_one_wrong_date_does_not_hold_a_named_folder(world):
    for i in range(50):
        jpeg(world.src / f"Seaside/IMG_{i}.jpg", D(2024, 8, 5))
    set_mtime(jpeg(world.src / "Seaside/IMG_x.jpg", D(2027, 12, 31)), D(2024, 9, 1))
    assert sum(t.startswith("2024/Seaside-05.08/") for t in world.placed().values()) == 51


@pytest.mark.parametrize("folder", ["Viber", "Recipes"])
def test_folder_that_keeps_getting_photos_does_not_wait_for_ever(world, folder):
    for month in range(1, 13):
        jpeg(world.src / folder / f"IMG_{month}.jpg", D(2026, month, 20))
    plan = world.plan()
    assert (len(plan.actions), plan.held) == (10 + 1, 1)


def test_busy_days_all_year_are_not_one_event(world):
    for i in range(0, 350, 2):
        for n in range(5):
            jpeg(world.src / f"IMG_{i}_{n}.jpg", D(2025, 1, 1) + dt.timedelta(days=i))
    folders = {t.split("/")[1] for t in world.placed().values()}
    assert len(folders) == 12 and all(f.startswith("Misc-") for f in folders)


def test_undated_photo_holds_its_event_only_when_it_is_from_the_same_time(world):
    jpeg(world.src / "Wedding/IMG_1.jpg", D(2026, 11, 20))
    late = set_mtime(jpeg(world.src / "Wedding/IMG_2.jpg"), D(2026, 12, 5))
    assert (world.plan().held, late) == (2, None)
    jpeg(world.src / "Seaside/IMG_3.jpg", DAY)
    set_mtime(jpeg(world.src / "Seaside/IMG_4.jpg"), D(2026, 12, 5))
    plan = world.plan()
    assert ([a.source.name for a in plan.actions], plan.held) == (["IMG_3.jpg"], 3)


def test_kept_file_takes_the_date_of_its_twin(mover):
    jpeg(mover.src / "Wedding/x.jpg", None, None, salt="same")
    jpeg(mover.src / "DCIM/IMG-20240705-WA0001.jpg", None, None, salt="same")
    assert mover.placed()["Wedding/x.jpg"] == "2024/Wedding-05.07/x.jpg"


def test_unreadable_source_folder_does_not_stop_the_job(world, monkeypatch):
    jpeg(world.src / "IMG_1.jpg", DAY)
    (world.src / "lost+found").mkdir()
    real = os.scandir

    def scandir(path):
        if str(path).endswith("lost+found"):
            raise PermissionError(errno.EACCES, "no", str(path))
        return real(path)
    monkeypatch.setattr(planner.os, "scandir", scandir)
    plan = world.plan()
    assert (len(plan.actions), plan.unreadable) == (1, 1)


def test_undo_reports_a_renamed_photo_when_the_source_name_is_in_use_again(mover):
    jpeg(mover.src / "IMG_1.jpg", DAY)
    result = mover.run()
    (mover.dst / OUT).parent.rename(mover.dst / "2024/Winter-05.02")
    (mover.src / "IMG_1.jpg").write_text("new photo")
    assert undo(mover, result.journal) == (0, 1)


def test_undo_resolves_a_photo_left_under_both_names(mover):
    src = jpeg(mover.src / "IMG_1.jpg", DAY)
    result = mover.run()
    os.link(mover.dst / OUT, src)
    assert undo(mover, result.journal) == (1, 0)
    assert (mover.tree(), mover.tree(mover.src)) == ([], ["IMG_1.jpg"])


def test_full_disk_still_names_the_undo_journal(mover, monkeypatch, caplog):
    jpeg(mover.src / "IMG_1.jpg", DAY)
    monkeypatch.setattr(ap, "_native_rename", fail_with(errno.ENOSPC))
    caplog.set_level("INFO")
    with pytest.raises(OSError):
        mover.run()
    assert "journal-" in caplog.text


def test_source_folder_with_another_name_for_misc_is_not_an_event(world):
    jpeg(world.dst / "2024/Misc-01.02-29.02/x.jpg", DAY)
    world.config["misc_names"] = ["Rest"]
    jpeg(world.src / "Rest/IMG_1.jpg", D(2024, 8, 5))
    assert world.placed() == {"Rest/IMG_1.jpg": "2024/Misc-01.08-31.08/IMG_1.jpg"}


def test_smaller_version_with_other_camera_is_a_different_photo(world):
    jpeg(world.dst / "2024/Any-05.02/IMG_1.jpg", DAY, "Canon", pad=1000)
    jpeg(world.src / "IMG_1.jpg", DAY, "Nikon")
    assert world.placed() == {"IMG_1.jpg": "2024/Any-05.02/IMG_1 (2).jpg"}


def test_subfolders_that_differ_only_in_case_or_unicode_form_are_merged(world):
    word = "Fête"
    jpeg(world.dst / "2024" / unicodedata.normalize("NFD", f"{word}-05.02") / "Detail/x.jpg", DAY)
    jpeg(world.src / word / "detail/IMG_1.jpg", DAY)
    jpeg(world.src / word / "DETAIL/IMG_2.jpg", DAY)
    parents = {t.rsplit("/", 1)[0] for t in world.placed().values()}
    assert parents == {unicodedata.normalize("NFD", f"2024/{word}-05.02") + "/Detail"}


def test_move_mode_also_takes_files_that_were_copied_before(world):
    jpeg(world.src / "IMG_1.jpg", DAY)
    world.run()
    world.config["mode"] = "move"
    assert world.placed() == {"IMG_1.jpg": "to-sort/duplicates/2024-02-05/IMG_1.jpg"}


def test_missing_review_folder_outside_the_target_fails(world):
    world.config["review"] = str(world.root / "not-mounted")
    with pytest.raises(FileNotFoundError):
        world.plan()


# --- metadata

def test_long_number_is_not_a_date():
    assert name_date("received_2011122314455667.jpeg") is None


def test_broken_gps_does_not_lose_the_date(tmp_path):
    raw = bytearray(tiff(DAY, "Canon", (45.0, 5.0)))
    at = raw.index(struct.pack("<HHI", 0x8825, 4, 1)) + 8
    raw[at:at + 4] = struct.pack("<I", 0x7FFFFFFF)
    path = tmp_path / "a.tif"
    path.write_bytes(raw)
    assert (read_meta(path).taken, read_meta(path).make) == (DAY, "Canon")


def test_tiff_directory_at_the_end_of_a_large_file(tmp_path):
    raw = tiff(DAY, None)
    count = struct.unpack_from("<H", raw, 8)[0]
    at = 3 << 20
    path = tmp_path / "scan.tif"
    path.write_bytes(raw[:4] + struct.pack("<I", at) + raw[8:] + b"\0" * (at - len(raw))
                     + raw[8:8 + 2 + 12 * count + 4])
    assert read_meta(path).taken == DAY


def test_hostile_heic_and_dng_are_cheap(tmp_path):
    items = b"".join(struct.pack(">HHH", i, 0, 65535) for i in range(3000))
    iloc = box(b"iloc", b"\0\0\0\0\0\0" + struct.pack(">H", 3000) + items)
    infe = box(b"infe", b"\2\0\0\0" + struct.pack(">HH", 65000, 0) + b"Exif\0")
    iinf = box(b"iinf", b"\0\0\0\0" + struct.pack(">H", 1) + infe)
    (tmp_path / "a.heic").write_bytes(box(b"meta", b"\0\0\0\0" + iinf + iloc))
    entries = b"".join(struct.pack("<HHII", i, 2, 1 << 20, 0) for i in range(60000))
    (tmp_path / "a.dng").write_bytes(b"II*\0" + struct.pack("<IH", 8, 60000) + entries)
    start = time.time()
    assert read_meta(tmp_path / "a.heic").taken is None
    assert read_meta(tmp_path / "a.dng").taken is None
    assert time.time() - start < 1


def test_video_without_a_gps_fix_has_no_position(tmp_path):
    assert read_meta(mp4(tmp_path / "a.mp4", DAY, b"+00.0000+000.0000/")).gps is None
    assert read_meta(mp4(tmp_path / "b.mp4", DAY, b"+99.0000+017.0000/")).gps is None


def test_jpeg_with_padding_before_a_marker(tmp_path):
    path = jpeg(tmp_path / "a.jpg", DAY)
    data = path.read_bytes()
    path.write_bytes(data[:2] + b"\xff\xff\xff" + data[2:])
    assert read_meta(path).taken == DAY


def test_video_made_of_tiny_boxes_is_not_read_to_the_end():
    data = box(b"free", b"") * 1_000_000
    file = io.BytesIO(data)
    metadata._video(file, len(data))
    assert file.tell() < len(data) / 5
