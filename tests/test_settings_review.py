"""One test per finding of the settings review."""
import datetime as dt
import os
import subprocess

import pytest
from helpers import jpeg
from test_apply import cli as command

from spo import cli
from spo.config import ConfigError, load

D = dt.datetime
DAY = D(2024, 2, 5)


@pytest.fixture
def dirs(tmp_path):
    for name in ("a", "a/inner", "b", "x", "y"):
        (tmp_path / name).mkdir()
    return tmp_path


def one(dirs, **settings):
    return load({"job": [{"name": "a", "source": f"{dirs}/a", "target": f"{dirs}/x", **settings}]}).jobs[0]


@pytest.mark.parametrize("prefix", ["Private", "Private/", "private", "DCIM/Private", "./DCIM/Private/"])
def test_folder_is_excluded_with_or_without_a_slash_at_the_end(world, prefix):
    jpeg(world.src / "Phone/DCIM/Private/IMG_1.jpg", DAY)
    jpeg(world.src / "Phone/DCIM/NotPrivate/IMG_2.jpg", DAY)
    world.config["exclude_prefix"] = [prefix]
    assert [a.source.name for a in world.plan().actions] == ["IMG_2.jpg"]


@pytest.mark.parametrize("key", ["exclude_prefix", "exclude_postfix"])
@pytest.mark.parametrize("value", ["*.gif", "Private/*", "**/Private/**", "IMG_?", "./", " "])
def test_patterns_and_empty_values_are_rejected(dirs, key, value):
    with pytest.raises(ConfigError, match=key):
        one(dirs, **{key: [value]})


@pytest.mark.parametrize("first,second", [("a", "a"), ("a", "a/inner"), ("a/inner", "a")])
def test_a_photo_can_belong_to_one_job_only(dirs, first, second):
    with pytest.raises(ConfigError, match="job a and job b"):
        load({"job": [{"name": "a", "source": f"{dirs}/{first}", "target": f"{dirs}/x"}, {"name": "b", "source": f"{dirs}/{second}", "target": f"{dirs}/y"}]})


def test_overlap_is_found_when_the_spelling_differs(dirs):
    """macOS disks ignore case; a hard case for Linux is simulated with a disk that does the same."""
    if not (dirs / "A").exists():
        pytest.skip("this disk tells upper and lower case apart")
    with pytest.raises(ConfigError, match="overlap"):
        one(dirs, target=f"{dirs}/A/inner")


@pytest.mark.parametrize("bad", [
    {"at": "45.7640;4.8357"}, {"at": 45.7640}, {"at": "45.7640,4.8357", "radius": "5m"},
    {"at": "200m", "range": "45.7640,4.8357"}, {"at": "45.7640,4.8357", "range": "5"}, {"nmae": "Home", "at": "45.7640,4.8357"},
])
def test_messages_about_places_do_not_reveal_where_they_are(dirs, bad):
    with pytest.raises(ConfigError) as e:
        one(dirs, exclude_places=[{"name": "Home", **bad}])
    assert "Home" in str(e.value)
    assert "45.7640" not in str(e.value) and "4.8357" not in str(e.value)


def test_folder_names_with_spaces_at_the_end(dirs):
    (dirs / "phone ").mkdir()
    assert one(dirs, source=f"{dirs}/phone ").source == dirs / "phone "


@pytest.mark.parametrize("value", [False, 0, [], ""])
def test_wrong_state_dir_is_not_ignored(dirs, value):
    with pytest.raises(ConfigError, match="state_dir"):
        load({"state_dir": value, "job": [{"name": "a", "source": f"{dirs}/a", "target": f"{dirs}/x"}]})


@pytest.mark.skipif(os.sys.platform == "darwin", reason="macOS allows UTF-8 names only")
def test_init_that_fails_leaves_no_file(world):
    folder = world.root / os.fsdecode(b"caf\xe9")
    folder.mkdir()
    with pytest.raises(ConfigError):
        cli.init(world.root / "new.toml", [folder, world.dst])
    assert not (world.root / "new.toml").exists()


def test_only_spos_own_old_plans_are_deleted(world, monkeypatch):
    monkeypatch.setattr(cli, "KEEP_PLANS", 2)
    jpeg(world.src / "IMG_1.jpg", DAY)
    state = world.settings.state_dir
    state.mkdir()
    (state / "plan-holiday.tsv").write_text("mine")
    cmd, kw = command(world, "plan")
    s = world.settings
    for _ in range(4):
        cli.run_job(s.jobs[0], s, True)
    assert (state / "plan-holiday.tsv").exists() and len(list(state.glob("plan-2*.tsv"))) == 2
    assert subprocess.run(cmd, capture_output=True, **kw).returncode == 0
