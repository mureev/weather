"""US National Weather Service, using the documented points and hourly grids."""

from __future__ import annotations

import datetime as dt
import math
import re
from collections import defaultdict
from zoneinfo import ZoneInfo

from ..cache import TTLCache
from ..config import settings
from ..models import Current, Day, Hour, ParseError, Place
from ..ru_text import wind_dir_from_bearing
from .regional import DIRECTIONS, Forecast, condition, instant, number

ORIGIN = "https://api.weather.gov"
HEADERS = {"Accept": "application/geo+json", "User-Agent": "CMWeather/1.0"}
# Deliberately coarse. The points endpoint decides where NWS actually serves,
# including border cities and ocean coordinates.
AREAS = ((24, 50, -125, -66), (51, 72, -180, -129), (51, 55, 172, 180),
         (18, 23, -161, -154), (17, 19, -68, -64), (13, 21, 144, 147),
         (-15, -10, -172, -168))
_grids = TTLCache[tuple[str, str] | None](86400, 86400, settings.cache_max_entries)


def covers(place: Place) -> bool:
    return any(s <= place.lat <= n and w <= place.lon <= e for s, n, w, e in AREAS)


def grid(point: dict, lat: float, lon: float) -> tuple[str, str]:
    xlon, xlat = point["geometry"]["coordinates"]
    if not (math.isclose(xlat, lat, abs_tol=0.001)
            and math.isclose(xlon, lon, abs_tol=0.001)):
        raise ParseError("wrong place in NWS points")
    props = point["properties"]
    office, x, y = props["gridId"], props["gridX"], props["gridY"]
    if not re.fullmatch(r"[A-Z]{3}", office) or type(x) is not int or type(y) is not int:
        raise ParseError("invalid NWS grid identifiers")
    path = f"/gridpoints/{office}/{x},{y}/forecast/hourly"
    if props["forecastHourly"] != ORIGIN + path:
        raise ParseError("NWS points and hourly grid disagree")
    # The point endpoint reports New York for San Juan. The SJU office grid
    # publishes Atlantic time, which is UTC-4 year-round.
    tz = "America/Puerto_Rico" if office == "SJU" else props["timeZone"]
    return path, tz


async def fetch(client, place: Place):
    entry = _grids.get_fresh(place.slug)
    if entry is None:
        point = await client.get(f"{ORIGIN}/points/{place.lat:.2f},{place.lon:.2f}",
                                 headers=HEADERS, follow_redirects=False)
        if point.status_code == 404:
            _grids.put(place.slug, None)
            return None
        point.raise_for_status()
        route = grid(point.json(), place.lat, place.lon)
        _grids.put(place.slug, route)
    else:
        route = entry.value
    if route is None:
        return None
    path, tz = route
    reply = await client.get(ORIGIN + path, headers=HEADERS, follow_redirects=False)
    if reply.status_code == 404:
        _grids.drop(place.slug)
    reply.raise_for_status()
    return reply.json(), tz


def _temperature(row: dict) -> float:
    value, unit = number(row.get("temperature")), row.get("temperatureUnit")
    if value is None or unit not in ("F", "C"):
        raise ParseError("NWS hourly temperature has no recognized unit or value")
    return round((value - 32) * 5 / 9, 1) if unit == "F" else value


def _percent(data) -> float | None:
    if isinstance(data, dict) and data.get("unitCode") == "wmoUnit:percent":
        return number(data.get("value"))
    return None


def _hour(row: dict, start: dt.datetime) -> Hour:
    speed = re.fullmatch(r"(\d+) (mph|km/h)", row.get("windSpeed") or "")
    wind_ms = None if speed is None else int(speed[1]) * (
        0.44704 if speed[2] == "mph" else 1 / 3.6)
    direction = row.get("windDirection")
    bearing = DIRECTIONS.index(direction) * 22.5 if direction in DIRECTIONS else None
    desc, icon = condition(row.get("shortForecast"))
    return Hour(time=start.isoformat(), at=int(start.timestamp()), temp_c=_temperature(row),
                condition=desc, icon=icon, precip_prob=_percent(row.get("probabilityOfPrecipitation")),
                wind_ms=wind_ms, wind_dir=wind_dir_from_bearing(bearing))


def parse(raw, place: Place, now: dt.datetime, preferred_tz: str | None) -> Forecast:
    payload, grid_tz = raw
    vertices = payload["geometry"]["coordinates"][0]
    lon, lat = zip(*vertices, strict=True)
    # NWS cells are roughly 2.5 km. Reject a different valid grid response,
    # even when the endpoint returned 200 and the data look plausible.
    if (payload["geometry"]["type"] != "Polygon"
            or not min(lat) - 0.01 <= place.lat <= max(lat) + 0.01
            or not min(lon) - 0.03 <= place.lon <= max(lon) + 0.03
            or max(lat) - min(lat) > 0.12 or max(lon) - min(lon) > 0.3):
        raise ParseError("wrong place in NWS hourly grid")
    tz = ZoneInfo(preferred_tz or grid_tz)
    props = payload["properties"]
    if not dt.timedelta(minutes=-10) <= now - instant(props["updateTime"]) <= dt.timedelta(hours=12):
        raise ParseError("stale NWS hourly issuance")

    grouped: dict[dt.date, list[Hour]] = defaultdict(list)
    hours, current, prev_end = [], None, None
    for row in props["periods"]:
        start, end = instant(row["startTime"]), instant(row["endTime"])
        local = start.astimezone(tz)
        if (local.utcoffset() != start.utcoffset()
                or end.astimezone(tz).utcoffset() != end.utcoffset()):
            raise ParseError("NWS period has an unexpected timezone offset")
        utc_start, utc_end = start.astimezone(dt.UTC), end.astimezone(dt.UTC)
        if utc_end - utc_start != dt.timedelta(hours=1) or (
                prev_end is not None and utc_start != prev_end):
            raise ParseError("NWS hourly series is discontinuous")
        prev_end = utc_end
        hour = _hour(row, local)
        hours.append(hour)
        grouped[local.date()].append(hour)
        if utc_start <= now < utc_end:
            current = Current(temp_c=hour.temp_c, condition=hour.condition, icon=hour.icon,
                              humidity_pct=_percent(row.get("relativeHumidity")),
                              wind_ms=hour.wind_ms, wind_dir=hour.wind_dir,
                              observed_at=hour.time, observed_epoch=hour.at)

    daily = []
    today = now.astimezone(tz).date()
    for date, rows in grouped.items():
        first = dt.datetime.combine(date, dt.time(), tzinfo=tz).timestamp()
        last = dt.datetime.combine(date + dt.timedelta(days=1), dt.time(), tzinfo=tz).timestamp()
        full_day = len(rows) * 3600 == last - first
        if date < today or (date > today and not full_day):
            continue
        temps = [hour.temp_c for hour in rows]
        noon = dt.datetime.combine(date, dt.time(12), tzinfo=tz).timestamp()
        sample = min(rows, key=lambda hour: abs(hour.at - noon))
        daily.append(Day(date.isoformat(), temp_min_c=min(temps) if full_day else None,
                         temp_max_c=max(temps) if full_day else None,
                         condition=sample.condition, icon=sample.icon))

    if current is None or len(daily) < 4:
        raise ParseError("NWS has no current hourly forecast or too few days")
    return Forecast(current, hours, daily, tz.key, estimated=True)
