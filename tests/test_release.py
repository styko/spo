"""The built release must work on its own, away from the source code."""
import datetime as dt
import gzip
import hashlib
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from helpers import jpeg

import spo

ROOT = Path(__file__).parent.parent
D = dt.datetime


def build(folder):
    subprocess.run([sys.executable, "-I", ROOT / "scripts/build_release.py", folder], check=True, capture_output=True)
    return folder


@pytest.fixture(scope="module")
def release(tmp_path_factory):
    return build(tmp_path_factory.mktemp("release"))


def run(program, *args):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    return subprocess.run([sys.executable, program, *args], capture_output=True, text=True, check=False, env=env,
                          cwd=Path(program).parent)


def test_same_source_gives_the_same_files(release, tmp_path):
    again = build(tmp_path)
    for name in os.listdir(release):
        assert (release / name).read_bytes() == (again / name).read_bytes(), name


def test_checksums_match(release):
    lines = (release / "SHA256SUMS").read_text().splitlines()
    assert len(lines) == 1 and sorted(os.listdir(release)) == ["SHA256SUMS", "spo.pyz"]
    for line in lines:
        digest, name = line.split("  ")
        assert hashlib.sha256((release / name).read_bytes()).hexdigest() == digest


def test_version(release):
    assert run(release / "spo.pyz", "--version").stdout.strip() == spo.__version__


def test_program_sorts_a_named_trip_with_env_and_state_next_to_it(release, world):
    program = world.root / "spo.pyz"
    program.write_bytes((release / program.name).read_bytes())
    for i in range(20):
        jpeg(world.src / f"IMG_{i}.jpg", D(2024, 8, 1 + i // 5, 9, i), gps=(47.26, 11.39))
    assert run(program, "init", world.src, world.dst).returncode == 0
    config = world.root / "spo.toml"
    config.write_text(config.read_text().replace("dry_run = true", "dry_run = false\nmin_age_minutes = 0"))
    out = run(program, "run")
    assert out.returncode == 0, out.stdout + out.stderr
    assert {str(p.parent.relative_to(world.dst)) for p in world.dst.rglob("*.jpg")} == {
        "2024/Austria-Innsbruck-01.08-04.08"}
    journal = next((world.root / "state").glob("journal-*.jsonl"))
    assert run(program, "undo", journal).returncode == 0
    assert len(world.tree(world.src)) == 20


def test_licence_and_place_credit_travel_with_the_program(release):
    with zipfile.ZipFile(release / "spo.pyz") as z:
        assert z.read("LICENSE") == (ROOT / "LICENSE").read_bytes()
        places = gzip.decompress(z.read("spo/places.tsv.gz")).decode().splitlines()[0]
    shown = " ".join(run(release / "spo.pyz", "--help").stdout.split())  # the help is wrapped
    for text in (places, shown):
        assert "GeoNames" in text and "CC BY 4.0" in text
