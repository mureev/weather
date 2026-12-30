"""Environment and Climate Change Canada City Page Weather, by verified city ID."""

from __future__ import annotations

import datetime as dt
import math
from zoneinfo import ZoneInfo

from ..models import Current, Day, Hour, ParseError, Place
from ..ru_text import wind_dir_from_bearing
from .regional import DIRECTIONS, Forecast, condition, instant, number

ITEMS = "https://api.weather.gc.ca/collections/citypageweather-realtime/items/"
# Citypage locations are forecast areas, not nearest-station observations.
# Keep each record's identity and anchor together. Never search upstream with
# the user's coordinates or pick a result from across an international border.
SITES = (
    ("on-118", "Ottawa", 45.40, -75.69, "America/Toronto"),
    ("on-143", "Toronto", 43.65, -79.38, "America/Toronto"),
    ("bc-74", "Vancouver", 49.24, -123.12, "America/Vancouver"),
    ("qc-147", "Montréal", 45.51, -73.55, "America/Toronto"),
    ("ab-52", "Calgary", 51.05, -114.06, "America/Edmonton"),
    ("nu-21", "Iqaluit", 63.75, -68.52, "America/Iqaluit"),
    ("ns-19", "Halifax", 44.65, -63.60, "America/Halifax"),
    ("qc-133", "Québec", 46.81, -71.21, "America/Toronto"),
    ("mb-38", "Winnipeg", 49.89, -97.13, "America/Winnipeg"),
    ("ab-50", "Edmonton", 53.54, -113.49, "America/Edmonton"),
)
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def site_for(place: Place):
    return next((site for site in SITES
                 if math.hypot(place.lat - site[2],
                               (place.lon - site[3]) * math.cos(math.radians(site[2]))) <= 0.08),
                None)


def covers(place: Place) -> bool:
    return site_for(place) is not None


async def fetch(client, place: Place):
    site = site_for(place)
    response = await client.get(ITEMS + site[0], params={"f": "json"},
                                headers={"Accept": "application/geo+json", "User-Agent": "CMWeather/1.0"},
                                follow_redirects=False)
    response.raise_for_status()
    return response.json(), site


def _en(record, key: str):
    value = record.get(key)
    return value.get("en") if isinstance(value, dict) else None


def _value(record, unit: str) -> float | None:
    return number(_en(record, "value")) if isinstance(record, dict) and _en(
        record, "units") == unit else None


def _wind(wind: dict) -> tuple[float | None, str | None]:
    speed = _value(wind.get("speed"), "km/h")
    bearing = _value(wind.get("bearing"), "degrees")
    direction = _en(wind.get("direction") or {}, "value")
    if bearing is None and direction in DIRECTIONS:
        bearing = DIRECTIONS.index(direction) * 22.5
    return (speed / 3.6 if speed is not None else None, wind_dir_from_bearing(bearing))


def _days(group, tz: ZoneInfo, now: dt.datetime) -> list[Day]:
    issued = instant(_en(group, "timestamp"))
    # Citypage can publish its scheduled bulletin shortly before the timestamp
    # printed on it. Keep the separate, stricter freshness check on observations.
    if not dt.timedelta(minutes=-20) <= now - issued <= dt.timedelta(hours=18):
        raise ParseError("stale ECCC daily issuance")
    base, today = issued.astimezone(tz).date(), now.astimezone(tz).date()
    days: dict[dt.date, Day] = {}
    seen = set()
    for row in group["forecasts"]:
        name, _, suffix = (_en(row["period"], "value") or "").partition(" ")
        if name not in WEEKDAYS or suffix not in ("", "night"):
            continue
        date = base + dt.timedelta(days=(WEEKDAYS.index(name) - base.weekday()) % 7)
        if date < today:
            continue
        if (date, suffix) in seen:
            raise ParseError("duplicate ECCC daily period")
        seen.add((date, suffix))
        day = days.setdefault(date, Day(date.isoformat()))
        for temp in row.get("temperatures", {}).get("temperature", []):
            kind, value = _en(temp, "class"), _value(temp, "C")
            if kind == "high" and not suffix:
                day.temp_max_c = value
            elif kind == "low" and suffix:
                day.temp_min_c = value
        if not suffix or day.condition is None:
            day.condition, day.icon = condition(_en(row["abbreviatedForecast"], "textSummary"))
    return [days[date] for date in sorted(days)]


def parse(raw, place: Place, now: dt.datetime, preferred_tz: str | None) -> Forecast:
    payload, site = raw
    site_id, name, lat, lon, site_tz = site
    props = payload["properties"]
    xlon, xlat = payload["geometry"]["coordinates"]
    names = (name, "Ottawa (Kanata - Orléans)") if site_id == "on-118" else (name,)
    if (site != site_for(place) or payload["id"] != site_id or props["identifier"] != site_id
            or _en(props, "name") not in names
            or not (abs(xlat - lat) <= 0.01 and abs(xlon - lon) <= 0.01)):
        raise ParseError("wrong place in ECCC City Page Weather")
    tz = ZoneInfo(preferred_tz or site_tz)
    c = props["currentConditions"]
    observed = instant(_en(c, "timestamp"))
    temperature = _value(c.get("temperature"), "C")
    if temperature is None or not dt.timedelta(minutes=-5) <= now - observed <= dt.timedelta(minutes=90):
        raise ParseError("ECCC station observation missing or stale")
    speed, direction = _wind(c.get("wind") or {})
    desc, icon = condition(_en(c, "condition"))
    pressure = _value(c.get("pressure"), "kPa")
    current = Current(temp_c=temperature, condition=desc, icon=icon, wind_ms=speed,
                      wind_dir=direction, humidity_pct=_value(c.get("relativeHumidity"), "%"),
                      pressure_mmhg=pressure * 7.50062 if pressure is not None else None,
                      observed_at=observed.isoformat(), observed_epoch=int(observed.timestamp()))

    hours = []
    for row in props["hourlyForecastGroup"]["hourlyForecasts"]:
        at = instant(row["timestamp"]).astimezone(tz)
        epoch = int(at.timestamp())
        if hours and epoch - hours[-1].at != 3600:
            raise ParseError("ECCC hourly series is discontinuous")
        desc, icon = condition(_en(row, "condition"))
        wind = row.get("wind") or {}
        speed, direction = _wind(wind)
        gust = _value(wind.get("gust"), "km/h")
        hours.append(Hour(time=at.isoformat(), at=epoch, temp_c=_value(row.get("temperature"), "C"),
                          condition=desc, icon=icon, precip_prob=_value(row.get("lop"), "%"),
                          wind_ms=speed, wind_dir=direction,
                          wind_gust_ms=gust / 3.6 if gust is not None else None))
    days = _days(props["forecastGroup"], tz, now)
    if (len(days) < 4 or sum(hour.temp_c is not None for hour in hours) < 12
            or not now.timestamp() - 3600 <= hours[0].at <= now.timestamp() + 7200):
        raise ParseError("ECCC hourly forecast missing or stale, or too few days")
    return Forecast(current, hours, days, tz.key)
