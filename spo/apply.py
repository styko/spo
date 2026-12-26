"""Carry out a plan. Nothing is overwritten, and every change is in an undo journal."""
import ctypes
import datetime as dt
import errno
import fcntl
import hashlib
import json
import logging
import os
import re
import sqlite3
import sys
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .metadata import file_hash
from .planner import Action, Plan

log = logging.getLogger("spo")
FATAL = {errno.ENOSPC, errno.EDQUOT, errno.EROFS, errno.ENOTSUP}
LEFTOVER_SECONDS = 3600  # younger temporary files may belong to another run
CLAIMED = re.compile(r"\.spo-[0-9a-f]{12}-(.+)")
PART = re.compile(r"\.syncthing\.spo-[0-9a-f]{32}\.tmp")
UNSUPPORTED = {errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}


def private(path: Path, mode: str):
    """Open a file that only this user can read: it lists photo names and places."""
    return open(path, mode, encoding="utf-8", errors="surrogateescape",
                opener=lambda name, flags: os.open(name, flags, 0o600))


def _is_empty(folder: Path) -> bool:
    with os.scandir(folder) as entries:
        return next(entries, None) is None


class Busy(Exception):
    pass


class State:
    """State folder: a lock, and the list of source files that were already copied."""

    def __init__(self, folder: Path):
        self.dir = Path(folder)

    def __enter__(self):
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._lock = private(self.dir / "lock", "w")
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._lock.close()
            raise Busy(f"another run is using {self.dir}") from None
        private(self.dir / "state.db", "a").close()
        self._db = sqlite3.connect(self.dir / "state.db", isolation_level=None)
        self._db.execute("CREATE TABLE IF NOT EXISTS done (path BLOB PRIMARY KEY, size INTEGER, mtime_ns INTEGER)")
        self._db.execute("CREATE TABLE IF NOT EXISTS looks (path BLOB PRIMARY KEY, size INTEGER, mtime_ns INTEGER, "
                         "model REAL, paper REAL, lines REAL)")
        return self

    def __exit__(self, *_):
        self._db.close()
        self._lock.close()

    def _execute(self, sql: str, *values):
        try:
            return self._db.execute(sql, values)
        except sqlite3.Error as e:
            raise OSError(errno.ENOSPC, f"can't use {self.dir / 'state.db'}: {e}") from None

    def is_done(self, path, size: int, mtime_ns: int) -> bool:
        row = self._execute("SELECT size, mtime_ns FROM done WHERE path = ?", os.fsencode(path)).fetchone()
        return row == (size, mtime_ns)

    def mark(self, path, size: int, mtime_ns: int):
        self._execute("INSERT OR REPLACE INTO done VALUES (?, ?, ?)", os.fsencode(path), size, mtime_ns)

    def forget(self, path):
        self._execute("DELETE FROM done WHERE path = ?", os.fsencode(path))

    def look(self, path, size: int, mtime_ns: int) -> tuple[float, float, float] | None:
        """What Documents found out about this version of a photo."""
        return self._execute("SELECT model, paper, lines FROM looks WHERE path = ? AND size = ? AND mtime_ns = ?",
                             os.fsencode(path), size, mtime_ns).fetchone()

    def keep_look(self, path, size: int, mtime_ns: int, look: tuple[float, float, float]):
        self._execute("INSERT OR REPLACE INTO looks VALUES (?, ?, ?, ?, ?, ?)", os.fsencode(path), size, mtime_ns, *look)

    @property
    def _targets(self) -> Path:
        return self.dir / "targets.json"

    def _known(self) -> dict[str, bool]:
        """Folders that had files -> whether they were a disk of their own."""
        try:
            known = json.loads(self._targets.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return known if isinstance(known, dict) else {}

    def _save(self, known: dict[str, bool]):
        part = self._targets.with_suffix(".tmp")
        with private(part, "w") as f:
            json.dump(known, f)
        os.replace(part, self._targets)

    def remember(self, folder: Path):
        known, mounted = self._known(), os.path.ismount(folder)
        if known.get(str(folder)) is not mounted:
            self._save({**known, str(folder): mounted})

    def forget_empty(self, folders: set[Path]):
        gone = {str(f) for f in folders if f.is_dir() and _is_empty(f)}
        known = self._known()
        if gone & known.keys():
            self._save({k: v for k, v in known.items() if k not in gone})

    def check_mounted(self, folder: Path, may_be_empty: bool = False):
        """Stop when a disk that was there before is missing: files would land in the folder below it."""
        was, empty = self._known().get(str(folder)), _is_empty(folder)
        if was and not os.path.ismount(folder):
            raise OSError(errno.ENOENT, f"this was a disk of its own before and is a normal folder now, is the disk mounted? "
                                        f"{folder} (if this is right, delete {self._targets})")
        if empty and not may_be_empty:
            if was is not None:
                raise OSError(errno.ENOENT, f"the folder had files before and is empty now, is the disk mounted? {folder} "
                                            f"(if you emptied it yourself, delete {self._targets})")
            log.warning("%s is empty; if it should be on another disk, check that the disk is mounted", folder)
        elif not empty:
            self.remember(folder)


@dataclass
class Result:
    done: int = 0
    failed: int = 0
    skipped: int = 0
    journal: Path | None = None


def _unchanged(path: Path, size: int, mtime_ns: int) -> bool:
    stat = path.stat()
    return (stat.st_size, stat.st_mtime_ns) == (size, mtime_ns)


def _sync_folder(folder: Path):
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _native_rename(source: Path, target: Path):
    """One atomic step that fails if the target exists. Python has no function for it."""
    libc = ctypes.CDLL(None, use_errno=True)
    old, new = os.fsencode(source), os.fsencode(target)
    if sys.platform == "darwin":
        failed = libc.renamex_np(old, new, 4)  # RENAME_EXCL
    elif hasattr(libc, "renameat2"):
        failed = libc.renameat2(-100, old, -100, new, 1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise OSError(errno.ENOSYS, "no renameat2")
    if failed:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(target))


def _rename_new(source: Path, target: Path, ours: bool = False):
    """Rename that never replaces a file, even one that appeared a moment ago (os.rename would).

    ours: the source has a temporary name that nobody else uses.
    """
    try:
        _native_rename(source, target)
        return
    except OSError as e:
        if e.errno not in UNSUPPORTED:
            raise
    before = source.lstat()
    try:
        os.link(source, target)  # also fails if the target exists
    except OSError as e:
        if e.errno in UNSUPPORTED | {errno.EPERM}:
            raise OSError(errno.ENOTSUP, "this disk can't rename files without the risk of overwriting others",
                          str(target)) from None
        raise
    if ours:
        source.unlink()
        return
    try:
        _discard(source, before)
    except OSError:
        if source.exists() and os.path.samestat(source.lstat(), target.lstat()):
            target.unlink()  # the source stays, so take back its second name
        raise


def _restore(claimed: Path, path: Path):
    try:
        try:
            _rename_new(claimed, path, ours=True)
        except FileExistsError:
            _rename_new(claimed, path.with_name(f"{path.stem} (kept {uuid.uuid4().hex[:8]}){path.suffix}"), ours=True)
    except OSError as e:
        raise OSError(e.errno, f"{e.strerror}; nothing is lost, but the file is now called {claimed}") from None


def _discard(path: Path, expected: os.stat_result) -> bool:
    """Delete a file that has a copy elsewhere. False: it was replaced meanwhile, and the new version stays."""
    # Under a name nobody else uses it can be checked and deleted without a race. After a crash, recover() needs the
    # old name.
    name = path.name if len(os.fsencode(path.name)) < 230 else f"long-name{path.suffix}"
    claimed = path.with_name(f".spo-{uuid.uuid4().hex[:12]}-{name}")
    try:
        os.rename(path, claimed)
    except FileNotFoundError:
        return True  # someone else removed it: the copy is the only one now, so it stays
    if not _unchanged(claimed, expected.st_size, expected.st_mtime_ns):
        _restore(claimed, path)
        return False
    try:
        claimed.unlink()
    except OSError:
        _restore(claimed, path)
        raise
    return True


def recover(roots: Iterable[Path]):
    """Clean up after a run that was killed: hidden files get their name back, half copies are deleted."""
    for root in roots:
        for folder, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in files:
                claimed = CLAIMED.fullmatch(name)
                if not claimed and not PART.fullmatch(name):
                    continue
                path = Path(folder, name)
                try:
                    if time.time() - path.lstat().st_ctime < LEFTOVER_SECONDS:
                        continue
                    if claimed:
                        _restore(path, path.with_name(claimed[1]))
                        log.warning("restored after an interrupted run: %s", path.with_name(claimed[1]))
                    else:
                        path.unlink()
                except OSError as e:
                    log.warning("%s: %s", path, e.strerror)


def _copy(source: Path, target: Path):
    """Copy through a temporary file, so a half-written photo never has a real name."""
    before = source.stat()
    # Syncthing never syncs files named like its own temporary files.
    part = target.parent / f".syncthing.spo-{uuid.uuid4().hex}.tmp"
    digest = hashlib.sha256()
    try:
        with open(source, "rb") as src, open(part, "xb") as dst:
            while chunk := src.read(1 << 20):
                digest.update(chunk)
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        if file_hash(part) != digest.hexdigest() or not _unchanged(source, before.st_size, before.st_mtime_ns):
            raise OSError(errno.EIO, "copy does not match the source")
        os.utime(part, ns=(before.st_atime_ns, before.st_mtime_ns))
        _rename_new(part, target, ours=True)
    finally:
        part.unlink(missing_ok=True)


def _move(source: Path, target: Path):
    try:
        _rename_new(source, target)
        return
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
    if not os.access(source.parent, os.W_OK | os.X_OK):
        raise OSError(errno.EACCES, "it can't be removed from its folder, so it was not copied either")
    before = source.stat()
    _copy(source, target)
    made = target.stat()
    try:
        # The new names must survive a power cut before the only other copy goes.
        for folder in target.parents:
            if not os.access(folder, os.W_OK):
                break
            _sync_folder(folder)
        gone = _discard(source, before)
    except OSError:
        # Without this, every run would add another copy.
        if source.exists() and _unchanged(source, before.st_size, before.st_mtime_ns):
            _discard(target, made)
        raise
    if not gone:
        raise OSError(errno.EAGAIN, "source changed while it was copied, both files are kept")


def _check_keeper(action: Action):
    """A duplicate may only be put aside while the copy that stays is really there."""
    try:
        digest = file_hash(action.source)
        before = action.keeper.stat()
        # The keeper is read last, and both are checked again: hashing a long video takes a while.
        same = (file_hash(action.keeper) == digest
                and _unchanged(action.keeper, before.st_size, before.st_mtime_ns)
                and _unchanged(action.source, action.size, action.mtime_ns))
    except OSError:
        same = False
    if not same:
        raise OSError(errno.ENOENT, f"the copy to keep is missing or different: {action.keeper}")


class _Journal:
    """The whole plan is on disk before the first change, then a line before and after every file."""

    def __init__(self, plan: Plan, mode: str, folder: Path):
        self.path = folder / f"journal-{dt.datetime.now():%Y%m%d-%H%M%S-%f}.jsonl"
        self._file = private(self.path, "x")
        roots = [str(plan.job.target), str(plan.job.review)]
        for number, a in enumerate(plan.actions):
            if a.target:
                self._write({"n": number, "mode": mode, "source": str(a.source), "target": str(a.target),
                             "size": a.size, "mtime_ns": a.mtime_ns, "roots": roots})
        self._sync()
        _sync_folder(folder)

    def _write(self, record: dict):
        self._file.write(json.dumps(record) + "\n")

    def _sync(self):
        self._file.flush()
        os.fsync(self._file.fileno())
        self._synced = time.monotonic()

    def note(self, what: str, number: int, **more):
        self._write({what: number, **more})
        self._file.flush()
        if time.monotonic() - self._synced > 1:  # not for every file: that would wear out an SD card
            self._sync()

    def close(self):
        self._sync()
        self._file.close()


def apply_plan(plan: Plan, mode: str, state: State) -> Result:
    result = Result()
    if not plan.actions:
        return result
    journal = _Journal(plan, mode, state.dir)
    result.journal = journal.path
    log.info("undo journal: %s", result.journal)
    remembered = False
    try:
        for number, a in enumerate(plan.actions):
            try:
                if not _unchanged(a.source, a.size, a.mtime_ns):
                    raise OSError(errno.EAGAIN, "file changed since it was scanned")
                if a.keeper:
                    _check_keeper(a)
                if a.target:
                    a.target.parent.mkdir(parents=True, exist_ok=True)
                    journal.note("start", number)
                    (_move if mode == "move" else _copy)(a.source, a.target)
                    result.done += 1
                    journal.note("done", number, mtime_ns=_file_time(a.target, a.mtime_ns))
                    if a.kind == "photo" and not remembered:
                        state.remember(plan.job.target)
                        remembered = True
                else:
                    result.skipped += 1
                if mode == "copy":
                    state.mark(a.source, a.size, a.mtime_ns)
            except OSError as e:
                if e.errno in FATAL:
                    raise
                log.error("%s: %s", a.source, e.strerror or e)
                result.failed += 1
                journal.note("failed", number)
    finally:
        journal.close()
    return result


def _file_time(path: Path, default: int) -> int:
    """As the disk stored it: exFAT and others round it."""
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return default


def _undo_entry(entry: dict, state: State) -> bool:
    """False: this change never happened. Raises OSError when it can't be reversed safely."""
    source, target = Path(entry["source"]), Path(entry["target"])
    size, mtime_ns, move = entry["size"], entry["mtime_ns"], entry["mode"] == "move"
    if not entry["started"]:
        # Never happened, or a power cut lost the last notes.
        if not os.path.lexists(target) or (source.exists() if move else not state.is_done(source, size, mtime_ns)):
            return False
    if not os.path.lexists(target):
        in_place = source.exists() and _unchanged(source, size, mtime_ns)
        if in_place if move else not state.is_done(source, size, mtime_ns):
            return False
        raise OSError(errno.ENOENT, "no longer there, moved or renamed since the run")
    both = move and os.path.lexists(source)
    if both and not os.path.samestat(source.lstat(), target.lstat()):
        # The run was cut off between the copy and the removal of the source, or this is another photo.
        if not (_unchanged(source, size, mtime_ns) and _unchanged(target, size, entry["target_mtime_ns"])
                and file_hash(source) == file_hash(target)):
            raise OSError(errno.EEXIST, "the source name is in use, left in place")
    if not _unchanged(target, size, entry["target_mtime_ns"]):
        raise OSError(errno.EAGAIN, "changed since the run, left in place")
    if both:
        target.unlink()  # one file under two names, from a run that was cut off
    elif move:
        source.parent.mkdir(parents=True, exist_ok=True)
        _move(target, source)
    else:
        if not source.exists() or not _unchanged(source, size, mtime_ns):
            raise OSError(errno.ENOENT, "the source is gone or edited, so this copy is kept")
        target.unlink()
    state.forget(source)
    roots = {Path(r) for r in entry["roots"]}
    for folder in target.parents:
        if folder in roots:
            break
        try:
            folder.rmdir()
        except OSError:
            break
    return True


ENTRY = {"n": int, "mode": str, "source": str, "target": str, "size": int, "mtime_ns": int, "roots": list}


def _read_journal(path: Path) -> tuple[list[dict], int]:
    """(entries to undo, number of broken lines)"""
    entries: dict[int, dict] = {}
    broken = 0
    for line in Path(path).read_text(encoding="utf-8", errors="surrogateescape").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            record = None
        number = next(iter(record.values()), None) if isinstance(record, dict) and len(record) < 3 else None
        known = entries.get(number) if type(number) is int else None
        if isinstance(record, dict) and all(isinstance(record.get(k), kind) for k, kind in ENTRY.items()):
            entries[record["n"]] = {**record, "target_mtime_ns": record["mtime_ns"], "started": False}
        elif known and "start" in record:
            known["started"] = True
        elif known and isinstance(record.get("mtime_ns"), int) and "done" in record:
            known["target_mtime_ns"] = record["mtime_ns"]
        elif known and "failed" in record:
            del entries[known["n"]]
        elif not (isinstance(record, dict) and "failed" in record):
            log.error("unreadable journal line, skipped")
            broken += 1
    return list(entries.values()), broken


def _done_later(journal: Path) -> set[tuple[str, str]]:
    """(source, target) of the files that newer runs moved or copied."""
    done = set()
    for path in Path(journal).resolve().parent.glob("journal-*.jsonl"):
        if path.name > Path(journal).name:
            done.update((e["source"], e["target"]) for e in _read_journal(path)[0] if e["started"])
    return done


def undo(journal: Path, state: State) -> tuple[int, int]:
    """Reverse one run. Returns (undone, left alone)."""
    entries, left = _read_journal(journal)
    later = _done_later(journal)
    recover({Path(r) for e in entries for r in e["roots"]})
    undone, touched = 0, set()
    for entry in reversed(entries):
        if (entry["source"], entry["target"]) in later:
            log.info("%s: put there by a later run, left in place", entry["target"])
            continue
        try:
            if _undo_entry(entry, state):
                undone += 1
                touched.update(Path(r) for r in entry["roots"] if Path(entry["target"]).is_relative_to(r))
        except OSError as e:
            log.error("%s: %s", entry["target"], e.strerror or e)
            left += 1
    state.forget_empty(touched)
    return undone, left
