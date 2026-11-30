"""Deutscher Wetterdienst MOSMIX_L for verified station forecasts."""

from __future__ import annotations

import datetime as dt
import json
import math
from collections import defaultdict
from dataclasses import dataclass
from io import BytesIO
from itertools import pairwise
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from ..cache import TTLCache
from ..config import settings
from ..models import Current, Hour, ParseError, Place
from ..ru_text import wind_dir_from_bearing
from .openmeteo import WMO
from .regional import Forecast, daily_from_hourly, instant, number

ROOT = "https://opendata.dwd.de/weather/local_forecasts/mos/MOSMIX_L/single_stations/"
NS = {"k": "http://www.opengis.net/kml/2.2",
      "d": "https://opendata.dwd.de/weather/lib/pointforecast_dwd_extension_V1_0.xsd"}


@dataclass(frozen=True)
class Station:
    code: str
    label: str
    lat: float
    lon: float
    timezone: str | None
    elevation: int | None = None


# These previously verified stations retain their own timezones for outages.
# The published catalogue supplies routes anywhere else.
STATIONS = tuple(Station(*row) for row in json.loads(
    Path(__file__).with_name("dwd_stations.json").read_text(encoding="utf-8")))
_catalogue: dict[int, list[Station]] = defaultdict(list)
for _code, _label, _lat, _lon, _height in json.loads(
    Path(__file__).with_name("dwd_catalogue.json").read_text(encoding="utf-8")
):
    _catalogue[math.floor(_lat)].append(Station(_code, _label, _lat, _lon, None, _height))

_archives = TTLCache[bytes | None](900, 900, settings.cache_max_entries)
_zones = TTLCache[str](86400, 86400, settings.cache_max_entries)
DISCOVERY_RADIUS = 0.09


def _distance(place: Place, lat: float, lon: float) -> float:
    lon_delta = math.remainder(place.lon - lon, 360)
    return math.hypot(place.lat - lat, lon_delta * math.cos(math.radians(lat)))


def station_for(place: Place) -> Station | None:
    def distance(station: Station) -> float:
        return _distance(place, station.lat, station.lon)

    verified = min(STATIONS, key=distance, default=None)
    if verified is not None and distance(verified) <= 0.15:
        return verified
    bands = range(math.floor(place.lat - DISCOVERY_RADIUS),
                  math.floor(place.lat + DISCOVERY_RADIUS) + 1)
    nearby = (station for band in bands for station in _catalogue.get(band, ()))
    station = min(nearby, key=distance, default=None)
    return station if station is not None and distance(station) <= DISCOVERY_RADIUS else None


def covers(place: Place) -> bool:
    return station_for(place) is not None


def route_timezone(place: Place, grid: dict | None, zone: str | None) -> str | None:
    station = station_for(place)
    if station is None:
        return None
    if station.timezone:
        return zone or station.timezone
    cached = _zones.get_fresh(place.slug)
    if grid is None:
        return cached.value if cached is not None else None
    lat, lon, elevation = (number(grid.get(key)) for key in ("latitude", "longitude", "elevation"))
    if (zone is None or lat is None or lon is None or elevation is None or station.elevation is None
            or abs(lat) > 90 or abs(lon) > 180 or _distance(place, lat, lon) > DISCOVERY_RADIUS
            or abs(elevation - station.elevation) > 150):
        _zones.drop(place.slug)
        return None
    _zones.put(place.slug, zone)
    return zone


def forecast_url(code: str) -> str:
    return f"{ROOT}{code}/kml/MOSMIX_L_LATEST_{code}.kmz"


async def fetch(client, place: Place):
    station = station_for(place)
    if station is None:
        raise ParseError("place outside DWD station coverage")
    code = station.code
    entry = _archives.get_fresh(code)
    if entry is not None:
        return (entry.value, station) if entry.value is not None else None
    data = bytearray()
    url = forecast_url(code)
    async with client.stream("GET", url, follow_redirects=False) as reply:
        if reply.status_code == 404:
            _archives.put(code, None)
            return None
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
    if station != station_for(place):
        raise ParseError("wrong place for DWD route")
    with ZipFile(BytesIO(archive)) as zipped:
        files = zipped.infolist()
        if len(files) != 1 or not files[0].filename.endswith(".kml") or files[0].file_size > 524288:
            raise ParseError("unexpected size or members in DWD single-station archive")
        root = ElementTree.fromstring(zipped.read(files[0]))
    doc = root.find("k:Document", NS)
    marks = doc.findall("k:Placemark", NS)
    if len(marks) != 1 or marks[0].findtext("k:name", namespaces=NS) != station.code:
        raise ParseError("wrong station in DWD single-station archive")
    mark = marks[0]
    xlon, xlat, height = map(float, mark.findtext("k:Point/k:coordinates", namespaces=NS).split(","))
    if not (math.isclose(xlat, station.lat, abs_tol=0.01)
            and math.isclose(xlon, station.lon, abs_tol=0.01)):
        raise ParseError("wrong station coordinates in DWD single-station archive")
    if station.elevation is not None and not math.isclose(height, station.elevation, abs_tol=15):
        raise ParseError("wrong station height in DWD single-station archive")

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

    timezone = preferred_tz or station.timezone
    if timezone is None:
        raise ParseError("unverified timezone for DWD station")
    tz = ZoneInfo(timezone)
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
    days = [day for day in daily_from_hourly(hours, tz, now) if day.temp_max_c is not None]
    dates = [dt.date.fromisoformat(day.date) for day in days]
    one_day = dt.timedelta(days=1)
    for index, (previous, following) in enumerate(pairwise(dates), 1):
        if following - previous != one_day:
            days = days[:index]
            break
    if (len(days) < 4 or dates[0] > now.astimezone(tz).date() + one_day
            or sum(hour.at >= current.observed_epoch and hour.temp_c is not None
                   for hour in hours) < 24):
        raise ParseError("DWD station has no continuous local forecast")
    return Forecast(current, hours, days, tz.key, estimated=True, site_label=station.label)
