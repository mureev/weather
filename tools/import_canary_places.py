"""Build the rotating canary's city pool from the GeoNames cities15000 export."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
REGIONS = ("AF", "AM", "AS", "EU", "OC")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="GeoNames cities15000.zip")
    args = parser.parse_args()
    capitals = json.loads((ROOT / "app/capitals.json").read_text(encoding="utf-8"))
    regions = {city["country_code"]: city["region"] for city in capitals}
    capital_ids = {str(city["id"]) for city in capitals}
    cities = defaultdict(list)
    with ZipFile(args.archive) as archive, archive.open("cities15000.txt") as source:
        for line in source:
            row = line.decode("utf-8").rstrip("\r\n").split("\t")
            code, country, timezone = row[7], row[8], row[17]
            if row[0] in capital_ids or code not in ("PPL", "PPLA", "PPLA2") or not timezone:
                continue
            if regions.get(country) not in REGIONS:
                continue
            cities[country].append((int(row[14]), int(row[0]),
                                   [regions[country], f"{row[1]} ({country})", timezone,
                                    round(float(row[4]), 2), round(float(row[5]), 2),
                                    int(row[16] or 0)]))
    # Interleave countries before taking the pool. This avoids a region's
    # biggest country filling every slot while keeping recognisable cities.
    ranked = {country: sorted(rows, reverse=True) for country, rows in cities.items()}
    selected = defaultdict(list)
    for rank in range(3):
        for country, rows in sorted(ranked.items()):
            if rank < len(rows):
                selected[regions[country]].append(rows[rank][2])
    rows = [row for region in REGIONS for row in selected[region][:36]]
    lines = ",\n".join("  " + json.dumps(row, ensure_ascii=False) for row in rows)
    (ROOT / "tools/canary_places.json").write_text("[\n" + lines + "\n]\n", encoding="utf-8")
    print(f"Imported {len(rows)} city and timezone pairs")


if __name__ == "__main__":
    main()
