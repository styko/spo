import datetime as dt

from helpers import jpeg, set_mtime

D = dt.datetime
LYON, INNSBRUCK = (45.76, 4.84), (47.26, 11.39)


def shoot(world, start, count, prefix="IMG_", folder="", gps=None):
    for i in range(count):
        jpeg(world.src / folder / f"{prefix}{i:04}.jpg", start + dt.timedelta(minutes=i), gps=gps)


def folders(world):
    return {t.rsplit("/", 1)[0] for t in world.placed().values()}


def test_few_photos_go_to_the_monthly_folder(world):
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    assert world.placed() == {"IMG_1.jpg": "2024/Misc-01.02-29.02/IMG_1.jpg"}


def test_dense_days_become_a_series(world):
    shoot(world, D(2024, 7, 5, 10), 8, "A_IMG_")
    shoot(world, D(2024, 7, 7, 10), 8, "B_IMG_")
    assert folders(world) == {"2024/Unnamed-05.07-07.07"}


def test_single_day_series_has_one_date(world):
    shoot(world, D(2024, 7, 5, 10), 15)
    assert folders(world) == {"2024/Unnamed-05.07"}


def test_series_is_split_at_new_year(world):
    shoot(world, D(2023, 12, 31, 10), 10, "A")
    shoot(world, D(2024, 1, 1, 10), 10, "B")
    assert folders(world) == {"2023/Unnamed-31.12", "2024/Unnamed-01.01"}


def test_busy_days_are_named_from_gps_and_take_photos_without_it(world):
    for day in range(1, 5):
        shoot(world, D(2024, 8, day, 9), 5, f"G{day}", gps=INNSBRUCK)
    jpeg(world.src / "IMG_nogps.jpg", D(2024, 8, 2, 20))
    jpeg(world.src / "IMG_single.jpg", D(2024, 8, 20), gps=INNSBRUCK)
    placed = world.placed()
    assert placed["IMG_nogps.jpg"].startswith("2024/Austria-Innsbruck-01.08-04.08/")
    assert placed["IMG_single.jpg"].startswith("2024/Misc-01.08-31.08/")


def test_every_place_follows_the_same_pattern(world):
    shoot(world, D(2024, 3, 2, 9), 15, "A", gps=LYON)
    shoot(world, D(2024, 8, 3, 9), 15, "B", gps=INNSBRUCK)
    assert folders(world) == {"2024/France-Lyon-02.03", "2024/Austria-Innsbruck-03.08"}


def trip(world, first, days, gps, per_day=5):
    for i in range(days):
        day = first + dt.timedelta(days=i)
        shoot(world, day, per_day, f"{day:%m%d}_", gps=gps)


def test_quiet_trip_gets_a_folder(world):
    trip(world, D(2024, 8, 1, 9), 4, INNSBRUCK, per_day=3)
    assert folders(world) == {"2024/Austria-Innsbruck-01.08-04.08"}


def test_five_photos_are_enough_for_a_folder(world):
    trip(world, D(2024, 8, 1, 9), 1, INNSBRUCK, per_day=5)
    assert folders(world) == {"2024/Austria-Innsbruck-01.08"}


def test_fewer_than_five_photos_or_three_a_day_are_no_event(world):
    trip(world, D(2024, 8, 1, 9), 1, INNSBRUCK, per_day=4)
    trip(world, D(2024, 9, 1, 9), 12, INNSBRUCK, per_day=2)
    assert folders(world) == {"2024/Misc-01.08-31.08", "2024/Misc-01.09-30.09"}


def test_event_is_split_where_the_country_changes(world):
    trip(world, D(2024, 7, 30, 9), 2, LYON)
    trip(world, D(2024, 8, 1, 9), 4, INNSBRUCK)
    trip(world, D(2024, 8, 5, 9), 3, LYON)
    assert folders(world) == {"2024/France-Lyon-30.07-31.07", "2024/Austria-Innsbruck-01.08-04.08",
                              "2024/France-Lyon-05.08-07.08"}


def test_few_photos_at_home_before_a_trip_stay_out_of_it(world):
    trip(world, D(2024, 7, 31, 9), 1, LYON, per_day=4)
    trip(world, D(2024, 8, 1, 9), 4, INNSBRUCK)
    assert folders(world) == {"2024/Misc-01.07-31.07", "2024/Austria-Innsbruck-01.08-04.08"}


def test_short_hop_across_the_border_stays_in_the_trip(world):
    trip(world, D(2024, 8, 1, 9), 3, INNSBRUCK)
    trip(world, D(2024, 8, 4, 9), 1, LYON, per_day=4)
    trip(world, D(2024, 8, 5, 9), 3, INNSBRUCK)
    assert folders(world) == {"2024/Austria-Innsbruck-01.08-07.08"}


def test_days_without_gps_belong_to_the_days_around_them(world):
    trip(world, D(2024, 7, 31, 9), 1, None)
    trip(world, D(2024, 8, 1, 9), 2, INNSBRUCK)
    trip(world, D(2024, 8, 3, 9), 2, None)
    assert folders(world) == {"2024/Austria-Innsbruck-31.07-04.08"}


def test_long_trip_is_an_event_but_photos_every_day_are_not(world):
    trip(world, D(2024, 3, 1, 9), 100, LYON, per_day=3)
    trip(world, D(2024, 6, 9, 9), 40, INNSBRUCK, per_day=3)  # right after the daily photos at home
    assert folders(world) == {"2024/Misc-01.03-31.03", "2024/Misc-01.04-30.04", "2024/Misc-01.05-31.05",
                              "2024/Misc-01.06-30.06", "2024/Austria-Innsbruck-09.06-18.07"}


def test_late_photo_joins_an_existing_folder_with_that_day(world):
    jpeg(world.dst / "2024/Alps-01.08-10.08/x.jpg", D(2024, 8, 1))
    jpeg(world.dst / "2024/Summer-01.06-31.08/y.jpg", D(2024, 6, 1))  # longer than 21 days: never joined
    jpeg(world.src / "IMG_1.jpg", D(2024, 8, 4))
    jpeg(world.src / "IMG_2.jpg", D(2024, 8, 14))
    assert world.placed() == {"IMG_1.jpg": "2024/Alps-01.08-10.08/IMG_1.jpg",
                              "IMG_2.jpg": "2024/Misc-01.08-31.08/IMG_2.jpg"}


def test_named_folder_keeps_its_name_and_subpath(world):
    jpeg(world.src / "Emma 1. month/IMG_1.jpg", D(2024, 8, 2))
    jpeg(world.src / "Emma 1. month/detail/IMG_2.jpg", D(2024, 8, 9))
    jpeg(world.src / "DCIM/Camera/IMG_3.jpg", D(2024, 8, 20))
    assert sorted(world.placed().values()) == [
        "2024/Emma-1-month-02.08-09.08/IMG_1.jpg", "2024/Emma-1-month-02.08-09.08/detail/IMG_2.jpg",
        "2024/Misc-01.08-31.08/IMG_3.jpg"]


def test_loose_photo_joins_a_named_folder_from_the_same_run(world):
    jpeg(world.src / "Seaside/IMG_1.jpg", D(2024, 8, 2))
    jpeg(world.src / "Seaside/IMG_2.jpg", D(2024, 8, 9))
    jpeg(world.src / "DCIM/IMG_3.jpg", D(2024, 8, 5))
    assert folders(world) == {"2024/Seaside-02.08-09.08"}


def test_named_folder_is_split_by_year_and_dates_leave_the_name(world):
    shoot(world, D(2018, 8, 25), 4, "A", "Hiking 17-11-2018")
    shoot(world, D(2019, 3, 3), 4, "B", "Hiking 17-11-2018")
    assert folders(world) == {"2018/Hiking-25.08", "2019/Hiking-03.03"}


def test_named_folder_joins_the_same_name_from_an_earlier_run(world):
    jpeg(world.dst / "2024/Wedding-02.08-03.08/x.jpg", D(2024, 8, 2))
    jpeg(world.src / "wedding/IMG_1.jpg", D(2024, 8, 30))
    assert folders(world) == {"2024/Wedding-02.08-03.08"}


def test_year_only_folder_is_not_a_name(world):
    jpeg(world.src / "2024/IMG_1.jpg", D(2024, 8, 2))
    assert folders(world) == {"2024/Misc-01.08-31.08"}


def test_event_moves_only_when_all_of_it_is_old_enough(world):
    shoot(world, D(2026, 11, 24, 10), 8, "A")
    shoot(world, D(2026, 11, 26, 10), 8, "B")
    plan = world.plan()  # on 25 December, 30 days back is 25 November
    assert (len(plan.actions), plan.held) == (0, 16)
    world.now = D(2026, 12, 26, 12)
    assert folders(world) == {"2026/Unnamed-24.11-26.11"}


def test_age_limit_applies_to_every_kind_of_file(world):
    new = D(2026, 12, 20)
    world.config["mode"] = "move"
    jpeg(world.dst / "2026/Any-20.12/x.jpg", new, salt="same")
    jpeg(world.src / "IMG_dup.jpg", new, salt="same")
    jpeg(world.src / "Screenshot_20261220_100000.jpg", None, None)
    set_mtime(jpeg(world.src / "meme.jpg", None, None), new)
    set_mtime(jpeg(world.src / "IMG_1.jpg"), new)
    jpeg(world.src / "Named/IMG_2.jpg", new)
    jpeg(world.src / "IMG_3.jpg", new)
    plan = world.plan()
    assert (plan.actions, plan.held) == ([], 6)
    world.now = D(2027, 1, 19)
    assert len(world.plan().actions) == 6


def test_age_limit_boundary(world):
    jpeg(world.src / "IMG_1.jpg", D(2026, 11, 25))
    jpeg(world.src / "IMG_2.jpg", D(2026, 11, 26))
    assert list(world.placed()) == ["IMG_1.jpg"]


def test_sync_conflict_copy_is_dated_by_the_photo_not_the_conflict(world):
    name = "IMG_1.sync-conflict-20260301-101010-ABCDEFG.jpg"
    jpeg(world.src / name, D(2024, 2, 5))
    assert world.placed() == {name: f"2024/Misc-01.02-29.02/{name}"}


def test_files_still_being_written_are_held_back(world):
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5))
    world.config["min_age_minutes"] = 10
    world.now = D.now()
    assert world.plan().held == 1


def test_downloads_and_screenshots_go_to_review(world):
    set_mtime(jpeg(world.src / "funny owl.jpg", None, None), D(2024, 7, 5))
    jpeg(world.src / "Screenshot_20240705_143001.jpg", None, None)
    assert world.placed() == {"funny owl.jpg": "to-sort/unsure/undated/funny owl.jpg",
                              "Screenshot_20240705_143001.jpg": "to-sort/screenshots/2024-07-05/Screenshot_20240705_143001.jpg"}


def test_undated_photo_is_estimated_from_mtime(world):
    set_mtime(jpeg(world.src / "IMG_1.jpg"), D(2015, 3, 1))
    assert world.placed() == {"IMG_1.jpg": "2015/Misc-estimated/IMG_1.jpg"}


def test_bulk_copy_mtime_is_not_a_date(world):
    for i in range(20):
        set_mtime(jpeg(world.src / f"IMG_{i}.jpg"), D(2015, 3, 1))
    assert folders(world) == {"to-sort/no-date"}


def test_exact_duplicates(world):
    jpeg(world.dst / "2024/Any-05.02/other name.jpg", D(2024, 2, 5), salt="same")
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5), salt="same")
    assert world.placed() == {"IMG_1.jpg": ""}
    world.config["mode"] = "move"
    assert world.placed() == {"IMG_1.jpg": "to-sort/duplicates/2024-02-05/IMG_1.jpg"}


def test_copy_that_exists_only_in_review_is_not_a_duplicate(world):
    jpeg(world.dst / "to-sort/duplicates/IMG_1.jpg", D(2024, 2, 5), salt="same")
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5), salt="same")
    assert world.placed() == {"IMG_1.jpg": "2024/Misc-01.02-29.02/IMG_1.jpg"}


def test_smaller_version_goes_to_review_but_a_larger_one_is_filed(world):
    jpeg(world.dst / "2024/Any-05.02/IMG_1.jpg", D(2024, 2, 5, 8), pad=1000)
    jpeg(world.dst / "2024/Any-05.02/IMG_2.jpg", D(2024, 2, 5, 9), pad=1000)
    jpeg(world.src / "IMG_1.jpg", D(2024, 2, 5, 8))
    jpeg(world.src / "IMG_2.jpg", D(2024, 2, 5, 9), pad=5000)
    assert world.placed() == {"IMG_1.jpg": "to-sort/smaller-version/2024-02-05/IMG_1.jpg", "IMG_2.jpg": "2024/Any-05.02/IMG_2 (2).jpg"}


def test_name_clashes_ignore_case_and_never_overwrite(world):
    jpeg(world.dst / "2024/Misc-01.02-29.02/img_1.JPG", D(2024, 2, 1))
    jpeg(world.src / "DCIM/IMG_1.jpg", D(2024, 2, 5))
    jpeg(world.src / "Camera/IMG_1.jpg", D(2024, 2, 6))
    assert sorted(world.placed().values()) == ["2024/Misc-01.02-29.02/IMG_1 (2).jpg",
                                               "2024/Misc-01.02-29.02/IMG_1 (3).jpg"]


def test_hidden_files_symlinks_and_other_types_are_ignored(world):
    jpeg(world.src / ".syncthing.IMG_1.jpg.tmp", D(2024, 2, 5))
    jpeg(world.src / ".stversions/IMG_1.jpg", D(2024, 2, 5))
    (world.src / "IMG_2.jpg").symlink_to(jpeg(world.root / "outside.jpg", D(2024, 2, 5)))
    (world.src / "tax.pdf").write_text("x")
    plan = world.plan()
    assert (plan.actions, plan.ignored) == ([], 1)


def test_missing_target_fails_instead_of_being_created(world):
    import pytest
    settings = world.settings
    world.dst.rmdir()
    from spo.planner import build_plan
    with pytest.raises(FileNotFoundError):
        build_plan(settings.jobs[0], settings, world.now, lambda *a: False)
