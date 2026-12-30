"""The mixed resolution of MET Norway's feed is part of its contract."""

import asyncio
import datetime as dt
from collections import deque
from copy import deepcopy
from email.utils import formatdate

import httpx2
import pytest

from app import cities, service
from app.models import ParseError
from app.sources import metno, openmeteo

ISSUED = dt.datetime(2026, 11, 30, 17, tzinfo=dt.UTC)
NOW = ISSUED + dt.timedelta(minutes=25)


def payload(start=ISSUED):
    return {
        "type": "Feature", "geometry": {"type": "Point", "coordinates": [-175.20, -21.14, 7]},
        "properties": {
            "meta": {"updated_at": start.isoformat(), "units": dict(metno.UNITS)},
            "timeseries": [
                {"time": (start + dt.timedelta(hours=hour)).isoformat(),
                 "data": {"instant": {"details": {"air_temperature": 23 + hour % 3,
                                                 "wind_speed": 4, "relative_humidity": 80}},
                          ("next_1_hours" if hour < 60 else "next_6_hours"):
                              {"summary": {"symbol_code": "rainshowers_night"},
                               "details": {"precipitation_amount": 1}}}}
                for hour in (*range(60), *range(60, 223, 6))
            ],
        },
    }


def test_metno_preserves_local_dates_and_does_not_invent_later_hours():
    place = cities.ad_hoc(-21.14, -175.20)
    forecast = metno.parse(payload(), place, NOW, "Pacific/Tongatapu")
    assert forecast.estimated
    assert forecast.current.observed_at == "2026-12-01T06:00:00+13:00"
    assert forecast.current.pressure_mmhg is None
    assert len(forecast.hourly) == 60
    assert forecast.hourly[-1].precip_mm == 1
    assert forecast.daily[0].date == "2026-12-01"
    assert len(forecast.daily) >= 8
    metno._zones.drop(place.slug)


def test_metno_rejects_wrong_identity_units_and_missing_near_term():
    place = cities.ad_hoc(-21.14, -175.20)
    raw = payload()
    raw["geometry"]["coordinates"][0] += 0.4
    with pytest.raises(ParseError, match="coordinates"):
        metno.parse(raw, place, NOW, "Pacific/Tongatapu")
    raw = payload()
    raw["properties"]["meta"]["units"]["air_temperature"] = "fahrenheit"
    with pytest.raises(ParseError, match="units"):
        metno.parse(raw, place, NOW, "Pacific/Tongatapu")
    raw = payload()
    del raw["properties"]["timeseries"][10]
    with pytest.raises(ParseError, match="discontinuous"):
        metno.parse(raw, place, NOW, "Pacific/Tongatapu")


def test_metno_obeys_expiry_revalidates_and_backs_off(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(metno, "_replies", {})
    monkeypatch.setattr(metno, "_requests", deque())
    monkeypatch.setattr(metno, "_resume_at", 0.0)
    monkeypatch.setattr(metno.time, "time", lambda: clock[0])
    modified = formatdate(900, usegmt=True)
    status = [200, 304, 429]
    sent = []

    class Client:
        async def get(self, url, *, headers, params, follow_redirects):
            code = status.pop(0)
            sent.append(headers)
            reply = {"Expires": formatdate(clock[0] + 120, usegmt=True),
                     "Retry-After": "120"}
            if code == 200:
                reply["Last-Modified"] = modified
            return httpx2.Response(code, headers=reply, request=httpx2.Request("GET", url),
                                   json={"forecast": 1} if code == 200 else None)

    async def check():
        client, place = Client(), cities.ad_hoc(-21.14, -175.20)
        assert await metno.fetch(client, place) == {"forecast": 1}
        clock[0] += 100
        assert await metno.fetch(client, place) == {"forecast": 1}
        clock[0] += 21
        assert await metno.fetch(client, place) == {"forecast": 1}
        assert sent[-1]["If-Modified-Since"] == modified
        clock[0] += 121
        with pytest.raises(httpx2.HTTPStatusError):
            await metno.fetch(client, place)
        with pytest.raises(ParseError, match="429 retry delay"):
            await metno.fetch(client, cities.ad_hoc(7.09, 171.38))
        assert len(sent) == 3

    asyncio.run(check())


def test_metno_is_a_second_choice_and_uses_the_last_verified_zone(monkeypatch):
    place = cities.ad_hoc(-21.14, -175.20)
    grid = {"timezone": "Pacific/Tongatapu",
            "current": {"time": service.local_now("UTC").isoformat(), "temperature_2m": 23}}
    raw = payload(dt.datetime.now(dt.UTC).replace(minute=0, second=0, microsecond=0))

    async def global_forecast(*_):
        return grid or None

    async def met_forecast(*_):
        return deepcopy(raw)

    monkeypatch.setattr(openmeteo, "fetch", global_forecast)
    monkeypatch.setattr(metno, "fetch", met_forecast)
    try:
        first = asyncio.run(service.get_weather(place, force=True))
        assert first.selected == "openmeteo"
        assert first.sources["metno"].available
        grid.clear()
        fallback = asyncio.run(service.get_weather(place, force=True))
        assert fallback.selected == "metno"
        assert fallback.place.tz == "Pacific/Tongatapu"
    finally:
        service.invalidate(place.slug)
        metno._zones.drop(place.slug)


@pytest.mark.parametrize("value,delay", [
    (None, 60), ("bad", 60), ("-30", 60), ("0", 60), ("120", 120),
    ("0" * 5000 + "123", 123), ("9" * 5000, 86400), ("86400", 86400),
    (formatdate(900, usegmt=True), 60), (formatdate(1210, usegmt=True), 210),
    (formatdate(999999, usegmt=True), 86400),
])
def test_retry_delay_is_bounded(value, delay):
    assert metno._retry_delay(value, 1000) == delay


def test_overlapping_replies_preserve_the_longer_pause_and_cached_forecasts(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(metno, "monotonic", lambda: clock[0])
    monkeypatch.setattr(metno, "_requests", deque())
    monkeypatch.setattr(metno, "_resume_at", 0.0)
    monkeypatch.setattr(metno, "_pause_status", 429)
    place = cities.ad_hoc(-21.14, -175.20)
    other = cities.ad_hoc(7.09, 171.38)
    cached = metno.Reply({"cached": True}, float("inf"), None)
    monkeypatch.setattr(metno, "_replies", {place.slug: cached})
    sent = []

    class Client:
        async def get(self, url, **kwargs):
            sent.append(url)
            code = 503 if len(sent) == 1 else 200
            return httpx2.Response(code, headers={"Retry-After": "120"},
                                   request=httpx2.Request("GET", url), json={"ok": True})

    async def check():
        client = Client()
        metno._back_off(503, None, 1000)
        assert not metno._resume_at
        with pytest.raises(httpx2.HTTPStatusError):
            await metno.fetch(client, other)
        assert other.slug not in metno._replies
        clock[0] += 5
        metno._back_off(429, None, 1000)
        assert await metno.fetch(client, place) == cached.data
        clock[0] = 129.99
        with pytest.raises(ParseError, match="503 retry delay"):
            await metno.fetch(client, other)
        assert len(sent) == 1
        clock[0] = 130
        assert await metno.fetch(client, other) == {"ok": True}
        assert len(sent) == 2

    asyncio.run(check())
