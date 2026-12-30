"""End-to-end through the API, with the upstreams stubbed.

No network is required or wanted here: the container this was built in has no
outbound route to Yandex, and a test suite that needs one is a test suite that
fails on a train.
"""


import dataclasses
import datetime as dt
import gzip
import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import get_args

import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from app import routing, service, sun
from app.contract import Forecast, QueryError, SearchQuota, SearchResults, Source
from app.main import app
from app.sources import gismeteo, openmeteo, yandex_html
from tests.test_extract import HTML, NOW_C, _page_clock

# The stub agrees with the fixture rather than with a number typed in July.
# `NOW_C` is read straight out of the recorded page; the 0.6 is the *gap*,
# which is what the divergence assertions are actually about.
OM_NOW = round(NOW_C - 0.6, 1)
RECORDED = _page_clock(HTML).date()
STAMP = _page_clock(HTML).strftime("%Y-%m-%dT%H:%M")

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def client_(request, monkeypatch):
    fix = request.path.parent / "fixtures"
    raw = (fix / "current.html").read_text(encoding="utf-8", errors="replace")
    day_page = (fix / "ya-day5.html").read_text(encoding="utf-8", errors="replace")

    # One clock for the app and the stubs, pinned to the day the fixtures
    # describe -- as `tests/mock_server.py` does through YW_TODAY. Unpinned,
    # `date.today()` here was the runner's date (UTC on GitHub) while the app
    # asks Moscow's, so the day tests failed every night from 21:00 to 24:00
    # UTC; and about six months after a recording, year inference reorders
    # the ten days and the byte budget moves with the calendar (Feb 2027).
    instant = dt.datetime.fromisoformat(STAMP).replace(tzinfo=sun.zone("Europe/Moscow"))

    def pinned_now(tz: str) -> dt.datetime:
        return instant.astimezone(sun.zone(tz))

    monkeypatch.setattr(sun, "local_now", pinned_now)
    monkeypatch.setattr(service, "local_now", pinned_now)

    async def fake_fetch(_client, url):
        m = re.search(r"/day-(\d+)", url)
        if not m:
            return raw
        # The recorded page describes one day, read off its own stamps. The
        # parser rejects a page about a different day than the one requested
        # -- correctly -- so the stub restamps it, otherwise every test here
        # would exercise that rejection instead of the feature.
        page_day = re.search(r'dateTime="(\d{4}-\d\d-\d\d)T', day_page).group(1)
        want = service.local_now("Europe/Moscow").date() + dt.timedelta(days=int(m.group(1)))
        # The recorded day belongs to Yoshkar-Ola. Model a successful response for this request.
        page = re.sub(r'(<link rel="canonical" href=")[^"]+', lambda match: match[1] + url, day_page)
        return page.replace(f"{page_day}T", f"{want.isoformat()}T")

    async def fake_om(_client, _place):
        # Close enough to agree with the fixture's +16°, so the referee stays
        # quiet and we are testing the happy path rather than the alarm.
        return {
            "utc_offset_seconds": 10800,
            "current": {"time": STAMP, "temperature_2m": OM_NOW,
                        "apparent_temperature": 15.0, "relative_humidity_2m": 88,
                        "surface_pressure": 993.0, "wind_speed_10m": 1.2,
                        "wind_direction_10m": 270, "weather_code": 0},
            "hourly": {"time": [STAMP], "temperature_2m": [OM_NOW],
                       "weather_code": [0], "precipitation": [0.0],
                       "precipitation_probability": [0]},
            "daily": {"time": [RECORDED.isoformat()], "temperature_2m_max": [NOW_C + 8],
                      "temperature_2m_min": [NOW_C - 2], "weather_code": [61],
                      "precipitation_probability_max": [40]},
        }

    async def no_gismeteo(_client, _url, **_kw):
        # **_kw so the stub keeps matching `fetch_html` as it grows keywords.
        # It silently stopped matching once already, and the failure was
        # invisible: the route search swallowed the TypeError as a fetch error
        # and the test still passed, for the wrong reason.
        raise RuntimeError("stubbed out")

    monkeypatch.setattr(yandex_html, "fetch_html", fake_fetch)
    monkeypatch.setattr(gismeteo, "fetch_html", no_gismeteo)
    monkeypatch.setattr(openmeteo, "fetch", fake_om)
    service.invalidate()
    return TestClient(app)


def with_debug_token(monkeypatch, token: str = "s3cret-for-tests") -> dict[str, str]:
    """Configure a debug token for one test and return the header that carries
    it. Settings are a frozen dataclass read at import, so the instance
    `app.main` holds is swapped for a copy rather than edited."""
    from app import main

    monkeypatch.setattr(main, "settings",
                        dataclasses.replace(main.settings, debug_token=token))
    return {"X-Debug-Token": token}


def _validate_response(response, spec, schema):
    from jsonschema import Draft202012Validator
    from referencing import Registry

    for name, header in spec.get("headers", {}).items():
        if header.get("required"):
            raw = response.headers.get(name, "")
            assert re.fullmatch(r"[0-9]+", raw), name
            assert int(raw) == header["example"]
            Draft202012Validator(header["schema"], registry=Registry()).validate(int(raw))
    if "content" not in spec:
        assert response.content == b""
        assert "content-type" not in response.headers
        return
    assert response.headers["content-type"].split(";")[0] == "application/json"
    media = spec["content"]["application/json"]
    # Resolve component references in the pinned document. Never request a
    # remote schema or coerce the wire value through the service's own model.
    validator = Draft202012Validator({**media["schema"], "components": schema["components"]},
                                       registry=Registry())
    validator.validate(media["example"])
    validator.validate(response.json())


SCHEMA = json.loads((ROOT / "contracts/weather.openapi.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("path,status", [
    (path, int(code)) for path, item in SCHEMA["paths"].items() for code in item["get"]["responses"]
])
def test_browser_response_matches_openapi_example(client_, monkeypatch, path, status):
    from app.sources import geocode

    spec = SCHEMA["paths"][path]["get"]["responses"][str(status)]
    params = spec["x-example-query"]

    async def unavailable(*args, **kwargs):
        raise RuntimeError("unavailable")

    async def no_observations(*args, **kwargs):
        return None

    async def no_search(*args, **kwargs):
        if status == 503:
            raise geocode.Unavailable()
        return None

    if path == "/api/weather" and status == 429:
        monkeypatch.setattr(service, "cold", service.Budget(0, burst=0))
    if path == "/api/weather" and status == 503:
        monkeypatch.setattr(yandex_html, "fetch_html", unavailable)
        monkeypatch.setattr(openmeteo, "fetch", no_observations)
    if path == "/api/day":
        instant = dt.datetime(2026, 11, 15, 12, tzinfo=dt.UTC)
        monkeypatch.setattr(service, "local_now", lambda tz: instant.astimezone(sun.zone(tz)))
    if path == "/api/day" and status == 503:
        monkeypatch.setattr(service.yandex_day, "load", unavailable)
    if path == "/api/search" and status in (429, 503):
        monkeypatch.setattr(geocode, "search", no_search)
    response = client_.get("/weather" + path, params=params)
    assert response.status_code == status
    _validate_response(response, spec, SCHEMA)
    if status == 204:
        return
    body = response.json()
    example = spec["content"]["application/json"]["example"]
    if path == "/api/weather" and status in (200, 429, 503):
        assert body["health"]["status"] == example["health"]["status"]
        assert "current" not in body["sources"]["gismeteo"]
        for key in ("lat", "lon"):
            assert body["place"][key] == example["place"][key]
    elif path == "/api/day" and status == 200:
        assert body["day"]["date"] == example["day"]["date"]
    elif path == "/api/cities" and status == 200:
        assert body["default"] == example["default"]
    elif path == "/api/search" and status == 200:
        assert body["results"][0]["name_en"] == example["results"][0]["name_en"]
    else:
        assert body == example


def test_contract_cannot_fetch_external_references(monkeypatch):
    from httpx2 import Response
    from referencing.exceptions import Unresolvable

    def unexpected(*args, **kwargs):
        pytest.fail("contract validation attempted a network request")

    monkeypatch.setattr(urllib.request, "urlopen", unexpected)
    media = {"schema": {"$ref": "https://example.invalid/schema"}, "example": {}}
    with pytest.raises(Unresolvable):
        _validate_response(Response(200, json={}), {"content": {"application/json": media}}, SCHEMA)


def test_contract_rejects_bad_wire_types_missing_keys_and_missing_headers():
    from httpx2 import Response
    from jsonschema import ValidationError

    spec = SCHEMA["paths"]["/api/weather"]["get"]["responses"]["429"]
    body = spec["content"]["application/json"]["example"]
    with pytest.raises(AssertionError, match="Retry-After"):
        _validate_response(Response(429, json=body), spec, SCHEMA)
    for invalid in ({**body, "place": {**body["place"], "lat": "42"}},
                    {k: v for k, v in body.items() if k != "health"},
                    {**body, "sources": {"gismeteo": {**body["sources"]["gismeteo"], "current": None}}}):
        with pytest.raises(ValidationError):
            _validate_response(Response(429, headers={"Retry-After": "60"}, json=invalid), spec, SCHEMA)


class TestRequestErrors:
    def test_browser_contract_describes_query_errors_and_retry_headers(self):
        from tools.export_openapi import browser_schema

        schema = browser_schema()
        assert {"HTTPValidationError", "ValidationError"}.isdisjoint(schema["components"]["schemas"])
        endpoints = {
            "cities": {200, 400},
            "day": {200, 204, 400, 404, 503},
            "weather": {200, 400, 404, 429, 503},
            "search": {200, 400, 429, 503},
        }
        for name, statuses in endpoints.items():
            responses = schema["paths"]["/api/" + name]["get"]["responses"]
            assert set(responses) == {str(status) for status in statuses}
            for status in statuses - {200, 204}:
                response = responses[str(status)]
                model = "QueryError"
                if status in {429, 503}:
                    header = response["headers"]["Retry-After"]
                    assert header["required"] and header["schema"]["type"] == "integer"
                    if name == "weather":
                        model = "Forecast"
                    elif name == "search":
                        model = "SearchQuota" if status == 429 else "SearchResults"
                ref = response["content"]["application/json"]["schema"]["$ref"]
                assert ref == "#/components/schemas/" + model
                assert model in schema["components"]["schemas"]


    @pytest.mark.parametrize("route", [
        "api/weather?lat=private-input&lon=2",
        "api/weather?force=private-input",
        "api/day",
        "api/day?date=private-input",
        "api/cities?region=private-input",
        "api/search?q=" + "private-input" * 6,
        "credits/openmeteo?exact=private-input",
    ])
    def test_bad_queries_do_not_echo_input(self, client_, route):
        response = client_.get("/weather/" + route)
        assert response.status_code == 400
        TypeAdapter(QueryError).validate_python(response.json())
        assert isinstance(response.json()["detail"], str)
        assert "private-input" not in response.text

    @pytest.mark.parametrize("route", ["weather", "day"])
    def test_unknown_city_keeps_its_name_private(self, client_, route):
        response = client_.get(f"/weather/api/{route}?city=private-input&date={RECORDED}")
        assert response.status_code == 404
        assert response.json() == {"detail": "unknown city"}

    @pytest.mark.parametrize("status", [429, 503])
    def test_search_failure_has_a_retry_delay(self, client_, monkeypatch, status):
        from app.sources import geocode

        async def unavailable(*args, **kwargs):
            if status == 429:
                return None
            raise geocode.Unavailable()

        monkeypatch.setattr(geocode, "search", unavailable)
        response = client_.get("/weather/api/search?q=London")
        assert response.status_code == status
        assert response.headers["Retry-After"] == "60"
        TypeAdapter(SearchQuota if status == 429 else SearchResults).validate_python(response.json())
        assert response.json()["results"] == []
        assert "truncated" not in response.json()


class TestWeatherEndpoint:
    def test_forecast_with_a_failed_source_matches_the_browser_contract(self, client_):
        from tools.export_openapi import browser_schema

        payload = client_.get("/weather/api/weather").json()
        assert payload["sources"]["gismeteo"]["available"] is False
        assert "current" not in payload["sources"]["gismeteo"]
        validated = TypeAdapter(Forecast).validate_python(payload)
        assert validated["sources"]["yandex"]["hourly"][0].at is not None
        routes = browser_schema()["paths"]
        assert set(routes) == {"/api/weather", "/api/day", "/api/cities", "/api/search"}
        forecast = routes["/api/weather"]["get"]["responses"]
        # All three outcomes share the same wire format but their examples
        # describe different availability and must not be identical.
        for code, status in (("200", "degraded"), ("429", "down"), ("503", "down")):
            content = forecast[code]["content"]
            assert set(content) == {"application/json"}
            media = content["application/json"]
            assert media["schema"] == {"$ref": "#/components/schemas/Forecast"}
            assert media["example"]["health"]["status"] == status

    def test_default_city(self, client_):
        r = client_.get("/weather/api/weather")
        assert r.status_code == 200
        d = r.json()
        assert d["place"]["name"] == "Йошкар-Ола"
        ya = d["sources"]["yandex"]
        assert ya["current"]["temp_c"] == NOW_C
        assert len(ya["daily"]) == 10
        assert len(ya["hourly"]) == 24

    def test_city_choice_trace_logs_only_a_valid_attempt_and_its_outcome(self, client_, caplog):
        with caplog.at_level("INFO", logger="yw"):
            assert client_.get("/weather/api/weather").status_code == 200
            assert client_.get("/weather/api/weather", headers={
                "X-Weather-Choice": "arbitrary-input"}).status_code == 200
            assert client_.get("/weather/api/weather?city=missing-choice", headers={
                "X-Weather-Choice": "6abca652ba09"}).status_code == 404
        trace = [r.message for r in caplog.records if r.message.startswith("weather_choice ")]
        assert len(trace) == 2
        assert trace[0] == "weather_choice id=6abca652ba09 received"
        assert trace[1].startswith("weather_choice id=6abca652ba09 status=404 health=- duration_ms=")

    def test_every_source_ships_in_one_payload(self, client_):
        """Switching sources must not cost a request -- and, more to the point,
        the three readings have to be from the same moment or comparing them
        means nothing."""
        d = client_.get("/weather/api/weather").json()
        assert set(d["sources"]) == {"yandex", "gismeteo", "openmeteo"}
        assert d["sources"]["yandex"]["available"] is True
        assert d["sources"]["openmeteo"]["available"] is True

    def test_yandex_is_selected_by_default(self, client_):
        assert client_.get("/weather/api/weather").json()["selected"] == "yandex"

    def test_unavailable_source_says_why(self, client_):
        gm = client_.get("/weather/api/weather").json()["sources"]["gismeteo"]
        assert gm["available"] is False
        assert gm["reason"]
        # `.get`, not `[...]`: empty fields are pruned from the wire format, so
        # "no current reading" is now an absent key rather than a null one.
        # Both are the same answer -- in JavaScript `undefined != null` is
        # false, which is the comparison every reader in app.js makes.
        assert gm.get("current") is None

    def test_provenance_is_reported_per_source(self, client_):
        d = client_.get("/weather/api/weather").json()
        assert d["sources"]["yandex"]["provenance"]["temp_c"] == 1
        assert d["sources"]["yandex"]["fallback_profile"] is False

    def test_divergence_is_recorded_but_decides_nothing(self, client_):
        """The two disagree by 0.6°. Both are served, both are
        selectable, and the delta is on the record for whoever is debugging."""
        d = client_.get("/weather/api/weather").json()
        assert d["health"]["divergence_c"]["yandex/openmeteo"] == pytest.approx(0.6)
        assert d["selected"] == "yandex"

    def test_lat_lon_addressing(self, client_):
        r = client_.get("/weather/api/weather?lat=56.63&lon=47.9")
        assert r.status_code == 200
        assert r.json()["sources"]["yandex"]["current"]["temp_c"] == NOW_C

    def test_a_gps_fix_gets_its_own_time_zone(self, client_, monkeypatch):
        """Every ad-hoc place used to be "Europe/Moscow": the client's «сейчас»
        and «сегодня» follow `place.tz`, so Novosibirsk was four hours out."""
        async def om(_c, _place):
            return {"timezone": "Asia/Novosibirsk", "utc_offset_seconds": 25200,
                    "current": {"time": service.local_now("Asia/Novosibirsk").strftime("%Y-%m-%dT%H:%M"), "temperature_2m": 9.0}}

        monkeypatch.setattr(openmeteo, "fetch", om)
        d = client_.get("/weather/api/weather?lat=55.03&lon=82.92").json()
        assert d["place"]["tz"] == "Asia/Novosibirsk"

    def test_a_named_global_city_uses_only_its_connected_source(self, client_, monkeypatch):
        from app import service

        async def unexpected(*_a, **_kw):
            pytest.fail("an unconfigured source was asked for a global city")

        async def forecast(*_a, **_kw):
            return {"timezone": "Asia/Thimphu", "utc_offset_seconds": 21600,
                    "current": {"time": service.local_now("Asia/Thimphu").strftime("%Y-%m-%dT%H:%M"), "temperature_2m": 13.0}}

        monkeypatch.setattr(openmeteo, "fetch", forecast)
        monkeypatch.setattr(service, "_yandex", unexpected)
        monkeypatch.setattr(service, "fetch_gismeteo", unexpected)
        response = client_.get("/weather/api/weather?lat=27.47&lon=89.64&exact=true")
        assert response.status_code == 200
        forecast = response.json()
        assert forecast["selected"] == "openmeteo"
        assert forecast["health"]["status"] == "ok"
        assert forecast["sources"]["yandex"]["supported"] is False
        assert forecast["sources"]["gismeteo"]["supported"] is False

    def test_open_meteo_is_asked_to_resolve_the_zone(self):
        import asyncio

        from app import cities
        seen: dict = {}

        class Recorder:
            async def get(self, _url, params=None, timeout=None):
                seen.update(params)
                raise RuntimeError("offline")

        asyncio.run(openmeteo.fetch(Recorder(), cities.ad_hoc(55.03, 82.92)))
        assert seen["timezone"] == "auto"

    @pytest.mark.parametrize("route", ["api/weather", "api/day", "credits/openmeteo"])
    @pytest.mark.parametrize("key, value", [("lat", "0"), ("lon", "0"), ("lat", "51.5"), ("lon", "-0.12")])
    @pytest.mark.parametrize("city", [None, "kazan"])
    def test_incomplete_coordinates_never_fall_back_to_a_city(self, client_, monkeypatch, route, key, value, city):
        from app import main

        async def unexpected(*args, **kwargs):
            pytest.fail("a partial coordinate reached the forecast service")

        monkeypatch.setattr(main, "get_weather", unexpected)
        monkeypatch.setattr(main, "get_day", unexpected)
        params = {key: value}
        if city:
            params["city"] = city
        if route == "api/day":
            params["date"] = RECORDED.isoformat()
        response = client_.get(f"/weather/{route}", params=params)
        assert response.status_code == 400
        assert response.json()["detail"] == "Both coordinates are required"

    def test_complete_coordinates_still_take_priority_over_city(self, client_, monkeypatch):
        from app import main

        places = []

        async def record_day(place, date):
            places.append(place.slug)

        monkeypatch.setattr(main, "get_day", record_day)
        params = {"city": "kazan", "lat": 55.76, "lon": 37.62}
        response = client_.get("/weather/api/weather", params=params)
        assert response.status_code == 200
        assert response.json()["place"]["slug"] == "moscow"
        day = client_.get("/weather/api/day", params={**params, "date": RECORDED.isoformat()})
        assert day.status_code == 204
        assert places == ["moscow"]
        credits = client_.get("/weather/credits/openmeteo", params=params)
        assert credits.status_code == 200
        assert credits.headers["cache-control"] == "no-store"
        assert credits.text == client_.get("/weather/credits/openmeteo?city=moscow").text
        assert credits.text != client_.get("/weather/credits/openmeteo").text

    def test_coordinates_out_of_range_are_refused(self, client_):
        assert client_.get("/weather/api/weather?lat=999&lon=0").status_code == 400

    def test_unknown_city_is_a_404_not_a_silent_default(self, client_):
        assert client_.get("/weather/api/weather?city=atlantis").status_code == 404

    def test_gps_near_a_registry_city_uses_the_registry_entry(self, client_):
        """A fix near Yoshkar-Ola should use the registry entry, which has a
        verified slug -- a more reliable way to ask than raw coordinates."""
        d = client_.get("/weather/api/weather?lat=56.64&lon=47.90").json()
        assert d["place"]["slug"] == "yoshkar-ola"
        assert d["place"]["ad_hoc"] is False

    def test_named_search_keeps_its_coordinates_near_a_registry_city(self, client_):
        r = client_.get("/weather/api/weather?lat=56.64&lon=47.90&exact=true")
        place = r.json()["place"]
        assert place["ad_hoc"] is True
        assert (place["lat"], place["lon"]) == (56.64, 47.90)


class TestForceTakesTheToken:
    """`force=1` skips the cache, and the cache is what holds this app to one
    fetch per source per city per ten minutes, however many people are asking.
    Honoured for anyone, it let any stranger spend the server's upstream
    requests -- from the server's address, which is the one thing Gismeteo has
    already shown it will block (DECISIONS.md §7) -- as fast as they could send
    them.

    So it takes the debug token now. Without it the request is still answered,
    from the cache, exactly as if `force` had not been asked for.
    """

    @pytest.fixture
    def asked(self, client_, monkeypatch):
        """Every URL Yandex is asked for, so a test can tell a cache hit from
        a refetch without reading timestamps."""
        urls: list[str] = []
        inner = yandex_html.fetch_html

        async def counting(c, url, **kw):
            urls.append(url)
            return await inner(c, url, **kw)

        monkeypatch.setattr(yandex_html, "fetch_html", counting)
        return urls

    def test_fetch_time_stays_with_the_cached_forecast_across_local_midnight(self, client_, asked, monkeypatch):
        now = dt.datetime.combine(RECORDED, dt.time(20, 59), dt.UTC)

        async def live_grid(*args):
            return {"current": {"time": now.isoformat(), "temperature_2m": OM_NOW}}

        monkeypatch.setattr(openmeteo, "fetch", live_grid)
        monkeypatch.setattr(service, "local_now", lambda tz: now.astimezone(sun.zone(tz)))
        first = client_.get("/weather/api/weather").json()
        assert first["health"]["status"] != "down"
        assert first["fetched_at"] == now.isoformat(timespec="seconds")
        count = len(asked)
        assert count > 0
        now += dt.timedelta(minutes=2)
        second = client_.get("/weather/api/weather").json()
        assert second["fetched_at"] == first["fetched_at"]
        assert len(asked) == count
        monkeypatch.setattr(service.cold, "take", lambda: False)
        refused = client_.get("/weather/api/weather?lat=0&lon=0&exact=true")
        assert refused.status_code == 429
        TypeAdapter(Forecast).validate_python(refused.json())
        assert refused.headers["Retry-After"] == "60"
        assert refused.json()["fetched_at"] == now.isoformat(timespec="seconds")
        assert len(asked) == count

    def test_a_stranger_is_answered_from_the_cache(self, client_, asked,
                                                   monkeypatch):
        with_debug_token(monkeypatch)
        assert client_.get("/weather/api/weather").status_code == 200
        before = len(asked)
        assert before, "the first request should have fetched upstream"
        for headers in ({}, {"X-Debug-Token": "a-good-guess"}):
            r = client_.get("/weather/api/weather?force=1", headers=headers)
            assert r.status_code == 200
        assert len(asked) == before, \
            "force=1 without the debug token went upstream anyway"

    def test_the_token_still_forces_a_refetch(self, client_, asked, monkeypatch):
        token = with_debug_token(monkeypatch)
        client_.get("/weather/api/weather")
        before = len(asked)
        client_.get("/weather/api/weather?force=1", headers=token)
        assert len(asked) > before

    def test_no_token_configured_means_nobody_has_one(self, client_, asked,
                                                      monkeypatch):
        """Unset is the default, and an empty header compared against an empty
        setting is equal -- so without an explicit check, every box that never
        configured a token would have handed `force` back to everyone."""
        empty = with_debug_token(monkeypatch, "")
        client_.get("/weather/api/weather")
        before = len(asked)
        client_.get("/weather/api/weather?force=1", headers=empty)
        assert len(asked) == before


class TestTheServersNotesAreForTheToken:
    """`detail` -- the URLs tried, the exceptions, the validator's verdicts and
    the route that reached Gismeteo, proxy and all -- rode in every payload to
    every phone, and to anyone who asked /api/health. Nothing in `static/`
    reads it. It goes to whoever holds the debug token now (DECISIONS.md §38),
    and everything the app, `make status` and the canary do read stays."""

    def test_a_stranger_gets_the_verdict_and_none_of_the_notes(self, client_):
        r = client_.get("/weather/api/weather")
        d = r.json()
        assert "detail" not in d["health"]
        assert [k for k, sv in d["sources"].items() if "detail" in sv] == []
        assert d["health"]["status"] in ("ok", "degraded")
        assert {"warnings", "age_s", "divergence_c"} <= set(d["health"])
        for sv in d["sources"].values():
            assert {"available", "provenance", "fallback_profile",
                    "dropped_fields", "warnings"} <= set(sv)
        assert d["sources"]["gismeteo"]["reason"]   # stubbed out, and says so
        assert r.headers["cache-control"] == "no-cache"

    def test_the_token_gets_the_notes_and_no_cache_keeps_them(self, client_,
                                                              monkeypatch):
        r = client_.get("/weather/api/weather", headers=with_debug_token(monkeypatch))
        d = r.json()
        assert "detail" in d["health"]
        assert all("detail" in sv for sv in d["sources"].values())
        assert d["sources"]["gismeteo"]["detail"]
        # A shared cache that kept this would hand it to the next stranger.
        assert r.headers["cache-control"] == "no-store"

    def test_a_proxy_never_reaches_a_stranger(self, client_, monkeypatch):
        """The finding this answers, end to end. Gismeteo reached through a
        proxy puts the proxy in `health.detail`, and every payload carried it
        to whoever asked. `_mask` always took the password out; the address
        stayed, because it is what a maintainer needs to see."""
        proxy = "http://scout:tiger@203.0.113.9:3128"
        monkeypatch.setitem(routing._sticky, "route",
                            ("https://meteofor.lv/ru", proxy))

        async def through_the_proxy(place, today=None):
            # Gismeteo's parser is not what is under test: any reading will do.
            got, _url = await yandex_html.load(None, place, today=today)
            return got, None

        monkeypatch.setattr(service, "fetch_gismeteo", through_the_proxy)
        stranger = client_.get("/weather/api/weather")
        assert stranger.json()["sources"]["gismeteo"]["available"] is True
        assert "203.0.113.9" not in stranger.text

        own = client_.get("/weather/api/weather",
                          headers=with_debug_token(monkeypatch))
        assert [x for x in own.json()["health"]["detail"]
                if x.startswith("gismeteo via")] == \
            ["gismeteo via https://meteofor.lv/ru via http://203.0.113.9:3128"]
        assert "tiger" not in own.text


class TestDegradation:
    def test_yandex_down_selects_the_next_available_source(
            self, request, monkeypatch):
        async def boom(_client, _url):
            raise RuntimeError("connection refused")

        async def fake_om(_client, _place):
            return {"current": {"time": service.local_now("UTC").isoformat(),
                                "temperature_2m": OM_NOW, "weather_code": 0}}

        monkeypatch.setattr(yandex_html, "fetch_html", boom)
        monkeypatch.setattr(gismeteo, "fetch_html", boom)
        monkeypatch.setattr(openmeteo, "fetch", fake_om)
        service.invalidate()

        d = TestClient(app).get("/weather/api/weather").json()
        assert d["selected"] == "openmeteo"
        assert d["sources"]["openmeteo"]["current"]["temp_c"] == OM_NOW
        assert d["sources"]["yandex"]["available"] is False
        assert d["health"]["status"] == "degraded"

    def test_everything_down_with_no_cache_is_an_honest_503(self, monkeypatch):
        async def boom(*_a, **_k):
            raise RuntimeError("no route to host")

        async def no_om(_client, _place):
            return None

        monkeypatch.setattr(yandex_html, "fetch_html", boom)
        monkeypatch.setattr(gismeteo, "fetch_html", boom)
        monkeypatch.setattr(openmeteo, "fetch", no_om)
        service.invalidate()

        r = TestClient(app).get("/weather/api/weather")
        assert r.status_code == 503
        TypeAdapter(Forecast).validate_python(r.json())
        assert r.headers["Retry-After"] == "60"
        assert r.json()["health"]["status"] == "down"

    def test_wide_divergence_no_longer_overrides_the_selection(
            self, request, monkeypatch, client_):
        """Deliberate behaviour change from the two-source design.

        Back when you could only see one number, a 28° disagreement caused the
        app to reject Yandex and silently substitute Open-Meteo. With three
        readings on screen that override is both unnecessary and the wrong
        shape: the app would be quietly discarding an explicit choice. Now the
        disagreement is visible on the tabs, recorded in health, and decides
        nothing.
        """
        raw = (request.path.parent / "fixtures" / "current.html").read_text(
            encoding="utf-8", errors="replace")

        async def fake_fetch(_c, _u):
            return raw

        async def boom(_c, _u):
            raise RuntimeError("stubbed out")

        async def cold_om(_c, _p):
            return {"current": {"time": service.local_now("UTC").isoformat(),
                                "temperature_2m": -12.0, "weather_code": 0}}

        monkeypatch.setattr(yandex_html, "fetch_html", fake_fetch)
        monkeypatch.setattr(gismeteo, "fetch_html", boom)
        monkeypatch.setattr(openmeteo, "fetch", cold_om)
        service.invalidate()

        d = TestClient(app).get("/weather/api/weather").json()
        assert d["selected"] == "yandex"
        assert d["sources"]["yandex"]["current"]["temp_c"] == NOW_C
        assert d["sources"]["openmeteo"]["current"]["temp_c"] == -12.0
        # The gap, computed rather than typed: the point of this test is that
        # a wide divergence is *recorded and does not decide*, not that it is
        # any particular width.
        assert d["health"]["divergence_c"]["yandex/openmeteo"] == \
            pytest.approx(NOW_C - (-12.0))

    def test_a_wrong_city_is_not_rescued_by_asking_another_way(
            self, request, monkeypatch):
        """Kazan by slug comes back as Yoshkar-Ola and is rejected. Asking
        again by lat/lon until some page agrees is the plausible wrong fix
        (DECISIONS §12), and it used to serve Yoshkar-Ola under «Казань»."""
        fix = request.path.parent / "fixtures"
        by_slug = (fix / "current.html").read_text(encoding="utf-8", errors="replace")
        by_point = (fix / "latlon.html").read_text(encoding="utf-8", errors="replace")

        async def fetch(_c, url):
            return by_point if "?lat=" in url else by_slug

        async def boom(*_a, **_k):
            raise RuntimeError("stubbed out")

        async def no_om(_c, _p):
            return None

        monkeypatch.setattr(yandex_html, "fetch_html", fetch)
        monkeypatch.setattr(gismeteo, "fetch_html", boom)
        monkeypatch.setattr(openmeteo, "fetch", no_om)
        service.invalidate()
        ya = TestClient(app).get("/weather/api/weather?city=kazan").json()[
            "sources"]["yandex"]
        assert ya["available"] is False and ya["reason"] == "другой город"

    def test_one_unreadable_hour_label_does_not_500_the_app(
            self, request, monkeypatch, client_):
        """«24:00» parses as an hour; the night-icon pass ran `dt.time(24, 0)`
        on every serve, over the cached payload, and took every source down
        with it (and /api/health, while there was one)."""
        raw = (request.path.parent / "fixtures" / "current.html").read_text(
            encoding="utf-8", errors="replace")
        # The first hour label in the strip, whatever the recording's weather
        # made it. This was the literal «07:00: +9°» until a re-recording at
        # +7° turned the forgery into a no-op and the assert below caught it.
        label = re.search(r"(?<!\d)\d\d:\d\d(?=: [+\u2212-]?\d+°)", raw)
        assert label, "the strip no longer labels its hours «HH:MM: +N°»"
        odd = raw[:label.start()] + "24:00" + raw[label.end():]
        assert odd != raw

        async def fetch(_c, _u):
            return odd

        async def boom(*_a, **_k):
            raise RuntimeError("stubbed out")

        async def no_om(_c, _p):
            return None

        monkeypatch.setattr(yandex_html, "fetch_html", fetch)
        monkeypatch.setattr(gismeteo, "fetch_html", boom)
        monkeypatch.setattr(openmeteo, "fetch", no_om)
        service.invalidate()
        c = TestClient(app, raise_server_exceptions=False)
        assert c.get("/weather/api/weather").status_code == 200
        # And again, from the cache: the pass runs on every serve, not once.
        assert c.get("/weather/api/weather").status_code == 200

    def test_a_bug_in_one_sources_assembly_costs_one_tab(self, client_,
                                                          monkeypatch):
        def broken(*_a, **_k):
            raise ValueError("year 55841 is out of range")

        monkeypatch.setattr(service, "align_to_now", broken)
        # With the token, because the exception's text is in `detail`.
        d = client_.get("/weather/api/weather",
                        headers=with_debug_token(monkeypatch)).json()
        assert d["sources"]["yandex"]["available"] is False
        assert d["sources"]["yandex"]["reason"] == "не прочиталось"
        assert any("55841" in x for x in d["sources"]["yandex"]["detail"])

    def test_stale_cache_beats_nothing(self, request, monkeypatch, client_):
        raw = (request.path.parent / "fixtures" / "current.html").read_text(
            encoding="utf-8", errors="replace")

        async def ok(_c, _u):
            return raw

        async def no_om(_c, _p):
            return None

        async def boom0(_c, _u):
            raise RuntimeError("stubbed out")

        monkeypatch.setattr(yandex_html, "fetch_html", ok)
        monkeypatch.setattr(gismeteo, "fetch_html", boom0)
        monkeypatch.setattr(openmeteo, "fetch", no_om)
        service.invalidate()
        c = TestClient(app)
        first = c.get("/weather/api/weather").json()
        assert first["sources"]["yandex"]["current"]["temp_c"] == NOW_C

        async def boom(*_a, **_k):
            raise RuntimeError("gone")

        monkeypatch.setattr(yandex_html, "fetch_html", boom)
        # With the token: an anonymous `force` is answered from the cache now
        # (TestForceTakesTheToken), which would never reach the broken fetch.
        token = with_debug_token(monkeypatch)
        d = c.get("/weather/api/weather?force=1", headers=token).json()
        assert d["sources"]["yandex"]["current"]["temp_c"] == NOW_C
        assert d["health"]["status"] == "stale"
        assert any("устарели" in w for w in d["health"]["warnings"])


class TestStrangersCannotSpendTheServersAddress:
    """GPS fixes and searches are keyed by coordinates and free text, so each
    new one is a fresh round of upstream requests from this server's address.
    Unbudgeted, one client decided how often that happened."""

    @pytest.fixture
    def rounds(self, client_, monkeypatch):
        seen: list[str] = []

        async def om(_c, place):
            seen.append(place.slug)
            return None

        monkeypatch.setattr(openmeteo, "fetch", om)
        monkeypatch.setattr(service, "cold", service.Budget(per_hour=0, burst=3))
        return seen

    def test_new_coordinates_stop_going_upstream_past_the_budget(
            self, client_, rounds):
        for i in range(10):
            r = client_.get(f"/weather/api/weather?lat={-40 + i}&lon=-20")
            if i < 3:
                assert r.status_code in (200, 503)
            else:
                assert r.status_code == 429
                assert r.headers["Retry-After"] == "60"
                assert r.json()["health"]["status"] == "down"
        assert len(rounds) == 3
        assert r.json()["sources"]["yandex"]["reason"] == "слишком часто"

    def test_exhausted_budget_still_serves_a_previous_forecast(self, client_, monkeypatch):
        url = "/weather/api/weather?lat=56.63&lon=47.89&exact=true"
        monkeypatch.setattr(service, "cold", service.Budget(per_hour=0, burst=1))
        first = client_.get(url)
        assert first.status_code == 200
        assert first.json()["place"]["ad_hoc"]
        monkeypatch.setattr(service._cache, "get_fresh", lambda key: None)

        async def unexpected(*args):
            pytest.fail("quota refusal reached the providers")

        monkeypatch.setattr(service, "_build", unexpected)
        stale = client_.get(url)
        assert stale.status_code == 200
        assert "Retry-After" not in stale.headers
        assert stale.json()["health"]["status"] == "stale"
        assert stale.json()["health"]["warnings"] == ["Слишком много запросов — попробуйте через минуту"]
        assert stale.json()["sources"] == first.json()["sources"]
        assert stale.json()["fetched_at"] == first.json()["fetched_at"]

    def test_the_registry_is_never_rationed(self, client_, rounds):
        for i in range(5):
            client_.get(f"/weather/api/weather?lat={-40 + i}&lon=-20")
        assert client_.get("/weather/api/weather?city=yoshkar-ola").status_code == 200

    def test_an_outage_is_remembered_rather_than_refetched(self, monkeypatch):
        asked: list[str] = []

        async def refused(_c, url, **_kw):
            asked.append(url)
            raise RuntimeError("refused")

        async def no_om(_c, _p):
            return None

        monkeypatch.setattr(yandex_html, "fetch_html", refused)
        monkeypatch.setattr(gismeteo, "fetch_html", refused)
        monkeypatch.setattr(openmeteo, "fetch", no_om)
        service.invalidate()
        c = TestClient(app)
        assert c.get("/weather/api/weather").status_code == 503
        once = len(asked)
        for _ in range(5):
            assert c.get("/weather/api/weather").status_code == 503
        assert len(asked) == once


class TestSurfaces:
    def test_cities(self, client_):
        d = client_.get("/weather/api/cities").json()
        assert d["default"] == "yoshkar-ola"
        assert any(c["name"] == "Йошкар-Ола" for c in d["cities"])

    def test_health_is_retired_and_says_where_to_look(self, client_, monkeypatch):
        """Gone, not missing (DECISIONS.md §38). A 404 there is also what a
        wrong BASE_PATH or a proxy that never reached the app would answer;
        only the app can say 410, so whatever still asks learns that the site
        is up and where the answer moved. Saying so costs no weather."""
        from app import main

        async def no_weather(*_a, **_k):
            raise AssertionError("the retired /api/health went to the sources")

        monkeypatch.setattr(main, "get_weather", no_weather)
        r = client_.get("/weather/api/health")
        assert r.status_code == 410
        assert r.json() == {"retired": "2026-10-02",
                            "build": "/weather/api/version",
                            "sources": "/weather/api/weather"}

    def test_manifest_scope_follows_base_path(self, client_):
        m = client_.get("/weather/manifest.webmanifest").json()
        assert m["scope"] == "/weather/" and m["start_url"] == "/weather/"

    def test_service_worker_is_allowed_the_whole_subsection(self, client_):
        r = client_.get("/weather/sw.js")
        assert r.headers["Service-Worker-Allowed"] == "/weather/"

    def test_debug_routes_404_without_a_token(self, client_):
        """404, not 403 -- their existence is not advertised."""
        assert client_.get("/weather/api/debug/selftest").status_code == 404

    def test_debug_routes_take_the_token_and_nothing_else(self, client_,
                                                          monkeypatch):
        token = with_debug_token(monkeypatch)
        flush = "/weather/api/debug/flush"
        assert client_.post(flush).status_code == 403
        assert client_.post(flush, headers={"X-Debug-Token": "x"}).status_code == 403
        assert client_.post(flush, headers=token).json() == {"flushed": "all"}

    def test_an_empty_base_path_serves_a_bare_subdomain(self):
        """Documented as `BASE_PATH=""`. It used to mean "/weather" (an empty
        value read as unset), and "/" -- the only way to get an empty base --
        put /healthz behind the static mount, failing the image's health
        check."""
        import os
        import subprocess
        import sys

        code = ("from fastapi.testclient import TestClient\n"
                "from app.main import app\n"
                "c = TestClient(app)\n"
                "print(*(c.get(p).status_code for p in "
                "('/healthz', '/api/version', '/', '/sw.js')))\n")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                             env={**os.environ, "BASE_PATH": ""},
                             capture_output=True, text=True, timeout=60)
        assert out.stdout.split()[-4:] == ["200"] * 4, out.stderr[-500:]

    def test_root_redirects_into_the_subsection(self, client_):
        r = client_.get("/", follow_redirects=False)
        assert r.status_code in (307, 308)
        assert r.headers["location"] == "/weather/"


class TestWhatTheServerAsks:
    """The server keeps a new image only when three questions get the right
    answer, and it asks them from the owner's infrastructure repository, where
    nothing in this one can see them. A change that stopped answering one
    would pass every other test here, ship, and be rolled back by the server
    on every deploy -- quietly, since the old image goes on serving. So the
    answers are pinned here, each beside who asks."""

    def test_the_page_title_is_exactly_what_the_deploy_check_greps_for(
            self, client_):
        """The deploy check fetches https://mureev.com/weather/ and keeps the
        new image only if the body contains the literal `<title>Погода</title>`.
        Translate the title here, decorate it or merely reformat it --
        `<title>Погода · Weather</title>`, an attribute, a line break -- and
        every deploy is rolled back. The English interface retitles the
        page from app.js, in the DOM, after the check has read the body; that
        is not what this pins. Bytes, because a grep reads bytes."""
        r = client_.get("/weather/")
        assert r.status_code == 200
        head = r.content.split(b"</head>", 1)[0]
        assert re.findall(rb"<title\b.*?</title>", head, re.S) == \
            ["<title>Погода</title>".encode()]

    def test_version_answers_with_the_build(self, client_):
        """The deploy check's second question: `/weather/api/version` must
        answer 2xx or 3xx. It is also how anyone tells which build is live,
        and CI asks it for the commit it just built."""
        r = client_.get("/weather/api/version")
        assert r.status_code == 200
        assert set(r.json()) == {"build", "built_at", "shell"}

    def test_healthz_says_only_that_the_process_is_up(self, client_):
        """The image's own HEALTHCHECK, which the server reads as the third
        answer. Nothing about the sources: a probe that asked them would
        restart the container whenever the weather sites have a bad hour."""
        r = client_.get("/healthz")
        assert (r.status_code, r.json()) == (200, {"ok": True})


class TestTheCanaryReadsWhatTheAppServes:
    """`tools/canary.py` is the one thing that reads the live site on a
    schedule, and a key it asks for that the payload does not carry is a check
    that never runs and never says so. That happened: it asked `/api/health`
    for `dropped_fields`, which that endpoint called `dropped`. So these feed
    it the payload the real app builds, never a dict typed to match the
    canary's own expectations."""

    @pytest.fixture
    def canary(self, client_, monkeypatch):
        from tools import canary

        def fetch(url, timeout):
            r = client_.get(url.removeprefix("http://testserver"))
            if r.status_code >= 400:
                raise urllib.error.HTTPError(url, r.status_code, r.reason_phrase,
                                             r.headers, None)
            return r.json()

        monkeypatch.setattr(canary, "fetch", fetch)
        return lambda *args: canary.main(["--site", "http://testserver/weather",
                                          "--default-city", *args])

    def test_a_calm_day_passes_and_a_missing_source_does_not(self, canary):
        # Gismeteo is stubbed out here, as it is refused on some boxes.
        assert canary("--allow-missing", "gismeteo") == 0
        assert canary() == 1

    def test_a_dropped_field_fails_it(self, canary, monkeypatch):
        """Dropped by the validator, not typed into a payload: a humidity of
        743 fails its range contract on the way through the real assembly."""
        calm = openmeteo.fetch

        async def soaked(c, place):
            raw = await calm(c, place)
            raw["current"]["relative_humidity_2m"] = 743
            return raw

        monkeypatch.setattr(openmeteo, "fetch", soaked)
        assert canary("--allow-missing", "gismeteo") == 1

    def test_a_stale_payload_is_not_read_as_todays(self, canary, client_,
                                                   monkeypatch):
        """With every source failing, the app serves its last good payload --
        with 200, because a phone should still see it, and with the provenance
        of the fetch that worked. Read as today's, a morning on which nothing
        answers would pass. It is exit 2, as the 503 from /api/health was."""
        assert client_.get("/weather/api/weather").status_code == 200

        async def gone(*_a, **_k):
            raise RuntimeError("gone")

        async def no_om(_c, _p):
            return None

        monkeypatch.setattr(yandex_html, "fetch_html", gone)
        monkeypatch.setattr(openmeteo, "fetch", no_om)
        # Ten minutes later, as far as the cache is concerned.
        monkeypatch.setattr(service._cache, "get_fresh", lambda _k: None)
        r = client_.get("/weather/api/weather")
        assert (r.status_code, r.json()["health"]["status"]) == (200, "stale")
        assert canary("--allow-missing", "gismeteo") == 2


class TestSecurityHeaders:
    def test_csp_forbids_every_third_party(self, client_):
        csp = client_.get("/weather/api/cities").headers["content-security-policy"]
        assert "default-src 'self'" in csp
        assert "connect-src 'self'" in csp
        assert "frame-ancestors 'none'" in csp
        # No host allowlist anywhere: if a CDN is not named, it cannot load.
        assert "http://" not in csp and "https://" not in csp

    def test_geolocation_is_permitted_only_to_us(self, client_):
        pp = client_.get("/weather/api/cities").headers["permissions-policy"]
        assert "geolocation=(self)" in pp

    def test_no_referrer(self, client_):
        h = client_.get("/weather/api/cities").headers
        assert h["referrer-policy"] == "no-referrer"


class TestFrontEndHygiene:
    """The HTML is a security surface. These assertions are cheap and the
    failure they prevent -- a 'quick' CDN import added months from now -- is
    silent."""

    def test_no_connection_hints(self, request):
        html = (request.path.parent.parent / "static" / "index.html").read_text(
            encoding="utf-8")
        for hint in ('rel="preconnect"', 'rel="dns-prefetch"', 'rel="preload"'):
            assert hint not in html

    def test_no_cross_origin_urls(self, request):
        html = (request.path.parent.parent / "static" / "index.html").read_text(
            encoding="utf-8")
        import re
        for m in re.finditer(r'(?:src|href)="(https?://[^"]+)"', html):
            pytest.fail(f"third-party subresource in index.html: {m.group(1)}")

    def test_service_worker_blocks_cross_origin(self, request):
        sw = (request.path.parent.parent / "static" / "sw.js").read_text(
            encoding="utf-8")
        assert "url.origin !== self.location.origin" in sw
        assert "403" in sw


class TestTheDayEndpoint:
    """`/api/day` is the one request this app makes because somebody tapped
    something. Everything about it is shaped by that being optional."""

    @staticmethod
    def when(days: int) -> str:
        return (RECORDED + dt.timedelta(days=days)).isoformat()

    def test_it_returns_the_day_that_was_asked_for(self, client_):
        want = self.when(3)
        r = client_.get(f"/weather/api/day?date={want}&city=yoshkar-ola")
        assert r.status_code == 200
        got = r.json()
        assert set(got) == {"day"}
        assert got["day"]["date"] == want

    def test_it_carries_eight_columns_with_gusts(self, client_):
        d = client_.get(f"/weather/api/day?date={self.when(2)}").json()["day"]
        assert len(d["hours"]) == 8
        assert all(h["wind_ms"] is not None for h in d["hours"])
        assert any(h.get("wind_gust_ms") for h in d["hours"])

    def test_a_day_with_no_page_is_204_and_not_an_error(self, client_):
        """A GPS fix has no addressable page and a date past the tenth has no
        page at all. Neither is a failure -- it is a question with no answer,
        and the screen carries on with what the main payload gave it."""
        assert client_.get(
            f"/weather/api/day?date={self.when(40)}").status_code == 204

    def test_a_day_with_no_page_costs_nothing(self, client_, monkeypatch):
        """No page means no lock and no client: building a client loads the CA
        bundle on the event loop, and a flood of these 204s used to slow every
        other request by two orders of magnitude."""
        built: list[int] = []
        monkeypatch.setattr(service, "client", lambda *a, **k: built.append(1))
        r = client_.get("/weather/api/day?city=moscow&date=2001-01-01")
        assert r.status_code == 204 and not built

    def test_a_refused_day_is_not_asked_for_again_for_ten_minutes(self, client_,
                                                                   monkeypatch):
        """Registry cities never draw on the strangers' budget (§37), and this
        endpoint multiplies each of them by ten dates. With a minute's memory
        of a refusal, an outage could be retried sixty times a minute through
        here alone -- six cities, ten days -- against a host already refusing
        this server. Ten minutes makes it six, and the screen loses nothing:
        the day is drawn from the main payload either way (§25)."""
        asked: list[int] = []

        load = service.yandex_day.load

        async def refused(*a, **k):
            asked.append(1)
            if len(asked) == 1:
                raise RuntimeError("private failure")
            return await load(*a, **k)

        monkeypatch.setattr(service.yandex_day, "load", refused)
        want = self.when(4)
        url = f"/weather/api/day?city=kazan&date={want}"
        key = f"kazan|{want}"
        service._days.drop(key)
        try:
            from types import SimpleNamespace

            from app import cache

            now = 10000
            monkeypatch.setattr(cache, "time", SimpleNamespace(time=lambda: now))
            for age in (0, 540, 600):
                now = 10000 + age
                response = client_.get(url)
                assert response.status_code == 503
                assert response.headers["Retry-After"] == str(601 - age)
                assert response.headers["Cache-Control"] == "no-store"
                TypeAdapter(QueryError).validate_python(response.json())
                assert response.json() == {"detail": "Day detail unavailable"}
                assert len(asked) == 1, "a refused day was asked for again within ten minutes"
            now += 1
            assert client_.get(url).status_code == 200
            assert len(asked) == 2, "a refused day was never asked for again"
        finally:
            service._days_missing.drop(key)

    def test_a_malformed_date_is_refused(self, client_):
        assert client_.get("/weather/api/day?date=tuesday").status_code == 400

    def test_it_is_not_in_the_cold_load(self, client_):
        """The whole justification for fetching on demand is that nothing
        waits for it. If this ever became part of the first paint, the ten
        requests it replaced would have to come back."""
        js = (ROOT / "frontend" / "src" / "main.ts").read_text(encoding="utf-8")
        boot = js[js.index("function boot()"):].split("function activeWeather", 1)[0]
        assert "api/day" not in boot, \
            "the day detail is being fetched during boot rather than on tap"


class TestItIsCheapToLoad:
    """Bytes on the wire, as a budget rather than a hope.

    A weather app is opened for four seconds on a phone that is often on a
    train. The whole of it -- shell, script, service worker, first payload --
    should arrive in less than a photograph.

    These are regression guards, not aspirations. Every number here was
    measured, and the budgets sit just above the measurement, so the test that
    fails is the one where somebody adds a charting library.
    """

    SHELL = ("index.html", "app.js", "sw.js")

    @staticmethod
    def wire_bytes(response) -> int:
        """What actually crossed the network.

        Not `len(response.content)`: the test client decompresses gzip
        transparently, so reading the body measures the file on disk and the
        budget silently becomes three times what you wrote. The first version
        of this test reported 82 kB for a 26 kB load and I nearly raised the
        limit to match. `Content-Length` is set by the compression middleware
        after compressing, so it is the real figure -- when there is one.

        **Past 64 KiB there is not.** Starlette sends a file in 64 KiB chunks,
        and given more than one its gzip middleware streams the result with no
        length at all. `app.js` crossed that line and this raised `KeyError`
        where a size belonged. The middleware compresses at level 6 without a
        flush, so compressing the body again at level 6 is the same byte count;
        the test below holds that wherever a length is still stated.
        """
        n = response.headers.get("content-length")
        return int(n) if n else len(gzip.compress(response.content, compresslevel=6))

    def test_recompressing_matches_a_stated_length(self, client_):
        for name in ("sw.js", "api/weather"):
            r = client_.get(f"/weather/{name}", headers={"Accept-Encoding": "gzip"})
            stated = int(r.headers["content-length"])
            assert stated == len(gzip.compress(r.content, compresslevel=6)), name

    def test_the_api_is_compressed(self, client_):
        """22.8 kB of very repetitive JSON compresses to 2.5 kB. Nothing in
        front of the app was doing this: the nginx location block for /weather/
        has no gzip directive, so every byte went out raw."""
        r = client_.get("/weather/api/weather", headers={"Accept-Encoding": "gzip"})
        assert r.status_code == 200
        assert r.headers.get("content-encoding") == "gzip"

    def test_the_shell_is_compressed(self, client_):
        for name in self.SHELL:
            r = client_.get(f"/weather/{name}", headers={"Accept-Encoding": "gzip"})
            assert r.headers.get("content-encoding") == "gzip", name
            assert self.wire_bytes(r) < len(r.content), name

    def test_it_varies_on_accept_encoding(self, client_):
        """Without `Vary`, a shared cache can hand a gzipped body to a client
        that never asked for one. There is a CDN-shaped hole here even though
        there is no CDN today."""
        r = client_.get("/weather/app.js", headers={"Accept-Encoding": "gzip"})
        assert "accept-encoding" in r.headers.get("vary", "").lower()

    def test_a_client_that_cannot_decompress_still_gets_the_file(self, client_):
        r = client_.get("/weather/app.js", headers={"Accept-Encoding": "identity"})
        assert r.status_code == 200 and "content-encoding" not in r.headers

    def test_a_cold_load_fits_in_a_budget(self, client_):
        """Shell plus first payload, compressed, as a phone would fetch it.

        Raised once, from 32 kB, and worth recording what bought it. Three
        things landed together: the day-detail screen and the navigation it
        needed (+3.7 kB of `app.js`), its stylesheet (+1.3 kB), and Open-Meteo's
        hourly series going from one day to ten (+3.2 kB of payload). The last
        of those is the whole reason any day of the forecast can be opened, and
        it costs nothing upstream -- the request was already being made and the
        answer thrown away.

        A note on the other two, because it is a real cost of this codebase's
        house style: a good deal of `app.js` is prose. Comments explaining the
        bug behind a line are the most valuable text in this repository and
        they are also bytes on a phone. That trade is made deliberately and
        this is where the bill arrives. Stripping them at serve time was
        considered and rejected: a comment remover that mangles one regex
        literal is a silent, catastrophic failure, and this is 41 kB fetched
        once and then held by the service worker for good.

        **Raised twice in one sitting, which is the pattern this test exists to
        resist**, so the second one is worth pinning down. It bought parts of
        day for all ten days from Gismeteo -- forty more objects per payload --
        and those have to be in the *main* payload rather than fetched on
        demand, because the day screen's whole design is that it works before
        the network answers and offline. That is the trade, stated: an extra
        2 kB on every cold load so that opening a day never waits.

        What should refuse a third raise: anything that is not paid for by
        something visible offline. Growth in `app.js` for a feature that only
        works online belongs behind a fetch, not in the shell.

        **Raised a third time anyway, to 48.5 kB, and it is worth being honest
        that this one is decoration.** The weather now moves differently for
        each of eighteen conditions instead of three, day and night apart. It
        is paid for by the offline rule -- the sky is stylesheet and a lookup
        table, so it works with the radio off and it is what the app looks like
        every time it is opened. But it buys no information, and if a fourth
        raise is ever wanted for something that does, this is the 3 kB to take
        it out of.

        **Raised a fourth time, to 55.8 kB, for two things the owner asked for
        on the same night** (2026-10-02), each with its own entry. The English
        interface (§36) is about 3.7 kB: every string now exists in two
        languages, plus the English readings of what the sources say. The
        install banner (§35) is about 2.5 kB, most of it a phone drawn in CSS
        rather than shipped as an image. The sky above was *not* taken out to
        pay for them: neither is information about the weather, so the rule
        written here does not apply, and the owner, not this test, decides
        whether the sky is worth its bytes. Both name what to give back first
        if a fifth raise is refused -- the phone drawing, then the sky.

        **Raised a fifth time, to 64 kB, and this one is room rather than a
        feature** (2026-10-02, the owner's call, DECISIONS.md §42). The fourth
        left 43 bytes between the shell and the budget, so the next change to
        the sky would have had to stop and ask. 64 kB still fails on what this
        test exists for -- a charting library, a web font, a framework -- and
        leaves the sky room to move. The uncompressed budget went the same day:
        it measured the comments more than the code, and the comments are the
        house style (§24).
        """
        total = 0
        for path in (*self.SHELL, "api/weather"):
            r = client_.get(f"/weather/{path}", headers={"Accept-Encoding": "gzip"})
            total += self.wire_bytes(r)
        assert total < 64_000, (
            f"a cold load is now {total/1000:.1f} kB compressed; it was 41 kB. "
            f"Something sizeable joined the shell -- check before raising this.")

    def test_static_assets_say_how_long_they_may_be_kept(self, client_):
        """Unhashed shell files must revalidate -- a cached copy that never
        checks is a device pinned to an old build for ever, which is the bug
        the derived service-worker version exists to prevent. Icons are content
        and may be kept."""
        for name in self.SHELL:
            assert client_.get(f"/weather/{name}").headers["cache-control"] == "no-cache"
        icon = client_.get("/weather/icons/icon-192.png")
        assert "max-age=" in icon.headers["cache-control"]

    def test_nothing_in_the_shell_is_fetched_from_elsewhere(self, client_):
        """Restated here as a *performance* claim rather than a privacy one:
        every extra origin is a DNS lookup, a TCP handshake and a TLS
        negotiation before a single byte arrives."""
        html = client_.get("/weather/index.html").text
        assert "http://" not in html.replace("http://www.w3.org", "")


class TestTheLaunchIsOneContinuousColour:
    """Tap to first paint, with nothing flashing in between.

    Three separate things decide what the screen shows in the first half
    second, each read by a different consumer at a different moment:

      manifest background_color   iOS, to draw the standalone launch screen
      the critical <style>        the browser, for the first paint
      --sky1's default            the browser again, once 30 kB of CSS is read

    They were #0b1220, nothing, and #0d1630. So the splash was near-black, the
    gap before the stylesheet parsed was the WebView's own white, and the app
    then arrived in a third colour. Three transitions where there should be
    none.

    They are written in three places because nothing can read all three, so
    this asserts they agree instead.
    """

    @staticmethod
    def _critical_colour(html: str) -> str:
        import re
        head = html.split("</style>", 1)[0]
        assert "html{background:" in head, \
            "the critical style block is gone -- the first paint is white again"
        return re.search(r"html\{background:(#[0-9a-f]{6})", head).group(1)

    def test_the_critical_block_comes_before_the_stylesheet(self, client_):
        """It exists to be parsed first. Anywhere else and it is decoration."""
        html = client_.get("/weather/index.html").text
        assert html.index("html{background:") < html.index("Layout priorities")

    def test_the_splash_and_the_first_paint_are_the_same_colour(self, client_):
        html = client_.get("/weather/index.html").text
        manifest = client_.get("/weather/manifest.webmanifest").json()
        assert manifest["background_color"] == self._critical_colour(html)

    def test_the_first_paint_matches_the_default_canvas(self, client_):
        html = client_.get("/weather/index.html").text
        dark = re.search(r"--bg:(#[0-9a-f]{6})", html).group(1)
        assert self._critical_colour(html) == dark

    def test_the_theme_colour_agrees_too(self, client_):
        html = client_.get("/weather/index.html").text
        manifest = client_.get("/weather/manifest.webmanifest").json()
        assert manifest["theme_color"] == manifest["background_color"]
        assert f'content="{manifest["theme_color"]}" id="theme-color"' in html

    def test_there_is_a_skeleton_shaped_like_the_app(self, client_):
        """Not a dimmed full stop. On a cold install this is the app for a
        second or two, and it should look like the app."""
        html = client_.get("/weather/index.html").text
        assert 'class="boot"' in html
        assert 'class="sky-art"' in html
        for part in ("strip", "card", "card tall"):
            assert f'<i class="{part}">' in html

    def test_the_skeleton_invents_no_data(self, client_):
        """Same rule as everywhere else here: never show a plausible number
        that is not real. Furniture is honest; a fake temperature is not."""
        import re
        boot = re.search(r'<div class="boot".*?</div>', client_.get(
            "/weather/index.html").text, re.S).group(0)
        assert not re.search(r"[0-9]", boot)

    def test_the_forecast_refresh_does_not_replay_an_animation(self, client_):
        """`#content` is replaced on every refresh; an animation there would
        replay every ten minutes, which is a tic rather than a transition."""
        import re
        html = client_.get("/weather/index.html").text
        content_rule = re.search(r"#content\{[^}]*\}", html)
        assert not content_rule or "animation" not in content_rule.group(0)

    def test_the_loading_state_is_announced(self, client_):
        """The skeleton is aria-hidden, so something has to speak."""
        html = client_.get("/weather/index.html").text
        assert 'class="sr"' in html and "Загружаем" in html


class TestTheInstallIcon:
    def test_the_shared_install_icon_matches_the_manifest(self, client_):
        Image = pytest.importorskip("PIL.Image", reason="pillow not installed")
        import io

        html = client_.get("/weather/index.html").text
        strings = (ROOT / "frontend" / "src" / "locale.ts").read_text(encoding="utf-8")
        manifest = client_.get("/weather/manifest.webmanifest").json()
        icon192 = next(i["src"] for i in manifest["icons"] if i["sizes"] == "192x192")
        relative = icon192.split("/weather/", 1)[1]
        assert f"const A2HS_ICON = '{relative}'" in strings
        apple = re.search(r'rel="apple-touch-icon" href="([^"]+)"', html).group(1)
        icons = [(i["src"], int(i["sizes"].split("x")[0])) for i in manifest["icons"]]
        for path, size in [*icons, (f"/weather/{apple}", 180)]:
            response = client_.get(path)
            assert response.status_code == 200, path
            im = Image.open(io.BytesIO(response.content)).convert("RGB")
            assert im.size == (size, size)

    def test_the_art_is_available_on_the_app_origin(self, client_):
        response = client_.get("/weather/clouds.avif")
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/avif"
        assert response.headers["cache-control"] == "no-cache"

    def test_revisioned_scenes_have_the_media_type_the_worker_requires(self, client_):
        response = client_.get("/weather/scenes/v3/rain.webp")
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/webp"
        assert "immutable" in response.headers["cache-control"]


class TestTwoLanguages:
    """The English interface, from the server's side: names spelled for
    English readers, and nothing about the reader's language sent upstream."""

    def test_the_built_in_cities_carry_their_english_names(self, client_):
        got = {c["slug"]: c["name_en"]
               for c in client_.get("/weather/api/cities").json()["cities"]}
        assert got["moscow"] == "Moscow"            # not the transliterated Moskva
        assert got["saint-petersburg"] == "Saint Petersburg"
        assert got["yoshkar-ola"] == "Yoshkar-Ola"

    def test_the_forecast_says_where_it_is_in_both(self, client_):
        place = client_.get("/weather/api/weather").json()["place"]
        assert (place["name"], place["name_en"]) == ("Йошкар-Ола", "Yoshkar-Ola")

    def test_a_gps_fix_is_named_in_latin_letters_too(self, client_):
        place = client_.get("/weather/api/weather?lat=55.30&lon=48.10").json()["place"]
        assert place["name_en"] and not re.search("[А-Яа-я]", place["name_en"])

    def test_a_search_asks_in_both_languages_whoever_is_asking(
            self, client_, monkeypatch):
        """Asking only in the reader's language would tell the geocoder what
        it is -- an Accept-Language header by another name (invariant 5). So
        every search asks twice, identically but for `language`, and the two
        answers are joined by the geocoder's own id."""
        from app.sources import geocode

        asked = []

        class Answer:
            def __init__(self, rows):
                self.rows = rows

            def raise_for_status(self):
                pass

            def json(self):
                return {"results": self.rows}

        async def fake_get(self, url, params=None, **_kw):
            asked.append(dict(params))
            name, admin, country = (("Лион", "Овернь — Рона — Альпы", "Франция")
                                    if params["language"] == "ru"
                                    else ("Lyon", "Auvergne-Rhône-Alpes", "France"))
            return Answer([{"id": 2996944, "name": name, "admin1": admin,
                            "country": country, "country_code": "FR",
                            "latitude": 45.75, "longitude": 4.85,
                            "timezone": "Europe/Lyon", "population": 2_100_000}])

        monkeypatch.setattr(geocode._cache, "get_fresh", lambda _k: None)
        monkeypatch.setattr(geocode._cache, "get_stale", lambda _k: None)
        import httpx2
        monkeypatch.setattr(httpx2.AsyncClient, "get", fake_get)
        hit = client_.get("/weather/api/search?q=lyon",
                          headers={"Accept-Language": "en-US"}).json()["results"][0]
        assert (hit["name"], hit["name_en"]) == ("Лион", "Lyon")
        assert hit["subtitle_en"] == "Auvergne-Rhône-Alpes, France"
        assert sorted(a["language"] for a in asked) == ["en", "ru"]
        assert len({tuple(sorted((k, v) for k, v in a.items() if k != "language"))
                    for a in asked}) == 1

    def test_capital_search_works_without_upstream_budget(self, client_, monkeypatch):
        from app import main, service

        budget = service.Budget(per_hour=0)
        budget.tokens = 5
        monkeypatch.setattr(main, "cold", budget)
        r = client_.get("/weather/api/search", params={"q": "Сан-Хосе, Коста-Рика"})
        assert r.status_code == 200
        city = r.json()["results"][0]
        assert city["name_en"] == "San José"
        assert city["subtitle_en"] == "Costa Rica"
        for query, name in (("北京", "Beijing"), ("東京", "Tokyo"), ("القاهرة", "Cairo"),
                            ("Washington, DC", "Washington, DC"), ("Fiji", "Suva")):
            result = client_.get("/weather/api/search", params={"q": query}).json()
            assert result["results"][0]["name_en"] == name
            assert result["truncated"] is False
        assert client_.get("/weather/api/search", params={"q": "Charlotte, NC"}).status_code == 429
        assert budget.take()

    def test_canonical_registered_city_keeps_its_sources_after_search(self, client_):
        city = client_.get("/weather/api/search?q=moscow").json()["results"][0]
        assert city["slug"] == "moscow"
        assert city["registered"] is True
        assert city["subtitle_en"] == "Russia"

    def test_the_installed_name_follows_the_page_not_a_header(self, client_):
        assert client_.get("/weather/manifest.webmanifest?lang=en").json()["name"] \
            == "Weather"
        assert client_.get("/weather/manifest.webmanifest",
                           headers={"Accept-Language": "en"}).json()["name"] == "Погода"


def test_credits_cover_every_provider_and_keep_permission_visible(client_):
    base = "/weather/credits"
    index = client_.get(base, params={"lang": "en"})
    assert index.status_code == 200
    assert index.text.count("Permission unconfirmed") == 2
    for source in get_args(Source):
        assert f'href="{base}/{source}?lang=en"' in index.text
        page = client_.get(f"{base}/{source}", params={"lang": "en"})
        assert page.status_code == 200
        assert '<html lang="en">' in page.text
        assert "Terms of use" in page.text
        assert "Weather is an independent client" in page.text
        pending = "Permission to republish in Weather is unconfirmed" in page.text
        assert pending == (source in {"yandex", "gismeteo"})
        assert page.headers["Referrer-Policy"] == "no-referrer"
    assert client_.get(f"{base}/unknown").status_code == 404
    redirects = {"openmeteo": "https://open-meteo.com/", "geonames": "https://www.geonames.org/"}
    for key, url in redirects.items():
        response = client_.get(f"{base}/link/{key}", follow_redirects=False)
        assert response.headers["Location"] == url
        assert response.headers["Referrer-Policy"] == "no-referrer"
    assert client_.get(f"{base}/link/unknown").status_code == 404


def test_source_credits_link_to_the_selected_forecast(client_):
    base = "/weather/credits"
    city = {"city": "yoshkar-ola"}
    assert "yandex.ru/pogoda/ru/yoshkar-ola" in client_.get(f"{base}/yandex", params=city).text
    legacy = client_.get(f"{base}/gismeteo", params=city)
    assert "gismeteo.ru/weather-yoshkar-ola-11975/" in legacy.text
    assert "meteofor.lv/ru/weather-yoshkar-ola-11975/" in legacy.text
    berlin = {"lat": 52.52, "lon": 13.405, "exact": "true"}
    assert "MOSMIX_L_LATEST_" in client_.get(f"{base}/dwd", params=berlin).text
    coords = {"lat": 45.40, "lon": -75.69, "exact": "true"}
    assert 'on-118?f=json"' in client_.get(f"{base}/eccc", params=coords).text
    assert "forecast.weather.gov/MapClick.php" in client_.get(
        f"{base}/nws", params={"lat": 38.90, "lon": -77.04, "exact": "true"}).text
    page = client_.get(f"{base}/openmeteo", params=coords)
    assert '<html lang="ru">' in page.text
    assert "latitude=45.4000&amp;longitude=-75.6900" in page.text
    assert "open-meteo.com/en/terms" in page.text
    assert page.headers["Cache-Control"] == "no-store"
    assert client_.get(f"{base}/openmeteo", params={"lat": 45.4}).status_code == 400
    assert client_.get(f"{base}/openmeteo", params=coords | {"lat": 91}).status_code == 400


def test_old_global_reading_yields_to_another_source_or_a_marked_cache(client_, monkeypatch):
    stamp = service.local_now("UTC")
    current = {"time": stamp.isoformat(), "temperature_2m": 7}

    async def forecast(*args):
        return {"timezone": "Asia/Thimphu", "current": current}

    monkeypatch.setattr(openmeteo, "fetch", forecast)
    url = "/weather/api/weather?lat=27.47&lon=89.64&exact=true"
    first = client_.get(url).json()
    assert first["selected"] == "openmeteo"
    current.update(time=(stamp - dt.timedelta(hours=1)).isoformat(), temperature_2m=28)
    monkeypatch.setattr(service._cache, "get_fresh", lambda key: None)
    saved = client_.get(url).json()
    assert saved["health"]["status"] == "stale"
    assert saved["sources"]["openmeteo"]["current"]["temp_c"] == 7
    assert saved["fetched_at"] == first["fetched_at"]
    service.invalidate()
    cold = client_.get(url)
    assert cold.status_code == 503
    assert cold.json()["health"]["status"] == "down"
    assert cold.json()["place"]["tz"] == "Asia/Thimphu"
    other = client_.get("/weather/api/weather").json()
    assert other["selected"] == "yandex"
    assert other["health"]["status"] == "degraded"
    assert not other["sources"]["openmeteo"]["available"]
    assert "current" not in other["sources"]["openmeteo"]


def test_shifted_page_yields_to_fresh_reading(client_, monkeypatch):
    original = service._yandex

    async def delayed(*args):
        page, error = await original(*args)
        page.first_hour -= 10800
        page.generated_at -= 10800
        return page, error

    monkeypatch.setattr(service, "_yandex", delayed)
    response = client_.get("/weather/api/weather")
    assert response.status_code == 200
    data = response.json()
    assert data["selected"] == "openmeteo"
    assert data["sources"]["yandex"]["reason"] == "неверное время"
    assert "generated_at" not in data["sources"]["yandex"]


def test_shifted_page_cannot_replace_saved_forecast(client_, monkeypatch):
    url = "/weather/api/weather"
    first = client_.get(url).json()
    assert first["selected"] == "yandex"
    original = service._yandex

    async def delayed(*args):
        page, error = await original(*args)
        page.first_hour -= 10800
        page.generated_at -= 10800
        return page, error

    async def unavailable(*args):
        return {}

    monkeypatch.setattr(service, "_yandex", delayed)
    monkeypatch.setattr(openmeteo, "fetch", unavailable)
    monkeypatch.setattr(service._cache, "get_fresh", lambda key: None)
    saved = client_.get(url).json()
    assert saved["health"]["status"] == "stale"
    assert saved["sources"] == first["sources"]
    assert saved["fetched_at"] == first["fetched_at"]


def test_directory_sizes_match_the_contract(client_, monkeypatch):
    from typing import get_args

    from app import cities
    from app.contract import Region
    from app.sources import geocode
    from tools.export_openapi import browser_schema

    extra = dataclasses.replace(cities.default(), slug="extra-demo", name="Extra", name_en="Extra")
    monkeypatch.setitem(cities.REGISTRY, extra.slug, extra)
    assert browser_schema() == SCHEMA
    sample = SCHEMA["paths"]["/api/cities"]["get"]["responses"]["200"]
    assert len(sample["content"]["application/json"]["example"]["capitals"]) == 8
    models = SCHEMA["components"]["schemas"]
    props = models["Cities"]["properties"]
    assert "maxItems" not in props["cities"]
    sizes = []
    for region in (None, *get_args(Region)):
        params = {"region": region} if region else {}
        body = client_.get("/weather/api/cities", params=params).json()
        assert {item["slug"] for item in body["cities"]} == set(cities.REGISTRY)
        assert body["capitals"] == geocode.capitals(region)
        sizes.append(len(body["capitals"]))
    assert sizes[0] == 8
    assert max(sizes) == props["capitals"]["maxItems"]
    assert models["SearchResults"]["properties"]["results"]["maxItems"] == 8


@pytest.mark.parametrize(("unique", "partial"), [(8, False), (9, False), (9, True)])
def test_search_reports_only_local_truncation(client_, monkeypatch, unique, partial):
    from app.sources import geocode

    asked = []

    async def candidates(client, q, lang):
        asked.append(lang)
        if partial and lang == "en":
            return None
        rows = [{"id": i, "latitude": i, "longitude": 20, "name": f"Candidate {i}",
                 "population": 100 - i} for i in range(1, unique + 1)]
        return [rows[0], *rows]

    monkeypatch.setattr(geocode, "_ask", candidates)
    monkeypatch.setattr(geocode, "_cache", geocode.TTLCache(ttl_s=60, grace_s=60))
    for _ in range(2):
        response = client_.get("/weather/api/search?q=candidate")
        assert response.status_code == 200
        data = response.json()
        assert data["truncated"] is (unique > 8)
        assert [row["name"] for row in data["results"]] == [f"Candidate {i}" for i in range(1, 9)]
    assert len(asked) == (4 if partial else 2)


@pytest.mark.parametrize("bad", [[None], "invalid", {"current": ["temperature_2m"], "timezone": "Asia/Thimphu"}])
def test_bad_grid_can_fall_back_to_saved_data_or_return_down(client_, monkeypatch, bad):
    monkeypatch.setattr(service, "cold", service.Budget(60, burst=3))
    grid = {"timezone": "Asia/Thimphu",
            "current": {"time": service.local_now("UTC").isoformat(), "temperature_2m": 10}}

    async def fetch(*args):
        return grid

    monkeypatch.setattr(openmeteo, "fetch", fetch)
    url = "/weather/api/weather?lat=27.47&lon=89.64&exact=true"
    first = client_.get(url).json()
    assert first["selected"] == "openmeteo"
    grid = bad
    monkeypatch.setattr(service._cache, "get_fresh", lambda key: None)
    saved = client_.get(url)
    assert saved.status_code == 200 and saved.json()["health"]["status"] == "stale"
    assert saved.json()["sources"] == first["sources"]
    service.invalidate()
    cold = client_.get(url)
    assert cold.status_code == 503 and cold.json()["health"]["status"] == "down"
    if isinstance(bad, dict):
        assert cold.json()["place"]["tz"] == "Asia/Thimphu"


def test_debug_download_preserves_body_without_rendering_or_caching(client_, monkeypatch):
    body = "<!doctype html><title>Погода</title>\r\n"

    async def recorded(*args):
        return body

    monkeypatch.setattr(yandex_html, "fetch_html", recorded)
    headers = with_debug_token(monkeypatch)
    response = client_.get("/weather/api/debug/raw", headers=headers)
    assert response.status_code == 200 and response.content == body.encode()
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.headers["content-disposition"] == 'attachment; filename="current.html"'
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


def test_debug_success_and_failures_are_never_stored(client_, monkeypatch, caplog):
    base = "/weather/api/debug/"
    with_debug_token(monkeypatch, "")
    disabled = client_.get(base + "raw")
    headers = with_debug_token(monkeypatch)
    for result, status in (
        (disabled, 404),
        (client_.get(base + "raw"), 403),
        (client_.get(base + "raw?lat=invalid", headers=headers), 400),
        (client_.get(base + "selftest", headers=headers), 200),
        (client_.post(base + "flush", headers=headers), 200),
    ):
        assert result.status_code == status
        assert result.headers["cache-control"] == "no-store"

    async def failed(*args):
        raise RuntimeError("private-message")

    monkeypatch.setattr(yandex_html, "fetch_html", failed)
    result = client_.get(base + "raw", headers=headers)
    assert result.status_code == 500 and result.headers["cache-control"] == "no-store"
    assert "private-message" not in result.text + caplog.text


def test_short_failure_messages_are_not_public_reasons():
    assert service._reason("private-message") == "недоступен"
    for reason in ("нет города", "нет подключения"):
        assert service._reason(reason) == reason


def test_transport_diagnostics_use_response_status_only(client_, monkeypatch):
    import httpx2

    async def fail(*args, **kwargs):
        request = httpx2.Request("GET", "https://example.invalid/private-marker/403")
        raise httpx2.HTTPStatusError("private-marker 403", request=request, response=httpx2.Response(429))

    monkeypatch.setattr(yandex_html, "fetch_html", fail)
    headers = with_debug_token(monkeypatch)
    response = client_.get("/weather/api/debug/selftest", headers=headers)
    assert "private-marker" not in response.text
    stages = response.json()["stages"]
    assert stages and all(stage["fetch"]["error"] == "HTTP 429" for stage in stages.values())
    forecast = client_.get("/weather/api/weather")
    assert "private-marker" not in forecast.text
    assert forecast.json()["sources"]["yandex"]["reason"] == "слишком часто"
    assert service._reason("path/403/") == "недоступен"
    diagnostic = client_.get("/weather/api/weather", headers=headers)
    assert "private-marker" not in diagnostic.text
    assert "HTTP 429" in str(diagnostic.json()["sources"]["yandex"]["detail"])


def test_forecast_budget_leaves_room_for_the_browser():
    script = (ROOT / "frontend/src/main.ts").read_text()
    timeout = int(re.search(r"const WEATHER_TIMEOUT = ([0-9_]+)", script).group(1))
    assert 0 < service.FORECAST_BUDGET_S * 1000 <= timeout - 5000


def test_slow_page_sources_leave_the_first_grid_available(client_, monkeypatch):
    import asyncio

    stopped = set()

    def delayed(name):
        async def fetch(*args, **kwargs):
            try:
                await asyncio.sleep(5)
            finally:
                stopped.add(name)
        return fetch

    monkeypatch.setattr(service, "FORECAST_BUDGET_S", 0.25)
    monkeypatch.setattr(yandex_html, "fetch_html", delayed("yandex"))
    monkeypatch.setattr(service, "fetch_gismeteo", delayed("gismeteo"))
    monkeypatch.setattr(openmeteo, "local_window", delayed("window"))
    response = client_.get("/weather/api/weather")
    assert response.status_code == 200
    assert response.json()["selected"] == "openmeteo"
    assert response.json()["health"]["status"] == "degraded"
    assert stopped == {"yandex", "gismeteo", "window"}
    assert response.elapsed.total_seconds() < 3


def test_forecast_deadline_preserves_cache_or_returns_503(client_, monkeypatch):
    import asyncio

    async def stalled(*args, **kwargs):
        await asyncio.sleep(5)

    url = "/weather/api/weather"
    first = client_.get(url).json()
    monkeypatch.setattr(service, "FORECAST_BUDGET_S", 0.15)
    monkeypatch.setattr(yandex_html, "fetch_html", stalled)
    monkeypatch.setattr(service, "fetch_gismeteo", stalled)
    monkeypatch.setattr(openmeteo, "fetch", stalled)
    monkeypatch.setattr(service._cache, "get_fresh", lambda key: None)
    saved = client_.get(url).json()
    assert saved["health"]["status"] == "stale"
    assert saved["fetched_at"] == first["fetched_at"]
    service.invalidate()
    cold = client_.get(url)
    assert cold.status_code == 503
    assert cold.headers["Retry-After"] == "60"
    assert cold.json()["health"]["status"] == "down"


def test_waiter_deadline_and_cancellation_leave_the_owner_alone(client_, monkeypatch):
    import asyncio

    from app import cities

    async def check():
        place = cities.default()
        started = asyncio.Event()
        resume = asyncio.Event()
        original = openmeteo.fetch

        async def pause(*args):
            started.set()
            await resume.wait()
            return await original(*args)

        monkeypatch.setattr(openmeteo, "fetch", pause)
        owner = asyncio.create_task(service.get_weather(place))
        await asyncio.wait_for(started.wait(), 2)
        waiter = asyncio.create_task(service.get_weather(place))
        await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        monkeypatch.setattr(service, "FORECAST_BUDGET_S", 0.05)
        failed = await asyncio.wait_for(service.get_weather(place), 1)
        assert failed.health.status is service.Status.DOWN
        assert service._down.get_fresh(place.slug) is None
        assert not owner.done()
        resume.set()
        result = await owner
        assert result.sources["openmeteo"].available
        assert (await service.get_weather(place)).selected == result.selected

    asyncio.run(check())


def test_cancelled_owner_cannot_leave_a_short_budget_failure_in_cache(client_, monkeypatch):
    import asyncio

    from app import cities

    async def stalled(*args, **kwargs):
        await asyncio.sleep(5)

    async def check():
        place = cities.default()
        started = asyncio.Event()
        original = openmeteo.fetch

        async def pause(*args):
            started.set()
            await stalled()

        monkeypatch.setattr(yandex_html, "fetch_html", stalled)
        monkeypatch.setattr(service, "fetch_gismeteo", stalled)
        monkeypatch.setattr(openmeteo, "fetch", pause)
        owner = asyncio.create_task(service.get_weather(place))
        await asyncio.wait_for(started.wait(), 2)
        monkeypatch.setattr(service, "FORECAST_BUDGET_S", 0.3)
        waiter = asyncio.create_task(service.get_weather(place))
        await asyncio.sleep(0.1)
        owner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await owner
        assert (await asyncio.wait_for(waiter, 1)).health.status is service.Status.DOWN
        assert service._down.get_fresh(place.slug) is None
        monkeypatch.setattr(openmeteo, "fetch", original)
        assert (await service.get_weather(place)).selected == "openmeteo"

    asyncio.run(check())


@pytest.mark.parametrize("during", [True, False])
def test_slow_failure_cannot_extend_the_last_forecast_grace_period(client_, monkeypatch, during):
    from app import cities

    url = "/weather/api/weather"
    first = client_.get(url).json()
    key = cities.default().slug
    entry = service._cache.get_stale(key)
    monkeypatch.setattr(service._cache, "get_fresh", lambda key: None)

    async def no_data(*args, **kwargs):
        if during:
            entry.stored_at -= service._cache.grace_s + 2
        return None

    async def no_page(*args, **kwargs):
        return None, "timeout"

    monkeypatch.setattr(service, "_yandex", no_page)
    monkeypatch.setattr(service, "fetch_gismeteo", no_page)
    monkeypatch.setattr(openmeteo, "fetch", no_data)
    if during:
        assert client_.get(url).status_code == 503
        return
    stale = client_.get(url).json()
    assert stale["health"]["status"] == "stale"
    assert stale["fetched_at"] == first["fetched_at"]
    entry.stored_at -= service._cache.grace_s + 2
    assert service._down.get_fresh(key) is not None
    assert client_.get(url).status_code == 503


def test_day_page_for_a_different_city_is_never_cached(client_, monkeypatch):
    # The captured Yoshkar-Ola page has the exact date we request for Kazan.
    raw = (ROOT / "tests/fixtures/ya-day5.html").read_text()
    date = re.search(r'dateTime="(\d{4}-\d\d-\d\d)T', raw).group(1)
    today = service.local_now("Europe/Moscow").date().isoformat()
    calls = []

    async def wrong_city(client, url):
        calls.append(url)
        return raw.replace(f"{date}T", f"{today}T")

    monkeypatch.setattr(yandex_html, "fetch_html", wrong_city)
    url = f"/weather/api/day?city=kazan&date={today}"
    for _ in range(2):
        response = client_.get(url)
        assert response.status_code == 503
        assert int(response.headers["Retry-After"]) > 0
        assert response.json() == {"detail": "Day detail unavailable"}
    assert len(calls) == 1
    assert service._days.get_fresh(f"kazan|{today}") is None


def test_search_deadline_keeps_one_language_and_does_not_cache_partial_results(client_, monkeypatch):
    import asyncio

    from app.sources import geocode

    asked = []

    async def slow(client, q, lang):
        asked.append(lang)
        if lang == "ru" or q == "testmissing":
            await asyncio.sleep(5)
        return [{"name": "Lyon", "country": "France", "latitude": 45.75, "longitude": 4.85, "id": 2996944}]

    monkeypatch.setattr(geocode, "_ask", slow)
    monkeypatch.setattr(geocode, "FORECAST_BUDGET_S", 0.05)
    monkeypatch.setattr(geocode, "_cache", geocode.TTLCache(ttl_s=60, grace_s=60))
    monkeypatch.setattr(service.cold, "take", lambda **kwargs: True)
    for _ in range(2):
        result = client_.get("/weather/api/search?q=lyon")
        assert result.json()["results"][0]["name"] == "Lyon"
    assert sorted(asked) == ["en", "en", "ru", "ru"]
    failed = client_.get("/weather/api/search?q=testmissing")
    assert failed.status_code == 503
    assert failed.headers["Retry-After"] == "60"


def test_day_deadline_records_a_failed_load_once(client_, monkeypatch):
    import asyncio

    calls = []

    async def slow(*args, **kwargs):
        calls.append(1)
        await asyncio.sleep(5)

    monkeypatch.setattr(service.yandex_day, "load", slow)
    monkeypatch.setattr(service, "FORECAST_BUDGET_S", 0.05)
    for _ in range(2):
        failed = client_.get(f"/weather/api/day?city=kazan&date={RECORDED}")
        assert failed.status_code == 503
        assert int(failed.headers["Retry-After"]) >= 600
    assert len(calls) == 1


def test_day_waiter_timeout_does_not_poison_the_cache(client_, monkeypatch):
    import asyncio
    import weakref

    from app import cities

    monkeypatch.setattr(service, "_locks", weakref.WeakValueDictionary())

    async def check():
        place = cities.default()
        started = asyncio.Event()
        resume = asyncio.Event()
        original = service.yandex_day.load

        async def pause(*args, **kwargs):
            started.set()
            await resume.wait()
            return await original(*args, **kwargs)

        monkeypatch.setattr(service.yandex_day, "load", pause)
        owner = asyncio.create_task(service.get_day(place, RECORDED))
        await asyncio.wait_for(started.wait(), 2)
        monkeypatch.setattr(service, "FORECAST_BUDGET_S", 0.05)
        with pytest.raises(service.DayUnavailable) as failure:
            await asyncio.wait_for(service.get_day(place, RECORDED), 1)
        assert failure.value.retry_after == 1
        assert service._days_missing.get_fresh(f"{place.slug}|{RECORDED}") is None
        resume.set()
        result = await owner
        assert result.hours
        assert await service.get_day(place, RECORDED) == result

    asyncio.run(check())


def test_day_waiter_gets_the_lock_but_no_time_to_finish(client_, monkeypatch):
    import asyncio
    import weakref

    from app import cities

    monkeypatch.setattr(service, "_locks", weakref.WeakValueDictionary())

    async def check():
        place = cities.default()
        started = asyncio.Event()
        retry = asyncio.Event()

        async def pause(*args, **kwargs):
            (retry if started.is_set() else started).set()
            await asyncio.sleep(5)

        monkeypatch.setattr(service.yandex_day, "load", pause)
        owner = asyncio.create_task(service.get_day(place, RECORDED))
        await asyncio.wait_for(started.wait(), 2)
        monkeypatch.setattr(service, "FORECAST_BUDGET_S", 0.3)
        waiter = asyncio.create_task(service.get_day(place, RECORDED))
        await asyncio.sleep(0)
        owner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await owner
        with pytest.raises(service.DayUnavailable) as failure:
            await asyncio.wait_for(waiter, 1)
        assert retry.is_set()
        assert failure.value.retry_after == 1
        assert service._days_missing.get_fresh(f"{place.slug}|{RECORDED}") is None

    asyncio.run(check())


def test_geocoder_validates_before_join_and_cache(client_, monkeypatch):
    import httpx2

    from app.sources import geocode

    city = {"id": 45, "name": "Testville", "latitude": 20, "longitude": 30}
    bad = [None, *[{**city, field: value} for field, value in (
        ("latitude", True), ("longitude", False), ("id", True), ("latitude", 91),
        ("longitude", -181), ("name", " "), ("country", []), ("admin1", 1),
    )]]
    answers = {"ru": bad, "en": bad}

    async def fake_get(self, url, params, **kwargs):
        return httpx2.Response(200, request=httpx2.Request("GET", url),
                               json={"results": answers[params["language"]]})

    monkeypatch.setattr(geocode, "_cache", geocode.TTLCache(ttl_s=60, grace_s=60))
    monkeypatch.setattr(httpx2.AsyncClient, "get", fake_get)
    url = "/weather/api/search?q=testville"
    assert client_.get(url).status_code == 503
    answers["ru"] = []
    answers["en"] = [*bad, dict(city, registry="kazan", aliases=True, population="unknown")]
    hit, = client_.get(url).json()["results"]
    assert hit["name"] == "Testville" and not hit.get("registered")
    answers["en"] = [dict(city, name="Recovered")]
    assert client_.get(url).json()["results"][0]["name"] == "Recovered"
    answers["en"] = []
    assert client_.get(url + "empty").json()["results"] == []
