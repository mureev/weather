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


@pytest.mark.parametrize("case", ["aligned", "shifted", "offline", "incomplete", "whole-hour"])
def test_local_midnight_uses_the_returned_zone_and_preserves_the_first_answer(monkeypatch, case):
    now = dt.datetime(2026, 12, 5, 18, 43, tzinfo=dt.UTC)
    today = dt.date(2026, 12, 6)
    place = cities.ad_hoc(27.72, 85.32)
    original = response(today if case == "aligned" else today - dt.timedelta(days=1))
    if case == "whole-hour":
        original["timezone"] = "Asia/Dhaka"
    corrected = response(today)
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
