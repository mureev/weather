"""Protect against accepting another station or placing rain in the wrong hour."""

import datetime as dt
from io import BytesIO
from zipfile import ZipFile

import pytest

from app import cities
from app.models import ParseError
from app.sources import dwd


def recording(issued: dt.datetime, station_code: str = "10382", *,
              coordinates: str = "13.32,52.57,37", incomplete: bool = False):
    count = 144
    stamps = "".join(
        f"<d:TimeStep>{(issued + dt.timedelta(hours=i + 1)).isoformat()}</d:TimeStep>"
        for i in range(count))
    temperatures = " ".join(["275.15"] + ["276.15"] * (count - 1 - incomplete))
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
