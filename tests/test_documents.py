"""exclude_documents. The model itself is too large for the tests; it is replaced, apart from the limits."""
import datetime as dt
import hashlib
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from helpers import jpeg, mp4

from spo import cli, documents
from spo.apply import State

D = dt.datetime
DAY = D(2024, 2, 5)
PAPER, PHOTO = (0.9, 0.8, 0.05), (0.1, 0.2, 0.05)


@pytest.fixture
def looks(world, monkeypatch):
    """Files with "doc" in their name are documents. Returns the names that were looked at."""
    seen = []

    def look(self, path):
        seen.append(path.name)
        if "broken" in path.name:
            raise OSError(None, "can't be opened")
        return PAPER if "doc" in path.name else PHOTO
    monkeypatch.setattr(documents, "check_ready", lambda folder: None)
    monkeypatch.setattr(documents.Documents, "_look", look)
    world.config.update(exclude_documents=True, mode="move")
    return seen


def job(world, dry_run=False):
    s = world.settings
    return cli.run_job(s.jobs[0], s, dry_run)


# Model, paper, lines of real photos, checked by a person.
@pytest.mark.parametrize("scores,expected", [
    ((0.94, 0.81, 0.036), True), ((0.89, 0.67, 0.027), True), ((0.69, 0.40, 0.038), True),  # few lines, but clear
    ((0.65, 0.77, 0.104), True), ((0.60, 0.65, 0.077), True),
    ((0.60, 0.04, 0.087), False), ((0.59, 0.73, 0.031), False), ((0.52, 0.27, 0.041), False), ((0.51, 0.38, 0.041), False),
    ((0.35, 0.41, 0.084), False), ((0.07, 0.52, 0.203), False), ((0.0, 0.0, 0.0), False),
])
def test_limits(scores, expected):
    assert documents.looks_like_document(*scores) is expected


def test_documents_stay_in_the_source(world, looks, caplog):
    caplog.set_level(logging.INFO)
    jpeg(world.src / "IMG_1_doc.jpg", DAY)
    jpeg(world.src / "IMG_2.jpg", DAY)
    mp4(world.src / "VID_doc.mp4", DAY)
    jpeg(world.src / "Screenshot_20240205_doc.jpg", DAY)
    assert job(world)
    assert world.tree(world.src) == ["IMG_1_doc.jpg"]
    assert "left out as documents: 1" in caplog.text and "stays in the source" in caplog.text
    assert sorted(looks) == ["IMG_1_doc.jpg", "IMG_2.jpg"]  # not the video, and screenshots have their own folder


def test_every_photo_is_looked_at_once_unless_it_changes(world, looks):
    path = jpeg(world.src / "IMG_1_doc.jpg", DAY)
    for _ in range(3):
        job(world, dry_run=True)
    assert looks == ["IMG_1_doc.jpg"]
    jpeg(path, DAY, pad=100)
    job(world)
    assert len(looks) == 2 and path.exists()


def test_photo_that_cannot_be_checked_stays(world, looks):
    jpeg(world.src / "IMG_broken.jpg", DAY)
    assert not job(world)
    assert world.tree(world.src) == ["IMG_broken.jpg"]


def test_plan_lists_the_documents(world, looks, caplog):
    caplog.set_level(logging.INFO)
    jpeg(world.src / "IMG_1_doc.jpg", DAY)
    job(world, dry_run=True)
    plan = next(world.settings.state_dir.glob("plan-*.tsv"))
    assert f"document\t{world.src}/IMG_1_doc.jpg\t(stays in the source)\n" in plan.read_text()
    assert f"full list: {plan}" in caplog.text


def test_photos_that_are_too_new_are_checked_when_their_turn_comes(world, looks):
    now = dt.datetime.now()
    jpeg(world.src / "IMG_1_doc.jpg", now - dt.timedelta(days=10))
    jpeg(world.src / "IMG_2_doc.jpg", now - dt.timedelta(days=50))
    job(world)
    assert looks == ["IMG_2_doc.jpg"]
    world.config["older_than_days"] = 5
    job(world)
    assert looks == ["IMG_2_doc.jpg", "IMG_1_doc.jpg"]
    assert world.tree(world.src) == ["IMG_1_doc.jpg", "IMG_2_doc.jpg"]


def test_other_excludes_come_first(world, looks):
    jpeg(world.src / "Private/IMG_1.jpg", DAY)
    world.config["exclude_prefix"] = ["Private/"]
    job(world)
    assert looks == []


def test_off_by_default(world, looks):
    del world.config["exclude_documents"]
    jpeg(world.src / "IMG_1_doc.jpg", DAY)
    job(world)
    assert (looks, world.tree(world.src)) == ([], [])


@pytest.mark.parametrize("missing", ["package", "model"])
def test_nothing_moves_while_a_part_is_missing(world, monkeypatch, caplog, capsys, missing):
    world.config.update(exclude_documents=True, mode="move")
    monkeypatch.setattr(documents.importlib.util, "find_spec", lambda name: None if missing == "package" else object())
    jpeg(world.src / "IMG_1.jpg", DAY)
    s = world.settings
    assert cli._try_job(s.jobs[0], s, False) is False
    assert world.tree(world.src) == ["IMG_1.jpg"]
    hint = "pip install" if missing == "package" else "get-model"
    assert hint in caplog.text and "Traceback" not in caplog.text
    assert cli.check(s) == 1
    assert hint in capsys.readouterr().out


def test_model_is_downloaded_once_and_checked(tmp_path, monkeypatch):
    source, folder = tmp_path / "source", tmp_path / "state"
    source.write_bytes(b"model")
    with pytest.raises(documents.NotReady):
        documents.fetch_model(folder, source.as_uri())
    assert list(folder.iterdir()) == []
    monkeypatch.setattr(documents, "MODEL_SHA256", hashlib.sha256(b"model").hexdigest())
    path = documents.fetch_model(folder, source.as_uri())
    source.unlink()
    assert documents.fetch_model(folder, source.as_uri()) == path and path.read_bytes() == b"model"


def test_usage_data_is_switched_off_before_the_library_loads(tmp_path, monkeypatch):
    """The README promises that nothing leaves the computer."""
    class Library:
        def find_spec(self, name, path=None, target=None):
            if name == "onnxruntime":
                seen.append(os.environ.get("ORT_DISABLE_TELEMETRY"))
                raise ImportError("stop here")
    seen = []
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    monkeypatch.delitem(sys.modules, "onnxruntime", raising=False)
    monkeypatch.setattr(sys, "meta_path", [Library(), *sys.meta_path])
    with pytest.raises(ImportError, match="stop here"):
        documents._Model(tmp_path / "model")
    assert seen == ["1"]


# --- with the real packages

def test_the_library_leaves_no_trace_in_the_home_folder(tmp_path):
    """onnxruntime stores a device ID there as soon as it is loaded with its usage data switched on."""
    pytest.importorskip("onnxruntime")
    home = tmp_path / "home"
    home.mkdir()
    (tmp_path / "model").write_bytes(b"broken")
    code = ("import sys, time; from pathlib import Path; from spo import documents\n"
            "try: documents._Model(Path(sys.argv[1]))\n"
            "except documents.NotReady: assert 'onnxruntime' in sys.modules; time.sleep(2); print('loaded')")
    env = {k: v for k, v in os.environ.items() if k != "ORT_DISABLE_TELEMETRY" and not k.startswith("XDG_")}
    ran = subprocess.run([sys.executable, "-B", "-c", code, tmp_path / "model"], capture_output=True, text=True, check=False,
                         cwd=Path(__file__).parent.parent, env={**env, "HOME": str(home)})
    assert ran.stdout == "loaded\n", ran.stderr
    assert [str(f.relative_to(home)) for f in home.rglob("*")] == []


@pytest.mark.skipif("SPO_TEST_MODEL" not in os.environ, reason="needs the folder with the model in SPO_TEST_MODEL")
def test_real_model_tells_a_page_from_a_landscape():
    from PIL import Image, ImageDraw
    model = documents._Model(Path(os.environ["SPO_TEST_MODEL"]) / documents.MODEL)
    page = Image.new("RGB", (384, 512), (238, 236, 230))
    draw = ImageDraw.Draw(page)
    for y in range(50, 470, 14):
        x = 40
        for i in range(9):
            width = 14 + (y * 7 + i * 31) % 34
            if x + width < 344:
                draw.rectangle((x, y, x + width, y + 5), fill=(40, 40, 45))
            x += width + 7
    land = Image.new("RGB", (512, 384), (120, 175, 235))
    draw = ImageDraw.Draw(land)
    draw.ellipse((390, 40, 440, 90), fill=(255, 225, 110))
    draw.polygon([(0, 260), (130, 110), (250, 250), (360, 140), (512, 270), (512, 384), (0, 384)], fill=(90, 110, 120))
    draw.rectangle((0, 280, 512, 384), fill=(70, 135, 60))
    scores = model(page), model(land)
    print("page %.3f, landscape %.3f" % scores)
    assert documents.looks_like_document(scores[0], *documents.paper_and_lines(page))
    assert not documents.looks_like_document(scores[1], *documents.paper_and_lines(land))


def test_damaged_model_is_refused(tmp_path):
    pytest.importorskip("onnxruntime")
    (tmp_path / documents.MODEL).write_bytes(b"broken")
    with pytest.raises(documents.NotReady, match="damaged"):
        documents._Model(tmp_path / documents.MODEL)


def test_pictures_are_opened_turned_and_measured(world, monkeypatch):
    image_module = pytest.importorskip("PIL.Image")
    pytest.importorskip("pillow_heif")
    page = image_module.new("RGB", (2000, 1000), "white")
    for y in range(0, 1000, 20):
        page.paste("black", (0, y, 2000, y + 6))
    exif = image_module.Exif()
    exif[0x112] = 6  # turned by 90 degrees
    for name in ("page.jpg", "page.heic", "page.png"):
        if name.endswith("heic"):
            __import__("pillow_heif").register_heif_opener()
        page.save(world.root / name, **({"exif": exif} if name.endswith("jpg") else {}))
        small = documents.small_picture((world.root / name).read_bytes())
        assert small.size == ((256, 512) if name.endswith("jpg") else (512, 256))
        paper, lines = documents.paper_and_lines(small)
        assert paper > 0.4 and lines > 0.04
    assert documents.paper_and_lines(image_module.new("RGB", (512, 300), "red")) == (0.0, 0.0)

    monkeypatch.setattr(documents, "check_ready", lambda folder: None)
    monkeypatch.setattr(documents, "_Model", lambda path: lambda image: 0.5)
    (world.root / "bad.jpg").write_bytes(b"\xff\xd8\xff nothing")
    with State(world.settings.state_dir) as state:
        check = documents.Documents(state)
        assert check(world.root / "page.jpg", 1, 1)
        with pytest.raises(OSError, match="opened"):
            check(world.root / "bad.jpg", 1, 1)
        monkeypatch.setattr(documents, "MAX_PIXELS", 1000)
        assert not check(world.root / "page.png", 1, 1)
