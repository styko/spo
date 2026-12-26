"""Build spo/places.tsv.gz, the offline list of towns used to name trips.

Download these two files into an empty folder, then pass that folder:
  https://download.geonames.org/export/dump/cities500.zip
  https://download.geonames.org/export/dump/countryInfo.txt
  python3 -I scripts/build_places.py <folder>

Data: GeoNames (https://www.geonames.org), CC BY 4.0.
"""
import gzip
import io
import sys
import zipfile
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "spo" / "places.tsv.gz"
# Places that no longer exist. Parts of a town (PPLX) are kept without a name: they only tell the country.
SKIP = {"PPLH", "PPLQ", "PPLW", "PPLCH"}


def main() -> int:
    folder = Path(sys.argv[1])
    lines = ["# Towns and countries from GeoNames (https://www.geonames.org), CC BY 4.0, shortened"]
    for row in (folder / "countryInfo.txt").read_text(encoding="utf-8").splitlines():
        if row and not row.startswith("#"):
            fields = row.split("\t")
            lines.append(f"C\t{fields[0]}\t{fields[4].removeprefix('The ')}")
    with zipfile.ZipFile(folder / "cities500.zip") as z, z.open("cities500.txt") as f:
        for row in io.TextIOWrapper(f, encoding="utf-8"):
            fields = row.rstrip("\n").split("\t")
            if fields[7] not in SKIP and fields[2]:
                lat, lon = float(fields[4]), float(fields[5])
                if fields[7] == "PPLX":
                    lines.append(f"P\t{fields[8]}\t{lat:.3f}\t{lon:.3f}\t{fields[14]}")
                    continue
                lines.append(f"T\t{fields[8]}\t{lat:.3f}\t{lon:.3f}\t{fields[14]}\t{fields[2]}")
    # mtime=0: the same data always gives the same file.
    OUT.write_bytes(gzip.compress(("\n".join(lines) + "\n").encode(), 9, mtime=0))
    print(f"{len(lines) - 1} places, {OUT.stat().st_size} bytes: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
