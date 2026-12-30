"""The public response shapes used by the browser and OpenAPI exporter."""

from __future__ import annotations

from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import Field

from .models import Current, Day, Hour, Place, Status

Source = Literal["yandex", "gismeteo", "openmeteo", "nws", "eccc", "dwd", "metno"]
Region = Literal["EU", "AS", "AF", "AM", "OC"]


class ForecastSource(TypedDict):
    key: Source
    label: str
    available: bool
    supported: NotRequired[bool]
    current_forecast: NotRequired[bool]
    site_label: NotRequired[str]
    reason: NotRequired[str]
    current: NotRequired[Current]
    hourly: list[Hour]
    daily: list[Day]
    nowcast: NotRequired[str]
    provenance: dict[str, int]
    fallback_profile: bool
    dropped_fields: list[str]
    warnings: list[str]


class ForecastHealth(TypedDict):
    status: Status
    warnings: list[str]
    divergence_c: dict[str, float]
    age_s: int


class Forecast(TypedDict):
    place: Place
    fetched_at: str
    selected: Source
    sources: dict[Source, ForecastSource]
    health: ForecastHealth
    night: bool
    sunlight: NotRequired[list[tuple[int, str | None]]]


class DayDetail(TypedDict):
    day: Day


class City(TypedDict):
    slug: str
    name: str
    name_en: str | None


class SearchCity(City):
    lat: float
    lon: float
    subtitle: str | None
    subtitle_en: str | None
    registered: NotRequired[bool]


class Cities(TypedDict):
    default: str
    cities: Annotated[list[City], Field(description="Complete configured registry, never truncated.")]
    capitals: Annotated[list[SearchCity], Field(
        max_length=61,
        description="All eight featured cities by default, or the complete selected region.",
    )]


SEARCH_LIMIT = 8


class SearchResults(TypedDict):
    results: Annotated[list[SearchCity], Field(max_length=SEARCH_LIMIT)]
    truncated: NotRequired[Annotated[bool, Field(description=(
        "On success, more unique candidates were available than returned. "
        "Suggestions can be local only or include up to 20 candidates per available language. "
        "False does not guarantee all worldwide matches. Absent on errors."
    ))]]


class SearchQuota(SearchResults):
    detail: str


class QueryError(TypedDict):
    detail: str


BROWSER_PATHS = frozenset({"/api/weather", "/api/day", "/api/cities", "/api/search"})
