"""Source orchestration.

Connected sources are fetched concurrently and returned together. The
switcher compares readings from the same fetch round.

What changed when the third source arrived, and why:

The two-source design made Open-Meteo a *referee*. Its job was to disagree, and
a wide disagreement caused the app to reject Yandex and substitute Open-Meteo
automatically. That was the right call when you could only ever see one number
and had no way to judge it yourself.

It is the wrong call now. With three readings side by side you can see the
disagreement directly, and an app that silently swaps your explicitly-chosen
source for a different one is doing the thing this codebase avoids everywhere
else: making a decision quietly on your behalf. So the divergence is still
computed, and still recorded in `health.divergence_c` in every payload, and it
no longer overrides anything.

**Per-source validation is untouched**, because it answers a different
question. "These two sources disagree" is a judgement call. "This source
returned 743 in a temperature field" is a broken parser, and that value gets
dropped — never clamped — exactly as before.

The failure ladder, per source, independently::

    a field fails a contract  -> drop that field, serve the rest, say so
    the source is unusable    -> that tab is disabled with a reason
    every source is unusable  -> serve the last good payload, marked stale
    nothing cached either     -> 503 with an honest error
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import time
import weakref
from copy import deepcopy
from zoneinfo import ZoneInfo

import httpx2

from .cache import TTLCache
from .config import FORECAST_BUDGET_S, settings
from .http import client, transport_failure
from .logs import log_fallback
from .models import Day, Health, ParseError, Place, SourceView, Status, Weather
from .routing import fetch_gismeteo, label_route, sticky_route
from .series import align_to_now
from .sources import dwd, eccc, metno, nws, openmeteo, yandex_day, yandex_html
from .sun import hour_times, is_night, light_schedule, local_now, nightify, zone
from .validation import (
    Report,
    check_coherence,
    check_continuity,
    check_daily_series,
    check_series,
    validate_current,
    validate_days,
)

log = logging.getLogger(__name__)

_cache: TTLCache[Weather] = TTLCache(settings.cache_ttl_s, settings.stale_grace_s,
                                     settings.cache_max_entries)
# Weak, so a lock lives exactly as long as someone holds or awaits it. Keyed
# like the caches -- slugs, GPS fixes, (place, date) -- and a plain dict here
# was the one store invariant 8 missed: it kept every key it ever saw.
_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()

# A short memory for "everything was down": without it every request during an
# outage repeated the whole fan-out -- thirteen upstream requests for a registry
# city -- against hosts that were already refusing.
_down: TTLCache[Weather] = TTLCache(60, 60, settings.cache_max_entries)
# Ten minutes for a day page. Registry cities never draw on the strangers'
# budget, and /api/day multiplies each by ten dates, so a minute's memory let
# an outage be retried sixty times a minute through it alone (§37, §42).
_days_missing: TTLCache[bool] = TTLCache(600, 600, settings.cache_max_entries * 4)


class Budget:
    """A token bucket: `burst` at once, refilled at `per_hour`."""

    def __init__(self, per_hour: int, burst: int = 20) -> None:
        self.rate = max(per_hour, 0) / 3600.0
        self.burst = float(burst)
        self.tokens = float(burst)
        self.at = time.monotonic()

    def take(self, reserve: int = 0) -> bool:
        now = time.monotonic()
        self.tokens = min(self.burst, self.tokens + (now - self.at) * self.rate)
        self.at = now
        if self.tokens < 1.0 + reserve:
            return False
        self.tokens -= 1.0
        return True


cold = Budget(settings.cold_fetches_per_hour)

# Preference order. The first available one is what a fresh install shows;
# after that the choice is the user's and lives in localStorage.
REGIONAL = {"nws": ("NWS", nws), "eccc": ("ECCC", eccc), "dwd": ("DWD", dwd),
            "metno": ("MET Norway", metno)}
BASE_SOURCES = ("yandex", "gismeteo", "openmeteo")
ORDER = (*BASE_SOURCES[:2], "nws", "eccc", "dwd", "openmeteo", "metno")
LABELS = {"yandex": "Яндекс", "gismeteo": "Gismeteo", "openmeteo": "Open-Meteo",
          **{key: label for key, (label, _) in REGIONAL.items()}}


def _lock(key: str) -> asyncio.Lock:
    lock = _locks.get(key)
    if lock is None:
        # Bound to a local first: a weak dict would drop a lock nobody holds
        # yet before it could be returned.
        lock = _locks[key] = asyncio.Lock()
    return lock


def _recent_failure(key: str):
    down = _down.get_fresh(key)
    if down and down.value.health.status is Status.STALE:
        # The short failure cache must never extend the original grace period.
        previous = _cache.get_stale(key)
        if previous is None or previous.value is not down.value:
            return None
    return down


def _after_queue_timeout(place: Place, key: str) -> Weather:
    # A different request still owns the lock. Never mark its cache stale
    # or store a negative result on its behalf.
    if fresh := _cache.get_fresh(key):
        weather = deepcopy(fresh.value)
        weather.health.age_s = fresh.age_s
        return _sunlit(weather)
    if down := _recent_failure(key):
        return _sunlit(deepcopy(down.value))
    weather = Weather(place=place, fetched_at=local_now("UTC").isoformat(timespec="seconds"), health=Health())
    for source in BASE_SOURCES:
        weather.sources[source] = SourceView(key=source, label=LABELS[source], reason="нет ответа")
    return _sunlit(_all_down(weather, deepcopy(_cache.get_stale(key))))


async def get_weather(place: Place, *, force: bool = False) -> Weather:
    deadline = asyncio.get_running_loop().time() + FORECAST_BUDGET_S
    key = place.slug
    if not force:
        fresh = _cache.get_fresh(key)
        if fresh is not None:
            fresh.value.health.age_s = fresh.age_s
            return _sunlit(fresh.value)

    lock = _lock(key)
    queued = lock.locked()
    try:
        async with asyncio.timeout_at(deadline):
            await lock.acquire()
    except TimeoutError:
        log.warning("forecast lock timed out")
        return _after_queue_timeout(place, key)
    try:
        if asyncio.get_running_loop().time() >= deadline:
            return _after_queue_timeout(place, key)
        if not force:
            fresh = _cache.get_fresh(key)
            if fresh is not None:
                fresh.value.health.age_s = fresh.age_s
                return _sunlit(fresh.value)
            down = _recent_failure(key)
            if down is not None:
                return _sunlit(down.value)
            if place.ad_hoc and not cold.take():
                return _sunlit(_refused(place, _cache.get_stale(key)))
        return _sunlit(await _build(place, key, deadline, queued=queued))
    finally:
        lock.release()


def _sunlit(weather: Weather) -> Weather:
    """Put the right half of the sky behind every icon.

    None of the three sources can be relied on for this. Yandex ships a real
    day/night flag in its icon codes; Gismeteo has the information in its
    markup but we read conditions from the tooltips, which are just words;
    Open-Meteo's WMO codes have no concept of it at all. Reading Gismeteo's
    flag would fix one source, leave the other two wrong, and add a per-source
    detail that rots at their next redesign.

    So it is computed once, here, from the place and the clock -- see `sun.py`
    for why arithmetic rather than a fixed evening window. It runs on *serve*
    rather than on build, and is idempotent, because a payload cached at 19:50
    and served from the stale grace at 22:00 would otherwise still be sunny.

    Daily icons are deliberately left alone: a day's summary is a day.
    """
    place = weather.place
    now = local_now(place.tz)
    dark_now = is_night(place.lat, place.lon, now)
    weather.night = dark_now
    weather.sunlight = light_schedule(place.lat, place.lon, now)
    for sv in weather.sources.values():
        try:
            _sunlit_source(sv, place, now, dark_now)
        except Exception as error:
            # This runs on every serve, over a cached payload. Anything it
            # raises would 500 every request until the entry expired.
            log.error("night icons for %s failed: %s", sv.key, type(error).__name__)
    return weather


def _sunlit_source(sv: SourceView, place: Place, now: dt.datetime,
                   dark_now: bool) -> None:
    if sv.current is not None:
        sv.current.icon = nightify(sv.current.icon, dark_now)
    if sv.hourly:
        when = hour_times([h.time for h in sv.hourly], place.tz, now)
        for hour, stamp in zip(sv.hourly, when, strict=True):
            if stamp is not None:
                hour.icon = nightify(hour.icon, is_night(place.lat, place.lon, stamp))
    for day in sv.daily:
        _sunlit_parts(day, place)


# The hour each named part of a day is centred on. Yandex's own boundaries --
# ночь 00-06, утро 06-12, день 12-18, вечер 18-24 -- so these are the midpoints
# of the blocks the source is describing, not a guess about when morning is.
_PART_HOUR = {"ночь": 3, "утро": 9, "день": 15, "вечер": 21}


def _sunlit_parts(day: Day, place: Place) -> None:
    """A night part gets a night icon.

    The «ночь» row was drawing a sun behind a cloud, because `nightify` was
    applied to the current reading and the hourly strip and nothing else.

    Resolved by solar position rather than by "ночь means dark", for the same
    reason `sun.py` exists at all: this is Yoshkar-Ola, where «вечер» is dark by
    four in December and bright at ten in June, and a rule keyed on the word
    would be wrong for half the year in one direction or the other.
    """
    try:
        date = dt.date.fromisoformat(day.date)
    except (TypeError, ValueError) as exc:
        log_fallback("service.sunlit_parts", exc)
        return
    for part in day.parts:
        hour = _PART_HOUR.get(part.name)
        if hour is None:
            continue
        when = dt.datetime.combine(date, dt.time(hour), tzinfo=zone(place.tz))
        part.icon = nightify(part.icon, is_night(place.lat, place.lon, when))


async def _within(deadline: float, provider: str, fetch, fallback=(None, "timeout")):
    try:
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError
        async with asyncio.timeout_at(deadline):
            return await fetch()
    except TimeoutError:
        log.warning("%s forecast deadline reached", provider)
        return fallback


async def _grid(c, place, now, deadline):
    raw = await _within(deadline, "openmeteo", lambda: openmeteo.fetch(c, place), None)
    if raw is None:
        return None
    if not isinstance(raw, dict):
        log.warning("open-meteo returned an unexpected response type")
        return None
    # A date correction runs alongside the other providers. A slow retry
    # must not discard the original grid or restart the clock.
    return await _within(deadline, "openmeteo window",
                         lambda: openmeteo.local_window(c, place, raw, now), raw)


async def _build(place: Place, key: str, deadline: float, *, queued: bool) -> Weather:
    now = local_now("UTC")
    previous = _cache.get_stale(key)
    async with client() as c:
        if place.ad_hoc:
            ya = gm = (None, "нет подключения")
            adapters = {k: adapter for k, (_, adapter) in REGIONAL.items()
                        if adapter.covers(place)}
            om_raw, *regional = await asyncio.gather(
                _grid(c, place, now, deadline),
                *(_within(deadline, k, lambda k=k, adapter=adapter: _fetch_regional(c, place, k, adapter))
                  for k, adapter in adapters.items()),
            )
        else:
            adapters, regional = {}, []
            ya, gm, om_raw = await asyncio.gather(
                _within(deadline, "yandex", lambda: _yandex(c, place)),
                _within(deadline, "gismeteo", lambda: fetch_gismeteo(place, today=local_now(place.tz).date())),
                _grid(c, place, now, deadline),
            )

    weather = Weather(place=place, fetched_at=now.isoformat(timespec="seconds"),
                      health=Health())

    # Likewise its zone: asked for with `timezone=auto`, read back here, before
    # anything below interprets an hour label against it.
    resolved = (om_raw or {}).get("timezone") if place.ad_hoc else None
    trusted_tz = resolved if isinstance(resolved, str) and _known_zone(resolved) else None
    for (provider, adapter), (raw, error) in zip(adapters.items(), regional, strict=True):
        if raw is None and error is None:
            continue
        provider_tz = trusted_tz
        if provider == "dwd":
            provider_tz = dwd.route_timezone(place, om_raw, trusted_tz)
            if provider_tz is None:
                continue
        view = SourceView(key=provider, label=LABELS[provider], reason=_reason(error))
        if error:
            view.detail.append(error)
        else:
            view, hint = _view_from_regional(view, adapter, raw, place, now, provider_tz)
            trusted_tz = trusted_tz or hint
        if provider == "dwd" and not view.available and dwd.station_for(place).timezone is None:
            continue
        weather.sources[provider] = view
    if trusted_tz:
        place.tz = trusted_tz

    weather.sources["yandex"] = _safely(
        "yandex", _view_from_scrape, "yandex", ya, previous, now, place.tz)
    weather.sources["gismeteo"] = _safely(
        "gismeteo", _view_from_scrape, "gismeteo", gm, previous, now, place.tz)
    if place.ad_hoc:
        weather.sources["yandex"].supported = False
    if place.ad_hoc or gm == (None, "нет города"):
        weather.sources["gismeteo"].supported = False
    weather.sources["openmeteo"] = _safely(
        "openmeteo", _view_from_openmeteo, om_raw, now, place.tz)

    # Which door actually opened. Never rendered; it is the first thing you
    # want when Gismeteo is fine on your laptop and disabled on the server.
    route = sticky_route()
    if weather.sources["gismeteo"].available and route is not None:
        weather.health.detail.append(f"gismeteo via {label_route(route)}")

    available = [k for k in ORDER if k in weather.sources and weather.sources[k].available]
    if not available:
        # A cancelled owner can leave the next request only a fraction of
        # its timeout. Do not cache that timeout for callers with a full budget.
        if queued and asyncio.get_running_loop().time() >= deadline:
            return _all_down(weather, deepcopy(_cache.get_stale(key)))
        down = _all_down(weather, _cache.get_stale(key))
        _down.put(key, down)
        return down

    weather.selected = available[0]
    _record_divergence(weather)

    worst = Status.OK
    for k in available:
        if weather.sources[k].warnings or weather.sources[k].dropped_fields:
            worst = Status.DEGRADED
    if any(not s.available and s.supported is not False for s in weather.sources.values()):
        worst = Status.DEGRADED
    weather.health.status = worst

    _cache.put(key, weather)
    return weather


def _known_zone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except Exception as exc:
        log_fallback("service.known_zone", exc, warn=not isinstance(exc, (ValueError, KeyError, TypeError)))
        return False
    return True


# --- per-source assembly ---------------------------------------------------

def _safely(key: str, build, *args) -> SourceView:
    """One source's assembly, unable to take the other two down with it.

    The parsers are wrapped where they are called; validation, alignment and
    coherence were not, so one odd value from one source turned the whole
    envelope into a 500 -- the degradation ladder skipped straight past "that
    tab is disabled" and, with no exception handled, past the stale payload.
    """
    try:
        return build(*args)
    except Exception as e:
        log.error("assembling %s failed: %s", key, type(e).__name__)
        sv = SourceView(key=key, label=LABELS[key], reason="не прочиталось")
        sv.detail.append(f"{type(e).__name__}: {e}")
        return sv


async def _yandex(c: httpx2.AsyncClient, place: Place):
    try:
        got, _url = await yandex_html.load(
            c, place, today=local_now(place.tz).date())
        log.info("yandex ok")
        return got, None
    except ParseError as e:
        log.warning("yandex unusable: %s", type(e).__name__)
        return None, str(e)
    except Exception as e:
        log.warning("yandex fetch error: %s", type(e).__name__)
        return None, transport_failure(e)


async def _fetch_regional(c, place: Place, key: str, adapter):
    try:
        async with asyncio.timeout(5):
            return await adapter.fetch(c, place), None
    except TimeoutError:
        log.warning("%s request timed out", key)
        return None, "timeout"
    except Exception as error:
        log.warning("%s request failed: %s", key, type(error).__name__)
        return None, str(error) if isinstance(error, ParseError) else transport_failure(error)


def _view_from_regional(view: SourceView, adapter, raw, place: Place,
                        now: dt.datetime, tz: str | None) -> tuple[SourceView, str | None]:
    try:
        parsed = adapter.parse(raw, place, now, tz)
        rep = Report()
        cur = validate_current(parsed.current, rep)
        hours = check_series(parsed.hourly, rep)
        days = validate_days(parsed.daily, rep)
        check_daily_series(days, rep)
        if parsed.estimated:
            today = now.astimezone(ZoneInfo(parsed.timezone)).date().isoformat()
            check_coherence(cur, hours, [day for day in days if day.date == today],
                            rep, parsed.timezone)
        if cur is None or cur.temp_c is None:
            raise ParseError("current temperature did not pass validation")
        view.current = cur
        view.daily = days
        # Observations and predictions are distinct. An observation may belong
        # to the previous hour, so trim against the server's current hour.
        view.hourly = align_to_now(hours, cur, int(now.timestamp()), parsed.timezone)
        view.current_forecast = True if parsed.estimated else None
        view.site_label = parsed.site_label
        view.available, view.reason = True, None
        view.provenance = {"temp_c": 1}
        view.dropped_fields, view.warnings = rep.dropped, list(rep.warnings)
        return view, parsed.timezone
    except Exception as error:
        view.reason = "не прочиталось"
        view.detail.append(f"{type(error).__name__}: {error}")
        log.warning("%s forecast rejected: %s", view.key, type(error).__name__)
        return view, None


def _page_time(key, got, now: dt.datetime) -> str:
    """Reject only confirmed shifts. Keep uncertain pages with a warning."""
    def direction(epoch: int | None, early: int, late: int) -> int | None:
        if epoch is None:
            return None
        age = now.timestamp() - epoch
        return -1 if age < -early else 1 if age >= late else 0

    if key == "gismeteo":
        stamp = direction(got.current.observed_epoch if got.current else None, 300, 5400)
        if stamp is None:
            return "shifted" if direction(got.generated_at, 300, 5400) else "unknown"
        return "shifted" if stamp else "ok"
    generated = direction(got.generated_at, 300, 3600)
    first = direction(got.first_hour, 3900, 7200)
    if generated == first == 0:
        return "ok"
    if generated and generated == first:
        return "shifted"
    return "unknown"


def _view_from_scrape(key: str, result, previous, now: dt.datetime, tz: str = "UTC") -> SourceView:
    got, error = result
    sv = SourceView(key=key, label=LABELS[key])
    if got is None:
        sv.available = False
        sv.reason = _reason(error)
        if error:
            sv.detail.append(error)
        return sv

    rep = Report()
    timing = _page_time(key, got, now)
    if timing == "shifted":
        sv.reason = "неверное время"
        return sv
    if timing == "unknown":
        rep.warn("Не удалось проверить время данных")
    current = validate_current(got.current, rep)
    daily = validate_days(got.daily, rep)
    hourly = check_series(got.hourly, rep)
    check_daily_series(daily, rep)
    # Last, because it is the only layer that needs the others' output: it asks
    # whether these fields agree with each other, not whether each is possible.
    check_coherence(current, hourly, daily, rep, tz)
    # Every source begins its hourly series somewhere different -- the next
    # hour, midnight, or now. Normalise before it reaches the screen, or the
    # same strip means three different things depending on which tab is open.
    hourly = align_to_now(hourly, current,
                          current.observed_epoch if current else None, tz)

    if previous is not None:
        prev_view = previous.value.sources.get(key)
        if prev_view is not None and prev_view.current is not None:
            check_continuity(current.temp_c if current else None,
                             prev_view.current.temp_c, previous.age_s, rep)

    if current is None or current.temp_c is None:
        sv.available = False
        sv.reason = "не прочиталось"
        sv.detail.extend(rep.warnings)
        return sv

    sv.available = True
    sv.current = current
    sv.daily = daily
    sv.hourly = hourly
    sv.nowcast = got.nowcast if timing == "ok" else None
    sv.provenance = got.provenance
    sv.dropped_fields = rep.dropped
    sv.warnings = list(rep.warnings)

    if sv.fallback_profile:
        sv.warnings.append(
            f"{LABELS[key]}: все поля получены запасным способом — вероятно, "
            "вёрстка изменилась. Данные пока сходятся, но парсер стоит проверить."
        )
    return sv


# Keep labels short enough for a source tab. Diagnostics retain HTTP status codes.
# server, plain curl and stdlib urllib included.
_HTTP_REASONS = {
    "403": "заблокирован",
    "404": "не найдено",
    "429": "слишком часто",
    "500": "сбой источника",
    "502": "сбой источника",
    "503": "недоступен",
}


def _reason(error: str | None) -> str:
    """Only explicit HTTP status markers identify a failed response."""
    if not error:
        return "недоступен"
    for code in re.findall(r"\bHTTP ([0-9]{3})\b", error):
        if code in _HTTP_REASONS:
            return _HTTP_REASONS[code]
    if "timeout" in error.lower() or "timed out" in error.lower():
        return "нет ответа"
    if "wrong place" in error:
        return "другой город"
    if "нет данных" in error:
        return "нет города"
    return error if error in ("нет города", "нет подключения") else "недоступен"


def _view_from_openmeteo(raw, now: dt.datetime, tz: str = "UTC") -> SourceView:
    sv = SourceView(key="openmeteo", label=LABELS["openmeteo"])
    if not raw:
        sv.available = False
        sv.reason = "недоступен"
        return sv
    cur = openmeteo.to_current(raw)
    if cur is None or cur.temp_c is None:
        sv.available = False
        sv.reason = "нет данных"
        return sv

    # A successful download can still contain an old model reading.
    if not openmeteo.fresh_at_fetch(cur.observed_epoch, now):
        sv.reason = "нет данных"
        sv.detail.append("Open-Meteo current time missing, invalid or outside the freshness window")
        return sv
    rep = Report()
    sv.current = validate_current(cur, rep)
    sv.daily = validate_days(openmeteo.to_daily(raw), rep)
    # Aligned like the other two. This source returns whole calendar days, so
    # before the timestamps existed its strip opened at midnight -- meaning the
    # same row of columns meant "the rest of today" on two tabs and "since
    # midnight" on the third. `align_to_now` was written for exactly this and
    # simply could not be applied here until `Hour.at` was populated: without an
    # instant to align to it returns the list untouched, which is why adding the
    # call alone would have looked like it worked and changed nothing.
    hours = check_series(openmeteo.to_hourly(raw), rep)
    sv.hourly = align_to_now(hours, sv.current,
                             sv.current.observed_epoch if sv.current else None, tz)
    sv.available = sv.current is not None and sv.current.temp_c is not None
    sv.reason = None if sv.available else "нет данных"
    sv.dropped_fields = rep.dropped
    sv.warnings = list(rep.warnings)
    # A JSON API has no layout to fall back through, so provenance is flat.
    sv.provenance = {"temp_c": 1}
    return sv


def _record_divergence(w: Weather) -> None:
    """Pairwise temperature deltas, for the record and nothing else."""
    keys = [k for k in ORDER
            if k in w.sources and w.sources[k].available and w.sources[k].current
            and w.sources[k].current.temp_c is not None]
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            delta = round(w.sources[a].current.temp_c
                          - w.sources[b].current.temp_c, 1)
            w.health.divergence_c[f"{a}/{b}"] = delta
            if abs(delta) >= settings.divergence_warn_c:
                w.health.detail.append(
                    f"{a} and {b} disagree by {abs(delta):.1f}°C")


class RateLimitedForecast(Weather):
    """Distinguish quota exhaustion from a provider outage without changing the payload."""


def _refused(place: Place, previous) -> Weather:
    """The cold-fetch budget is spent: the last payload if there is one, else
    an envelope that says why -- the shape the client already renders for an
    outage -- and nothing goes upstream. Never cached."""
    warning = "Слишком много запросов — попробуйте через минуту"
    if previous is not None:
        return _stale(previous, warning)
    w = RateLimitedForecast(place=place, health=Health(),
                            fetched_at=local_now("UTC").isoformat(timespec="seconds"))
    for k in BASE_SOURCES:
        w.sources[k] = SourceView(key=k, label=LABELS[k], reason="слишком часто")
    w.health.status = Status.DOWN
    w.health.warnings.append(warning)
    return w


def _stale(previous, warning: str) -> Weather:
    stale = previous.value
    stale.health.status = Status.STALE
    stale.health.age_s = previous.age_s
    stale.health.warnings = [warning]
    return stale


def _all_down(w: Weather, previous) -> Weather:
    """Nothing worked. The last good payload, or an honest failure."""
    if previous is not None:
        return _stale(previous, f"Данные устарели на {previous.age_s // 60} мин — "
                                "ни один источник сейчас не отвечает")

    w.health.status = Status.DOWN
    w.health.warnings.append("Ни один источник не отвечает, кэш пуст")
    for sv in w.sources.values():
        w.health.detail.extend(sv.detail)
    return w


# --- one day, on demand -----------------------------------------------------

# Its own cache, and four times the entries: the key is (place, date) rather
# than place, so ten days of one city fills ten slots. Bounded like everything
# else here -- the key space is city searches crossed with dates, which is the
# usual "effectively infinite" shape.
_days: TTLCache[Day] = TTLCache(settings.cache_ttl_s, settings.stale_grace_s,
                                settings.cache_max_entries * 4)


class DayUnavailable(Exception):
    def __init__(self, age_s: int = 0, *, queued: bool = False):
        # A cache entry is fresh through the last whole second of its TTL.
        self.retry_after = 1 if queued else max(1, _days_missing.ttl_s + 1 - age_s)


def _cached_day(key: str, place: Place) -> Day | None:
    if fresh := _days.get_fresh(key):
        return _sunlit_hours(fresh.value, place)
    if failure := _days_missing.get_fresh(key):
        raise DayUnavailable(failure.age_s)
    return None


async def get_day(place: Place, want: dt.date) -> Day | None:
    """The deep detail for one day, fetched when somebody opens it.

    Returns None rather than raising when the day simply has no page -- a GPS
    fix has no slug to address, and a date outside the ten is not an error, it
    is a question with no answer. A failed fetch raises DayUnavailable while
    the browser keeps the main forecast visible.
    """
    today = local_now(place.tz).date()
    if yandex_day.url_for(place, (want - today).days) is None:
        # No page to ask for: a GPS fix, or a date outside the ten. Answered
        # before any lock or client exists, so asking costs nothing.
        return None
    key = f"{place.slug}|{want.isoformat()}"
    if day := _cached_day(key, place):
        return day

    deadline = asyncio.get_running_loop().time() + FORECAST_BUDGET_S
    lock = _lock("day:" + key)
    queued = lock.locked()
    try:
        async with asyncio.timeout_at(deadline):
            await lock.acquire()
    except TimeoutError:
        log.warning("day lock timed out")
        if day := _cached_day(key, place):
            return day
        raise DayUnavailable(queued=True) from None
    try:
        if day := _cached_day(key, place):
            return day
        try:
            if asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError
            async with asyncio.timeout_at(deadline), client() as c:
                day = await yandex_day.load(c, place, want, today=today)
        except Exception as e:
            log.info("day detail unavailable: %s", type(e).__name__)
            if queued and isinstance(e, TimeoutError):
                raise DayUnavailable(queued=True) from None
            _days_missing.put(key, True)
            raise DayUnavailable() from None
        # Only the hours need checking: everything else this page carries is
        # prose -- sunrise, sunset, day length -- and `check_series` now applies
        # the per-hour contracts as well as looking at the series' shape.
        day.hours = check_series(day.hours, Report())
        _days.put(key, day)
        return _sunlit_hours(day, place)
    finally:
        lock.release()


def _sunlit_hours(day: Day, place: Place) -> Day:
    """Night icons for a day's own hours. Idempotent, like `_sunlit`."""
    for hour in day.hours:
        if hour.at is None:
            continue
        when = dt.datetime.fromtimestamp(hour.at, tz=zone(place.tz))
        hour.icon = nightify(hour.icon, is_night(place.lat, place.lon, when))
    return day


def cache_stats() -> dict:
    return _cache.stats()


def invalidate(key: str | None = None) -> None:
    for store in (_cache, _down):
        if key:
            store.drop(key)
        else:
            for k in store:
                store.drop(k)
    for k in list(_days_missing):
        _days_missing.drop(k)
    # The per-day cache too, always. It is keyed by place *and* date, so there
    # is no single key to drop -- and a test that clears one cache and not the
    # other passes for a reason nobody chose.
    for k in list(_days):
        _days.drop(k)
