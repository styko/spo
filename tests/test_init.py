"""The first settings file is written by the program itself."""
import os
import re
from pathlib import Path

import pytest

from spo import cli
from spo.config import KEYS, ConfigError, load, read_config


@pytest.fixture
def config_file(world, monkeypatch):
    path = world.root / "new.toml"
    monkeypatch.setattr(cli, "DEFAULT_CONFIG", path)
    monkeypatch.chdir(world.root)
    return path


def test_init_with_folders_is_ready_to_plan(world, config_file, capsys):
    assert cli.main(["init", str(world.src), str(world.dst)]) == 0
    settings = load(read_config(config_file))
    job = settings.jobs[0]
    assert (job.source, job.target, job.review) == (world.src, world.dst, world.dst / "to-sort")
    assert (job.dry_run, job.mode, job.older_than_days) == (True, "move", 30)
    assert config_file.stat().st_mode & 0o777 == 0o600
    assert str(config_file) in capsys.readouterr().out


def test_relative_folders_become_full_paths(world, config_file):
    assert cli.main(["init", os.path.relpath(world.src), os.path.relpath(world.dst)]) == 0
    assert load(read_config(config_file)).jobs[0].source == world.src


@pytest.mark.parametrize("name", ["my photos", "it's #1 $HOME", 'say "hi"', "back\\\\1"])
def test_unusual_folder_names_survive(world, config_file, name):
    source = world.root / name
    source.mkdir()
    assert cli.main(["init", str(source), str(world.dst)]) == 0
    assert load(read_config(config_file)).jobs[0].source == source


def test_first_start_without_a_command_writes_the_file(config_file, capsys):
    assert cli.main([]) == 0
    assert config_file.exists() and "source" in capsys.readouterr().out
    with pytest.raises(ConfigError):  # the folders are left for the user to fill in
        load(read_config(config_file))


def test_later_start_without_a_command_shows_the_help(config_file, capsys):
    config_file.write_text("mine")
    assert cli.main([]) == 0
    assert "usage: spo" in capsys.readouterr().out and config_file.read_text() == "mine"


def test_existing_file_is_never_overwritten(world, config_file):
    config_file.write_text("mine")
    assert cli.main(["init", str(world.src), str(world.dst)]) == 2
    assert config_file.read_text() == "mine"


@pytest.mark.parametrize("args", [["{src}"], ["{src}", "{src}/inside"], ["{src}", "/does/not/exist"], ["{src}", "{src}"]])
def test_bad_folders_write_nothing(world, config_file, args):
    (world.src / "inside").mkdir()
    assert cli.main(["init", *(a.replace("{src}", str(world.src)) for a in args)]) == 2
    assert not config_file.exists()


def test_config_option_chooses_the_file(world, config_file):
    other = world.root / "other.toml"
    assert cli.main(["--config", str(other), "init", str(world.src), str(world.dst)]) == 0
    assert other.exists() and not config_file.exists()


def test_missing_settings_point_to_init(config_file, capsys):
    assert cli.main(["plan"]) == 2
    assert "init" in capsys.readouterr().err


def test_every_setting_is_in_the_template_and_the_readme(config_file):
    cli.main([])
    names = set(re.findall(r"^#?(\w+) = ", config_file.read_text(), re.M))
    assert names == KEYS
    readme = (Path(__file__).parent.parent / "README.md").read_text()
    assert [k for k in KEYS if f"`{k}`" not in readme] == []


def test_examples_in_the_template_work_when_switched_on(world, config_file):
    """Every line that is only commented out, as opposed to explained, must be valid."""
    cli.main(["init", str(world.src), str(world.dst)])
    text = re.sub(r"^#(?! \S)", "", config_file.read_text(), flags=re.M)
    config_file.write_text(text)
    settings = load(read_config(config_file))
    assert len(settings.jobs) == 2 and settings.jobs[0].exclude_places[0].name == "Shop"


def test_examples_in_the_readme_work(tmp_path):
    readme = (Path(__file__).parent.parent / "README.md").read_text()
    examples = re.findall(r"```toml\n(.*?)```", readme, re.S)
    assert len(examples) == 2
    for example in examples:
        file = tmp_path / "spo.toml"
        file.write_text(example)
        jobs = load(read_config(file)).jobs
        assert len(jobs) == 2 and all(j.dry_run for j in jobs)
