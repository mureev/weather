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
                "current": {"temp_c": 0, "observed_epoch": int(NOW.timestamp())},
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


def test_scheduled_check_merges_shared_cities_without_losing_regional_expectations(monkeypatch):
    from tools import canary

    paths = []
    monkeypatch.setattr(canary, "build_of", lambda *_: "test")
    monkeypatch.setattr(canary, "default_city", lambda *args: paths.append(args) or 0)
    monkeypatch.setattr(canary, "run_point_checks", lambda _, __, checks: paths.append(checks) or 1)
    assert canary.main(["--allow-missing", "gismeteo", "--sample-date", "2026-12-01"]) == 1
    assert paths[0][-1] == "gismeteo"
    checks = paths[1]
    cities = {check.point.name: check for check in checks}
    assert len(checks) == len({check.point.coords for check in checks})
    assert cities["Kathmandu"].provider == "dwd"
    assert cities["Windsor"].outside_coverage
    assert {check.provider for check in checks} >= {"nws", "eccc", "dwd"}
    assert len(checks) == 18
    assert sum(check.survey for check in checks) == 5


def test_regional_samples_repeat_in_a_week_and_change_next_week():
    from tools.canary import scheduled_points

    monday = dt.date(2026, 11, 30)
    first = scheduled_points(monday)
    assert first == scheduled_points(monday + dt.timedelta(days=6))
    second = scheduled_points(monday + dt.timedelta(days=7))
    assert [check for check in first if not check.survey] == [
        check for check in second if not check.survey]
    assert {check.point.coords for check in first if check.survey}.isdisjoint(
        check.point.coords for check in second if check.survey)


def test_regional_check_reads_provider_fields_even_when_the_global_forecast_is_healthy():
    from tools.canary import PointCheck, check_regional

    forecast = payload()
    dwd = deepcopy(forecast["sources"]["openmeteo"])
    dwd["current"]["observed_epoch"] = int(NOW.timestamp())
    dwd["current_forecast"] = True
    forecast["sources"]["dwd"] = dwd
    check = PointCheck(TOKYO, "dwd")
    assert check_regional(forecast, check, NOW) == []
    dwd["hourly"].reverse()
    dwd["dropped_fields"] = ["precip_prob"]
    assert check_regional(forecast, check, NOW) == [
        "dwd hourly timestamps are missing or misplaced",
        "dwd dropped precip_prob",
    ]

def test_world_check_catches_old_readings_inside_a_new_response():
    data = payload()
    for stamp in (None, True, int(NOW.timestamp()) - 3600, int(NOW.timestamp()) + 301):
        data["sources"]["openmeteo"]["current"]["observed_epoch"] = stamp
        assert check_point(data, TOKYO, NOW) == ["freshness: Open-Meteo reading outside the fetch window"]
