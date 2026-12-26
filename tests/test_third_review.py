"""One test per finding of the fourth review round, and the review folders by day."""
import datetime as dt
import errno
import os
import shutil
import sqlite3
import subprocess

import pytest
from helpers import jpeg, set_mtime
from test_apply import cli

from spo import apply as ap
from spo.cli import run_job

D = dt.datetime
DAY = D(2024, 2, 5)
OUT = "2024/Misc-01.02-29.02/IMG_1.jpg"


@pytest.fixture
def mover(world):
    world.config["mode"] = "move"
    return world


@pytest.fixture
def two_disks(mover, monkeypatch):
    real = ap._native_rename

    def rename(a, b):
        if a.is_relative_to(mover.src) != b.is_relative_to(mover.src):
            raise OSError(errno.EXDEV, "two disks")
        real(a, b)
    monkeypatch.setattr(ap, "_native_rename", rename)
    return mover


class Killed(BaseException):
    pass


def job(world, dry_run=False):
    s = world.settings
    return run_job(s.jobs[0], s, dry_run)


def undo(world, journal):
    with ap.State(world.settings.state_dir) as state:
        return ap.undo(journal, state)


def journals(world):
    return sorted(world.settings.state_dir.glob("journal-*"))


def empty(folder):
    for p in folder.iterdir():
        shutil.rmtree(p) if p.is_dir() else p.unlink()


# --- is the disk mounted?

def test_review_folder_outside_the_target_may_be_emptied(mover):
    review = mover.root / "review"
    review.mkdir()
    mover.config["review"] = str(review)
    jpeg(mover.src / "Screenshot_20240205_101010.jpg", None, None)
    assert job(mover)  # only a review file, the target stays empty
    assert job(mover)  # now spo has seen the review folder with files in it
    empty(review)
    jpeg(mover.src / "IMG_1.jpg", DAY)
    assert job(mover)
    empty(review)
    assert job(mover)
    assert mover.tree() == [OUT]


@pytest.mark.parametrize("dry_run", [True, False])
def test_target_that_was_only_looked_at_is_protected_too(mover, dry_run):
    jpeg(mover.dst / "2020/Old-01.01/x.jpg", D(2020, 1, 1))
    job(mover, dry_run)
    empty(mover.dst)
    jpeg(mover.src / "IMG_1.jpg", DAY)
    with pytest.raises(OSError, match="empty"):
        job(mover)
    assert mover.tree(mover.src) == ["IMG_1.jpg"]


def test_undo_with_the_disk_gone_keeps_the_protection(mover):
    review = mover.root / "review"
    review.mkdir()
    mover.config["review"] = str(review)
    jpeg(mover.src / "IMG_1.jpg", DAY)
    jpeg(mover.src / "Screenshot_20240205_101010.jpg", None, None)
    job(mover)
    empty(mover.dst)
    assert undo(mover, journals(mover)[0]) == (1, 1)
    with pytest.raises(OSError, match="empty"):
        job(mover)


def test_mount_point_with_a_stray_file_is_noticed(mover, monkeypatch):
    mounted = [True]
    monkeypatch.setattr(ap.os.path, "ismount", lambda p: mounted[0] and str(p) == str(mover.dst))
    jpeg(mover.src / "IMG_1.jpg", DAY)
    job(mover)
    empty(mover.dst)
    (mover.dst / ".DS_Store").write_text("x")
    mounted[0] = False
    jpeg(mover.src / "IMG_2.jpg", DAY)
    with pytest.raises(OSError, match="targets.json"):
        job(mover)
    (mover.settings.state_dir / "targets.json").unlink()  # as the message says
    assert job(mover)


# --- two disks

@pytest.mark.skipif(os.getuid() == 0, reason="root may delete everywhere")
def test_source_that_cannot_be_emptied_is_not_copied_every_night(two_disks):
    folder = jpeg(two_disks.src / "a/IMG_1.jpg", DAY).parent
    folder.chmod(0o555)
    try:
        for _ in range(2):
            assert not job(two_disks)
    finally:
        folder.chmod(0o755)
    assert (two_disks.tree(), two_disks.tree(two_disks.src)) == ([], ["a/IMG_1.jpg"])


@pytest.mark.parametrize("broken", ["rename", "sync"])
def test_copy_is_removed_when_the_source_stays_for_another_reason(two_disks, monkeypatch, broken):
    src = jpeg(two_disks.src / "IMG_1.jpg", DAY)
    real = os.rename

    def fail(*a):
        if broken == "sync" or str(a[0]) == str(src):
            raise PermissionError(errno.EPERM, "no")
        return real(*a)
    monkeypatch.setattr(*((ap.os, "rename") if broken == "rename" else (ap, "_sync_folder")), fail)
    if broken == "sync":
        plan = two_disks.plan()
        monkeypatch.setattr(ap._Journal, "__init__", lambda self, *a: self.__dict__.update(
            path=two_disks.root / "j", _file=open(two_disks.root / "j", "w"), _synced=0))
        with ap.State(two_disks.settings.state_dir) as state:
            assert ap.apply_plan(plan, "move", state).failed == 1
    else:
        assert two_disks.run().failed == 1
    assert (two_disks.tree(), two_disks.tree(two_disks.src)) == ([], ["IMG_1.jpg"])


def kill_at_unlink(monkeypatch):
    real = ap.Path.unlink

    def unlink(self, *a, **kw):
        if self.name.startswith(".spo-"):
            raise Killed
        return real(self, *a, **kw)
    monkeypatch.setattr(ap.Path, "unlink", unlink)


def test_file_left_under_a_hidden_name_gets_its_name_back(two_disks, monkeypatch):
    data = jpeg(two_disks.src / "IMG_1.jpg", DAY).read_bytes()
    with monkeypatch.context() as m:
        kill_at_unlink(m)
        with pytest.raises(Killed):
            two_disks.run()
    assert two_disks.tree(two_disks.src)[0].startswith(".spo-")
    ap.recover([two_disks.src])
    assert two_disks.tree(two_disks.src)[0].startswith(".spo-")  # another run may be using it right now
    monkeypatch.setattr(ap, "LEFTOVER_SECONDS", -1)
    job(two_disks)
    assert two_disks.tree(two_disks.src) == []
    assert two_disks.tree() == [OUT, "to-sort/duplicates/2024-02-05/IMG_1.jpg"]
    assert (two_disks.dst / OUT).read_bytes() == data


def test_old_partial_copies_are_removed_but_not_syncthings_own(mover, monkeypatch):
    monkeypatch.setattr(ap, "LEFTOVER_SECONDS", -1)
    part = mover.dst / "2024/.syncthing.spo-0123456789abcdef0123456789abcdef.tmp"
    own = mover.dst / "2024/.syncthing.IMG_1.jpg.tmp"
    part.parent.mkdir()
    for p in (part, own):
        p.write_text("x")
    job(mover)
    assert (part.exists(), own.exists()) == (False, True)


def test_message_names_a_file_that_could_not_get_its_name_back(two_disks, monkeypatch, caplog):
    src = jpeg(two_disks.src / "IMG_1.jpg", DAY)
    real_rename, real_native = os.rename, ap._native_rename

    def rename(a, b):
        src.write_text("new version")
        real_rename(a, b)

    def native(a, b):
        if a.name.startswith(".spo-"):
            raise PermissionError(errno.EPERM, "no")
        real_native(a, b)
    monkeypatch.setattr(ap.os, "rename", rename)
    monkeypatch.setattr(ap, "_native_rename", native)
    assert two_disks.run().failed == 1
    hidden = two_disks.tree(two_disks.src)[0]
    assert hidden in caplog.text and (two_disks.src / hidden).read_text() == "new version"


# --- undo

def test_undo_after_a_power_cut_that_lost_the_last_notes(mover):
    for i in range(3):
        jpeg(mover.src / f"IMG_{i}.jpg", D(2024, 2, 5, 9, i))
    journal = mover.run().journal
    journal.write_text("".join(x for x in journal.read_text().splitlines(True) if '"start"' not in x and '"done"' not in x))
    assert undo(mover, journal) == (3, 0)
    assert len(mover.tree(mover.src)) == 3


def test_undo_never_takes_back_what_a_later_run_did(mover, monkeypatch):
    jpeg(mover.src / "IMG_1.jpg", DAY)
    with monkeypatch.context() as m:
        m.setattr(ap, "_move", lambda *a: (_ for _ in ()).throw(Killed()))
        with pytest.raises(Killed):
            mover.run()
    assert mover.run().done == 1
    first, second = journals(mover)
    assert undo(mover, first) == (0, 0)
    assert mover.tree() == [OUT]
    assert undo(mover, second) == (1, 0)


def test_undo_of_a_copy_made_right_before_a_crash(two_disks, monkeypatch):
    jpeg(two_disks.src / "IMG_1.jpg", DAY)
    with monkeypatch.context() as m:
        m.setattr(ap, "_discard", lambda *a: (_ for _ in ()).throw(Killed()))
        with pytest.raises(Killed):
            two_disks.run()
    assert undo(two_disks, journals(two_disks)[0]) == (1, 0)
    assert (two_disks.tree(), two_disks.tree(two_disks.src)) == ([], ["IMG_1.jpg"])


def test_strange_values_in_the_journal(world):
    jpeg(world.src / "IMG_1.jpg", DAY)
    journal = world.run().journal
    journal.write_text('{"start": []}\n{"done": {}}\n{"start": null}\n' + journal.read_text())
    assert undo(world, journal) == (1, 3)


def test_full_state_disk_is_a_normal_error(world, monkeypatch):
    jpeg(world.src / "IMG_1.jpg", DAY)

    class Full:
        def execute(self, *a):
            raise sqlite3.OperationalError("database or disk is full")

        def close(self):
            pass
    plan = world.plan()
    with ap.State(world.settings.state_dir) as state:
        state._db.close()
        state._db = Full()
        with pytest.raises(OSError, match="full"):
            ap.apply_plan(plan, "copy", state)


# --- places and names

def test_check_says_where_a_place_is_and_warns_about_a_hidden_one(world):
    world.config["exclude_places"] = [{"name": "Town", "at": "48.2082,16.3738", "range": "10km"},
                                      {"name": "Shop", "at": "48.21,16.37", "range": "100m"},
                                      {"name": "Swapped", "at": "16.3738,48.2082"}]
    cmd, kw = cli(world, "check")
    out = subprocess.run(cmd, capture_output=True, check=True, **kw).stdout
    assert "Town, 10 km around, near Vienna, Austria" in out
    assert "Shop lies inside Town" in out and "Swapped lies" not in out
    assert out.count("near Vienna") == 2


def test_plan_shows_places_without_any_photo(world):
    jpeg(world.src / "IMG_1.jpg", DAY, gps=(45.76, 4.84))
    here = {"at": "45.76,4.84"}
    world.config["exclude_places"] = [{"name": "Nowhere", "at": "1,1"}]
    world.config["place_prefixes"] = [{"name": "Cottage", **here}, {"name": "Boat", "at": "1,1"}]
    cmd, kw = cli(world, "plan")
    out = subprocess.run(cmd, capture_output=True, check=True, **kw).stdout
    assert "left out by place: Nowhere 0\n" in out
    assert "photos at places with a prefix: Boat 0, Cottage 1\n" in out


@pytest.mark.parametrize("folder,joins", [
    ("France-01.03-10.04", True), ("France-Lyon-01.03-10.04", True), ("United-Kingdom-London-01.03-10.04", True),
    ("Cottage-01.03-10.04", True), ("Cottage-France-Lyon-01.03-10.04", True),
    ("Georgia-wedding-01.03-10.04", False), ("Cottage-garden-01.03-10.04", False),
])
def test_only_long_folders_named_by_spo_take_late_photos(world, folder, joins):
    world.config["place_prefixes"] = [{"name": "Cottage", "at": "45.76,4.84"}]
    jpeg(world.dst / "2024" / folder / "x.jpg", D(2024, 3, 1))
    jpeg(world.src / "IMG_1.jpg", D(2024, 3, 20))
    assert list(world.placed().values()) == [f"2024/{folder if joins else 'Misc-01.03-31.03'}/IMG_1.jpg"]


# --- smaller versions: in the whole target, and in the same run

@pytest.mark.parametrize("where", ["2023/Wrong-01.01", "2024/Any-05.02", "loose"])
def test_larger_version_is_found_anywhere_in_the_target(world, where):
    jpeg(world.dst / where / "IMG_1.jpg", DAY, pad=1000)
    jpeg(world.src / "IMG_1.jpg", DAY)
    assert world.placed() == {"IMG_1.jpg": "to-sort/smaller-version/2024-02-05/IMG_1.jpg"}


@pytest.mark.parametrize("small,large", [("Camera", "Download"), ("Download", "Camera")])
def test_smaller_version_in_the_same_run(world, small, large):
    jpeg(world.src / small / "IMG_1.jpg", DAY)
    jpeg(world.src / large / "IMG_1.jpg", DAY, pad=1000)
    assert world.placed() == {f"{large}/IMG_1.jpg": OUT,
                              f"{small}/IMG_1.jpg": "to-sort/smaller-version/2024-02-05/IMG_1.jpg"}


def test_same_name_with_another_time_or_camera_is_another_photo(world):
    jpeg(world.src / "a1/IMG_1.jpg", DAY, "Canon")
    jpeg(world.src / "a2/IMG_1.jpg", DAY, "Nikon", pad=1000)
    jpeg(world.src / "a3/IMG_1.jpg", DAY + dt.timedelta(seconds=1), "Canon", pad=2000)
    assert not [t for t in world.placed().values() if "smaller" in t]


def test_smaller_version_waits_for_the_larger_one(world):
    """The larger one belongs to a named folder that isn't old enough yet."""
    jpeg(world.src / "Wedding/IMG_1.jpg", D(2026, 11, 20), pad=1000)
    jpeg(world.src / "Wedding/IMG_2.jpg", D(2026, 12, 1))
    jpeg(world.src / "DCIM/IMG_1.jpg", D(2026, 11, 20))
    plan = world.plan()
    assert (plan.actions, plan.held) == ([], 3)


# --- review folders by day

def test_review_files_are_sorted_by_the_day_they_were_taken(mover):
    jpeg(mover.dst / "2024/Any-05.02/a.jpg", DAY, salt="1")
    jpeg(mover.dst / "2024/Any-05.02/b.jpg", D(2024, 2, 6), salt="2")
    jpeg(mover.src / "x/IMG_1.jpg", DAY, salt="1")
    jpeg(mover.src / "y/IMG_1.jpg", DAY, salt="1")
    jpeg(mover.src / "y/IMG_2.jpg", D(2024, 2, 6), salt="2")
    jpeg(mover.src / "Screenshot_20240207_101010.jpg", None, None)
    set_mtime(jpeg(mover.src / "z/funny.jpg", None, None), D(2024, 2, 8))
    assert mover.placed() == {
        "x/IMG_1.jpg": "to-sort/duplicates/2024-02-05/IMG_1.jpg",
        "y/IMG_1.jpg": "to-sort/duplicates/2024-02-05/IMG_1 (2).jpg",
        "y/IMG_2.jpg": "to-sort/duplicates/2024-02-06/IMG_2.jpg",
        "Screenshot_20240207_101010.jpg": "to-sort/screenshots/2024-02-07/Screenshot_20240207_101010.jpg",
        "z/funny.jpg": "to-sort/unsure/undated/funny.jpg"}
    result = mover.run()
    assert undo(mover, result.journal) == (5, 0)
    assert len(mover.tree(mover.src)) == 5


def test_undated_file_with_a_file_time_in_the_future_does_not_wait_for_years(world):
    set_mtime(jpeg(world.src / "IMG_1.jpg"), D(2031, 1, 1))
    world.now = D.now() + dt.timedelta(hours=1)
    assert world.placed() == {"IMG_1.jpg": "to-sort/no-date/IMG_1.jpg"}
