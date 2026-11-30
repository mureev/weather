"""Common values at the boundary of the regional forecast adapters."""

from __future__ import annotations

import datetime as dt
import math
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
        (("mostly cloudy", "overcast", "cloudy"), 3),
        (("partly", "mainly sunny", "mainly clear", "mostly sunny", "mostly clear"), 2),
        (("clear", "sunny"), 0),
    ):
        if code == 3 and "partly cloudy" in text:
            return WMO[2]
        if any(word in text for word in keywords):
            return WMO[code]
    return None, None
