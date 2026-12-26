"""Settings from spo.toml. Everything above the first [[job]] counts for all jobs; a job can override it."""
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .places import distance_km

KEYS = {"name", "source", "target", "review", "mode", "dry_run", "older_than_days", "min_age_minutes", "keep_names",
        "skip_without_gps", "exclude_prefix", "exclude_postfix", "exclude_places", "exclude_places_for",
        "exclude_documents", "place_prefixes",
        "existing_folders_only", "existing_folders_ignore", "misc_names",
        "unnamed_names", "state_dir"}
BASE = Path(__file__).resolve().parent.parent
if BASE.is_file():  # running from spo.pyz: use the folder it is in
    BASE = BASE.parent
DEFAULT_STATE = BASE / "state"
DEFAULT_RANGE = "200m"  # GPS in phones is often 50 m off


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Place:
    gps: tuple[float, float]
    km: float
    name: str = ""

    def contains(self, gps: tuple[float, float]) -> bool:
        return distance_km(self.gps, gps) <= self.km


@dataclass(frozen=True)
class Job:
    name: str
    source: Path
    target: Path
    review: Path
    mode: str
    dry_run: bool
    older_than_days: int
    min_age_minutes: int
    keep_names: bool
    skip_without_gps: bool
    exclude_prefixes: tuple[str, ...]
    exclude_postfixes: tuple[str, ...]
    exclude_places: tuple[Place, ...]
    exclude_places_for: str
    exclude_documents: bool
    existing_folders_only: str
    existing_folders_ignore: tuple[str, ...]
    misc_names: tuple[str, ...]
    unnamed_names: tuple[str, ...]
    place_prefixes: tuple[Place, ...]


@dataclass(frozen=True)
class Settings:
    jobs: tuple[Job, ...]
    state_dir: Path


def read_config(path: Path) -> dict:
    try:
        return tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except ValueError as e:  # also covers text that is not UTF-8
        raise ConfigError(f"{path}: {e}") from None


def _get(table: Mapping, key: str, kind: type, default):
    value = table.get(key, default)
    if type(value) is not kind:  # not isinstance: True is an int in Python
        names = {str: "a text in quotes", bool: "true or false", int: "a whole number", list: "a list in [ ]"}
        raise ConfigError(f"{key} must be {names[kind]}, got {value!r}")
    return value.strip() if kind is str else value


def _path(table: Mapping, key: str) -> Path:
    if not _get(table, key, str, ""):
        raise ConfigError(f"{key} is not set")
    text = table[key]  # not stripped: a folder name may end with a space
    if not Path(text).is_absolute():
        raise ConfigError(f"{key} must be a full path, got {text!r}")
    return Path(text).resolve()


def _inside(a: Path, b: Path) -> bool:
    """Compares the folders too, because macOS and SMB accept other spellings of the same name."""
    if a.is_relative_to(b):
        return True
    try:
        return any(p.exists() and p.samefile(b) for p in (a, *a.parents))
    except OSError:
        return False


def _overlap(a: Path, b: Path) -> bool:
    return _inside(a, b) or _inside(b, a)


def _count(table: Mapping, key: str, default: int) -> int:
    value = _get(table, key, int, default)
    if value < 0:
        raise ConfigError(f"{key} can't be negative")
    return value


def _names(table: Mapping, key: str) -> tuple[str, ...]:
    values = _get(table, key, list, [])
    names = tuple(v.strip().removeprefix("./") if isinstance(v, str) else "" for v in values)
    if not all(names):
        raise ConfigError(f'{key} must be a list of texts, such as ["one", "two"]')
    for name in names:
        if "*" in name or "?" in name:
            raise ConfigError(f"{key}: {name!r}: * and ? have no special meaning here; "
                              'use "Folder/" for a folder and ".gif" in exclude_postfix for a file type')
    return names


def _folder_names(table: Mapping, key: str) -> tuple[str, ...]:
    names = _names(table, key)
    if any("/" in name for name in names):
        raise ConfigError(f'{key}: only the names of folders, without a path, such as "Home"')
    return names


def _places(table: Mapping, key: str) -> tuple[Place, ...]:
    """{ name = "Shop", at = "48.2082,16.3738", range = "200m" }"""
    places = []
    for entry in _get(table, key, list, []):
        # Messages end up in logs, so they never repeat what was written: it may be somebody's home.
        example = 'expected { name = "Shop", at = "48.2082,16.3738", range = "200m" }'
        if not isinstance(entry, dict):
            raise ConfigError(f"{key}: {example}")
        name, at, reach = (entry.get(k, DEFAULT_RANGE if k == "range" else "") for k in ("name", "at", "range"))
        label = repr(name) if isinstance(name, str) and name.strip() else f"place {len(places) + 1}"
        unknown = sorted(entry.keys() - {"name", "at", "range"})
        if unknown or not all(isinstance(v, str) for v in (name, at, reach)):
            raise ConfigError(f"{key}: {label}: " + (f"unknown: {', '.join(unknown)}; " if unknown else "") + example)
        name, at, reach = name.strip(), at.strip(), reach.strip()
        gps = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)", at)
        size = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(m|km)", reach)
        if not name:
            raise ConfigError(f"{key}: a place has no name")
        if len(name) > 60:
            raise ConfigError(f"{key}: the name {name[:20]!r}... is too long, 60 characters are allowed")
        if not gps or abs(float(gps[1])) > 90 or abs(float(gps[2])) > 180:
            raise ConfigError(f"{key}: {label}: at must be latitude,longitude such as 48.2082,16.3738")
        km = float(size[1]) / (1000 if size[2] == "m" else 1) if size else 0
        if not 0 < km <= 1000:
            raise ConfigError(f"{key}: {label}: range must be such as 200m or 2km")
        places.append(Place((float(gps[1]), float(gps[2])), km, name))
    return tuple(places)


def _prefixes(table: Mapping) -> tuple[Place, ...]:
    """Places whose name becomes part of a folder name."""
    out = []
    for place in _places(table, "place_prefixes"):
        name = re.sub(r"[\s.,'’-]+", "-", place.name).strip("-_")
        if not re.fullmatch(r"[\w-]+", name) or name.lower() in ("misc", "unnamed"):
            raise ConfigError(f"place_prefixes: {place.name!r} can't be used in a folder name")
        out.append(Place(place.gps, place.km, name))
    return tuple(out)


def _job(table: Mapping) -> Job:
    name, mode = _get(table, "name", str, ""), _get(table, "mode", str, "move")
    if not name:
        raise ConfigError('name is not set; every job needs one, such as name = "phone"')
    if not re.fullmatch(r"\w[\w-]{0,39}", name):
        raise ConfigError(f"name must be up to 40 letters, digits, - and _, got {name!r}")
    if mode not in ("copy", "move"):
        raise ConfigError(f'mode must be "copy" or "move", got {mode!r}')
    only = _get(table, "existing_folders_only", str, "none")
    if only not in ("none", "photos", "all"):
        raise ConfigError(f'existing_folders_only must be "none", "photos" or "all", got {only!r}')
    places_for = _get(table, "exclude_places_for", str, "all")
    if places_for not in ("photos", "all"):
        raise ConfigError(f'exclude_places_for must be "photos" or "all", got {places_for!r}')
    ignore, misc, unnamed = (_folder_names(table, key) for key in ("existing_folders_ignore", "misc_names", "unnamed_names"))
    source, target = _path(table, "source"), _path(table, "target")
    return Job(
        name=name, source=source, target=target,
        review=_path(table, "review") if _get(table, "review", str, "") else target / "to-sort",
        mode=mode, dry_run=_get(table, "dry_run", bool, True),
        older_than_days=_count(table, "older_than_days", 30), min_age_minutes=_count(table, "min_age_minutes", 10),
        keep_names=_get(table, "keep_names", bool, True), skip_without_gps=_get(table, "skip_without_gps", bool, False),
        exclude_prefixes=_names(table, "exclude_prefix"), exclude_postfixes=_names(table, "exclude_postfix"),
        exclude_places=_places(table, "exclude_places"), exclude_places_for=places_for,
        exclude_documents=_get(table, "exclude_documents", bool, False), existing_folders_only=only,
        existing_folders_ignore=ignore, misc_names=misc, unnamed_names=unnamed,
        place_prefixes=_prefixes(table))


def _check_keys(table: Mapping, allowed: set[str]):
    if "cron" in table:
        raise ConfigError("cron is not a setting any more; start spo with the scheduler of your system, see the README")
    unknown = sorted(table.keys() - allowed)
    if unknown:
        raise ConfigError(f"unknown setting: {', '.join(unknown)}")


def load(config: Mapping) -> Settings:
    common, own = {k: v for k, v in config.items() if k != "job"}, config.get("job", [])
    for key in ("name", "source"):
        if key in common:
            raise ConfigError(f"{key} belongs below a [[job]] line")
    _check_keys(common, KEYS)
    if not isinstance(own, list) or not own or not all(isinstance(t, dict) for t in own):
        raise ConfigError("there is no job: add a [[job]] line, with source and target below it")
    jobs = []
    for number, table in enumerate(own, 1):
        try:
            if "state_dir" in table:
                raise ConfigError("state_dir counts for all jobs and belongs above the first [[job]]")
            _check_keys(table, KEYS)
            jobs.append(_job({**common, **table}))
        except ConfigError as e:
            raise ConfigError(f"job {table.get('name') or number}: {e}") from None

    for i, a in enumerate(jobs):
        for b in jobs[i + 1:]:
            if a.name.casefold() == b.name.casefold():
                raise ConfigError(f"two jobs have the name {b.name}")
            if _overlap(a.source, b.source):  # what one job leaves out, the other would take
                raise ConfigError(f"job {a.name} and job {b.name} have the same source, or one is inside the other: "
                                  f"{a.source}, {b.source}")
    for a, table in zip(jobs, own, strict=True):
        # A prefix for all jobs may belong to any source, one for a single job only to its own.
        sources = [a.source] if "exclude_prefix" in table else [j.source for j in jobs]
        for prefix in a.exclude_prefixes:
            if prefix.startswith("/") and not any(Path(prefix).is_relative_to(s) for s in sources):
                raise ConfigError(f"job {a.name}: exclude_prefix: {prefix!r} is not inside the source folder")
        # Otherwise a job would pick up files that this tool has already sorted.
        if a.target.is_relative_to(a.review):
            raise ConfigError(f"job {a.name}: the review folder must not contain the target")
        for b in jobs:
            for what, out in (("target", b.target), ("review folder", b.review)):
                if _overlap(a.source, out):
                    raise ConfigError(f"job {a.name} source and job {b.name} {what} overlap: {a.source}, {out}")
    return Settings(tuple(jobs), _path(common, "state_dir") if "state_dir" in common else DEFAULT_STATE)
