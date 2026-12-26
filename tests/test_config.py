import pytest

from spo.config import KEYS, ConfigError, load, read_config


@pytest.fixture
def dirs(tmp_path):
    for name in ("a", "b", "x", "y"):
        (tmp_path / name).mkdir()
    return tmp_path


def one(dirs, common=None, **job):
    """One job, a -> x."""
    return load({**(common or {}), "job": [{"name": "a", "source": f"{dirs}/a", "target": f"{dirs}/x", **job}]})


def two(dirs, common=None, first=None, second=None):
    """Two jobs, a -> x and b -> x."""
    return load({"target": f"{dirs}/x", **(common or {}), "job": [
        {"name": "a", "source": f"{dirs}/a", **(first or {})}, {"name": "b", "source": f"{dirs}/b", **(second or {})}]}).jobs


def test_several_jobs(dirs):
    jobs = two(dirs, second={"target": f"{dirs}/y", "review": f"{dirs}/review"})
    assert [(j.name, j.source.name, j.target.name, j.review.name) for j in jobs] == [
        ("a", "a", "x", "to-sort"), ("b", "b", "y", "review")]


def test_safe_defaults(dirs):
    s = one(dirs)
    job = s.jobs[0]
    assert (job.mode, job.dry_run, job.older_than_days, job.min_age_minutes) == ("move", True, 30, 10)
    assert (job.keep_names, job.skip_without_gps, job.exclude_prefixes, job.exclude_places) == (True, False, (), ())
    assert s.state_dir.name == "state"


def place(at):
    return [{"name": "Here", "at": at}]


PER_JOB = [
    ("dry_run", False, True, "dry_run"), ("mode", "copy", "move", "mode"),
    ("older_than_days", 10, 20, "older_than_days"), ("min_age_minutes", 1, 0, "min_age_minutes"),
    ("keep_names", False, True, "keep_names"), ("skip_without_gps", True, False, "skip_without_gps"),
    ("exclude_prefix", ["A/"], ["B/"], "exclude_prefixes"), ("exclude_postfix", [".gif"], [".png"], "exclude_postfixes"),
    ("exclude_places_for", "photos", "all", "exclude_places_for"),
    ("exclude_documents", True, False, "exclude_documents"),
    ("misc_names", ["Rest"], ["Other"], "misc_names"), ("unnamed_names", ["Trip"], ["Event"], "unnamed_names"),
    ("existing_folders_ignore", ["Home"], ["Garden"], "existing_folders_ignore"),
    ("existing_folders_only", "photos", "all", "existing_folders_only"),
    ("exclude_places", place("1,2"), place("4,5"), "exclude_places"),
    ("place_prefixes", place("1,2"), place("4,5"), "place_prefixes"),
    ("review", "{d}/r1", "{d}/r2", "review"), ("target", "{d}/x", "{d}/y", "target"),
]


@pytest.mark.parametrize("name,common,own,field", PER_JOB)
def test_a_job_can_have_its_own_value_for_every_setting(dirs, name, common, own, field):
    common, own = (v.replace("{d}", str(dirs)) if isinstance(v, str) else v for v in (common, own))
    same = [getattr(j, field) for j in two(dirs, {name: common})]
    first, second = (getattr(j, field) for j in two(dirs, {name: common}, second={name: own}))
    assert same == [first, first] and second != first


def test_every_setting_is_covered_by_the_test_above():
    assert {name for name, *_ in PER_JOB} | {"name", "source", "state_dir"} == KEYS


def test_empty_value_switches_a_setting_off_for_one_job(dirs):
    jobs = two(dirs, {"exclude_places": place("1,2"), "exclude_prefix": ["A/"], "review": f"{dirs}/r"},
               second={"exclude_places": [], "exclude_prefix": [], "review": ""})
    assert (len(jobs[0].exclude_places), jobs[1].exclude_places, jobs[1].exclude_prefixes) == (1, (), ())
    assert jobs[1].review == dirs / "x/to-sort"


@pytest.mark.parametrize("job", [
    {"source": ""}, {"target": ""}, {"source": "relative"}, {"source": 5}, {"target": "{d}/a"}, {"target": "{d}"}, {"source": "{d}"},
    {"review": "{d}/a/r"}, {"review": "{d}"}, {"mode": "delete"}, {"mode": True}, {"existing_folders_only": True}, {"existing_folders_ignore": "Home"}, {"misc_names": ["a/b"]}, {"unnamed_names": [""]},
    {"existing_folders_ignore": ["2024/Home"]}, {"existing_folders_ignore": ["Home*"]}, {"existing_folders_only": "videos"}, {"dry_run": "false"}, {"dry_run": 0},
    {"older_than_days": -1}, {"older_than_days": "30"}, {"older_than_days": True}, {"older_than_days": 1.5},
    {"name": ""}, {"name": "my phone"}, {"name": "a/b"}, {"name": "-a"}, {"name": 5}, {"name": "a" * 41}, {"exclude_prefix": "Screenshots/"}, {"exclude_prefix": [""]}, {"exclude_postfix": [5]},
    {"exclude_places": {"name": "x", "at": "1,2"}}, {"exclude_places": ["1,2"]}, {"dryrun": False}, {"state_dir": "{d}/s"},
])
def test_bad_values_are_rejected(dirs, job):
    with pytest.raises(ConfigError):
        one(dirs, **{k: v.replace("{d}", str(dirs)) if isinstance(v, str) else v for k, v in job.items()})


@pytest.mark.parametrize("config", [
    {}, {"job": []}, {"job": {"source": "/a", "target": "/x"}}, {"job": [{"source": "/a"}]}, {"job": [{"target": "/x"}]},
    {"source": "/a", "target": "/x"}, {"source": "/a", "job": [{"target": "/x"}]}, {"name": "a", "job": [{"source": "/a", "target": "/x"}]},
    {"jobs": [{"source": "/a", "target": "/x"}]},
    {"dryrun": False, "job": [{"source": "/a", "target": "/x"}]},
])
def test_bad_structure_is_rejected(config):
    with pytest.raises(ConfigError):
        load(config)


def test_one_jobs_target_cannot_be_another_jobs_source(dirs):
    with pytest.raises(ConfigError):
        two(dirs, second={"source": f"{dirs}/x", "target": f"{dirs}/y"})


def test_full_path_prefix_must_be_in_the_source_of_its_job(dirs):
    two(dirs, {"exclude_prefix": [f"{dirs}/b/Old/"]})
    with pytest.raises(ConfigError, match="job a"):
        two(dirs, first={"exclude_prefix": [f"{dirs}/b/Old/"]})


def test_mistake_names_the_job(dirs):
    with pytest.raises(ConfigError, match="job b.*mode"):
        two(dirs, second={"mode": "delete"})


def test_file_that_is_not_toml_names_the_line(tmp_path):
    file = tmp_path / "spo.toml"
    file.write_text('mode = "copy"\nmode = move\n')
    with pytest.raises(ConfigError, match="line 2"):
        read_config(file)
    file.write_bytes(b"\xff\xfe")
    with pytest.raises(ConfigError):
        read_config(file)


def test_every_job_needs_a_name_of_its_own(dirs):
    with pytest.raises(ConfigError, match="job 2: name is not set"):
        two(dirs, second={"name": ""})
    with pytest.raises(ConfigError, match="two jobs have the name A"):
        two(dirs, second={"name": "A"})


@pytest.mark.parametrize("common,job", [({"cron": "0 3 * * *"}, {}), ({}, {"cron": "0 3 * * *"})])
def test_cron_setting_of_older_versions_is_explained(dirs, common, job):
    with pytest.raises(ConfigError, match="scheduler of your system"):
        one(dirs, common, **job)
