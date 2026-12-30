"""Continental routing, daylight saving and isolated regional failures."""

import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from app import cities, service
from app.models import ParseError
from app.sources import eccc, nws, openmeteo


def test_grid_lookup_rejects_a_different_point_or_forecast_endpoint():
    point = {
        "geometry": {"coordinates": [-77.04, 38.90]},
        "properties": {"gridId": "LWX", "gridX": 97, "gridY": 72,
                       "timeZone": "America/New_York",
                       "forecastHourly": nws.ORIGIN + "/gridpoints/LWX/97,72/forecast/hourly"},
    }
    assert nws.grid(point, 38.90, -77.04) == (
        "/gridpoints/LWX/97,72/forecast/hourly", "America/New_York")
    with pytest.raises(ParseError, match="wrong place"):
        nws.grid(point, 38.91, -77.04)
    point["properties"]["forecastHourly"] = nws.ORIGIN + "/gridpoints/LWX/97,71/forecast/hourly"
    with pytest.raises(ParseError, match="disagree"):
        nws.grid(point, 38.90, -77.04)


def test_nws_uses_the_right_fall_back_hour_without_swapping_the_local_day():
    tz = ZoneInfo("America/New_York")
    now = dt.datetime(2026, 11, 1, 6, 30, tzinfo=dt.UTC)
    start = now.replace(minute=0) - dt.timedelta(hours=3)
    rows = []
    for i in range(144):
        at = start + dt.timedelta(hours=i)
        rows.append({"startTime": at.astimezone(tz).isoformat(),
                     "endTime": (at + dt.timedelta(hours=1)).astimezone(tz).isoformat(),
                     "temperature": 32 + i % 8, "temperatureUnit": "F",
                     "shortForecast": "Overcast", "windSpeed": "10 mph"})
    shape = [[-77.05, 38.89], [-77.05, 38.91], [-77.03, 38.91], [-77.05, 38.89]]
    raw = {"geometry": {"type": "Polygon", "coordinates": [shape]},
           "properties": {"updateTime": start.isoformat(), "periods": rows}}
    place = cities.ad_hoc(38.90, -77.04)
    forecast = nws.parse((raw, tz.key), place, now, tz.key)
    assert forecast.estimated
    assert forecast.current.temp_c == 1.7
    assert forecast.current.observed_at == "2026-11-01T01:00:00-05:00"
    assert forecast.current.wind_ms == pytest.approx(4.4704)
    assert forecast.daily[0].date == "2026-11-01"
    assert forecast.daily[0].temp_min_c == 0
    assert forecast.daily[1].temp_min_c == 0
    with pytest.raises(ParseError, match="wrong place"):
        nws.parse((raw, tz.key), cities.ad_hoc(40.0, -77.04), now, tz.key)
    rows[8]["temperatureUnit"] = "unknown"
    with pytest.raises(ParseError, match="unit"):
        nws.parse((raw, tz.key), place, now, tz.key)


def test_eccc_route_requires_the_correct_city_not_a_nearby_foreign_result():
    place = cities.ad_hoc(45.42, -75.70)
    site = eccc.site_for(place)
    assert site[0] == "on-118"
    assert eccc.site_for(cities.ad_hoc(42.31, -83.04)) is None
    payload = {
        "id": site[0],
        "geometry": {"coordinates": [-75.69, 45.40]},
        "properties": {"identifier": site[0], "name": {"en": "Other city"}},
    }
    with pytest.raises(ParseError, match="wrong place"):
        eccc.parse((payload, site), place, dt.datetime(2026, 11, 30, tzinfo=dt.UTC), None)


@pytest.mark.parametrize("name", ["Ottawa", "Ottawa (Kanata - Orléans)"])
def test_eccc_ottawa_labels_require_the_same_site_and_coordinates(name):
    place = cities.ad_hoc(45.40, -75.69)
    site = eccc.site_for(place)
    now = dt.datetime(2026, 12, 12, 11, 14, tzinfo=dt.UTC)
    stamp = "2026-12-12T11:00:00Z"
    temp = {"value": {"en": -5}, "units": {"en": "C"}}
    props = {
        "identifier": "on-118", "name": {"en": name},
        "currentConditions": {"timestamp": {"en": stamp}, "temperature": temp},
        "hourlyForecastGroup": {"hourlyForecasts": [
            {"timestamp": f"2026-12-12T{hour}:00:00Z", "temperature": temp} for hour in range(12, 24)
        ]},
        "forecastGroup": {"timestamp": {"en": stamp}, "forecasts": [
            {"period": {"value": {"en": day}},
             "abbreviatedForecast": {"textSummary": {"en": "Overcast"}}}
            for day in ("Saturday", "Sunday", "Monday", "Tuesday")
        ]},
    }
    payload = {"id": "on-118", "geometry": {"coordinates": [-75.69, 45.40]}, "properties": props}
    forecast = eccc.parse((payload, site), place, now, None)
    assert forecast.current.temp_c == -5
    assert len(forecast.hourly) == 12 and len(forecast.daily) == 4
    for wrong in ({"id": "on-143"}, {"properties": {**props, "identifier": "on-143"}},
                  {"geometry": {"coordinates": [-79.38, 43.65]}},
                  {"geometry": {"coordinates": [float("nan"), 45.40]}},
                  {"geometry": {"coordinates": [-75.69, float("nan")]}}):
        with pytest.raises(ParseError, match="wrong place"):
            eccc.parse(({**payload, **wrong}, site), place, now, None)


def test_eccc_accepts_a_bulletin_published_shortly_before_its_scheduled_time():
    group = {
        "timestamp": {"en": "2026-11-30T16:00:00Z"},
        "forecasts": [
            {"period": {"value": {"en": weekday}},
             "abbreviatedForecast": {"textSummary": {"en": "Overcast"}}}
            for weekday in ("Monday", "Tuesday")
        ],
    }
    tz = ZoneInfo("America/Toronto")
    now = dt.datetime(2026, 11, 30, 15, 48, tzinfo=dt.UTC)
    assert [day.date for day in eccc._days(group, tz, now)] == ["2026-11-30", "2026-12-01"]
    with pytest.raises(ParseError, match="stale ECCC daily issuance"):
        eccc._days(group, tz, now - dt.timedelta(minutes=9))


def test_regional_failure_cannot_hide_the_global_forecast(monkeypatch):
    place = cities.ad_hoc(61.22, -149.90)

    async def reject(client, place):
        raise TimeoutError

    async def global_forecast(client, place):
        return {"timezone": "America/Anchorage",
                "current": {"time": service.local_now("UTC").isoformat(), "temperature_2m": 17}}

    monkeypatch.setattr(nws, "fetch", reject)
    monkeypatch.setattr(openmeteo, "fetch", global_forecast)
    try:
        forecast = asyncio.run(service.get_weather(place, force=True))
        assert forecast.selected == "openmeteo"
        assert forecast.sources["nws"].reason == "нет ответа"
        assert "eccc" not in forecast.sources
    finally:
        service.invalidate(place.slug)
