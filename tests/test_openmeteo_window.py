"""Local-midnight regression seen in Kathmandu at 2026-12-05 18:43 UTC."""
import asyncio
import datetime as dt

import pytest

from app import cities
from app.sources import openmeteo


def response(first):
    days = [(first + dt.timedelta(days=i)).isoformat() for i in range(10)]
    hours = [f"{day}T{hour:02}:00" for day in days for hour in range(24)]
    return {
        "timezone": "Asia/Kathmandu", "utc_offset_seconds": 20700,
        "current": {"time": days[0] + "T00:15",
                    **dict.fromkeys(openmeteo._CURRENT.split(","), 2)},
        "daily": {"time": days, **dict.fromkeys(openmeteo._DAILY.split(","), [2] * 10)},
        "hourly": {"time": hours, **dict.fromkeys(openmeteo._HOURLY.split(","), [2] * 240)},
        "hourly_units": {"snow_depth": "m"},
    }


@pytest.mark.parametrize("case", ["aligned", "shifted", "offline", "incomplete", "stale", "whole-hour"])
def test_local_midnight_uses_the_returned_zone_and_preserves_the_first_answer(monkeypatch, case):
    now = dt.datetime(2026, 12, 5, 18, 43, tzinfo=dt.UTC)
    today = dt.date(2026, 12, 6)
    place = cities.ad_hoc(27.72, 85.32)
    original = response(today if case == "aligned" else today - dt.timedelta(days=1))
    if case == "whole-hour":
        original["timezone"] = "Asia/Dhaka"
    corrected = response(today)
    original["current"]["time"] = "2026-12-06T00:15"
    if case == "stale":
        corrected["current"]["time"] = "2026-12-05T22:15"
    if case == "incomplete":
        corrected["hourly"]["temperature_2m"] = [2] * 216 + [None] * 24
    requests = []

    async def request(_, params):
        requests.append(params)
        return None if case == "offline" else corrected

    monkeypatch.setattr(openmeteo, "_request", request)
    result = asyncio.run(openmeteo.local_window(None, place, original, now))
    assert result is (corrected if case == "shifted" else original)
    assert len(requests) == (0 if case in ("aligned", "whole-hour") else 1)
    if requests:
        assert requests[0]["timezone"] == "Asia/Kathmandu"
        assert "forecast_days" not in requests[0]
        assert (requests[0]["start_date"], requests[0]["end_date"]) == ("2026-12-06", "2026-12-15")
    if case == "shifted":
        assert openmeteo.to_current(result).temp_c == 2
        assert len([h for h in openmeteo.to_hourly(result)
                    if h.time.startswith("2026-12-15") and h.temp_c == 2]) == 24


def test_ground_snow_comes_only_from_the_current_hour():
    raw = response(dt.date(2026, 12, 6))
    raw["hourly"]["snow_depth"] = [0, 0.15] + [0] * 238
    assert openmeteo.to_current(raw).snow_depth_cm == 0
    raw["current"]["time"] = "2026-12-06T01:45"
    assert openmeteo.to_current(raw).snow_depth_cm == 15


def test_newfoundland_corrects_a_forecast_one_day_ahead(monkeypatch):
    # 03:15 UTC is still 23:45 on the preceding date at UTC-03:30.
    now = dt.datetime(2026, 12, 6, 3, 15, tzinfo=dt.UTC)
    today = dt.date(2026, 12, 5)
    original = response(today + dt.timedelta(days=1))
    corrected = response(today)
    for payload in (original, corrected):
        payload["current"]["time"] = "2026-12-05T23:45"
        payload.update(timezone="America/St_Johns", utc_offset_seconds=-12600)
    calls = []

    async def request(_, params):
        calls.append(params)
        return corrected

    monkeypatch.setattr(openmeteo, "_request", request)
    place = cities.ad_hoc(47.56, -52.71)
    result = asyncio.run(openmeteo.local_window(None, place, original, now))
    assert result is corrected
    assert len(calls) == 1
    assert calls[0]["timezone"] == "America/St_Johns"
    assert "forecast_days" not in calls[0]
    assert (calls[0]["start_date"], calls[0]["end_date"]) == ("2026-12-05", "2026-12-14")


@pytest.mark.parametrize("age,accepted", [(-301, False), (-300, True), (3599, True), (3600, False)])
def test_age_at_fetch_controls_availability(age, accepted):
    from app import service

    now = dt.datetime(2026, 12, 6, 3, 15, tzinfo=dt.UTC)
    stamp = (now - dt.timedelta(seconds=age)).isoformat()
    raw = {"current": {"time": stamp, "temperature_2m": 0}}
    view = service._view_from_openmeteo(raw, now)
    assert view.available is accepted
    assert (view.current is not None) is accepted


@pytest.mark.parametrize("stamp,offset,zone,expected", [
    ("2026-12-06T00:15", 20700, "Asia/Kathmandu", "2026-12-05T18:30Z"),
    ("2026-12-05T23:45", -12600, "America/St_Johns", "2026-12-06T03:15Z"),
    ("2026-11-01T01:15", -14400, "America/New_York", "2026-11-01T05:15Z"),
    ("2026-11-01T01:15", -18000, "America/New_York", "2026-11-01T06:15Z"),
    ("2026-11-01T01:15", None, "America/New_York", None),
    ("2026-03-08T02:15", -18000, "America/New_York", None),
    ("2026-12-06T00:15+05:45", 20700, "Asia/Kathmandu", "2026-12-05T18:30Z"),
    ("2026-12-05T18:30Z", 20700, "Asia/Kathmandu", "2026-12-05T18:30Z"),
    ("2026-12-06T00:15", 3600, "Asia/Kathmandu", None),
    ("2026-12-06T00:15", True, "UTC", None),
    ("2026-12-06", 0, "UTC", None),
    ("bad", 0, "UTC", None),
    (None, 0, "UTC", None),
])
def test_reading_identifies_one_instant(stamp, offset, zone, expected):
    raw = {"current": {"time": stamp, "temperature_2m": 7}, "timezone": zone, "utc_offset_seconds": offset}
    reading = openmeteo.to_current(raw)
    assert reading.observed_epoch == (None if expected is None else dt.datetime.fromisoformat(expected).timestamp())


def test_date_only_mock_uses_one_instant_after_moscow_midnight(monkeypatch):
    import subprocess
    import sys

    monkeypatch.setenv("YW_TODAY", "2026-11-15")
    monkeypatch.setenv("YW_MOCK", "degraded")
    monkeypatch.delenv("YW_NOW", raising=False)
    subprocess.run([sys.executable, "-c", """
import datetime as dt
from app import sun
real = dt.datetime(2026, 12, 30, 22, 0, tzinfo=dt.UTC)
sun.local_now = lambda tz: real.astimezone(sun.zone(tz))
from tests import mock_server
from fastapi.testclient import TestClient
from app.main import app
response = TestClient(app).get('/weather/api/weather')
assert response.status_code == 200
forecast = response.json()
assert forecast['selected'] == 'openmeteo'
assert forecast['fetched_at'] == '2026-11-14T22:00:00+00:00'
assert forecast['sources']['openmeteo']['current']['observed_at'] == '2026-11-15T01:00'
"""], check=True)


@pytest.mark.parametrize("retry", ["valid", "incomplete", "offline"])
def test_malformed_current_keeps_the_zone_and_accepts_a_complete_retry(monkeypatch, retry):
    now = dt.datetime(2026, 12, 5, 18, 43, tzinfo=dt.UTC)
    raw = response(dt.date(2026, 12, 5))
    raw["current"] = ["temperature_2m"]
    corrected = response(dt.date(2026, 12, 6))
    # A missing optional value exercises the comparison with the first reading.
    corrected["current"]["weather_code"] = None
    if retry == "incomplete":
        del corrected["current"]["temperature_2m"]

    async def request(*args):
        return None if retry == "offline" else corrected

    monkeypatch.setattr(openmeteo, "_request", request)
    result = asyncio.run(openmeteo.local_window(None, cities.ad_hoc(27.72, 85.32), raw, now))
    assert result is (corrected if retry == "valid" else raw)
    assert result["timezone"] == "Asia/Kathmandu"
    assert (openmeteo.to_current(result) is not None) == (retry == "valid")
