"""Name an event after its country and town, offline. The list comes from GeoNames, see scripts/build_places.py."""
import datetime as dt
import gzip
import math
import re
from collections import defaultdict
from collections.abc import Iterable
from functools import lru_cache
from importlib.resources import files

CITY_KM = 15  # within this distance the largest town gives the name, not the nearest suburb
MAX_KM = 50
Point = tuple[float, float]


def distance_km(a: Point, b: Point) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1, h)))


@lru_cache(maxsize=1)
def _data() -> tuple[dict[str, str], dict[tuple[int, int], list]]:
    countries, cells = {}, defaultdict(list)
    packed = files(__package__).joinpath("places.tsv.gz").read_bytes()  # also works inside a .pyz
    for line in gzip.decompress(packed).decode("utf-8").split("\n"):
        kind, *rest = line.rstrip("\n").split("\t")
        if kind == "C":
            countries[rest[0]] = rest[1]
        elif kind == "T":
            gps = float(rest[1]), float(rest[2])
            cells[math.floor(gps[0]), math.floor(gps[1])].append((gps, int(rest[3]), rest[0], rest[4]))
        elif kind == "P":  # part of a town: has no name of its own here, but tells the country
            gps = float(rest[1]), float(rest[2])
            cells[math.floor(gps[0]), math.floor(gps[1])].append((gps, int(rest[3]), rest[0], ""))
    return countries, dict(cells)


def _edge_km(place: tuple[float, int, str, str]) -> float:
    """Distance to the edge of a town: the list has only centres, and large towns reach further."""
    km, population = place[:2]
    return km - min(5, math.sqrt(population / 15_700))  # a circle with 5,000 people per square km


@lru_cache(maxsize=100_000)
def _locate(gps: Point) -> tuple[str, str] | None:
    countries, cells = _data()
    lat, lon = math.floor(gps[0]), math.floor(gps[1])
    # One degree of longitude gets shorter towards the poles.
    reach = min(180, math.ceil(MAX_KM / (111 * max(0.01, math.cos(math.radians(min(89, abs(gps[0]) + 1)))))))
    near = []
    for a in (-1, 0, 1):
        for b in range(-reach, reach + 1):
            for place, population, country, name in cells.get((lat + a, (lon + b + 180) % 360 - 180), ()):
                km = distance_km(gps, place)
                if km <= MAX_KM:
                    near.append((km, population, country, name))
    towns = [p for p in near if p[3]]
    if not towns:
        return None
    # The nearest place decides the country, so a large city across the border can't.
    country = min(near, key=_edge_km)[2]
    towns = [p for p in towns if p[2] == country] or towns
    city = max((p for p in towns if p[0] <= CITY_KM), key=lambda p: p[1], default=min(towns))
    return countries.get(city[2], city[2]), city[3]


def locate(gps: Point) -> tuple[str, str] | None:
    """(country, town) in English, or None when no town is near."""
    return _locate((round(gps[0], 2), round(gps[1], 2)))


def _slug(text: str) -> str:
    return re.sub(r"[^\w]+", "-", text).strip("-")


@lru_cache(maxsize=1)
def _country_slugs() -> dict[str, str]:
    return {_slug(name): code for code, name in _data()[0].items()}


@lru_cache(maxsize=1000)
def is_trip_name(name: str) -> bool:
    """Whether a folder name can come from trip_name(): a country, or a country and one of its towns."""
    parts = name.split("-")
    for i in range(1, len(parts) + 1):
        code, town = _country_slugs().get("-".join(parts[:i])), "-".join(parts[i:])
        if code and (not town or any(p[2] == code and _slug(p[3]) == town for cell in _data()[1].values() for p in cell)):
            return True
    return False


def _main(days: dict[str, set[dt.date]], total: int) -> str | None:
    """The name seen on the most days, if it is the only one and covers at least half of them."""
    ranked = sorted(days.items(), key=lambda kv: -len(kv[1]))
    if not ranked or 2 * len(ranked[0][1]) < total or len(ranked) > 1 and len(ranked[0][1]) == len(ranked[1][1]):
        return None
    return ranked[0][0]


def trip_name(points: Iterable[tuple[dt.date, Point]]) -> str | None:
    """'Austria-Innsbruck', or 'Austria' without a main town. None when no place stands out."""
    countries, towns, all_days = defaultdict(set), defaultdict(lambda: defaultdict(set)), set()
    for day, gps in points:
        all_days.add(day)
        place = locate(gps)
        if place:
            countries[place[0]].add(day)
            towns[place[0]][place[1]].add(day)
    country = _main(countries, len(all_days))
    if not country:
        return None
    town = _main(towns[country], len(countries[country]))
    return _slug(f"{country} {town or ''}")
