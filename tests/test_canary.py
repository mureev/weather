"""Regressions that a weather-shaped response can otherwise hide."""

import datetime as dt
from copy import deepcopy

from tools.canary import Point, check_point

NOW = dt.datetime(2026, 1, 1, 16, 30, tzinfo=dt.UTC)
TOKYO = Point("Tokyo", "Asia/Tokyo", (35.69, 139.69))


def payload() -> dict:
    return {
        "place": {"lat": 35.69, "lon": 139.69, "tz": "Asia/Tokyo", "ad_hoc": True},
        "fetched_at": NOW.isoformat(),
        "health": {"status": "ok"},
        "sources": {
            "yandex": {"supported": False, "available": False},
            "openmeteo": {
                "available": True,
                "current": {"temp_c": 0},
                "daily": [{"date": f"2026-01-{day:02}"} for day in range(2, 12)],
                "hourly": [{"at": int(NOW.timestamp()) + i * 3600, "temp_c": 0} for i in range(24)],
                "provenance": {"temp_c": 1},
            },
        },
    }


def test_world_check_uses_the_city_day_and_accepts_an_unconnected_provider():
    assert check_point(payload(), TOKYO, NOW) == []


def test_world_check_distinguishes_stale_wrong_place_and_wrong_hour():
    wrong = deepcopy(payload())
    wrong["place"]["tz"] = "Europe/Moscow"
    wrong["health"]["status"] = "stale"
    wrong["sources"]["openmeteo"]["hourly"].reverse()
    issues = check_point(wrong, TOKYO, NOW + dt.timedelta(hours=1))
    assert [issue.split(":")[0] for issue in issues] == [
        "identity", "freshness", "availability", "contract",
    ]


def test_nws_forbids_grid_mismatch_even_when_forecast_structure_is_valid():
    import pytest

    from tools.nws_probe import Site, grid_path

    site = Site("Detroit", 42.33, -83.05, "America/Detroit")
    point = {"geometry": {"coordinates": [-83.05, 42.33]},
             "properties": {"gridId": "DTX", "gridX": 66, "gridY": 34}}
    assert grid_path(point, site) == "/gridpoints/DTX/66,34"
    point["geometry"]["coordinates"] = [-83.05, 42.30]
    with pytest.raises(ValueError, match="identity"):
        grid_path(point, site)


def test_nws_observation_checks_value_unit_and_real_timestamp():
    from tools.nws_probe import observation

    temperature = {"value": 0, "unitCode": "wmoUnit:degC"}
    payload = {"properties": {"temperature": temperature, "timestamp": NOW.isoformat()}}
    assert observation(payload, NOW)
    assert not observation(payload, NOW + dt.timedelta(hours=2))
    temperature["value"] = None
    assert not observation(payload, NOW)


def test_nws_intervals_keep_both_hours_of_the_fall_clock_change():
    from zoneinfo import ZoneInfo

    import pytest

    from tools.nws_probe import periods

    zone = ZoneInfo("America/New_York")
    midnight = dt.datetime(2026, 11, 1, 4, tzinfo=dt.UTC)
    rows = []
    for hour in range(120):
        start = midnight + dt.timedelta(hours=hour)
        end = start + dt.timedelta(hours=1)
        rows.append({"startTime": start.astimezone(zone).isoformat(),
                     "endTime": end.astimezone(zone).isoformat(),
                     "temperature": 50, "temperatureUnit": "F"})
    forecast = {"properties": {"periods": rows}}
    assert len(periods(forecast, zone, hourly=True)) == 120
    rows[2]["startTime"] = rows[1]["startTime"]
    with pytest.raises(ValueError, match="overlap"):
        periods(forecast, zone, hourly=True)
