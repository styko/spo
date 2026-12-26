import datetime as dt

import pytest
from helpers import jpeg

from spo.places import locate, trip_name

D = dt.datetime
INNSBRUCK, VIENNA, SPLIT, BORDEAUX = (47.26, 11.39), (48.208, 16.372), (43.508, 16.440), (44.84, -0.58)
SALZBURG, OCEAN = (47.80, 13.04), (30.0, -40.0)


def days(*places):
    return [(dt.date(2026, 8, 1 + i), gps) for i, gps in enumerate(places)]


@pytest.mark.parametrize("gps,expected", [
    (INNSBRUCK, ("Austria", "Innsbruck")),
    (SPLIT, ("Croatia", "Split")),
    (VIENNA, ("Austria", "Vienna")),
    ((50.08, 14.43), ("Czechia", "Prague")),
    ((51.50, -0.12), ("United Kingdom", "London")),
    ((-33.92, 18.42), ("South Africa", "Cape Town")),
])
def test_locate_uses_english_names(gps, expected):
    assert locate(gps) == expected


def test_suburb_gets_the_name_of_its_city():
    assert locate((48.305, 16.325))[1] == "Vienna"  # Klosterneuburg


def test_large_city_across_the_border_does_not_win():
    assert locate((48.573, 7.815))[0] == "Germany"  # Kehl, 5 km from Strasbourg


def test_middle_of_the_ocean_has_no_place():
    assert locate(OCEAN) is None


@pytest.mark.parametrize("places,expected", [
    ([INNSBRUCK] * 3, "Austria-Innsbruck"),
    ([INNSBRUCK] * 3 + [SALZBURG], "Austria-Innsbruck"),
    ([INNSBRUCK, SALZBURG], "Austria"),  # no main town
    ([INNSBRUCK, SPLIT], None),  # no main country
    ([BORDEAUX] * 2, "France-Bordeaux"),
    ([OCEAN] * 3, None),
    ([(51.50, -0.12)] * 2, "United-Kingdom-London"),
])
def test_trip_name(places, expected):
    assert trip_name(days(*places)) == expected


def test_days_count_not_photos():
    one_busy_day = [(dt.date(2026, 8, 1), SALZBURG)] * 50
    assert trip_name(one_busy_day + days(*[INNSBRUCK] * 4)[1:]) == "Austria-Innsbruck"


def test_trip_folder_is_named_and_split_at_new_year(world):
    for i in range(20):
        jpeg(world.src / f"IMG_{i}.jpg", D(2023, 12, 30, 10, i) + dt.timedelta(days=i // 5), gps=INNSBRUCK)
    jpeg(world.src / "IMG_nogps.jpg", D(2023, 12, 31, 20))
    assert {t.rsplit("/", 1)[0] for t in world.placed().values()} == {
        "2023/Austria-Innsbruck-30.12-31.12", "2024/Austria-Innsbruck-01.01-02.01"}


def test_trip_without_a_clear_place_stays_unnamed(world):
    for i in range(20):
        jpeg(world.src / f"IMG_{i}.jpg", D(2024, 8, 1 + i // 5, 10, i), gps=OCEAN)
    assert {t.rsplit("/", 1)[0] for t in world.placed().values()} == {"2024/Unnamed-01.08-04.08"}


def test_folders_of_the_early_version_are_still_understood(world):
    world.config.update(misc_names=["Rest"], unnamed_names=["Trip"])
    jpeg(world.dst / "2024/Rest-01.02-29.02/x.jpg", D(2024, 2, 1))
    jpeg(world.dst / "2024/Trip-05.07-08.07/y.jpg", D(2024, 7, 5))
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    jpeg(world.src / "IMG_2.jpg", D(2024, 7, 6))
    jpeg(world.src / "IMG_3.jpg", D(2024, 3, 5))
    assert world.placed() == {"IMG_1.jpg": "2024/Rest-01.02-29.02/IMG_1.jpg",
                              "IMG_2.jpg": "2024/Trip-05.07-08.07/IMG_2.jpg",
                              "IMG_3.jpg": "2024/Misc-01.03-31.03/IMG_3.jpg"}
