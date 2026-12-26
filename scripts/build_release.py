"""Build the release: the whole program in one runnable file, and its checksum.

  python3 -I scripts/build_release.py <output folder>

The same source always gives the same bytes, so anybody can check a release.
"""
import hashlib
import io
import stat
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "spo.pyz"
START = "import sys\n\nfrom spo.cli import main\n\nsys.exit(main())\n"
DATA = ("descriptions.bin", "places.tsv.gz", "template.toml")


def pyz() -> bytes:
    files = {"__main__.py": START.encode(), "LICENSE": (ROOT / "LICENSE").read_bytes()}
    for path in sorted((ROOT / "spo").iterdir()):
        if path.suffix == ".py" or path.name in DATA:
            files[f"spo/{path.name}"] = path.read_bytes()
    out = io.BytesIO()
    out.write(b"#!/usr/bin/env python3\n")
    with zipfile.ZipFile(out, "a") as z:
        for name, data in files.items():
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            z.writestr(info, data)  # stored, not compressed: the result must not depend on the zlib version
    return out.getvalue()


def main() -> int:
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    program = pyz()
    (folder / NAME).write_bytes(program)
    (folder / NAME).chmod(0o755)
    sums = f"{hashlib.sha256(program).hexdigest()}  {NAME}\n"
    (folder / "SHA256SUMS").write_text(sums)
    print(sums, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
