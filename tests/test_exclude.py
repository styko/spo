import datetime as dt
import re
import unicodedata
from pathlib import Path

import pytest
from helpers import jpeg, mp4

from spo.config import ConfigError
from spo.metadata import IMAGES, VIDEOS

DAY = dt.datetime(2024, 2, 5)
README = (Path(__file__).parent.parent / "README.md").read_text()
FILES = {"Camera/IMG_1.jpg", "Camera/IMG_2_edited.jpg", "Camera/clip.mp4", "Screenshots/Screenshot_1.jpg",
         "Screenshots old/IMG_3.jpg", "Camera/Screenshots/IMG_4.jpg"}


@pytest.fixture
def source(world):
    for name in FILES:
        (mp4 if name.endswith("mp4") else lambda p, d: jpeg(p, d))(_parent(world.src / name), DAY)
    return world


def _parent(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@pytest.mark.parametrize("prefix,postfix,left_out", [
    ([], [], set()),
    (["Screenshots/"], [], {"Screenshots/Screenshot_1.jpg", "Camera/Screenshots/IMG_4.jpg"}),
    (["screenshots"], [], {"Screenshots/Screenshot_1.jpg", "Screenshots old/IMG_3.jpg", "Camera/Screenshots/IMG_4.jpg"}),
    (["./Camera/Screenshots/"], [], {"Camera/Screenshots/IMG_4.jpg"}),
    (["IMG_"], [], {f for f in FILES if "/IMG_" in f}),
    (["Camera/IMG_"], [], {"Camera/IMG_1.jpg", "Camera/IMG_2_edited.jpg"}),
    (["{src}/Camera/"], [], {f for f in FILES if f.startswith("Camera/")}),
    ([], [".mp4"], {"Camera/clip.mp4"}),
    ([], ["_edited"], {"Camera/IMG_2_edited.jpg"}),
    ([], ["Camera/IMG_1.jpg"], {"Camera/IMG_1.jpg"}),
    (["Screenshots/"], [".MP4", "_edited"], {"Screenshots/Screenshot_1.jpg", "Camera/Screenshots/IMG_4.jpg", "Camera/clip.mp4", "Camera/IMG_2_edited.jpg"}),
])
def test_matching_files_are_left_out(source, prefix, postfix, left_out):
    source.config.update(exclude_prefix=[p.replace("{src}", str(source.src)) for p in prefix], exclude_postfix=postfix)
    plan = source.plan()
    assert FILES - {str(a.source.relative_to(source.src)) for a in plan.actions} == left_out
    assert plan.excluded == len(left_out)


def test_accents_match_in_both_unicode_forms(world):
    jpeg(world.src / unicodedata.normalize("NFD", "Fête/IMG_1.jpg"), DAY)
    world.config["exclude_prefix"] = ["Fête/"]
    assert world.plan().excluded == 1


@pytest.mark.parametrize("mode", ["copy", "move"])
def test_excluded_files_stay_in_the_source(source, mode):
    source.config.update(mode=mode, exclude_prefix=["Camera/"])
    source.run()
    camera = {f for f in FILES if f.startswith("Camera/")}
    assert set(source.tree(source.src)) == (camera if mode == "move" else FILES)
    assert len(source.tree()) == len(FILES - camera)


def test_full_path_outside_every_source_is_a_mistake(world):
    world.config["exclude_prefix"] = ["/somewhere/else/"]
    with pytest.raises(ConfigError):
        _ = world.settings


def test_defaults_take_every_documented_type_and_nothing_else(world):
    for ext in IMAGES | VIDEOS | {"pdf", "xmp", "aae", "cr3", "zip"}:
        (world.src / f"IMG_20240205_101010.{ext}").write_text(ext)
    for hidden in (".hidden.jpg", ".thumbnails/IMG_1.jpg", ".stfolder/IMG_2.jpg", "~syncthing~IMG_3.jpg.tmp"):
        _parent(world.src / hidden).write_text(hidden)
    plan = world.plan()
    assert {a.source.suffix[1:] for a in plan.actions} == IMAGES | VIDEOS
    assert (plan.ignored, plan.excluded) == (5 + 1, 0)


def test_readme_lists_exactly_the_supported_types():
    rows = {kind: set(re.search(rf"^\| {kind} \| (.*) \|$", README, re.M)[1].replace("`", "").split(", "))
            for kind in ("Photos", "Videos")}
    assert rows == {"Photos": IMAGES, "Videos": VIDEOS}
