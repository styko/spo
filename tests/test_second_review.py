"""One test per finding of the third code review."""
import datetime as dt
import errno
import io
import os
import signal

import pytest
from helpers import box, jpeg, set_mtime

from spo import apply as ap
from spo import metadata
from spo.cli import run_job
from spo.places import locate

D = dt.datetime
DAY = D(2024, 2, 5)
OUT = "2024/Misc-01.02-29.02/IMG_1.jpg"


@pytest.fixture
def mover(world):
    world.config["mode"] = "move"
    return world


@pytest.fixture
def two_disks(mover, monkeypatch):
    """Renames between source and target fail, as between two disks."""
    real = ap._native_rename

    def rename(a, b):
        if a.is_relative_to(mover.src) != b.is_relative_to(mover.src):
            raise OSError(errno.EXDEV, "two disks")
        real(a, b)
    monkeypatch.setattr(ap, "_native_rename", rename)
    return mover


def undo(world, journal):
    with ap.State(world.settings.state_dir) as state:
        return ap.undo(journal, state)


def days(world, numbers, per_day=3, tag="", **kw):
    for n in numbers:
        for i in range(per_day):
            when = D(2026, 5, 1, 9, i) + dt.timedelta(days=n)
            jpeg(world.src / f"IMG_{tag}{n:03}_{i}.jpg", when, salt=f"{tag}{n}-{i}", **kw)


def folders(world):
    return {str(p.parent.relative_to(world.dst)) for p in world.dst.rglob("*.jpg")}


# --- a disk that is not mounted

def test_target_that_is_suddenly_empty_stops_the_job(mover):
    jpeg(mover.src / "IMG_1.jpg", DAY)
    settings = mover.settings
    assert run_job(settings.jobs[0], settings, False)
    mover.dst.rename(mover.root / "disk")
    mover.dst.mkdir()
    jpeg(mover.src / "IMG_2.jpg", DAY)
    with pytest.raises(OSError, match="empty"):
        run_job(settings.jobs[0], settings, False)
    assert mover.tree(mover.src) == ["IMG_2.jpg"]


def test_target_emptied_by_undo_can_be_used_again(mover):
    jpeg(mover.src / "IMG_1.jpg", DAY)
    settings = mover.settings
    run_job(settings.jobs[0], settings, False)
    assert undo(mover, next(settings.state_dir.glob("journal-*"))) == (1, 0)
    assert run_job(settings.jobs[0], settings, False)
    assert mover.tree() == [OUT]


# --- moving between two disks

@pytest.mark.parametrize("name_taken", [False, True])
def test_new_version_that_arrives_before_the_delete_is_kept(two_disks, monkeypatch, name_taken):
    src = jpeg(two_disks.src / "IMG_1.jpg", DAY)
    real = os.rename

    def rename(a, b):
        if str(a) == str(src):  # the very last moment
            src.unlink()
            src.write_text("edited on the phone")
            real(a, b)
            if name_taken:
                src.write_text("and once more")
        else:
            real(a, b)
    monkeypatch.setattr(ap.os, "rename", rename)
    assert two_disks.run().failed == 1
    left = sorted(p.read_text() for p in two_disks.src.iterdir())
    assert left == (["and once more", "edited on the phone"] if name_taken else ["edited on the phone"])
    assert not [p for p in two_disks.src.iterdir() if p.name.startswith(".")]
    assert two_disks.tree() == [OUT]


def test_undo_works_when_the_target_disk_rounds_file_times(two_disks, monkeypatch):
    src = jpeg(two_disks.src / "IMG_1.jpg", DAY)
    os.utime(src, ns=(1707130000123456789, 1707130000123456789))
    real = os.utime
    monkeypatch.setattr(ap.os, "utime", lambda p, ns: real(p, ns=tuple(n // 2_000_000_000 * 2_000_000_000 for n in ns)))
    result = two_disks.run()
    assert result.done == 1
    assert undo(two_disks, result.journal) == (1, 0)
    assert two_disks.tree(two_disks.src) == ["IMG_1.jpg"]


def test_disk_without_a_safe_rename_stops_with_a_clear_message(mover, monkeypatch):
    def no(code):
        def call(*a, **kw):
            raise OSError(code, "injected")
        return call
    for i in range(3):
        jpeg(mover.src / f"IMG_{i}.jpg", DAY)
    monkeypatch.setattr(ap, "_native_rename", no(errno.EINVAL))
    monkeypatch.setattr(ap.os, "link", no(errno.EPERM))
    with pytest.raises(OSError, match="without the risk"):
        mover.run()
    assert len(mover.tree(mover.src)) == 3


# --- undo

@pytest.mark.parametrize("mode", ["copy", "move"])
def test_undo_leaves_what_a_later_run_did(world, mode):
    world.config["mode"] = mode
    for i in range(4):
        jpeg(world.src / f"IMG_{i}.jpg", D(2024, 2, 5, 9, i))
    plan = world.plan()
    del plan.actions[2:]  # as if the run was cut off
    with ap.State(world.settings.state_dir) as state:
        first = ap.apply_plan(plan, mode, state)
    second = world.run()
    assert (first.done, second.done) == (2, 2)
    assert undo(world, first.journal)[0] == 2
    assert len(world.tree()) == 2
    assert undo(world, second.journal) == (2, 0)
    assert (world.tree(), len(world.tree(world.src))) == ([], 4)


def test_undo_of_a_file_whose_move_was_cut_off_before_it_was_noted(mover):
    jpeg(mover.src / "IMG_1.jpg", DAY)
    journal = mover.run().journal
    journal.write_text("".join(line for line in journal.read_text().splitlines(True) if '"done"' not in line))
    assert undo(mover, journal) == (1, 0)


def test_strange_journal_lines_do_not_stop_undo(world):
    jpeg(world.src / "IMG_1.jpg", DAY)
    journal = world.run().journal
    journal.write_text('[1]\n{}\n7\n{"source": 1}\n' + journal.read_text())
    assert undo(world, journal) == (1, 4)


def test_state_is_private(mover):
    jpeg(mover.src / "IMG_1.jpg", DAY)
    mover.run()
    state = mover.settings.state_dir
    assert state.stat().st_mode & 0o077 == 0
    assert [p.name for p in state.iterdir() if p.stat().st_mode & 0o077] == []


# --- strange files in the source

def test_folder_that_can_be_listed_but_not_entered(world):
    if os.getuid() == 0:
        pytest.skip("root can enter every folder")
    jpeg(world.src / "IMG_1.jpg", DAY, salt="1")
    locked = jpeg(world.src / "locked/IMG_2.jpg", DAY, salt="2").parent
    locked.chmod(0o444)
    try:
        plan = world.plan()
    finally:
        locked.chmod(0o755)
    assert [a.source.name for a in plan.actions] == ["IMG_1.jpg"]


def test_named_pipe_does_not_block_the_scan(world):
    os.mkfifo(world.src / "IMG_1.jpg")

    def alarm(*_):
        pytest.fail("the scan hangs")
    old = signal.signal(signal.SIGALRM, alarm)
    signal.alarm(5)
    try:
        assert world.plan().actions == []
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def test_impossible_file_time_is_no_date(world, monkeypatch):
    from spo import planner
    jpeg(world.src / "IMG_1.jpg")
    real = planner.walk

    def walk(*args, **kw):
        for path, stat in real(*args, **kw):
            yield path, os.stat_result([*stat[:8], 300_000_000_000, stat[9]],
                                       {"st_mtime": 3e11, "st_mtime_ns": 300_000_000_000 * 10**9, "st_ctime": 1.0})
    monkeypatch.setattr(planner, "walk", walk)
    assert world.placed() == {"IMG_1.jpg": "to-sort/no-date/IMG_1.jpg"}


def test_file_time_in_the_future_does_not_hold_a_photo_for_years(world):
    set_mtime(jpeg(world.src / "IMG_1.jpg", DAY), D(2031, 1, 1))
    set_mtime(jpeg(world.src / "IMG_2.jpg"), D(2031, 1, 1))
    world.config["min_age_minutes"] = 10
    world.now = D.now() + dt.timedelta(hours=1)
    assert world.placed() == {"IMG_1.jpg": OUT, "IMG_2.jpg": "to-sort/no-date/IMG_2.jpg"}


def test_everything_new_waits_when_our_own_clock_is_behind(world):
    """A Raspberry Pi has no clock of its own and can start with an old date."""
    jpeg(world.src / "IMG_1.jpg", D(2026, 12, 1))
    jpeg(world.src / "IMG_2.jpg")
    jpeg(world.src / "IMG_3.jpg", DAY)
    world.config["min_age_minutes"] = 10
    world.now = D(2025, 6, 1)
    plan = world.plan()
    assert (plan.actions, plan.held) == ([], 3)


def test_box_limit_counts_for_the_whole_video():
    data = b"".join(box(b"moov", box(b"free", b"") * 90_000) for _ in range(10))
    file = io.BytesIO(data)
    metadata._video(file, len(data))
    assert file.tell() < len(data) / 5


def test_twin_of_a_too_new_photo_waits_too(mover):
    new = D(2026, 12, 20)
    jpeg(mover.dst / "2026/Any-20.12/x.jpg", new, salt="same")
    for folder in ("a", "b"):
        jpeg(mover.src / folder / "IMG_1.jpg", new, salt="same")
    plan = mover.plan()
    assert (plan.actions, plan.held) == ([], 2)


# --- names

@pytest.mark.parametrize("gps,country,town", [
    ((46.204, 6.143), "Switzerland", "Geneva"),
    ((47.53, 7.54), "Switzerland", "Basel"),  # a suburb, the nearest town centre is in France
    ((46.194, 6.237), "France", "Annemasse"),  # next to Geneva
    ((31.759, -106.487), "United States", "El Paso"),  # next to Ciudad Juarez
    ((47.614, 7.661), "Germany", None),  # next to Basel
    ((48.573, 7.815), "Germany", None),  # Kehl, next to Strasbourg
    ((48.573, 7.752), "France", "Strasbourg"),
])
def test_country_near_a_border(gps, country, town):
    place = locate(gps)
    assert place[0] == country and town in (None, place[1])


def test_late_photos_join_an_event_longer_than_three_weeks(mover):
    days(mover, range(40))
    mover.run()
    days(mover, (15, 16), tag="late")
    mover.run()
    assert folders(mover) == {"2026/Unnamed-01.05-09.06"}


def test_late_photo_joins_a_long_trip_but_not_a_long_folder_with_another_name(world):
    jpeg(world.dst / "2024/France-Lyon-01.03-10.04/x.jpg", D(2024, 3, 1))
    jpeg(world.dst / "2024/Garden-01.06-10.07/y.jpg", D(2024, 6, 1))
    jpeg(world.src / "IMG_1.jpg", D(2024, 3, 20))
    jpeg(world.src / "IMG_2.jpg", D(2024, 6, 20))
    assert world.placed() == {"IMG_1.jpg": "2024/France-Lyon-01.03-10.04/IMG_1.jpg",
                              "IMG_2.jpg": "2024/Misc-01.06-30.06/IMG_2.jpg"}


@pytest.mark.parametrize("folder", ["Android/media/com.whatsapp/WhatsApp Images", "Videos", "Pictures/Twitter"])
def test_app_folders_are_not_your_names(world, folder):
    jpeg(world.src / folder / "IMG_1.jpg", DAY)
    assert list(world.placed().values()) == [OUT]


def test_pixel_names_are_in_utc_so_the_photo_date_wins(world):
    jpeg(world.src / "PXL_20240229_233000123.jpg", D(2024, 3, 1, 0, 30))
    assert list(world.placed().values()) == ["2024/Misc-01.03-31.03/PXL_20240229_233000123.jpg"]
