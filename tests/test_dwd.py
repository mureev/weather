"""Protect against accepting another station or placing rain in the wrong hour."""

import datetime as dt
from io import BytesIO
from zipfile import ZipFile

import pytest

from app import cities
from app.models import ParseError
from app.sources import dwd


def recording(issued: dt.datetime, station_code: str = "10382", *, incomplete: bool = False):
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
          <k:Point><k:coordinates>13.32,52.57,37</k:coordinates></k:Point>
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
