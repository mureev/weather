"""Protect against accepting another station or placing rain in the wrong hour."""

import asyncio
import datetime as dt
from io import BytesIO
from zipfile import ZipFile

import pytest

from app import cities, service
from app.models import ParseError, Status
from app.sources import dwd, metno, openmeteo


def recording(issued: dt.datetime, station_code: str = "10382", *,
              coordinates: str = "13.32,52.57,37", incomplete: bool = False,
              missing_temperature: int | None = None):
    count = 144
    stamps = "".join(
        f"<d:TimeStep>{(issued + dt.timedelta(hours=i + 1)).isoformat()}</d:TimeStep>"
        for i in range(count))
    temps = ["275.15"] + ["276.15"] * (count - 1 - incomplete)
    if missing_temperature is not None:
        temps[missing_temperature] = "-"
    temperatures = " ".join(temps)
    rain = " ".join(["0.0", "2.0"] + ["0.0"] * (count - 2))
    xml = f"""<k:kml xmlns:k="{dwd.NS['k']}" xmlns:d="{dwd.NS['d']}">
      <k:Document>
        <k:ExtendedData><d:ProductDefinition>
          <d:Issuer>Deutscher Wetterdienst</d:Issuer><d:ProductID>MOSMIX</d:ProductID>
          <d:IssueTime>{issued.isoformat()}</d:IssueTime>
          <d:ForecastTimeSteps>{stamps}</d:ForecastTimeSteps>
        </d:ProductDefinition></k:ExtendedData>
        <k:Placemark><k:name>{station_code}</k:name>
          <k:Point><k:coordinates>{coordinates}</k:coordinates></k:Point>
          <k:ExtendedData>
            <d:Forecast d:elementName="TTT"><d:value>{temperatures}</d:value></d:Forecast>
            <d:Forecast d:elementName="RR1c"><d:value>{rain}</d:value></d:Forecast>
          </k:ExtendedData>
        </k:Placemark>
      </k:Document>
    </k:kml>"""
    result = BytesIO()
    with ZipFile(result, "w") as archive:
        archive.writestr("forecast.kml", xml)
    return result.getvalue()


def test_dwd_decodes_kelvin_and_uses_precipitation_for_the_hour_that_ends_at_its_stamp():
    place = cities.ad_hoc(52.52, 13.41)
    issued = dt.datetime(2026, 11, 30, 9, tzinfo=dt.UTC)
    now = issued + dt.timedelta(hours=1, minutes=20)
    forecast = dwd.parse((recording(issued), dwd.station_for(place)), place, now, None)
    assert forecast.estimated and forecast.site_label == "Berlin-Tegel"
    assert forecast.current.temp_c == 2
    assert forecast.hourly[0].time == "2026-11-30T11:00:00+01:00"
    assert forecast.hourly[0].precip_mm == 2
    assert forecast.hourly[1].precip_mm == 0
    assert forecast.hourly[-1].precip_mm is None


def test_dwd_rejects_a_different_station_and_a_shifted_forecast_column():
    place = cities.ad_hoc(52.52, 13.41)
    issued = dt.datetime(2026, 11, 30, 9, tzinfo=dt.UTC)
    now = issued + dt.timedelta(hours=2)
    with pytest.raises(ParseError, match="wrong station"):
        dwd.parse((recording(issued, "10147"), dwd.station_for(place)), place, now, None)
    with pytest.raises(ParseError, match="does not line up"):
        dwd.parse((recording(issued, incomplete=True), dwd.station_for(place)), place, now, None)


def test_dwd_uses_the_station_timezone_when_the_global_feed_cannot_resolve_it():
    place = cities.ad_hoc(27.72, 85.32)
    issued = dt.datetime(2026, 11, 30, 17, tzinfo=dt.UTC)
    now = issued + dt.timedelta(hours=1, minutes=25)
    archive = recording(issued, "44454", coordinates="85.37,27.70,1337")
    forecast = dwd.parse((archive, dwd.station_for(place)), place, now, None)
    assert forecast.timezone == "Asia/Kathmandu"
    assert forecast.current.observed_at == "2026-11-30T23:45:00+05:45"
    assert forecast.daily[0].date == "2026-12-01"


def test_dwd_never_routes_an_archive_beyond_the_verified_station_radius():
    assert dwd.station_for(cities.ad_hoc(-1.29, 36.82)).code == "63740"
    assert dwd.station_for(cities.ad_hoc(-1.29, 36.72)) is None


@pytest.mark.parametrize(("lat", "lon", "code", "zone"), [
    (14.69, -17.44, "61641", "Africa/Dakar"),
    (-15.78, -47.93, "83377", "America/Sao_Paulo"),
    (35.69, 139.69, "47687", "Asia/Tokyo"),
    (52.52, 13.41, "10382", "Europe/Berlin"),
    (-41.29, 174.78, "93436", "Pacific/Auckland"),
])
def test_dwd_routes_verified_directory_cities(lat, lon, code, zone):
    station = dwd.station_for(cities.ad_hoc(lat, lon))
    assert (station.code, station.timezone) == (code, zone)


@pytest.mark.parametrize("outage", [None, [None], "invalid"])
def test_dwd_discovers_sydney_and_keeps_its_zone_during_a_global_source_outage(monkeypatch, outage):
    place = cities.ad_hoc(-33.87, 151.21)
    station = dwd.station_for(place)
    assert station.code == "94768" and station.timezone is None
    issued = dt.datetime.now(dt.UTC).replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=3)
    archive = recording(issued, station.code, coordinates="151.22,-33.87,39")
    grid = {"latitude": -33.87, "longitude": 151.21, "elevation": 39,
            "timezone": "Australia/Sydney", "current": {"temperature_2m": 24}}

    async def global_forecast(*_):
        return grid or outage

    async def station_forecast(*_):
        return archive, station

    async def no_met_forecast(*_):
        return None

    monkeypatch.setattr(openmeteo, "fetch", global_forecast)
    monkeypatch.setattr(dwd, "fetch", station_forecast)
    monkeypatch.setattr(metno, "fetch", no_met_forecast)
    try:
        response = asyncio.run(service.get_weather(place, force=True))
        assert response.sources["dwd"].available
        assert response.sources["dwd"].site_label == station.label
        grid.clear()
        response = asyncio.run(service.get_weather(cities.ad_hoc(-33.87, 151.21), force=True))
        assert response.sources["dwd"].available
        assert response.selected == "dwd"
        assert response.health.status is Status.DEGRADED
        assert response.place.tz == "Australia/Sydney"
    finally:
        dwd._zones.drop(place.slug)
        service.invalidate(place.slug)


def test_dwd_requires_a_matching_grid_for_a_new_station():
    place = cities.ad_hoc(34.69, 135.50)
    grid = {"latitude": 34.69, "longitude": 135.50, "elevation": 230}
    assert dwd.route_timezone(place, grid, "Asia/Tokyo") is None
    grid["elevation"] = 23
    grid["longitude"] = 135.80
    assert dwd.route_timezone(place, grid, "Asia/Tokyo") is None


def test_dwd_does_not_offer_a_forecast_that_skips_tomorrow():
    place = cities.ad_hoc(11.56, 43.11)
    issued = dt.datetime(2026, 11, 30, 15, tzinfo=dt.UTC)
    now = issued + dt.timedelta(hours=1, minutes=45)
    archive = recording(issued, "63125", coordinates="43.15,11.55,15", missing_temperature=6)
    with pytest.raises(ParseError, match="no continuous local forecast"):
        dwd.parse((archive, dwd.station_for(place)), place, now, "Africa/Djibouti")
