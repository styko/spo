"""existing_folders_only, and two phones of the same make."""
import datetime as dt
import logging

import pytest
from helpers import jpeg, mp4

from spo import cli, documents

D = dt.datetime
TRIP, HOME = D(2024, 7, 10), D(2024, 8, 10)


@pytest.fixture
def trip(world):
    jpeg(world.dst / "2024/Slovenia-07.07-14.07/old.jpg", D(2024, 7, 7))
    world.config["existing_folders_only"] = "all"
    return world


def left(world):
    """Files that are in no action."""
    planned = {str(a.source.relative_to(world.src)) for a in world.plan().actions}
    return set(world.tree(world.src)) - planned


def test_only_files_from_the_days_of_a_named_folder_are_taken(trip):
    for name, day in (("in", TRIP), ("first", D(2024, 7, 7)), ("last", D(2024, 7, 14, 23, 59)), ("before", D(2024, 7, 6)),
                      ("after", D(2024, 7, 15)), ("year", D(2023, 7, 10)), ("undated", None)):
        jpeg(trip.src / f"{name}.jpg", day)
    for i in range(8):
        jpeg(trip.src / f"IMG_{i}.jpg", HOME.replace(minute=i))  # a busy day would get a new folder
    assert trip.placed() == {f"{n}.jpg": f"2024/Slovenia-07.07-14.07/{n}.jpg" for n in ("in", "first", "last")}
    assert trip.plan().no_folder == 12


@pytest.mark.parametrize("folder,taken", [
    ("Mallorca-05.08-15.08", True), ("Birthday-10.08", True), ("Spain-01.07-25.08", True),
    ("Unnamed-05.08-15.08", False), ("trip-10.08", False), ("Misc-01.08-31.08", False), ("Rest-01.08-31.08", False),
    ("School-01.01-31.12", False), ("Mallorca", False),
])
def test_which_folders_count(trip, folder, taken):
    trip.config.update(misc_names=["Rest"], unnamed_names=["Trip"])
    jpeg(trip.dst / "2024" / folder / "old.jpg", HOME)
    jpeg(trip.src / "IMG_1.jpg", HOME)
    assert trip.placed() == ({"IMG_1.jpg": f"2024/{folder}/IMG_1.jpg"} if taken else {})


@pytest.mark.parametrize("value,stays", [("none", set()), ("photos", {"IMG_1.jpg"}), ("all", {"IMG_1.jpg", "VID_1.mp4"})])
def test_it_can_count_for_photos_only(trip, value, stays):
    jpeg(trip.src / "IMG_1.jpg", HOME)
    mp4(trip.src / "VID_1.mp4", HOME)
    trip.config["existing_folders_only"] = value
    assert left(trip) == stays


def test_the_named_folder_wins_over_an_unnamed_one_and_over_the_source_folder(trip):
    jpeg(trip.dst / "2024/Unnamed-10.07/old.jpg", TRIP)
    jpeg(trip.src / "IMG_1.jpg", TRIP)
    jpeg(trip.src / "Beach/IMG_2.jpg", TRIP)
    assert set(trip.placed().values()) == {f"2024/Slovenia-07.07-14.07/IMG_{i}.jpg" for i in (1, 2)}


def test_files_that_are_left_out_are_not_treated_as_duplicates(trip):
    trip.config["mode"] = "move"
    jpeg(trip.dst / "2024/Misc-01.08-31.08/IMG_1.jpg", HOME, salt="same")
    jpeg(trip.src / "IMG_1.jpg", HOME, salt="same")
    assert trip.placed() == {}


def test_screenshots_from_those_days_still_go_to_review(trip):
    jpeg(trip.src / "Screenshot_20240710_101010.jpg", None, None)
    assert trip.placed() == {"Screenshot_20240710_101010.jpg": "to-sort/screenshots/2024-07-10/Screenshot_20240710_101010.jpg"}


def test_a_folder_made_by_another_job_opens_the_door(trip):
    """Your trip gets its folder first, then the photos of the same days from the second phone follow."""
    other = trip.root / "phone2"
    for i in range(6):
        jpeg(trip.src / f"IMG_{i}.jpg", D(2024, 9, 2, 9, i), gps=(47.26, 11.39))
    jpeg(other / "IMG_9.jpg", D(2024, 9, 2, 12))
    trip.config["existing_folders_only"] = "none"
    trip.config["target"] = str(trip.dst)
    trip.config["job"].append({"name": "second", "source": str(other), "existing_folders_only": "photos"})
    s = trip.settings
    for job in s.jobs:
        assert cli.run_job(job, s, False)
    assert "2024/Austria-Innsbruck-02.09/IMG_9.jpg" in trip.tree()


def test_slow_document_check_is_not_used_for_files_that_stay(trip, monkeypatch):
    seen = []
    monkeypatch.setattr(documents, "check_ready", lambda folder: None)
    monkeypatch.setattr(documents.Documents, "_look", lambda self, path: seen.append(path.name) or (0.0, 0.0, 0.0))
    trip.config["exclude_documents"] = True
    jpeg(trip.src / "IMG_1.jpg", TRIP)
    jpeg(trip.src / "IMG_2.jpg", HOME)
    s = trip.settings
    cli.run_job(s.jobs[0], s, True)
    assert seen == ["IMG_1.jpg"]


def test_the_log_says_how_many_files_stayed(trip, caplog):
    caplog.set_level(logging.INFO)
    jpeg(trip.src / "IMG_1.jpg", HOME)
    s = trip.settings
    cli.run_job(s.jobs[0], s, True)
    assert "left out, no named folder for that day: 1" in caplog.text


@pytest.mark.parametrize("ignore,taken", [
    ([], True), (["Garden"], False), (["garden"], False), (["Garden-10.08"], False), (["Garden-11.08"], True), (["Gard"], True),
])
def test_more_folders_can_be_ignored(trip, ignore, taken):
    jpeg(trip.dst / "2024/Garden-10.08/old.jpg", HOME)
    jpeg(trip.src / "IMG_1.jpg", HOME)
    trip.config["existing_folders_ignore"] = ignore
    assert bool(trip.placed()) is taken


def test_an_ignored_folder_gives_way_to_a_trip_on_the_same_day(trip):
    jpeg(trip.dst / "2024/Garden-10.07/old.jpg", TRIP)
    jpeg(trip.src / "IMG_1.jpg", TRIP)
    trip.config["existing_folders_ignore"] = ["Garden"]
    assert trip.placed() == {"IMG_1.jpg": "2024/Slovenia-07.07-14.07/IMG_1.jpg"}


def test_ignored_folders_still_take_what_needs_no_folder(trip):
    jpeg(trip.dst / "2024/Garden-10.08/old.jpg", HOME)
    mp4(trip.src / "VID_1.mp4", HOME)
    trip.config.update(existing_folders_only="photos", existing_folders_ignore=["Garden"])
    assert trip.placed() == {"VID_1.mp4": "2024/Garden-10.08/VID_1.mp4"}


def test_a_name_that_no_folder_has_is_reported(trip, caplog):
    trip.config["existing_folders_ignore"] = ["Slovenia", "Gardn"]
    trip.plan()
    assert "no folder called Gardn" in caplog.text and "called Slovenia" not in caplog.text


# --- other names for Misc and Unnamed

@pytest.mark.parametrize("names,misc,long", [
    ({"misc_names": ["Rest"], "unnamed_names": ["Trip"]}, "Rest", "Trip-01.03-10.04"),
    ({}, "Misc", None),
])
def test_folders_with_other_names_stay_in_use(world, names, misc, long):
    world.config.update(names)
    jpeg(world.dst / "2024/Rest-01.02-29.02/old.jpg", D(2024, 2, 1))
    jpeg(world.dst / "2024/Trip-01.03-10.04/old.jpg", D(2024, 3, 1))  # over 21 days: only when spo could have named it
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    jpeg(world.src / "IMG_2.jpg", D(2024, 3, 20))
    jpeg(world.src / "IMG_3.jpg", D(2024, 6, 5))
    assert world.placed() == {
        "IMG_1.jpg": f"2024/{misc}-01.02-29.02/IMG_1.jpg", "IMG_2.jpg": f"2024/{long or 'Misc-01.03-31.03'}/IMG_2.jpg",
        "IMG_3.jpg": "2024/Misc-01.06-30.06/IMG_3.jpg"}


# --- two phones of the same make

@pytest.mark.parametrize("where", ["target", "source"])
@pytest.mark.parametrize("model,smaller", [("SM-A", True), ("SM-B", False)])
def test_same_second_on_two_phones_is_not_a_smaller_version(world, where, model, smaller):
    large = world.dst / "2024/Any-10.07/20240710_101010.jpg" if where == "target" else world.src / "b/20240710_101010.jpg"
    jpeg(large, TRIP, "samsung", model="SM-A", pad=1000)
    jpeg(world.src / "20240710_101010.jpg", TRIP, "samsung", model=model)
    assert ("smaller-version" in world.placed()["20240710_101010.jpg"]) is smaller
