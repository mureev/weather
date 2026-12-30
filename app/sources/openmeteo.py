"""Open-Meteo: the third source, and the only one with an API.

It began as the referee. With two sources it was fetched to *disagree*: a wide
gap rejected the scrape and put Open-Meteo on screen in its place. That ended
when it became a tab of its own (`DECISIONS.md` §4). The three readings now sit
side by side, the gaps between them are recorded in the payload's
`health.divergence_c`, and nothing here overrules anything. What made it a
good referee still makes it a good third opinion: it shares no code, no model
and no vendor with the other two.

It is also the deepest source by the hour -- ten days of hourly values, which is
why this tab's day screen can draw a curve for any day you open -- and the only
one that is documented, versioned and needs no key.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx2

from ..config import settings
from ..logs import log_fallback
from ..models import Current, Day, Hour, Place
from ..ru_text import wind_dir_from_bearing

log = logging.getLogger(__name__)

# WMO 4677-ish codes as Open-Meteo emits them, in the vocabulary Yandex uses,
# so switching tabs does not change the words the sky is described in.
WMO: dict[int, tuple[str, str]] = {
    0: ("Ясно", "clear"),
    1: ("Малооблачно", "partly"),
    2: ("Облачно с прояснениями", "partly"),
    3: ("Пасмурно", "overcast"),
    45: ("Туман", "fog"), 48: ("Туман с изморозью", "fog"),
    51: ("Слабая морось", "drizzle"), 53: ("Морось", "drizzle"),
    55: ("Сильная морось", "drizzle"),
    56: ("Ледяная морось", "freezing"), 57: ("Сильная ледяная морось", "freezing"),
    61: ("Небольшой дождь", "rain"), 63: ("Дождь", "rain"),
    65: ("Сильный дождь", "rain-heavy"),
    66: ("Ледяной дождь", "freezing"), 67: ("Сильный ледяной дождь", "freezing"),
    71: ("Небольшой снег", "snow"), 73: ("Снег", "snow"),
    75: ("Сильный снег", "snow-heavy"), 77: ("Снежные зёрна", "snow"),
    80: ("Небольшой ливень", "rain"), 81: ("Ливень", "rain-heavy"),
    82: ("Сильный ливень", "rain-heavy"),
    85: ("Снегопад", "snow"), 86: ("Сильный снегопад", "snow-heavy"),
    95: ("Гроза", "thunder"),
    96: ("Гроза с градом", "thunder"), 99: ("Сильная гроза с градом", "thunder"),
}

_CURRENT = (
    "temperature_2m,apparent_temperature,relative_humidity_2m,"
    "surface_pressure,wind_speed_10m,wind_direction_10m,weather_code"
)
_HOURLY = "temperature_2m,weather_code,precipitation,precipitation_probability,snow_depth"
_DAILY = (
    "temperature_2m_max,temperature_2m_min,weather_code,"
    "precipitation_probability_max,precipitation_sum,"
    "apparent_temperature_max,apparent_temperature_min,"
    "wind_speed_10m_max,wind_direction_10m_dominant,"
    "uv_index_max,sunrise,sunset,daylight_duration"
)

def _cond(code: Any) -> tuple[str | None, str | None]:
    try:
        return WMO[int(code)]
    except (TypeError, ValueError, KeyError) as exc:
        log_fallback("openmeteo.cond", exc)
        return None, None


def forecast_params(place: Place) -> dict[str, str | int]:
    return {
        "latitude": f"{place.lat:.4f}",
        "longitude": f"{place.lon:.4f}",
        "current": _CURRENT,
        "hourly": _HOURLY,
        "daily": _DAILY,
        # A GPS fix or a searched place has no zone of its own -- `ad_hoc`
        # places are born "Europe/Moscow" -- so ask Open-Meteo to resolve it,
        # and the service adopts the answer. Otherwise Novosibirsk's days were
        # Moscow's days, its sunrise was printed in Moscow time, and the
        # client's «сейчас» column was four hours out.
        "timezone": "auto" if place.ad_hoc else place.tz,
        "wind_speed_unit": "ms",
        "forecast_days": 10,
        # No `forecast_hours`. It was capping the hourly array at 24 entries,
        # which is why the only source that can draw an Apple-style curve for
        # *any* day of the forecast was only ever asked about today. The cap
        # cost nothing to remove and was the single largest gap between what
        # this app showed and what it already had access to.
        #
        # 240 entries rather than 24. The payload is extremely repetitive, so
        # gzip absorbs nearly all of it -- and there is a test asserting the
        # compressed cold load stays inside its budget, which is the right
        # place for that argument to be settled.
    }


async def fetch(client: httpx2.AsyncClient, place: Place) -> dict[str, Any] | None:
    return await _request(client, forecast_params(place))


async def _request(client, params) -> dict[str, Any] | None:
    try:
        r = await client.get(settings.openmeteo_url, params=params,
                             timeout=settings.upstream_timeout_s)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        log.warning("open-meteo fetch failed: %s", type(e).__name__)
        return None


async def local_window(client, place: Place, raw, now: dt.datetime):
    """A fractional-offset midnight can leave the default forecast one day off."""
    if not isinstance(raw, dict) or not isinstance(raw.get("daily"), dict):
        return raw
    try:
        tz = ZoneInfo(raw["timezone"])
    except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        log_fallback("openmeteo.local_window", exc)
        return raw
    local = now.astimezone(tz)
    offset = local.utcoffset()
    if offset is None or offset.total_seconds() % 3600 == 0:
        return raw
    today = local.date()
    expected = [(today + dt.timedelta(days=i)).isoformat() for i in range(10)]
    previous = [(today - dt.timedelta(days=1)).isoformat(), *expected[:-1]]
    following = [*expected[1:], (today + dt.timedelta(days=10)).isoformat()]
    if raw["daily"].get("time") not in (previous, following):
        return raw
    params = forecast_params(place)
    del params["forecast_days"]
    params.update(timezone=tz.key, start_date=expected[0], end_date=expected[-1])
    retry = await _request(client, params)
    if not isinstance(retry, dict) or retry.get("timezone") != tz.key:
        return raw
    daily = retry.get("daily")
    hourly = retry.get("hourly")
    current = retry.get("current")
    if not all(isinstance(block, dict) for block in (daily, hourly, current)):
        return raw
    times = hourly.get("time")
    first_current = raw.get("current")
    if not isinstance(first_current, dict):
        first_current = {}
    if (daily.get("time") != expected or not isinstance(times, list)
            or not all(isinstance(stamp, str) for stamp in times)
            or not all(isinstance(daily.get(field), list) and len(daily[field]) == 10
                       for field in _DAILY.split(","))
            or not all(isinstance(hourly.get(field), list) and len(hourly[field]) == len(times)
                       for field in _HOURLY.split(","))
            or not all(field in current and (current[field] is not None or first_current.get(field) is None)
                       for field in _CURRENT.split(","))
            or current.get("temperature_2m") is None or not fresh_at_fetch(_current_epoch(retry), now)):
        return raw
    # A correct list of day labels alone used to conceal an empty last curve.
    last = today + dt.timedelta(days=9)
    midnight = dt.datetime.combine(last, dt.time(), tzinfo=tz)
    end = (midnight + dt.timedelta(days=1)).astimezone(dt.UTC)
    tick = midnight.astimezone(dt.UTC)
    last_day = set()
    while tick < end:
        last_day.add(tick.astimezone(tz).strftime("%Y-%m-%dT%H:%M"))
        tick += dt.timedelta(hours=1)
    present = {stamp for stamp, temp in zip(times, hourly["temperature_2m"], strict=True) if temp is not None}
    if not last_day <= present:
        return raw
    return retry


def _epoch(stamp: Any, offset_s: Any) -> int | None:
    """`"2026-08-01T14:00"` plus the response's UTC offset -> a UTC epoch.

    Open-Meteo formats every timestamp in the *requested* timezone and reports
    the offset it used in `utc_offset_seconds`, so the conversion is exact
    arithmetic on values from the same response. No clock is read and no
    timezone database is consulted -- which matters, because this is the number
    the whole app uses to decide which entry describes "now", and a series
    aligned against a guess is the bug `series.py` exists to prevent.
    """
    if not isinstance(stamp, str) or not isinstance(offset_s, (int, float)):
        return None
    try:
        naive = dt.datetime.fromisoformat(stamp)
    except ValueError as exc:
        log_fallback("openmeteo.epoch", exc)
        return None
    return int(naive.replace(tzinfo=dt.UTC).timestamp()) - int(offset_s)


def fresh_at_fetch(epoch: int | None, now: dt.datetime) -> bool:
    return epoch is not None and -300 <= now.timestamp() - epoch < 3600


def _current_epoch(raw: dict[str, Any]) -> int | None:
    """Resolve local time with the supplied offset. Never guess a DST fold."""
    stamp = raw["current"].get("time")
    if not isinstance(stamp, str) or len(stamp) < 16 or stamp[10] != "T":
        return None
    try:
        reading = dt.datetime.fromisoformat(stamp)
        if reading.tzinfo is not None:
            return int(reading.timestamp())
        offset = raw.get("utc_offset_seconds")
        if type(offset) is not int or not -43200 <= offset <= 50400:
            return None
        instant = reading.replace(tzinfo=dt.timezone(dt.timedelta(seconds=offset)))
        if "timezone" in raw:
            local = instant.astimezone(ZoneInfo(raw["timezone"]))
            if local.replace(tzinfo=None) != reading:
                return None
        return int(instant.timestamp())
    except (ValueError, TypeError, ZoneInfoNotFoundError, OverflowError, OSError) as exc:
        log_fallback("openmeteo.current_epoch", exc)
        return None


def to_current(raw: dict[str, Any]) -> Current | None:
    c = (raw or {}).get("current") or {}
    if not isinstance(c, dict) or "temperature_2m" not in c:
        return None
    cond, icon = _cond(c.get("weather_code"))
    hpa = c.get("surface_pressure")
    # Snow depth is hourly and expressed in metres. Only the hour containing
    # the current reading describes the ground underneath this sky.
    hourly = raw.get("hourly") or {}
    hour = str(c.get("time") or "")[:13] + ":00"
    times = hourly.get("time") or []
    depth = (_num(_at(hourly, "snow_depth", times.index(hour)))
             if hour in times and (raw.get("hourly_units") or {}).get("snow_depth") == "m" else None)
    return Current(
        snow_depth_cm=round(depth * 100, 2) if depth is not None else None,
        temp_c=_num(c.get("temperature_2m")),
        feels_like_c=_num(c.get("apparent_temperature")),
        condition=cond,
        icon=icon,
        humidity_pct=_num(c.get("relative_humidity_2m")),
        pressure_mmhg=round(hpa * 0.750062, 1) if isinstance(hpa, (int, float)) else None,
        wind_ms=_num(c.get("wind_speed_10m")),
        wind_dir=wind_dir_from_bearing(c.get("wind_direction_10m")),
        observed_at=c.get("time"),
        observed_epoch=_current_epoch(raw),
    )


def to_hourly(raw: dict[str, Any]) -> list[Hour]:
    """Every hour the response carries, not the first day of them.

    There used to be a 24 here, and it was the reason the one source that can
    draw an hour-by-hour curve for *any* day of the forecast was only ever
    asked about today. The day-detail screen slices this list by date, so the
    cap was the feature's only real obstacle -- see the note in `fetch` about
    where the size argument gets settled.
    """
    h = (raw or {}).get("hourly") or {}
    times = h.get("time") or []
    offset = (raw or {}).get("utc_offset_seconds")
    out: list[Hour] = []
    for i, t in enumerate(times):
        cond, icon = _cond(_at(h, "weather_code", i))
        out.append(Hour(
            time=t,
            at=_epoch(t, offset),
            temp_c=_num(_at(h, "temperature_2m", i)),
            condition=cond,
            icon=icon,
            precip_mm=_num(_at(h, "precipitation", i)),
            precip_prob=_num(_at(h, "precipitation_probability", i)),
        ))
    return out


def to_daily(raw: dict[str, Any]) -> list[Day]:
    d = (raw or {}).get("daily") or {}
    dates = d.get("time") or []
    out: list[Day] = []
    for i, date in enumerate(dates):
        cond, icon = _cond(_at(d, "weather_code", i))
        seconds = _num(_at(d, "daylight_duration", i))
        out.append(Day(
            date=date,
            temp_min_c=_num(_at(d, "temperature_2m_min", i)),
            temp_max_c=_num(_at(d, "temperature_2m_max", i)),
            condition=cond,
            icon=icon,
            precip_prob=_num(_at(d, "precipitation_probability_max", i)),
            precip_mm=_num(_at(d, "precipitation_sum", i)),
            feels_min_c=_num(_at(d, "apparent_temperature_min", i)),
            feels_max_c=_num(_at(d, "apparent_temperature_max", i)),
            wind_ms=_num(_at(d, "wind_speed_10m_max", i)),
            wind_dir=wind_dir_from_bearing(_at(d, "wind_direction_10m_dominant", i)),
            uv_index=_num(_at(d, "uv_index_max", i)),
            sunrise=_clock(_at(d, "sunrise", i)),
            sunset=_clock(_at(d, "sunset", i)),
            daylight=_duration(seconds),
        ))
    return out


def _clock(stamp: Any) -> str | None:
    """`2026-08-01T03:48` -> `03:48`. The date is already the row's key."""
    return stamp[11:16] if isinstance(stamp, str) and len(stamp) >= 16 else None


def _duration(seconds: float | None) -> str | None:
    """Seconds of daylight as «16 ч 12 мин», matching how Yandex words it --
    so the detail screen reads the same whichever tab you are on."""
    if seconds is None:
        return None
    minutes = round(seconds / 60)
    return f"{minutes // 60} ч {minutes % 60} мин"


def _at(block: dict[str, Any], key: str, i: int) -> Any:
    seq = block.get(key)
    if isinstance(seq, list) and i < len(seq):
        return seq[i]
    return None


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) else None
