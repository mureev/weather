"""MET Norway Locationforecast, initially offered in Oceania."""

from __future__ import annotations

import datetime as dt
import math
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from itertools import pairwise
from time import monotonic
from zoneinfo import ZoneInfo

from ..cache import TTLCache
from ..config import settings
from ..logs import log_fallback
from ..models import Current, Day, Hour, ParseError, Place
from ..ru_text import wind_dir_from_bearing
from .openmeteo import WMO
from .regional import Forecast, instant, number

URL = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
AGENT = "CMWeather/1.0 https://github.com/mureev/weather"
UNITS = {"air_temperature": "celsius", "relative_humidity": "%",
         "wind_speed": "m/s", "wind_from_direction": "degrees",
         "precipitation_amount": "mm"}
HOUR = dt.timedelta(hours=1)
SIX_HOURS = dt.timedelta(hours=6)


@dataclass(frozen=True)
class Reply:
    data: dict
    expires: float
    modified: str | None


_replies: dict[str, Reply | None] = {}
_requests: deque[float] = deque()
_resume_at = 0.0
_pause_status = 429
MAX_PAUSE = 24 * 60 * 60
_zones = TTLCache[str](86400, 86400, settings.cache_max_entries)


def covers(place: Place) -> bool:
    # A regional rollout of a worldwide feed. Rectangles include the island
    # groups on both sides of the date line and Australia's Indian Ocean side.
    return ((-55 <= place.lat <= 21 and (place.lon >= 130 or place.lon <= -120))
            or (-35 <= place.lat <= -8 and 95 <= place.lon < 130))


def _http_time(value: str | None, fallback: float) -> float:
    if value is None:
        return fallback
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.UTC)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        log_fallback("metno.http_time", exc)
        return fallback


def _retry_delay(value: str | None, received: float) -> float:
    text = (value or "").strip()
    if text.isascii() and text.isdecimal():
        digits = text.lstrip("0") or "0"
        delay = MAX_PAUSE if len(digits) > len(str(MAX_PAUSE)) else int(digits)
    elif not text or len(text) > 128:
        delay = 60
    else:
        delay = _http_time(text, received + 60) - received
    return max(60, min(MAX_PAUSE, delay))


def _back_off(status: int, value: str | None, received: float) -> None:
    global _resume_at, _pause_status
    if status != 429 and not (status == 503 and value is not None):
        return
    # In-flight requests can complete in either order. Keep the longest pause.
    until = monotonic() + _retry_delay(value, received)
    if until > _resume_at:
        _resume_at = until
        _pause_status = status


def _reserve(key: str, now: float) -> None:
    if key in _replies or len(_replies) < settings.cache_max_entries:
        return
    for old_key, entry in _replies.items():
        if entry is not None and entry.expires <= now:
            del _replies[old_key]
            return
    raise ParseError("MET Norway cache holds unexpired forecasts")


async def fetch(client, place: Place) -> dict:
    key, now = place.slug, time.time()
    previous = _replies.get(key)
    if previous is not None and previous.expires > now:
        return previous.data
    sent = monotonic()
    if sent < _resume_at:
        raise ParseError(f"MET Norway HTTP {_pause_status} retry delay")
    while _requests and sent - _requests[0] >= 1:
        _requests.popleft()
    if len(_requests) >= 10:
        raise ParseError("MET Norway 429 local request limit")
    _reserve(key, now)
    _requests.append(sent)
    headers = {"User-Agent": AGENT, "Accept": "application/geo+json"}
    if previous and previous.modified:
        headers["If-Modified-Since"] = previous.modified
    # Service requests for one place are single-flighted. The placeholder
    # reserves capacity while a new coordinate is being fetched.
    _replies[key] = None
    try:
        response = await client.get(URL, headers=headers, follow_redirects=False,
                                    params={"lat": f"{place.lat:.2f}", "lon": f"{place.lon:.2f}"})
        received = time.time()
        _back_off(response.status_code, response.headers.get("Retry-After"), received)
        if response.status_code == 304 and previous:
            data = previous.data
        else:
            response.raise_for_status()
            data = response.json()
        expires = _http_time(response.headers.get("Expires"), received + 300)
        modified = response.headers.get("Last-Modified")
        if response.status_code == 304 and previous and not modified:
            modified = previous.modified
        _replies[key] = Reply(data, max(expires, received + 60), modified)
        return data
    finally:
        if _replies[key] is None:
            if previous is None:
                del _replies[key]
            else:
                _replies[key] = previous


def _condition(symbol: str | None):
    base = (symbol or "").partition("_")[0]
    clear = {"clearsky": 0, "fair": 1, "partlycloudy": 2, "cloudy": 3, "fog": 45}
    if base in clear:
        return WMO[clear[base]]
    if "thunder" in base:
        return WMO[95]
    if "sleet" in base:
        return "Мокрый снег", "sleet"
    if "snow" in base:
        return WMO[75 if base.startswith("heavy") else 71 if base.startswith("light") else 73]
    if "rain" in base:
        return WMO[65 if base.startswith("heavy") else 61 if base.startswith("light") else 63]
    return None, None


def _daily(points: list[Hour], tz: ZoneInfo, now: dt.datetime) -> list[Day]:
    groups: dict[dt.date, list[Hour]] = defaultdict(list)
    for point in points:
        if point.temp_c is not None:
            groups[dt.datetime.fromtimestamp(point.at, tz).date()].append(point)
    today, days = now.astimezone(tz).date(), []
    for date, samples in groups.items():
        if date < today:
            continue
        midnight = dt.datetime.combine(date, dt.time(), tzinfo=tz)
        end = dt.datetime.combine(date + dt.timedelta(days=1), dt.time(), tzinfo=tz)
        if (samples[0].at - midnight.timestamp() > 21600
                or end.timestamp() - samples[-1].at > 21600
                or any(b.at - a.at > 21600 for a, b in pairwise(samples))):
            if date == today:
                continue
            break
        noon = dt.datetime.combine(date, dt.time(12), tzinfo=tz).timestamp()
        midpoint = min(samples, key=lambda point: abs(point.at - noon))
        temps = [point.temp_c for point in samples]
        days.append(Day(date.isoformat(), temp_min_c=min(temps), temp_max_c=max(temps),
                        condition=midpoint.condition, icon=midpoint.icon))
    return days


def parse(raw, place: Place, now: dt.datetime, preferred_tz: str | None) -> Forecast:
    geometry = raw["geometry"]
    lon, lat, elevation = map(number, geometry["coordinates"])
    if (raw["type"] != "Feature" or geometry["type"] != "Point"
            or lat is None or lon is None or elevation is None
            or not math.isclose(lat, place.lat, abs_tol=0.0001)
            or not math.isclose(lon, place.lon, abs_tol=0.0001)):
        raise ParseError("wrong MET Norway forecast coordinates")
    props = raw["properties"]
    meta = props["meta"]
    if not dt.timedelta(minutes=-5) <= now - instant(meta["updated_at"]) <= dt.timedelta(hours=12):
        raise ParseError("stale MET Norway forecast update")
    if any(meta["units"].get(field) != unit for field, unit in UNITS.items()):
        raise ParseError("unexpected MET Norway forecast units")
    cached = _zones.get_fresh(place.slug)
    timezone = preferred_tz or (cached.value if cached else None)
    if timezone is None:
        raise ParseError("MET Norway needs a verified local timezone")
    tz = ZoneInfo(timezone)
    rows = props["timeseries"]
    stamps = [instant(row["time"]).astimezone(dt.UTC) for row in rows]
    steps = [b - a for a, b in pairwise(stamps)]
    if any(step not in (HOUR, SIX_HOURS) for step in steps):
        raise ParseError("MET Norway forecast times are discontinuous")

    samples, hourly, current = [], [], None
    for i, (stamp, row) in enumerate(zip(stamps, rows, strict=True)):
        data = row["data"]
        instant_data = data["instant"]["details"]
        one_hour = data.get("next_1_hours") or {}
        period = one_hour or data.get("next_6_hours") or {}
        desc, icon = _condition((period.get("summary") or {}).get("symbol_code"))
        local = stamp.astimezone(tz).isoformat()
        point = Hour(time=local, at=int(stamp.timestamp()), condition=desc, icon=icon,
                     temp_c=number(instant_data.get("air_temperature")),
                     wind_ms=number(instant_data.get("wind_speed")),
                     wind_dir=wind_dir_from_bearing(number(instant_data.get("wind_from_direction"))),
                     precip_mm=number((one_hour.get("details") or {}).get("precipitation_amount")))
        samples.append(point)
        if i < len(steps) and steps[i] == HOUR and stamp + HOUR > now:
            hourly.append(point)
        if stamp <= now < stamp + HOUR:
            current = Current(temp_c=point.temp_c, condition=desc, icon=icon, wind_ms=point.wind_ms,
                              wind_dir=point.wind_dir, observed_at=local, observed_epoch=point.at,
                              humidity_pct=number(instant_data.get("relative_humidity")))
    daily = _daily(samples, tz, now)
    if (current is None or current.temp_c is None
            or len(hourly) < 24 or any(hour.temp_c is None for hour in hourly[:24])
            or len(daily) < 6
            or dt.date.fromisoformat(daily[0].date) > now.astimezone(tz).date() + dt.timedelta(days=1)
            or any(dt.date.fromisoformat(b.date) - dt.date.fromisoformat(a.date) != dt.timedelta(days=1)
                   for a, b in pairwise(daily))):
        raise ParseError("MET Norway forecast has no continuous local outlook")
    _zones.put(place.slug, tz.key)
    return Forecast(current, hourly, daily, tz.key, estimated=True)
