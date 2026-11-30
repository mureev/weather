#!/usr/bin/env python3
"""Probe the documented NWS API at public sites before enabling a provider.

Run with python -m tools.nws_probe. The output distinguishes unsupported
locations, forecast contract failures and absent or old station observations.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from .canary import instant

ORIGIN = "https://api.weather.gov"


@dataclass(frozen=True)
class Site:
    name: str
    lat: float
    lon: float
    zone: str | None


SITES = (
    Site("Washington", 38.90, -77.04, "America/New_York"),
    Site("Anchorage", 61.22, -149.90, "America/Anchorage"),
    Site("Honolulu", 21.31, -157.86, "Pacific/Honolulu"),
    Site("San Juan", 18.47, -66.11, "America/Puerto_Rico"),
    Site("Detroit", 42.33, -83.05, "America/Detroit"),
    Site("Windsor", 42.31, -83.04, None),
)


def get(path: str) -> dict:
    req = urllib.request.Request(ORIGIN + path, headers={
        "Accept": "application/geo+json",
        "User-Agent": "Weather-Coverage-Research/1.0",
    })
    with urllib.request.urlopen(req, timeout=12) as response:
        return json.load(response)


def grid_path(point: dict, site: Site) -> str:
    lon, lat = point["geometry"]["coordinates"]
    if not math.isclose(lat, site.lat, abs_tol=0.001) or not math.isclose(
            lon, site.lon, abs_tol=0.001):
        raise ValueError("point identity differs")
    props = point["properties"]
    office, x, y = props["gridId"], props["gridX"], props["gridY"]
    if not re.fullmatch(r"[A-Z]{3}", office) or type(x) is not int or type(y) is not int:
        raise ValueError("invalid grid identifiers")
    return f"/gridpoints/{office}/{x},{y}"


def periods(payload: dict, zone: ZoneInfo, hourly: bool) -> list[tuple[dt.datetime, dt.datetime]]:
    rows = payload["properties"]["periods"]
    minimum = 120 if hourly else 12
    if len(rows) < minimum:
        raise ValueError(f"expected at least {minimum} {'hourly' if hourly else 'daily'} periods")
    result: list[tuple[dt.datetime, dt.datetime]] = []
    for row in rows:
        start, end = instant(row["startTime"]), instant(row["endTime"])
        if start.utcoffset() != start.astimezone(zone).utcoffset():
            raise ValueError(f"date {start.isoformat()} has an unexpected local offset")
        start, end = start.astimezone(dt.UTC), end.astimezone(dt.UTC)
        if end <= start or (result and start != result[-1][1]):
            raise ValueError("forecast periods overlap or leave a gap")
        temp = row["temperature"]
        if type(temp) not in (int, float) or not math.isfinite(temp):
            raise ValueError("forecast temperature missing")
        unit = row["temperatureUnit"]
        if unit not in ("F", "C"):
            raise ValueError("unexpected forecast temperature unit")
        if hourly and end - start != dt.timedelta(hours=1):
            raise ValueError("hourly period has the wrong duration")
        if not hourly and type(row["isDaytime"]) is not bool:
            raise ValueError("daily period has no day/night flag")
        result.append((start, end))
    return result


def observation(payload: dict, now: dt.datetime) -> bool:
    props = payload["properties"]
    age = now - instant(props["timestamp"])
    value = props["temperature"]["value"]
    return (type(value) in (int, float) and math.isfinite(value)
            and props["temperature"]["unitCode"] == "wmoUnit:degC"
            and dt.timedelta(minutes=-5) <= age <= dt.timedelta(minutes=90))


def run_site(site: Site, now: dt.datetime, require_station: bool) -> tuple[str, bool]:
    try:
        point = get(f"/points/{site.lat:.2f},{site.lon:.2f}")
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return "outside coverage (404)", site.zone is None
        raise
    if site.zone is None:
        return "coverage changed: expected 404", False
    path = grid_path(point, site)
    zone = ZoneInfo(site.zone)
    hours = periods(get(path + "/forecast/hourly"), zone, hourly=True)
    days = periods(get(path + "/forecast"), zone, hourly=False)
    notes = [f"{len(hours)} hours", f"{len(days)} day/night periods"]
    if point["properties"]["timeZone"] != site.zone:
        notes.append(f"point time zone differs ({point['properties']['timeZone']})")
    current_hour = any(start <= now < end for start, end in hours)
    if not current_hour:
        notes.append("no forecast interval for now")
    try:
        current_station = station_temperature(path, now)
    except (OSError, ValueError, TypeError, KeyError) as error:
        notes.append(f"station request or contract failure: {error}")
        current_station = None
    else:
        notes.append(f"fresh station temperature ({current_station})" if current_station
                     else "no fresh temperature at the first two stations")
    return " · ".join(notes), current_hour and (not require_station or bool(current_station))


def station_temperature(path: str, now: dt.datetime) -> str | None:
    stations = get(path + "/stations")["features"]
    for station in stations[:2]:
        station_id = station["properties"]["stationIdentifier"]
        if not re.fullmatch(r"[A-Z0-9]{3,8}", station_id):
            raise ValueError("invalid observation station identifier")
        try:
            latest = get(f"/stations/{station_id}/observations/latest")
        except urllib.error.HTTPError as error:
            if error.code == 404:
                continue
            raise
        if observation(latest, now):
            return station_id
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-station", action="store_true",
                        help="also fail when two nearby stations cannot supply a fresh temperature")
    args = parser.parse_args()
    failed = False
    for site in SITES:
        try:
            message, ready = run_site(site, dt.datetime.now(dt.UTC), args.require_station)
        except (OSError, ValueError, TypeError, KeyError) as error:
            message, ready = f"request or contract failure: {error}", False
        print(f"{site.name}: {message}")
        failed |= not ready
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
