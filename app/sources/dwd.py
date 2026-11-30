"""Deutscher Wetterdienst MOSMIX_L for verified German station forecasts."""

from __future__ import annotations

import datetime as dt
import math
from io import BytesIO
from itertools import pairwise
from xml.etree import ElementTree
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from ..cache import TTLCache
from ..models import Current, Hour, ParseError, Place
from ..ru_text import wind_dir_from_bearing
from .openmeteo import WMO
from .regional import Forecast, daily_from_hourly, instant, number

ROOT = "https://opendata.dwd.de/weather/local_forecasts/mos/MOSMIX_L/single_stations/"
NS = {"k": "http://www.opengis.net/kml/2.2",
      "d": "https://opendata.dwd.de/weather/lib/pointforecast_dwd_extension_V1_0.xsd"}
# Each city uses a known station from the MOSMIX catalogue. The current
# reading is a model prediction at that station, so the UI names the station.
STATIONS = (
    ("10382", "Berlin-Tegel", 52.57, 13.32),
    ("10147", "Hamburg-Fuhlsbüttel", 53.63, 10.00),
    ("10637", "Frankfurt am Main", 50.05, 8.60),
    ("10738", "Stuttgart-Echterdingen", 48.68, 9.22),
    ("10865", "München Stadt", 48.17, 11.53),
    ("10400", "Düsseldorf", 51.30, 6.77),
    ("10469", "Leipzig-Schkeuditz", 51.42, 12.23),
)
_archives = TTLCache[bytes](900, 900, len(STATIONS))


def station_for(place: Place):
    return next((station for station in STATIONS
                 if math.hypot(place.lat - station[2], (place.lon - station[3])
                               * math.cos(math.radians(station[2]))) <= 0.15), None)


def covers(place: Place) -> bool:
    return station_for(place) is not None


async def fetch(client, place: Place):
    station = station_for(place)
    code = station[0]
    entry = _archives.get_fresh(code)
    if entry is not None:
        return entry.value, station
    data = bytearray()
    url = f"{ROOT}{code}/kml/MOSMIX_L_LATEST_{code}.kmz"
    async with client.stream("GET", url, follow_redirects=False) as reply:
        reply.raise_for_status()
        async for chunk in reply.aiter_bytes():
            data.extend(chunk)
            if len(data) > 65536:
                raise ParseError("DWD single-station archive exceeds its size limit")
    archive = bytes(data)
    _archives.put(code, archive)
    return archive, station


def _condition(weather: float | None, cloud: float | None):
    # The significant-weather code and cloud cover are independent columns.
    # Codes 0–3 have no significant weather, so use the explicit cloud cover.
    if weather in (0, 1, 2, 3) and cloud is not None and 0 <= cloud <= 100:
        return WMO[0 if cloud < 15 else 2 if cloud < 85 else 3]
    if weather in (68, 69, 83, 84):
        return "Мокрый снег", "sleet"
    return WMO.get(weather, (None, None)) if weather is not None else (None, None)


def parse(raw, place: Place, now: dt.datetime, preferred_tz: str | None) -> Forecast:
    archive, station = raw
    code, label, lat, lon = station
    if station != station_for(place):
        raise ParseError("wrong place for DWD route")
    with ZipFile(BytesIO(archive)) as zipped:
        files = zipped.infolist()
        if len(files) != 1 or not files[0].filename.endswith(".kml") or files[0].file_size > 524288:
            raise ParseError("unexpected size or members in DWD single-station archive")
        root = ElementTree.fromstring(zipped.read(files[0]))
    doc = root.find("k:Document", NS)
    marks = doc.findall("k:Placemark", NS)
    if len(marks) != 1 or marks[0].findtext("k:name", namespaces=NS) != code:
        raise ParseError("wrong station in DWD single-station archive")
    mark = marks[0]
    xlon, xlat, _ = map(float, mark.findtext("k:Point/k:coordinates", namespaces=NS).split(","))
    if not (math.isclose(xlat, lat, abs_tol=0.01) and math.isclose(xlon, lon, abs_tol=0.01)):
        raise ParseError("wrong station coordinates in DWD single-station archive")

    product = doc.find("k:ExtendedData/d:ProductDefinition", NS)
    if (product.findtext("d:Issuer", namespaces=NS) != "Deutscher Wetterdienst"
            or product.findtext("d:ProductID", namespaces=NS) != "MOSMIX"):
        raise ParseError("wrong DWD forecast product")
    issued = instant(product.findtext("d:IssueTime", namespaces=NS))
    if not dt.timedelta(0) <= now - issued <= dt.timedelta(hours=12):
        raise ParseError("stale DWD MOSMIX issuance")

    utc = [instant(el.text).astimezone(dt.UTC)
           for el in product.findall("d:ForecastTimeSteps/d:TimeStep", NS)]
    if (len(utc) < 120 or any((b - a).total_seconds() != 3600 for a, b in pairwise(utc))
            or utc[0] - issued != dt.timedelta(hours=1)):
        raise ParseError("DWD hourly series is discontinuous")

    wanted = {"TTT", "FF", "DD", "ww", "N", "RR1c", "R101"}
    values = {}
    for field in mark.findall("k:ExtendedData/d:Forecast", NS):
        name = field.get(f"{{{NS['d']}}}elementName")
        if name not in wanted:
            continue
        items = field.findtext("d:value", namespaces=NS).split()
        if name in values or len(items) != len(utc):
            raise ParseError(f"DWD field {name} does not line up with the forecast times")
        values[name] = [number(float(item)) if item != "-" else None for item in items]
    if "TTT" not in values:
        raise ParseError("DWD MOSMIX has no temperatures")

    def get(name, i):
        return values[name][i] if name in values and i < len(utc) else None

    tz = ZoneInfo(preferred_tz or "Europe/Berlin")
    hours, current = [], None
    for i, stamp in enumerate(utc):
        local = stamp.astimezone(tz)
        kelvin = get("TTT", i)
        desc, icon = _condition(get("ww", i), get("N", i))
        hour = Hour(time=local.isoformat(), at=int(stamp.timestamp()),
                    temp_c=round(kelvin - 273.15, 1) if kelvin is not None else None,
                    wind_ms=get("FF", i), wind_dir=wind_dir_from_bearing(get("DD", i)),
                    condition=desc, icon=icon,
                    # The publisher timestamps rain at the END of the hour.
                    precip_mm=get("RR1c", i + 1), precip_prob=get("R101", i + 1))
        hours.append(hour)
        if stamp <= now < stamp + dt.timedelta(hours=1):
            current = Current(temp_c=hour.temp_c, icon=icon, condition=desc,
                              wind_ms=hour.wind_ms, wind_dir=hour.wind_dir,
                              observed_at=hour.time, observed_epoch=hour.at)
    if current is None or current.temp_c is None:
        raise ParseError("DWD MOSMIX has no temperature for the current hour")
    return Forecast(current, hours, daily_from_hourly(hours, tz, now),
                    tz.key, estimated=True, site_label=label)
