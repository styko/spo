"""Places from the settings: photos taken there are left out, or their folders get a prefix."""
import datetime as dt
import subprocess

import pytest
from helpers import jpeg, mp4
from test_apply import cli

from spo.config import ConfigError

D = dt.datetime
SHOP, INNSBRUCK = (45.7600, 4.8400), (47.26, 11.39)
NORTH = 1 / 111.2  # degrees of latitude in one kilometre


def north(gps, km):
    return gps[0] + km * NORTH, gps[1]


def shoot(world, day, count, gps, tag=""):
    for i in range(count):
        jpeg(world.src / f"IMG_{tag}{day:%m%d}_{i}.jpg", day + dt.timedelta(minutes=i), gps=gps)


def folders(world):
    return {t.rsplit("/", 1)[0] for t in world.placed().values()}


def place(name, gps, **km):
    return {"name": name, "at": f"{gps[0]}, {gps[1]}", **km}


@pytest.mark.parametrize("places,left_out", [
    ([], 0),
    ([place("Shop", SHOP)], 2),  # 200 m when no range is given
    ([place("Shop", SHOP, range="50m")], 1),
    ([place("Shop", SHOP, range="1 km")], 3),
    ([place("Shop", SHOP, range="1.5km"), place("Hotel", INNSBRUCK, range="50m")], 4),
])
def test_photos_from_a_place_are_left_out(world, places, left_out):
    for name, gps in {"at": SHOP, "near": north(SHOP, 0.15), "street": north(SHOP, 0.6),
                      "town": north(SHOP, 3), "trip": INNSBRUCK, "nogps": None}.items():
        jpeg(world.src / f"IMG_{name}_1.jpg", D(2024, 2, 5), gps=gps)
    world.config["exclude_places"] = places
    plan = world.plan()
    assert (sum(plan.at_place.values()), len(plan.actions)) == (left_out, 6 - left_out)


@pytest.mark.parametrize("mode", ["copy", "move"])
def test_left_out_photos_stay_in_the_source(world, mode):
    world.config.update(mode=mode, exclude_places=[place("Shop", SHOP, range="100m")])
    jpeg(world.src / "IMG_shop_1.jpg", D(2024, 2, 5), gps=SHOP)
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    assert world.run().done == 1
    assert "IMG_shop_1.jpg" in world.tree(world.src)
    assert [t.rsplit("/", 1)[1] for t in world.tree()] == ["IMG_1.jpg"]


@pytest.mark.parametrize("setting,left_out", [
    ({}, {"IMG_shop_1.jpg", "VID_shop.mp4"}),
    ({"exclude_places_for": "all"}, {"IMG_shop_1.jpg", "VID_shop.mp4"}),
    ({"exclude_places_for": "photos"}, {"IMG_shop_1.jpg"}),
])
def test_videos_from_a_place_can_still_come_in(world, setting, left_out):
    world.config.update(exclude_places=[place("Shop", SHOP)], **setting)
    jpeg(world.src / "IMG_shop_1.jpg", D(2024, 2, 5), gps=SHOP)
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5), gps=INNSBRUCK)
    mp4(world.src / "VID_shop.mp4", D(2024, 2, 5), b"+45.7600+004.8400/")
    plan = world.plan()
    names = {"IMG_shop_1.jpg", "IMG_1.jpg", "VID_shop.mp4"}
    assert names - {a.source.name for a in plan.actions} == left_out
    assert plan.at_place == {"Shop": len(left_out)}


@pytest.mark.parametrize("wrong", ["videos", "", True])
def test_exclude_places_for_knows_two_values(world, wrong):
    world.config["exclude_places_for"] = wrong
    with pytest.raises(ConfigError, match="exclude_places_for"):
        _ = world.settings


def test_folder_gets_the_prefix_of_the_place(world):
    world.config["place_prefixes"] = [place("Grandma's house", SHOP, range="500m"), place("Ski", INNSBRUCK, range="10km")]
    shoot(world, D(2024, 3, 2, 9), 5, north(SHOP, 0.3))
    shoot(world, D(2024, 8, 3, 9), 5, north(INNSBRUCK, 5))
    shoot(world, D(2024, 9, 3, 9), 5, north(SHOP, 0.7))  # outside
    assert folders(world) == {"2024/Grandma-s-house-France-Lyon-02.03", "2024/Ski-Austria-Innsbruck-03.08",
                              "2024/France-Lyon-03.09"}


def test_place_with_a_prefix_is_split_from_the_days_around_it(world):
    world.config["place_prefixes"] = [place("Cottage", SHOP, range="1km")]
    shoot(world, D(2024, 8, 1, 9), 5, north(SHOP, 5))
    shoot(world, D(2024, 8, 2, 9), 5, SHOP)
    shoot(world, D(2024, 8, 3, 9), 5, SHOP)
    shoot(world, D(2024, 8, 4, 9), 5, north(SHOP, 5))
    assert folders(world) == {"2024/France-Lyon-01.08", "2024/Cottage-France-Lyon-02.08-03.08", "2024/France-Lyon-04.08"}


def test_few_photos_from_a_place_with_a_prefix_go_to_misc(world):
    world.config["place_prefixes"] = [place("Cottage", SHOP, range="1km")]
    shoot(world, D(2024, 8, 2, 9), 4, SHOP)
    assert folders(world) == {"2024/Misc-01.08-31.08"}


def test_prefix_works_where_no_town_is_near(world):
    world.config["place_prefixes"] = [place("Boat", (30, -40), range="5km")]
    shoot(world, D(2024, 8, 2, 9), 5, (30.0, -40.0))
    assert folders(world) == {"2024/Boat-02.08"}


def test_late_photo_joins_a_long_folder_with_a_prefix(world):
    world.config["place_prefixes"] = [place("Cottage", SHOP, range="1km")]
    jpeg(world.dst / "2024/Cottage-France-Lyon-01.07-10.08/x.jpg", D(2024, 7, 1))
    jpeg(world.src / "IMG_1.jpg", D(2024, 7, 20))
    assert folders(world) == {"2024/Cottage-France-Lyon-01.07-10.08"}


GOOD = {"name": "Shop", "at": "45.76,4.84", "range": "5m"}


@pytest.mark.parametrize("key", ["exclude_places", "place_prefixes"])
@pytest.mark.parametrize("bad", [
    {"at": "45.76"}, {"at": "91,0"}, {"at": "45,181"}, {"at": "nan,4"}, {"at": 45.76}, {"at": None}, {"range": "200"},
    {"range": "0m"}, {"range": "5000km"}, {"range": 200}, {"name": ""}, {"name": " "}, {"name": None}, {"radius": "5m"},
])
def test_bad_places_are_rejected(world, key, bad):
    world.config[key] = [GOOD]
    assert world.settings
    world.config[key] = [{k: v for k, v in {**GOOD, **bad}.items() if v is not None}]
    with pytest.raises(ConfigError, match=key):
        _ = world.settings


@pytest.mark.parametrize("name", ["a/b", "Misc", "..", "unnamed"])
def test_prefix_must_work_as_a_folder_name(world, name):
    world.config["exclude_places"] = [{**GOOD, "name": name}]
    assert world.settings
    world.config["place_prefixes"] = [{**GOOD, "name": name}]
    with pytest.raises(ConfigError, match="place_prefixes"):
        _ = world.settings


def test_plan_says_how_many_files_were_left_out_at_which_place(world):
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5), gps=SHOP)
    jpeg(world.src / "IMG_2.jpg", D(2024, 2, 5), gps=SHOP, salt="2")
    jpeg(world.src / "IMG_3.jpg", D(2024, 2, 5), gps=INNSBRUCK)
    jpeg(world.src / "IMG_4.jpg", D(2024, 2, 5))
    world.config["exclude_places"] = [place("Tom's shop", SHOP), place("Hotel", INNSBRUCK), place("Unused", (1, 1))]
    cmd, kw = cli(world, "plan")
    out = subprocess.run(cmd, capture_output=True, check=True, **kw).stdout
    assert "left out by place: Hotel 1, Tom's shop 2, Unused 0\n" in out
    assert "45.76" not in out


# --- files without GPS

def without_gps(world):
    """Files that have no position, whatever the reason."""
    jpeg(world.src / "IMG_nogps_1.jpg", D(2024, 2, 5))
    jpeg(world.src / "Screenshot_20240205_101010.jpg", None, None)
    jpeg(world.src / "Wedding/IMG_2.jpg", D(2024, 2, 5), salt="w")
    mp4(world.src / "VID_1.mp4", D(2024, 2, 5), b"+00.0000+000.0000/")
    (world.src / "IMG_20240205_111111.png").write_text("png")
    return set(world.tree(world.src))


def test_files_without_gps_are_sorted_by_default(world):
    without_gps(world)
    plan = world.plan()
    assert (len(plan.actions), plan.without_gps) == (5, 0)


@pytest.mark.parametrize("mode", ["copy", "move"])
def test_files_without_gps_stay_in_the_source(world, mode):
    left = without_gps(world)
    jpeg(world.src / "IMG_3.jpg", D(2024, 2, 5), gps=INNSBRUCK)
    jpeg(world.src / "IMG_shop.jpg", D(2024, 2, 5), gps=SHOP)
    world.config.update(mode=mode, skip_without_gps=True, exclude_places=[place("Shop", SHOP)])
    plan = world.plan()
    assert (plan.without_gps, plan.at_place) == (5, {"Shop": 1})
    assert world.run().done == 1
    assert world.tree() == ["2024/Misc-01.02-29.02/IMG_3.jpg"]
    assert set(world.tree(world.src)) >= left | {"IMG_shop.jpg"}


# --- excluded folders, at every level

@pytest.mark.parametrize("prefix,left_out", [
    ("Screenshots/", {"Screenshots/IMG_1.jpg", "DCIM/Screenshots/IMG_2.jpg"}),
    ("Camera/Old/", {"DCIM/Camera/Old/IMG_3.jpg"}),
    ("Old/", {"DCIM/Camera/Old/IMG_3.jpg"}),
    ("shots/", set()),
])
def test_folder_is_excluded_at_every_level(world, prefix, left_out):
    names = {"Screenshots/IMG_1.jpg", "DCIM/Screenshots/IMG_2.jpg", "DCIM/Camera/Old/IMG_3.jpg", "IMG_4.jpg"}
    for name in names:
        jpeg(world.src / name, D(2024, 2, 5), salt=name)
    world.config["exclude_prefix"] = [prefix]
    assert names - {str(a.source.relative_to(world.src)) for a in world.plan().actions} == left_out


def test_full_path_of_a_sibling_folder_is_a_mistake(world):
    world.config["exclude_prefix"] = [f"{world.src}-other/"]
    with pytest.raises(ConfigError):
        _ = world.settings


def test_each_pair_follows_its_own_settings(world):
    """Pair 1 leaves out the shop and moves, pair 2 has a prefix for it and copies; both share the target."""
    other = world.root / "src2"
    for root in (world.src, other):
        for i in range(5):
            jpeg(root / f"IMG_{i}.jpg", D(2024, 8, 2, 9, i), gps=SHOP, salt=f"{root}{i}")
        jpeg(root / "IMG_town.jpg", D(2024, 3, 2), gps=north(SHOP, 3), salt=str(root))
    del world.config["mode"]
    world.config.update(target=str(world.dst), job=[
        {"name": "a", "source": str(world.src), "exclude_places": [place("Shop", SHOP, range="1km")]},
        {"name": "b", "source": str(other), "mode": "copy", "place_prefixes": [place("Shop", SHOP, range="1km")]}])
    cmd, kw = cli(world, "run")
    out = subprocess.run(cmd, capture_output=True, check=False, **kw)
    assert out.returncode == 0, out.stdout + out.stderr
    assert (len(world.tree(world.src)), len(world.tree(other))) == (5, 6)
    assert {t.rsplit("/", 1)[0] for t in world.tree()} == {"2024/Misc-01.03-31.03", "2024/Shop-France-Lyon-02.08"}


def test_dry_run_of_one_pair_does_not_stop_the_other(world):
    other = world.root / "src2"
    for root in (world.src, other):
        jpeg(root / "IMG_1.jpg", D(2024, 8, 2), salt=str(root))
    world.config.update(target=str(world.dst), mode="move", dry_run=True, job=[
        {"name": "a", "source": str(world.src)}, {"name": "b", "source": str(other), "dry_run": False}])
    cmd, kw = cli(world, "plan")
    subprocess.run(cmd, capture_output=True, check=True, **kw)
    assert (len(world.tree(world.src)), len(world.tree(other))) == (1, 1)
    cmd, kw = cli(world, "run")
    subprocess.run(cmd, capture_output=True, check=True, **kw)
    assert (len(world.tree(world.src)), len(world.tree(other))) == (1, 0)
