"""Build the bundled MOSMIX_L routing index from DWD's published station metadata."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.request import urlopen

CATALOGUE = ("https://www.dwd.de/DE/leistungen/met_verfahren_mosmix/"
             "mosmix_stationskatalog.cfg?view=nasPublication&nn=16102")
DIRECTORY = "https://opendata.dwd.de/weather/local_forecasts/mos/MOSMIX_L/single_stations/"
DESTINATION = Path(__file__).resolve().parents[1] / "app/sources/dwd_catalogue.json"
ROW = re.compile(r"^\s*([A-Z0-9]{4,5})\s+\S{4}\s+(.+?)\s+"
                 r"(-?\d+\.\d{2})\s+(-?\d+\.\d{2})\s+(-?\d+)\s*$")


def decimal(value: str) -> float:
    degrees, minutes = map(int, value.lstrip("-").split("."))
    if minutes > 60:
        raise ValueError(f"invalid DWD coordinate {value}")
    return round((-1 if value.startswith("-") else 1) * (degrees + minutes / 60), 5)


def import_catalogue(catalogue: str, directory: str) -> list[list]:
    codes = set(re.findall(r'href="([0-9A-Z]{4,5})/"', directory))
    rows = {}
    for line in catalogue.splitlines()[2:]:
        if not line.strip():
            continue
        match = ROW.fullmatch(line)
        if not match:
            raise ValueError(f"unexpected DWD station row: {line!r}")
        code, name, latitude, longitude, elevation = match.groups()
        lat, lon = decimal(latitude), decimal(longitude)
        if code in rows or abs(lat) > 90 or abs(lon) > 180:
            raise ValueError(f"duplicate ID or invalid position: {code}")
        rows[code] = [code, name, lat, lon, int(elevation)]
    if len(rows) < 1000 or len(rows.keys() & codes) < len(rows) * 0.8:
        raise ValueError("DWD catalogue or forecast directory is incomplete")
    return [rows[code] for code in sorted(rows.keys() & codes)]


def read(path: Path | None, url: str) -> str:
    if path:
        return path.read_text(encoding="latin-1")
    with urlopen(url, timeout=20) as response:
        data = response.read(1_000_001)
    if len(data) > 1_000_000:
        raise ValueError("DWD metadata response exceeds the size limit")
    return data.decode("latin-1")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalogue", type=Path, help="use a downloaded station catalogue")
    parser.add_argument("--directory", type=Path, help="use a downloaded archive directory")
    args = parser.parse_args()
    rows = import_catalogue(read(args.catalogue, CATALOGUE), read(args.directory, DIRECTORY))
    lines = ",\n".join("  " + json.dumps(row, ensure_ascii=False) for row in rows)
    DESTINATION.write_text("[\n" + lines + "\n]\n", encoding="utf-8")
    print(f"Imported {len(rows)} DWD stations")


if __name__ == "__main__":
    main()
