"""Decide where every file goes. Reads files only; apply.py does the writing."""
import calendar
import datetime as dt
import logging
import os
import re
import stat as st
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .config import Job, Settings
from .metadata import IMAGES, VIDEOS, Meta, extension, file_hash, name_date, plausible, read_meta
from .places import is_trip_name, locate, trip_name

log = logging.getLogger("spo")

GAP_DAYS = 2
DENSE_DAY = 3
SERIES_FILES = 5
SERIES_MAX_DAYS = 60  # anything longer is somebody who takes photos every day
JOIN_MAX_DAYS = 21  # anything longer is a collection, not an event

UNNAMED = "Unnamed"
MISC = "Misc"
BULK_MTIME = 20

SCREENSHOT = re.compile(r"screen[-_ ]?shot|snímka obrazovky|bildschirmfoto", re.I)
# Names cameras, phones and messengers give to real photos.
CAMERA_NAME = re.compile(
    r"^(IMG|DSC[FN]?|_DSC|PXL|MVI|VID|GOPR|IMAG|IMAGE|SAM|WP|Sn[ií]mka|P\d|S\d{6})[-_ ]?\d|^\d{8}[-_]\d{6}", re.I)
# Folder names made by devices or by habit, which say nothing about the content.
GENERIC = re.compile(
    r"DCIM|Camera.*|\d{3}[A-Z_]{3}\w*|[\d\W_]+|(Nový priečinok|New folder|Untitled folder)\W*\d*\W*|Pictures|Photos?|"
    r"Fot(o|ky)|Obrázky|Images?|Downloads?|WhatsApp.*|Screenshots?|LOST\.DIR|"
    r"Viber.*|Telegram.*|Signal|Messenger|Instagram|Facebook|Snapchat|Canva|CapCut|Videocaptures|Clipped images|"
    r"Sketch to image|Movies|Bluetooth|Android|media|com\.[\w.]+|Videos?|Twitter|Reddit|TikTok|Pinterest|Misc.*|Unnamed.*", re.I)
RANGE = re.compile(r"(.+?)-(\d\d)\.(\d\d)(?:-(\d\d)\.(\d\d))?")


@dataclass
class Item:
    path: Path
    rel: Path
    size: int
    mtime_ns: int
    meta: Meta
    taken: dt.datetime | None
    file_time: dt.datetime | None  # None when it can't be right
    smaller_of: "Item | None" = None  # a larger version in the same run
    duplicate_of: "Item | None" = None

    @property
    def day(self) -> dt.date:
        return self.taken.date()


@dataclass(frozen=True)
class Action:
    source: Path
    target: Path | None  # None: identical file is already in the target, nothing to do
    kind: str
    size: int
    mtime_ns: int
    keeper: Path | None = None  # for duplicates: the identical file that stays


@dataclass
class Plan:
    job: Job
    actions: list[Action] = field(default_factory=list)
    held: int = 0
    ignored: int = 0
    excluded: int = 0
    without_gps: int = 0
    at_place: Counter[str] = field(default_factory=Counter)  # excluded place -> files
    at_prefix: Counter[str] = field(default_factory=Counter)  # place with a prefix -> files
    no_folder: int = 0
    documents: list[Path] = field(default_factory=list)
    unreadable: int = 0


def fold(name: str) -> str:
    """Key under which macOS and SMB treat two names as the same."""
    return unicodedata.normalize("NFC", name).casefold()


def _walk_error(error):
    if not isinstance(error, FileNotFoundError):  # Syncthing may remove a folder during the scan
        raise error


def walk(root: Path, skip: set[Path] = frozenset(), on_error: Callable[[OSError], None] = _walk_error):
    """(path, stat) of regular files; hidden entries, symlinks and skipped folders are left out."""
    for folder, dirs, files in os.walk(root, onerror=on_error):
        here = Path(folder)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and here / d not in skip)
        for name in sorted(files):
            path = here / name
            if name.startswith("."):
                continue
            try:
                stat = path.lstat()
            except FileNotFoundError:
                continue
            except OSError as e:
                on_error(e)
                continue
            if st.S_ISREG(stat.st_mode):  # a named pipe would block for ever
                yield path, stat


class Target:
    """What is already in the target folder, and which names are taken."""

    def __init__(self, job: Job, skip: set[Path]):
        self.root = job.target
        self.by_size: dict[int, list[Path]] = defaultdict(list)
        self.by_name: dict[str, list[Path]] = defaultdict(list)
        self.folders: dict[int, dict[str, str]] = defaultdict(dict)  # year -> folded name -> name
        self._names: dict[Path, dict[str, str]] = {}  # folder -> folded name -> name
        self._hashes: dict[Path, str | None] = {}
        for path, stat in walk(job.target, skip):
            parts = path.relative_to(job.target).parts
            self.by_size[stat.st_size].append(path)
            self.by_name[fold(path.name)].append(path)
            if len(parts) > 2 and re.fullmatch(r"\d{4}", parts[0]):
                self.folders[int(parts[0])].setdefault(fold(parts[1]), parts[1])

    def same(self, a: Path, b: Path) -> bool:
        return self._hash(a) is not None and self._hash(a) == self._hash(b)

    def _hash(self, path: Path) -> str | None:
        if path not in self._hashes:
            try:
                self._hashes[path] = file_hash(path)
            except OSError as e:
                log.warning("cannot compare %s: %s", path, e.strerror)
                self._hashes[path] = None
        return self._hashes[path]

    def copy_of(self, item: Item) -> Path | None:
        return next((p for p in self.by_size.get(item.size, ()) if self.same(item.path, p)), None)

    def has_larger_version(self, item: Item) -> bool:
        """Same name, camera and capture second, at least as large: probably a resized copy, maybe an edit."""
        if not (item.taken and item.meta.taken and extension(item.path.name) in IMAGES):
            return False
        for path in self.by_name.get(fold(item.path.name), ()):
            try:
                other, size = read_meta(path), path.stat().st_size
            except OSError:
                continue
            if (other.taken, other.make, other.model) == (item.meta.taken, item.meta.make, item.meta.model) and size >= item.size:
                return True
        return False

    def ranged(self, year: int):
        """(folder, name part, first day, last day) of folders that follow the naming rule."""
        for folder in self.folders[year].values():
            m = RANGE.fullmatch(folder)
            if not m:
                continue
            try:
                first = dt.date(year, int(m[3]), int(m[2]))
                last = dt.date(year, int(m[5]), int(m[4])) if m[4] else first
            except ValueError:
                continue
            if first <= last:
                yield folder, m[1], first, last

    def _listing(self, folder: Path) -> dict[str, str]:
        if folder not in self._names:
            self._names[folder] = {fold(n): n for n in os.listdir(folder)} if folder.is_dir() else {}
        return self._names[folder]

    def free(self, wanted: Path, root: Path) -> Path:
        """Reserve a name below root. Folders keep the spelling that exists; a taken file name gets ' (2)'."""
        folder = root
        for part in wanted.relative_to(root).parts[:-1]:
            folder /= self._listing(folder).setdefault(fold(part), part)
        names = self._listing(folder)
        path, number = folder / wanted.name, 2
        while fold(path.name) in names:
            path = folder / f"{wanted.stem} ({number}){wanted.suffix}"
            number += 1
        names[fold(path.name)] = path.name
        return path


def _span(first: dt.date, last: dt.date) -> str:
    return f"{first:%d.%m}" if first == last else f"{first:%d.%m}-{last:%d.%m}"


def _trimmed(days: list[dt.date]) -> tuple[dt.date, dt.date]:
    days = sorted(days)
    cut = int(len(days) * 0.02)
    return days[cut], days[-1 - cut]


def clean_name(name: str) -> str:
    """Folder name without full dates, spaces and dots; plain years stay."""
    name = re.sub(r"(?<!\d)(\d{1,2}[-_.]\d{1,2}[-_.]\d{4}|\d{4}[-_.]\d{1,2}[-_.]\d{1,2}|(19|20)\d{6})(?!\d)", " ", name)
    return re.sub(r"[\s.,-]+", "-", name).strip("-_")


def _named_folder(item: Item, job: Job) -> tuple[str, Path] | None:
    """First meaningful folder above the file, and the path below it."""
    parts, generic = item.rel.parts, tuple(map(fold, job.misc_names + job.unnamed_names))
    for i, part in enumerate(parts[:-1]):
        if not GENERIC.fullmatch(part) and not fold(part).startswith(generic) and clean_name(part):
            return clean_name(part), Path(*parts[i + 1:])
    return None


def _chains(days) -> list[tuple[dt.date, dt.date]]:
    """Merge days no more than GAP_DAYS apart into (first, last)."""
    out: list[tuple[dt.date, dt.date]] = []
    for day in sorted(days):
        if out and (day - out[-1][1]).days <= GAP_DAYS:
            out[-1] = (out[-1][0], day)
        else:
            out.append((day, day))
    return out


def _by_region(group: list[Item], region_of: Callable) -> list[tuple[tuple[str, str] | None, list[Item]]]:
    """Split where the region of the day changes, so days at home don't end up in a trip."""
    days = defaultdict(list)
    for item in group:
        days[item.day].append(item)
    parts: list[tuple[tuple[str, str] | None, list[Item]]] = []
    for day in sorted(days):
        seen = Counter(r for r in (region_of(i.meta.gps) for i in days[day] if i.meta.gps) if r)
        region = seen.most_common(1)[0][0] if seen else None
        if parts and (region is None or parts[-1][0] in (None, region)):
            parts[-1] = (parts[-1][0] or region, parts[-1][1] + days[day])
        else:
            parts.append((region, days[day]))
    out: list[tuple[tuple[str, str] | None, list[Item]]] = []
    for region, items in parts:
        if len(out) > 1 and out[-2][0] == region and len(out[-1][1]) < SERIES_FILES:
            hop = out.pop()[1]  # a few photos from elsewhere don't cut a trip in two
            out[-1] = (region, out[-1][1] + hop + items)
        else:
            out.append((region, items))
    return out


def _file_time(stat: os.stat_result, now: dt.datetime) -> dt.datetime | None:
    """None when it can't be right: out of range or in the future. The change time is set by this computer: if that one
    is in the future too, our own clock is behind, and the file has to wait."""
    if stat.st_mtime > now.timestamp() + 86400 and stat.st_ctime <= now.timestamp():
        return None
    try:
        return dt.datetime.fromtimestamp(stat.st_mtime_ns / 1e9)
    except (ValueError, OverflowError, OSError):
        return None


def _cutoff(job: Job, today: dt.date) -> dt.date:
    return today - dt.timedelta(days=job.older_than_days)


def _too_new(item: Item, cutoff: dt.date) -> bool:
    when = item.taken or item.file_time
    return when is not None and when.date() > cutoff


def _aside(folder: Path, item: Item) -> Path:
    """Path in a review folder, by the day the photo was taken."""
    if folder.name == "no-date":
        return folder / item.rel  # the old folder is the only hint there is
    taken = item.taken or item.duplicate_of and item.duplicate_of.taken
    return folder / (f"{taken:%Y-%m-%d}" if taken else "undated") / item.path.name


class _Sorter:
    def __init__(self, job: Job, settings: Settings, today: dt.date, target: Target):
        self.job, self.settings, self.target = job, settings, target
        self.cutoff = _cutoff(job, today)
        self.misc, self.unnamed = {fold(n) for n in (MISC, *job.misc_names)}, {fold(n) for n in (UNNAMED, *job.unnamed_names)}
        self.where: dict[int, Path] = {}  # id(item) -> wanted path; items without an entry are held

    def file_day(self, item: Item) -> dt.date | None:
        return item.file_time.date() if item.file_time else None

    def too_new(self, item: Item) -> bool:
        return _too_new(item, self.cutoff)

    def region(self, gps) -> tuple[str, str] | None:
        """A place from the settings, or else the country."""
        for place in self.job.place_prefixes:
            if place.contains(gps):
                return "prefix", place.name
        place = locate(gps)
        return ("country", place[0]) if place else None

    def event_name(self, region: tuple[str, str] | None, group: list[Item]) -> str:
        name = trip_name((i.day, i.meta.gps) for i in group if i.meta.gps)
        if region and region[0] == "prefix":
            return f"{region[1]}-{name}" if name else region[1]
        return name or UNNAMED

    def is_event_name(self, name: str) -> bool:
        """Whether spo gave this name. Other folders may be long collections that take in no photos."""
        prefixes = {p.name for job in self.settings.jobs for p in job.place_prefixes}
        return fold(name) in self.unnamed or is_trip_name(name) or any(
            name == p or name.startswith(f"{p}-") and is_trip_name(name.removeprefix(f"{p}-")) for p in prefixes)

    def review(self, item: Item, folder: str):
        self.where[id(item)] = _aside(self.job.review / folder, item)

    def place(self, item: Item, year: int, folder: str, below: Path | None = None):
        # Use the spelling that exists: macOS and SMB can't show two names that differ only in case.
        folder = self.target.folders[year].setdefault(fold(folder), folder)
        self.where[id(item)] = self.job.target / str(year) / folder / (below or item.path.name)

    def by_year(self, items: list[Item], name: str):
        years = defaultdict(list)
        for item in items:
            years[item.taken.year].append(item)
        for year, part in years.items():
            days = [i.day for i in part]
            for item in part:
                self.place(item, year, f"{name}-{_span(min(days), max(days))}")

    def sort(self, items: list[Item]):
        # What only comes in because of an existing folder goes there, whatever its source folder is called.
        bound = [i for i in items if self.needs_folder(i)]
        loose = [i for i in items if not self.needs_folder(i)]
        loose = bound + (self._named(loose) if self.job.keep_names else loose)
        loose = self._real(loose)
        loose = [i for i in loose if not self._join(i)]
        loose = self._take_series(loose)
        for item in loose:
            last = calendar.monthrange(item.taken.year, item.taken.month)[1]
            folders = [f"{name}-01.{item.taken:%m}-{last}.{item.taken:%m}" for name in (MISC, *self.job.misc_names)]
            known = self.target.folders[item.taken.year]
            self.place(item, item.taken.year, next((f for f in folders if fold(f) in known), folders[0]))

    def _named(self, items):
        groups, rest = defaultdict(list), []
        for item in items:
            named = _named_folder(item, self.job) if not SCREENSHOT.search(item.path.name) else None
            if named:
                groups[fold(named[0])].append((item, *named))
            else:
                rest.append(item)
        for group in groups.values():
            dated = [i for i, _, _ in group if i.taken]
            if not dated:
                rest += [i for i, _, _ in group]
                continue
            years = Counter(i.taken.year for i in dated)
            main = years.most_common(1)[0][0]
            # A handful of photos from another year is a wrong camera clock, not another event.
            real = {y for y, n in years.items() if y == main or n > 3 or n >= 0.05 * len(dated)}
            days = [i.day for i in dated if i.taken.year in real]
            # An event waits as a whole. A folder that is filled all the time would wait for ever, and so
            # would an event to which somebody adds undated pictures much later.
            near = dt.timedelta(days=JOIN_MAX_DAYS)
            if max(days) - min(days) <= near and any(
                    self.too_new(i) for i, _, _ in group
                    if (i.taken.year in real if i.taken else
                        min(days) - near <= (self.file_day(i) or dt.date.min) <= max(days) + near)):
                continue
            for year in real:
                name = group[0][1]
                folder = next((f for f, n, _, _ in self.target.ranged(year) if fold(n) == fold(name)), None)
                if not folder:
                    folder = f"{name}-{_span(*_trimmed([i.day for i in dated if i.taken.year == year]))}"
                for item, _, below in group:
                    own = item.taken.year if item.taken and item.taken.year in real else main
                    if own == year:
                        self.place(item, year, folder, below)
        return rest

    def _real(self, items):
        """Dated photos and videos; everything else goes to review or gets an estimated year."""
        dated, undated = [], []
        for item in items:
            name = item.path.name
            if SCREENSHOT.search(name):
                self.review(item, "screenshots")
            elif (extension(name) in IMAGES and not item.meta.make and not item.meta.taken
                  and not CAMERA_NAME.match(name)):
                self.review(item, "unsure")
            else:
                (dated if item.taken else undated).append(item)
        minutes = Counter(i.mtime_ns // 60_000_000_000 for i in undated)
        for item in undated:
            when = item.file_time
            # Many files with the same time were copied then, not taken then.
            if minutes[item.mtime_ns // 60_000_000_000] >= BULK_MTIME or not when or not plausible(when):
                self.review(item, "no-date")
            else:
                self.place(item, when.year, "Misc-estimated")
        return dated

    def _fitting(self, item: Item) -> str | None:
        """The existing folder that covers the day of a photo. The shortest one says most about it."""
        skip = self.misc | (self.unnamed if self.needs_folder(item) else set())
        fits = [((last - first).days, fold(name) in self.unnamed, folder)
                for folder, name, first, last in self.target.ranged(item.taken.year)
                if first <= item.day <= last and fold(name) not in skip and
                not (self.needs_folder(item) and self.ignored(folder, name)) and
                (last - first).days <= (SERIES_MAX_DAYS if self.is_event_name(name) else JOIN_MAX_DAYS)]
        return min(fits)[2] if fits else None

    def ignored(self, folder: str, name: str) -> bool:
        """existing_folders_ignore has the name without the dates, or the whole folder name."""
        return not {fold(folder), fold(name)}.isdisjoint(map(fold, self.job.existing_folders_ignore))

    def needs_folder(self, item: Item) -> bool:
        only = self.job.existing_folders_only
        return only == "all" or only == "photos" and extension(item.path.name) in IMAGES

    def has_no_folder(self, item: Item) -> bool:
        """Left out by existing_folders_only."""
        return self.needs_folder(item) and not (item.taken and self._fitting(item))

    def _join(self, item) -> bool:
        folder = self._fitting(item)
        if folder:
            self.place(item, item.taken.year, folder)
        return bool(folder)

    def _take_series(self, items):
        per_day = Counter(i.day for i in items)
        taken: set[int] = set()
        for start, end in _chains(d for d, n in per_day.items() if n >= DENSE_DAY):
            for region, group in _by_region([i for i in items if start <= i.day <= end], self.region):
                first, last = min(i.day for i in group), max(i.day for i in group)
                if (last - first).days > SERIES_MAX_DAYS:
                    continue
                if last > self.cutoff:
                    taken.update(map(id, group))  # may still be going on
                elif len(group) >= SERIES_FILES:
                    taken.update(map(id, group))
                    self.by_year(group, self.event_name(region, group))
        return [i for i in items if id(i) not in taken]


def _capture_time(name: str, meta: Meta, today: dt.date) -> dt.datetime | None:
    """Name first, then metadata. A date in the future is a wrong clock."""
    named = name_date(name)
    found = [named, meta.taken]
    if name.upper().startswith("PXL_") and named and meta.taken and abs(named - meta.taken) < dt.timedelta(days=1):
        found.reverse()  # Pixel phones write UTC into the name
    for when in found:
        if when and when.date() <= today + dt.timedelta(days=1):
            return when
    return None


def _excluded(path: Path, rel: Path, job: Job) -> bool:
    """A prefix counts from the start of any folder or file name, or as a full path. A postfix may omit the type."""
    starts = tuple(fold(p) for p in job.exclude_prefixes)
    ends = tuple(fold(p) for p in job.exclude_postfixes)
    inside = fold(str(rel))
    return (any(fold(str(path)).startswith(s) if s.startswith("/") else f"/{s}" in f"/{inside}" for s in starts)
            or inside.endswith(ends)
            or inside.rpartition(".")[0].endswith(tuple(e for e in ends if "." not in e)))


def _scan(job: Job, now: dt.datetime, is_done: Callable[..., bool], is_document: Callable[..., bool] | None,
          plan: Plan, has_no_folder: Callable[[Item], bool]) -> list[Item]:
    items = []

    def unreadable_folder(error: OSError):
        if not isinstance(error, FileNotFoundError):
            log.warning("cannot read %s: %s", error.filename, error.strerror)
            plan.unreadable += 1

    for counter, places in ((plan.at_place, job.exclude_places), (plan.at_prefix, job.place_prefixes)):
        for place in places:
            counter[place.name] = 0  # a place without photos may be a mistake, so it is shown too
    for path, stat in walk(job.source, on_error=unreadable_folder):
        if extension(path.name) not in IMAGES | VIDEOS:
            plan.ignored += 1
            continue
        if _excluded(path, path.relative_to(job.source), job):
            plan.excluded += 1
            continue
        if job.mode == "copy" and is_done(path, stat.st_size, stat.st_mtime_ns):
            continue
        # A file time far in the future is wrong and must not hold a dated photo until then. The change time
        # is set by this computer: if that one is in the future, our clock is behind and the file waits.
        changed = max([stat.st_ctime] + [stat.st_mtime] * (stat.st_mtime < now.timestamp() + 86400))
        age = now.timestamp() - changed
        if job.min_age_minutes and age < job.min_age_minutes * 60:
            plan.held += 1
            continue
        try:
            meta = read_meta(path)
        except FileNotFoundError:
            continue
        except OSError as e:
            log.warning("cannot read %s: %s", path, e.strerror)
            plan.unreadable += 1
            continue
        if job.skip_without_gps and not meta.gps:
            plan.without_gps += 1
            continue
        by_place = meta.gps and (job.exclude_places_for == "all" or extension(path.name) in IMAGES)
        place = next((p for p in job.exclude_places if p.contains(meta.gps)), None) if by_place else None
        if place:
            plan.at_place[place.name] += 1
            continue
        item = Item(path, path.relative_to(job.source), stat.st_size, stat.st_mtime_ns, meta,
                    _capture_time(path.name, meta, now.date()), _file_time(stat, now))
        if has_no_folder(item):
            plan.no_folder += 1
            continue
        # Last, because it is slow, and not for photos that wait anyway. Screenshots have a review folder of their own.
        if (job.exclude_documents and extension(path.name) in IMAGES and not SCREENSHOT.search(path.name)
                and not _too_new(item, _cutoff(job, now.date()))):
            try:
                if is_document(path, stat.st_size, stat.st_mtime_ns):
                    plan.documents.append(path)
                    continue
            except FileNotFoundError:
                continue
            except OSError as e:
                log.warning("cannot check %s: %s", path, e.strerror)
                plan.unreadable += 1
                continue
        near = next((p for p in job.place_prefixes if p.contains(meta.gps)), None) if meta.gps else None
        if near:
            plan.at_prefix[near.name] += 1
        items.append(item)
    return items


def _keep_order(item: Item, job: Job):
    """Of identical files, keep the one that says most about itself."""
    name = item.path.name
    return (_named_folder(item, job) is None, item.taken is None, not CAMERA_NAME.match(name), str(item.rel))


def _find_smaller(items: list[Item]):
    """Same name, camera and capture second in one run: only the largest is filed as a photo."""
    shots = defaultdict(list)
    for item in items:
        if item.meta.taken and extension(item.path.name) in IMAGES:
            shots[fold(item.path.name), item.meta.taken, item.meta.make, item.meta.model].append(item)
    for same in shots.values():
        largest = max(same, key=lambda i: i.size)
        for item in same:
            if item is not largest:
                item.smaller_of = largest


def check_folders(job: Job):
    needed = [job.source, job.target] + ([] if job.review.is_relative_to(job.target) else [job.review])
    for path in needed:
        if not path.is_dir():  # an unmounted disk must not look like an empty one
            raise FileNotFoundError(f"folder does not exist: {path}")


def build_plan(job: Job, settings: Settings, now: dt.datetime, is_done: Callable[..., bool],
               is_document: Callable[..., bool] | None = None) -> Plan:
    check_folders(job)
    plan = Plan(job)
    sorter = None

    def look_at_target() -> _Sorter:
        return _Sorter(job, settings, now.date(), Target(job, {j.review for j in settings.jobs}))
    if job.existing_folders_only != "none":
        sorter = look_at_target()
        known = {fold(n) for year in list(sorter.target.folders) for f, name, _, _ in sorter.target.ranged(year) for n in (f, name)}
        for name in job.existing_folders_ignore:
            if fold(name) not in known:  # maybe a typing error, and then photos come in that shouldn't
                log.warning("existing_folders_ignore: the target has no folder called %s", name)
    items = _scan(job, now, is_done, is_document, plan, sorter.has_no_folder if sorter else lambda item: False)
    if not items:
        return plan

    sorter = sorter or look_at_target()  # reading a large target takes a while, so not when there is nothing to do
    target = sorter.target
    move = job.mode == "move"
    fresh: list[Item] = []
    kept: dict[int, Path] = {}  # id(item) -> where its content is, or will be
    first_of: dict[int, list[Item]] = defaultdict(list)
    for item in sorted(items, key=lambda i: _keep_order(i, job)):
        item.duplicate_of = next((o for o in first_of[item.size] if target.same(o.path, item.path)), None)
        if item.duplicate_of:
            item.duplicate_of.taken = item.duplicate_of.taken or item.taken
        else:
            first_of[item.size].append(item)
    for item in items:
        if item.duplicate_of:
            continue
        existing = target.copy_of(item)
        if existing:
            kept[id(item)] = existing
        elif target.has_larger_version(item):
            sorter.review(item, "smaller-version")
        else:
            fresh.append(item)
    _find_smaller(fresh)
    for item in fresh:
        if item.smaller_of:
            sorter.review(item, "smaller-version")
    sorter.sort([i for i in fresh if not i.smaller_of])

    def add(item: Item, wanted: Path | None, kind: str, keeper: Path | None = None) -> Path | None:
        root = job.review if kind != "photo" else job.target
        path = target.free(wanted, root) if wanted else None
        plan.actions.append(Action(item.path, path, kind, item.size, item.mtime_ns, keeper))
        return path

    aside = job.review / "duplicates"
    in_review: dict[int, Path] = {}
    # Smaller versions after the larger ones, because they wait as long as those do.
    for item in sorted((i for i in items if not i.duplicate_of), key=lambda i: i.smaller_of is not None):
        if sorter.too_new(item) or item.smaller_of and id(item.smaller_of) not in kept:
            plan.held += 1
        elif id(item) in kept:
            add(item, _aside(aside, item) if move else None, "duplicate", kept[id(item)])
        elif id(item) in sorter.where:
            wanted = sorter.where[id(item)]
            if wanted.is_relative_to(job.review):
                in_review[id(item)] = job.review / wanted.relative_to(job.review).parts[0]
                kept[id(item)] = add(item, wanted, "review")
            else:
                kept[id(item)] = add(item, wanted, "photo")
        else:
            plan.held += 1
    # Duplicates last, and only next to a copy that stays: whoever empties duplicates/ must not lose a photo.
    for item in items:
        if not item.duplicate_of:
            continue
        keeper = id(item.duplicate_of)
        if keeper not in kept or sorter.too_new(item.duplicate_of):  # same photo, so the date of the kept file counts
            plan.held += 1
        elif keeper in in_review:
            add(item, _aside(in_review[keeper], item) if move else None, "review", kept[keeper])
        else:
            add(item, _aside(aside, item) if move else None, "duplicate", kept[keeper])
    return plan
