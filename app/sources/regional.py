"""Common values at the boundary of the regional forecast adapters."""

from __future__ import annotations

import datetime as dt
import math
from collections import defaultdict
from dataclasses import dataclass

from ..models import Current, Day, Hour, ParseError
from .openmeteo import WMO

DIRECTIONS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
              "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")


@dataclass
class Forecast:
    current: Current
    hourly: list[Hour]
    daily: list[Day]
    timezone: str
    estimated: bool = False
    site_label: str | None = None


def daily_from_hourly(hours: list[Hour], tz, now: dt.datetime) -> list[Day]:
    grouped: dict[dt.date, list[Hour]] = defaultdict(list)
    for hour in hours:
        grouped[dt.datetime.fromtimestamp(hour.at, tz).date()].append(hour)
    today = now.astimezone(tz).date()
    daily = []
    for date, rows in grouped.items():
        midnight = dt.datetime.combine(date, dt.time(), tzinfo=tz)
        duration = (midnight + dt.timedelta(days=1)).timestamp() - midnight.timestamp()
        full_day = len(rows) * 3600 == duration
        if date < today or (date > today and not full_day):
            continue
        temps = [hour.temp_c for hour in rows if hour.temp_c is not None]
        full_day &= len(temps) == len(rows)
        noon = dt.datetime.combine(date, dt.time(12), tzinfo=tz).timestamp()
        sample = min(rows, key=lambda hour: abs(hour.at - noon))
        daily.append(Day(date.isoformat(), temp_min_c=min(temps) if full_day else None,
                         temp_max_c=max(temps) if full_day else None,
                         condition=sample.condition, icon=sample.icon))
    return daily


def number(value) -> float | None:
    return float(value) if type(value) in (int, float) and math.isfinite(value) else None


def instant(value) -> dt.datetime:
    if not isinstance(value, str):
        raise ParseError("missing timestamp")
    stamp = dt.datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ParseError("timestamp has no offset")
    return stamp


def condition(text) -> tuple[str | None, str | None]:
    if not isinstance(text, str):
        return None, None
    text = text.casefold()
    for keywords, code in (
        (("thunder",), 95), (("freezing rain", "freezing drizzle", "ice pellets"), 66),
        (("heavy snow",), 75), (("snow", "flurr"), 73), (("drizzle",), 53),
        (("heavy rain",), 65), (("rain", "shower"), 63), (("fog",), 45),
        (("partly", "mainly sunny", "mainly clear", "mostly sunny", "mostly clear"), 2),
        (("overcast", "cloudy"), 3),
        (("clear", "sunny"), 0),
    ):
        if any(word in text for word in keywords):
            return WMO[code]
    return None, None
