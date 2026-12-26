"""Command line: init, check, plan, run, undo, get-model."""
import argparse
import datetime as dt
import json
import logging
import os
import re
import sys
import tomllib
from collections import Counter
from importlib.resources import files
from pathlib import Path

from . import __version__
from .apply import Busy, State, apply_plan, private, recover, undo
from .config import BASE, ConfigError, Job, Settings, load, read_config
from .documents import Documents, NotReady, check_ready, fetch_model
from .places import locate
from .planner import Plan, build_plan, check_folders

log = logging.getLogger("spo")
DEFAULT_CONFIG = BASE / "spo.toml"
KEEP_PLANS = 50


def init(file: Path, folders: list[Path]) -> int:
    """Write the first settings file. An existing one is never replaced."""
    if file.exists():
        raise ConfigError(f"{file} already exists; edit it, or delete it to start again")
    text = files(__package__).joinpath("template.toml").read_text(encoding="utf-8")
    if folders:
        if len(folders) != 2:
            raise ConfigError("init needs both folders: init <source> <target>")
        for key, folder in zip(("source", "target"), folders, strict=True):
            folder = folder.expanduser().resolve()
            if not folder.is_dir():
                raise ConfigError(f"folder does not exist: {folder}")
            text = text.replace(f'\n{key} = ""\n', f"\n{key} = {json.dumps(str(folder), ensure_ascii=False)}\n")
        load(tomllib.loads(text))
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError:
        raise ConfigError("a folder name is not valid UTF-8, so it can't be used in the settings") from None
    # O_EXCL: also safe when two runs start at once.
    with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(data)
    print(f"settings written: {file}")
    print("next: " + ("plan (shows what would happen, changes nothing)" if folders
                      else "set source and target in that file, then use plan"))
    return 0


def _write_manifest(plan: Plan, state: State) -> Path:
    path = state.dir / f"plan-{dt.datetime.now():%Y%m%d-%H%M%S-%f}-{plan.job.name}.tsv"
    with private(path, "x") as f:
        f.write("kind\tsource\ttarget\n")
        for a in plan.actions:
            f.write("\t".join(str(x).replace("\t", " ").replace("\n", " ")
                              for x in (a.kind, a.source, a.target or "(already in target)")) + "\n")
        for document in plan.documents:
            f.write("document\t" + str(document).replace("\t", " ").replace("\n", " ") + "\t(stays in the source)\n")
    plans = [p for p in state.dir.iterdir() if re.fullmatch(r"plan-\d{8}-\d{6}-\d{6}-[\w-]+\.tsv", p.name)]
    for old in sorted(plans)[:-KEEP_PLANS]:
        old.unlink()
    return path


def _summary(plan: Plan) -> str:
    folders: Counter[str] = Counter()
    for a in plan.actions:
        if a.target is None:
            folders["(already in target, skipped)"] += 1
        elif a.kind == "photo":
            folders["/".join(a.target.relative_to(plan.job.target).parts[:2])] += 1
        else:
            folders[f"{plan.job.review}/{a.target.relative_to(plan.job.review).parts[0]}"] += 1
    lines = [f"  {count:6}  {folder}" for folder, count in sorted(folders.items())]
    lines.append(f"  held back: {plan.held}, excluded: {plan.excluded}, without GPS: {plan.without_gps}, not photos or videos: {plan.ignored}, unreadable: {plan.unreadable}")
    if plan.job.existing_folders_only != "none":
        lines.append(f"  left out, no named folder for that day: {plan.no_folder}")
    if plan.job.exclude_documents:
        lines.append(f"  left out as documents: {len(plan.documents)}")
    for text, places in (("left out by place", plan.at_place), ("photos at places with a prefix", plan.at_prefix)):
        if places:
            lines.append(f"  {text}: " + ", ".join(f"{name} {n}" for name, n in sorted(places.items())))
    return "\n".join(lines)


def run_job(job: Job, settings: Settings, dry_run: bool) -> bool:
    """Returns True when nothing failed."""
    with State(settings.state_dir) as state:
        log.info("job %s: %s -> %s (%s)", job.name, job.source, job.target, job.mode)
        check_folders(job)
        state.check_mounted(job.target)
        if not job.review.is_relative_to(job.target):
            state.check_mounted(job.review, may_be_empty=True)
        if not dry_run:
            recover({job.source, job.target, job.review})
        now = dt.datetime.now()
        plan = build_plan(job, settings, now, state.is_done, Documents(state) if job.exclude_documents else None)
        log.info("job %s plan:\n%s", job.name, _summary(plan))
        if dry_run:
            where = f", full list: {_write_manifest(plan, state)}" if plan.actions or plan.documents else ""
            log.info("job %s: DRY RUN, nothing was changed%s", job.name, where)
            return not plan.unreadable
        result = apply_plan(plan, job.mode, state)
        log.info("job %s: %d done, %d skipped, %d failed%s", job.name, result.done, result.skipped, result.failed,
                 f", undo with: undo {result.journal}" if result.journal else "")
        return not result.failed and not plan.unreadable


def _try_job(job: Job, settings: Settings, dry_run: bool) -> bool:
    """As run_job. A job that fails doesn't keep the next one from running."""
    try:
        return run_job(job, settings, dry_run)
    except Busy as e:
        log.error("job %s not started: %s", job.name, e)
    except (OSError, NotReady) as e:
        log.error("job %s failed: %s", job.name, e)
    except Exception:
        log.exception("job %s failed", job.name)
    return False


def check(settings: Settings) -> int:
    ok = True
    print(f"state: {settings.state_dir}")
    for job in settings.jobs:
        print(f"job {job.name}:\n  source: {job.source}\n  target: {job.target}\n  review: {job.review}\n"
              f"  mode: {job.mode}, dry run: {job.dry_run}, older than {job.older_than_days} days, "
              f"unchanged for {job.min_age_minutes} minutes, keep names: {job.keep_names}, "
              f"skip without GPS: {job.skip_without_gps}, exclude documents: {job.exclude_documents}, "
              f"existing folders only: {job.existing_folders_only}")
        for what, values in (("starts", job.exclude_prefixes), ("ends", job.exclude_postfixes)):
            if values:
                print(f"  excluded when the path {what} with: {', '.join(values)}")
        for own, names in (("Misc", job.misc_names), ("Unnamed", job.unnamed_names)):
            if names:
                print(f"  folders used like {own}: {', '.join(names)}")
        if job.existing_folders_ignore:
            print(f"  existing folders that don't count: {', '.join(job.existing_folders_ignore)}")
        left_out = "left out" if job.exclude_places_for == "all" else "left out, photos only"
        for what, places in ((left_out, job.exclude_places), ("with a prefix", job.place_prefixes)):
            for i, place in enumerate(places):
                town = locate(place.gps)
                print(f"  place {what}: {place.name}, {place.km:g} km around, "
                      + (f"near {town[1]}, {town[0]}" if town else "no town near, are latitude and longitude swapped?"))
                first = next((p for p in places[:i] if p.contains(place.gps)), None)
                if first:
                    print(f"  NOTE: {place.name} lies inside {first.name}, which comes first and wins")
        if job.exclude_documents:
            try:
                check_ready(settings.state_dir)
            except NotReady as e:
                ok = False
                print(f"  PROBLEM: {e}")
        needs = [(job.source, os.R_OK | os.X_OK | (os.W_OK if job.mode == "move" else 0)),
                 (job.target, os.R_OK | os.W_OK | os.X_OK)]
        if job.review.exists() or not job.review.is_relative_to(job.target):
            needs.append((job.review, os.R_OK | os.W_OK | os.X_OK))
        for path, access in needs:
            if not path.is_dir() or not os.access(path, access):
                ok = False
                print(f"  PROBLEM: {path} is missing or this user lacks access")
    try:
        with State(settings.state_dir):
            pass
    except OSError as e:
        ok = False
        print(f"PROBLEM: state folder: {e}")
    except Busy:
        pass
    print("OK" if ok else "NOT OK")
    return 0 if ok else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="spo", description="Sort photos and videos into folders by year, trip and event.",
                                     epilog="MIT License. Place names: GeoNames (https://www.geonames.org), shortened, "
                                            "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/).")
    parser.add_argument("--config", type=Path, help=f"settings file (default: {DEFAULT_CONFIG})")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("init", help="write a settings file").add_argument(
        "folders", type=Path, nargs="*", metavar="source target", help="the two folders; can also be filled in later")
    commands.add_parser("check", help="validate the settings and folder access")
    for name, text in (("plan", "show what would happen, change nothing"), ("run", "run the jobs once, now")):
        commands.add_parser(name, help=text).add_argument("--job", metavar="NAME", help="only the job with this name")
    commands.add_parser("get-model", help="download the model for exclude_documents (89 MB)")
    commands.add_parser("undo", help="reverse one run").add_argument("journal", type=Path)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)

    try:
        file = args.config or DEFAULT_CONFIG
        if args.command == "init":
            return init(file, args.folders)
        if not args.command:
            if not file.exists():
                return init(file, [])
            parser.print_help()
            return 0
        if not file.is_file():
            raise ConfigError(f"no such file: {file}; create it with: init <source> <target>")
        settings = load(read_config(file))
        if args.command == "check":
            return check(settings)
        if args.command == "get-model":
            print(f"model ready: {fetch_model(settings.state_dir)}")
            return 0
        if args.command == "undo":
            with State(settings.state_dir) as state:
                undone, left = undo(args.journal, state)
            log.info("undone: %d, left alone: %d", undone, left)
            return 1 if left else 0
        jobs = [j for j in settings.jobs if args.job in (None, j.name)]
        if not jobs:
            raise ConfigError(f"there is no job {args.job}; the jobs are: {', '.join(j.name for j in settings.jobs)}")
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    except (OSError, ValueError, Busy, NotReady) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0 if all([_try_job(job, settings, args.command == "plan" or job.dry_run) for job in jobs]) else 1
