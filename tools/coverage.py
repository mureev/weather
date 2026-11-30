"""Measure configured forecast choices against Weather's city directory.

This report does not contact providers. Run the canary for live availability.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict

from app import cities
from app.service import REGIONAL
from app.sources import dwd
from app.sources.geocode import _CAPITALS, _registered
from app.sources.gismeteo import city_id

from .canary import REGIONAL as CANARY_POINTS


def city_routes() -> list[dict]:
    verified_nws = {point.coords for point, source in CANARY_POINTS if source == "nws"}
    routes = []
    for row in _CAPITALS:
        slug = _registered(row)
        place = cities.get(slug) if slug else cities.ad_hoc(row["latitude"], row["longitude"])
        sources, candidates = ["openmeteo"], []
        if slug:
            sources.append("yandex")
            if city_id(place):
                sources.append("gismeteo")
        else:
            for key, (_, adapter) in REGIONAL.items():
                if adapter.covers(place):
                    # Bounds and publisher metadata find candidates. A
                    # successful geographic check and forecast prove the route.
                    unverified_nws = key == "nws" and (place.lat, place.lon) not in verified_nws
                    unverified_dwd = key == "dwd" and not dwd.station_for(place).timezone
                    eligible = candidates if unverified_nws or unverified_dwd or key == "metno" else sources
                    eligible.append(key)
        routes.append({
            "city": row["name_en"],
            "country": row["country_code"],
            "region": row["region"],
            "capital": row.get("capital", True),
            "sources": sources,
            "candidates": candidates,
        })
    return routes


def summarize(rows: list[dict]) -> list[dict]:
    regions = defaultdict(list)
    for row in rows:
        regions[row["region"]].append(row)
    totals = []
    for region, directory in sorted(regions.items()):
        capitals = [row for row in directory if row["capital"]]
        with_choice = [row for row in directory if len(row["sources"]) >= 2]
        totals.append({
            "region": region,
            "cities": len(directory),
            "cities_with_choice": len(with_choice),
            "countries_with_capital": len({row["country"] for row in capitals}),
            "countries_with_choice_in_capital": len({
                row["country"] for row in with_choice if row["capital"]
            }),
        })
    return totals


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="include the underlying city rows")
    args = parser.parse_args()
    rows = city_routes()
    summary = summarize(rows)
    if args.json:
        print(json.dumps({"regions": summary, "cities": rows}, ensure_ascii=False, indent=2))
        return 0

    print("Configured forecast routes (run the canary for live availability)\n")
    print("| Region | Directory cities with 2+ sources | Country/territory capitals with 2+ sources |")
    print("| --- | ---: | ---: |")
    for row in summary:
        print(f"| {row['region']} | {row['cities_with_choice']}/{row['cities']} | "
              f"{row['countries_with_choice_in_capital']}/{row['countries_with_capital']} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
