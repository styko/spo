import datetime as dt
import errno
import os
import subprocess
import sys
from pathlib import Path

import pytest
from helpers import jpeg, to_toml

from spo import apply as ap

D = dt.datetime
OUT = "2024/Misc-01.02-29.02/IMG_1.jpg"
REPO = Path(__file__).parent.parent


def test_copy_keeps_source_content_and_mtime(world):
    src = jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    os.utime(src, (1700000000, 1700000000))
    result = world.run()
    assert (result.done, result.failed) == (1, 0)
    assert (world.dst / OUT).read_bytes() == src.read_bytes()
    assert (world.dst / OUT).stat().st_mtime == 1700000000


def test_second_copy_run_does_not_bring_back_a_deleted_photo(world):
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    world.run()
    (world.dst / OUT).unlink()
    assert world.run().done == 0
    assert world.tree() == []


def test_move_removes_the_source(world):
    world.config["mode"] = "move"
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    world.run()
    assert (world.tree(world.src), world.tree()) == ([], [OUT])


def test_move_leaves_syncthing_files_and_folders_alone(world):
    world.config["mode"] = "move"
    keep = [".stfolder/marker", ".stignore", ".stversions/IMG_9~20240101-101010.jpg", ".syncthing.IMG_8.jpg.tmp",
            "~syncthing~IMG_7.jpg.tmp", "Camera/.stfolder/marker"]
    for root in (world.src, world.dst):
        for name in keep:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text("syncthing")
    jpeg(world.src / "Camera/IMG_1.jpg", D(2024, 2, 5))
    assert world.run().done == 1
    assert world.tree(world.src) == sorted(keep)
    assert world.tree() == sorted([*keep, OUT])
    assert (world.src / "Camera").is_dir()


def test_temporary_copy_has_a_name_syncthing_ignores(world, monkeypatch):
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    seen = []
    monkeypatch.setattr(ap, "file_hash", lambda p: seen.append(p.name) or "wrong")
    world.run()
    assert seen[0].startswith(".syncthing.") and seen[0].endswith(".tmp")


def test_move_across_filesystems(world, monkeypatch):
    world.config["mode"] = "move"
    data = jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5)).read_bytes()
    real = ap._native_rename

    def rename(a, b):
        if str(a).startswith(str(world.src)):
            raise OSError(errno.EXDEV, "cross-device")
        real(a, b)
    monkeypatch.setattr(ap, "_native_rename", rename)
    assert world.run().done == 1
    assert (world.dst / OUT).read_bytes() == data
    assert world.tree(world.src) == []


def test_failed_verification_keeps_the_source_and_leaves_no_partial_file(world, monkeypatch):
    world.config["mode"] = "move"
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    monkeypatch.setattr(ap, "_native_rename", lambda a, b: (_ for _ in ()).throw(OSError(errno.EXDEV, "x")))
    monkeypatch.setattr(ap, "file_hash", lambda p: "wrong")
    result = world.run()
    assert (result.done, result.failed) == (0, 1)
    assert (world.tree(world.src), world.tree()) == (["IMG_1.jpg"], [])


def test_target_that_appears_after_planning_is_not_overwritten(world):
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    plan, s = world.plan(), world.settings
    (world.dst / OUT).parent.mkdir(parents=True)
    (world.dst / OUT).write_text("mine")
    with ap.State(s.state_dir) as state:
        assert ap.apply_plan(plan, "copy", state).failed == 1
    assert (world.dst / OUT).read_text() == "mine"


def test_full_disk_stops_the_run(world, monkeypatch):
    for i in range(3):
        jpeg(world.src / f"IMG_{i}.jpg", D(2024, 2, 5))
    calls = []

    def full(*a):
        calls.append(a)
        raise OSError(errno.ENOSPC, "full")
    monkeypatch.setattr(ap, "_copy", full)
    with pytest.raises(OSError):
        world.run()
    assert len(calls) == 1


@pytest.mark.parametrize("mode", ["copy", "move"])
def test_undo_restores_the_start_and_allows_a_rerun(world, mode):
    world.config["mode"] = mode
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    result = world.run()
    with ap.State(world.settings.state_dir) as state:
        assert ap.undo(result.journal, state) == (1, 0)
    assert (world.tree(world.src), list(world.dst.iterdir())) == (["IMG_1.jpg"], [])
    assert world.run().done == 1


def test_undo_keeps_a_copy_that_was_edited(world):
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    result = world.run()
    (world.dst / OUT).write_text("edited")
    with ap.State(world.settings.state_dir) as state:
        assert ap.undo(result.journal, state) == (0, 1)
    assert (world.dst / OUT).read_text() == "edited"


def test_only_one_process_can_hold_the_state(world):
    with ap.State(world.root / "state"):
        with pytest.raises(ap.Busy):
            ap.State(world.root / "state").__enter__()


def cli(world, *args, **extra):
    file = world.root / "test.toml"
    file.write_text(to_toml({**world.config, **extra}))
    return [sys.executable, "-m", "spo", "--config", str(file), *args], dict(cwd=REPO, text=True)


def test_cli_dry_run_writes_a_manifest_but_moves_nothing(world):
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    cmd, kw = cli(world, "run", dry_run=True)
    out = subprocess.run(cmd, capture_output=True, **kw)
    assert out.returncode == 0, out.stderr
    assert "2024/Misc-01.02-29.02" in out.stdout and "DRY RUN" in out.stdout
    assert world.tree() == []
    assert len(list((world.root / "state").glob("plan-*.tsv"))) == 1


def test_cli_run_then_undo(world):
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    cmd, kw = cli(world, "run")
    assert subprocess.run(cmd, capture_output=True, **kw).returncode == 0
    assert world.tree() == [OUT]
    journal = next((world.root / "state").glob("journal-*.jsonl"))
    cmd, kw = cli(world, "undo", str(journal))
    assert subprocess.run(cmd, capture_output=True, **kw).returncode == 0
    assert world.tree() == []


def test_cli_bad_config_exits_2_without_a_traceback(world):
    cmd, kw = cli(world, "check", mode="nope")
    out = subprocess.run(cmd, capture_output=True, **kw)
    assert out.returncode == 2 and "mode" in out.stderr and "Traceback" not in out.stderr


def test_a_failing_job_does_not_stop_the_next_one(world):
    good, bad = world.root / "g", world.root / "missing"
    good.mkdir()
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    world.config["job"].insert(0, {"name": "broken", "source": str(bad), "target": str(good)})
    cmd, kw = cli(world, "run")
    ran = subprocess.run(cmd, capture_output=True, **kw)
    assert ran.returncode == 1 and "job broken failed" in ran.stdout
    assert world.tree() == [OUT]


def test_run_only_the_job_with_this_name(world):
    other = world.root / "src2"
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    jpeg(other / "IMG_2.jpg", D(2024, 2, 5), salt="2")
    world.config["job"].append({"name": "tablet", "source": str(other), "target": str(world.dst)})
    cmd, kw = cli(world, "run")
    assert subprocess.run([*cmd, "--job", "phone"], capture_output=True, **kw).returncode == 0
    assert world.tree() == [OUT]
    wrong = subprocess.run([*cmd, "--job", "2"], capture_output=True, **kw)
    assert wrong.returncode == 2 and "the jobs are: phone, tablet" in wrong.stderr


@pytest.mark.parametrize("mode", ["copy", "move"])
def test_files_already_in_the_target_are_never_touched(world, mode):
    world.config["mode"] = mode
    day = D(2024, 2, 5)
    jpeg(world.dst / "2024/Any-05.02/same.jpg", day, salt="same")
    jpeg(world.dst / "2024/Any-05.02/IMG_clash.jpg", day)
    jpeg(world.dst / "2024/Any-05.02/IMG_large.jpg", D(2024, 2, 5, 8), pad=1000)
    jpeg(world.dst / "2024/Wrong-01.01/IMG_misplaced.jpg", D(2019, 7, 7))
    jpeg(world.dst / "loose.jpg", day)
    jpeg(world.dst / "to-sort/duplicates/old.jpg", day)
    (world.dst / "2024/notes.txt").write_text("notes")

    def snapshot():
        return {p: (p.read_bytes(), p.stat().st_ino, p.stat().st_mtime_ns, p.stat().st_mode)
                for p in world.dst.rglob("*") if p.is_file()}
    before = snapshot()
    jpeg(world.src / "IMG_twin.jpg", day, salt="same")  # duplicate
    jpeg(world.src / "IMG_clash.jpg", day, "OtherCam")  # name is taken
    jpeg(world.src / "IMG_large.jpg", D(2024, 2, 5, 8))  # smaller version
    jpeg(world.src / "IMG_new.jpg", day)  # joins the folder
    result = world.run()
    assert (result.done, result.failed) == ((4, 0) if mode == "move" else (3, 0))
    after = snapshot()
    assert {p: after.get(p) for p in before} == before
    with ap.State(world.settings.state_dir) as state:
        assert ap.undo(result.journal, state) == (result.done, 0)
    assert snapshot() == before
