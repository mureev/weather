"""FastAPI routes, security headers, static mount.

Everything hangs off `BASE_PATH` (default `/weather`) so the app can live as a
subsection of an existing site without a single hardcoded path anywhere else.
Set `BASE_PATH=""` and the same image serves a bare subdomain.

The header block is not decoration. `default-src 'self'` is what makes the
privacy claim true rather than aspirational: it is a browser-enforced guarantee
that no byte of this page comes from anywhere but this origin, so no third
party -- not a CDN, not a font host, and above all not a map-tile server -- ever
sees the phone's IP alongside a location. `geolocation=(self)` keeps the GPS
button working while denying it to anything embedded.
"""

from __future__ import annotations

import datetime
import hmac
import json
import logging
import mimetypes
import re
import time
from dataclasses import asdict
from pathlib import Path
from typing import cast

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from . import cities, logs
from .config import settings
from .contract import (
    SEARCH_LIMIT,
    Cities,
    DayDetail,
    Forecast,
    QueryError,
    Region,
    SearchQuota,
    SearchResults,
    Source,
)
from .http import transport_failure
from .models import Status, prune
from .service import (
    ORDER,
    DayUnavailable,
    RateLimitedForecast,
    cache_stats,
    client,
    cold,
    get_day,
    get_weather,
    invalidate,
)
from .source_credits import CREDIT_SITES, CREDITS, Lang, render_credits
from .sources import geocode
from .version import BUILD, SHELL, info

logs.configure()
logging.basicConfig(level=getattr(logging, settings.log_level.upper(), 20),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("yw")

STATIC = Path(__file__).resolve().parent.parent / "static"
BASE = settings.base_path

# The slim runtime can have no system mapping for WebP. The worker caches
# illustrations only when their response has the image media type.
mimetypes.add_type("image/webp", ".webp")

app = FastAPI(title="CM Weather", docs_url=None, redoc_url=None, openapi_url=None)

# Compression, and it is not a micro-optimisation. Measured on the real
# payloads: the weather JSON goes 22.8 kB -> 2.5 kB (89% -- it is a very
# repetitive document), the shell HTML 32 kB -> 11 kB, the script 29 kB ->
# 11 kB. A cold load drops from about 103 kB to about 28 kB, which on a phone
# on mobile data is the difference between "instant" and "loading".
#
# Nothing in front of us was doing it: nginx-proxy's vhost block for /weather/
# has no gzip directive, so every byte was going out raw.
#
# `minimum_size` because compressing a 200-byte 304 or a short error costs more
# than it saves, and BREACH is not a concern here for the usual reason: the
# responses contain no secret to extract. There is no session, no CSRF token
# and no auth material anywhere in the payload.
app.add_middleware(GZipMiddleware, minimum_size=800, compresslevel=6)

api = APIRouter()

CSP = (
    "default-src 'self'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'; "
    "object-src 'none'"
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    diagnostic = request.url.path.startswith(f"{BASE}/api/debug/")
    try:
        resp: Response = await call_next(request)
    except Exception as error:
        if not diagnostic:
            raise
        log.error("diagnostic failed: %s", type(error).__name__)
        resp = JSONResponse({"detail": "Diagnostic unavailable"}, status_code=500)
    if diagnostic:
        resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Permissions-Policy"] = (
        "geolocation=(self), camera=(), microphone=(), interest-cohort=()"
    )
    resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    return resp


# --- API -------------------------------------------------------------------

RETRY_HEADERS = {"Retry-After": "60"}


@app.exception_handler(RequestValidationError)
async def invalid_query(_request: Request, _error: RequestValidationError):
    # The default validation body repeats the submitted location or search.
    return JSONResponse({"detail": "Invalid query parameters"}, status_code=400)


def _resolve(city: str | None, lat: float | None, lon: float | None, *, exact: bool = False):
    """Resolve forecasts, day detail and credits with the same location rules."""
    if (lat is None) != (lon is None):
        raise HTTPException(400, "Both coordinates are required")
    if lat is not None and lon is not None:
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise HTTPException(400, "coordinates out of range")
        # A GPS fix can use a nearby verified slug. A named search result
        # needs the selected coordinates even when another town is nearby.
        nearby = None if exact else cities.nearest(lat, lon)
        return nearby or cities.ad_hoc(lat, lon)
    if city:
        place = cities.get(city)
        if place is None:
            raise HTTPException(404, "unknown city")
        return place
    return cities.default()


@api.get("/credits", include_in_schema=False)
async def source_index(lang: Lang = "ru"):
    return HTMLResponse(render_credits(BASE, lang, None, None))


@api.get("/credits/link/{site}", include_in_schema=False)
async def credit_website(site: str):
    target = CREDIT_SITES.get(site)
    if target is None:
        raise HTTPException(404, "Unknown credit link")
    return RedirectResponse(target)


@api.get("/credits/{provider}", include_in_schema=False)
async def source_page(provider: str, lang: Lang = "ru", city: str | None = None,
                         lat: float | None = None, lon: float | None = None, exact: bool = False):
    if provider not in CREDITS:
        raise HTTPException(404, "Unknown provider")
    has_place = bool(city) or lat is not None or lon is not None
    place = _resolve(city, lat, lon, exact=exact) if has_place else None
    headers = {"Cache-Control": "no-store"} if lat is not None else None
    return HTMLResponse(render_credits(BASE, lang, cast(Source, provider), place), headers=headers)


BAD_QUERY = {400: {"model": QueryError}}
PLACE_ERRORS = {**BAD_QUERY, 404: {"model": QueryError}}
RETRY = {"Retry-After": {"description": "Seconds before retrying", "required": True,
                         "schema": {"type": "integer", "minimum": 1}}}


@api.get("/api/weather", response_model=Forecast, responses={
    **PLACE_ERRORS,
    429: {"model": Forecast, "headers": RETRY},
    503: {"model": Forecast, "headers": RETRY},
})
async def weather(request: Request,
                  city: str | None = None,
                  lat: float | None = None,
                  lon: float | None = None,
                  exact: bool = False,
                  force: bool = False):
    """One normalized shape, carrying every source.

    Connected sources are fetched at the same moment and shipped together, so
    the switcher in the UI is a client-side choice with no refetch -- and, more
    importantly, so that comparing them compares like with like.

    `force` skips the cache, and the cache is the whole of this app's manners
    upstream: one fetch per source per city per ten minutes, however many
    people are asking. Honoured for anyone, it would let a stranger spend a
    full round of upstream fetches, from the server's address, on every
    request they cared to send. So it takes the debug token, the same one the
    debug routes take. Without it, `force` is accepted and ignored and the
    answer comes from the cache like any other -- which is also what the app's
    own refresh button gets, since it carries no token.

    The token also brings the server's notes along: `health.detail` and each
    source's `detail`, which everyone else is spared (`Weather.to_dict`,
    DECISIONS.md §38). That answer is `no-store`, so no cache between here
    and the caller keeps a copy to hand the next visitor.
    """
    token = _has_token(request)
    # A fresh ID per explicit tap joins a report on the device to these log
    # lines. Keep the trace to the validated ID, response outcome and timing.
    choice = request.headers.get("X-Weather-Choice", "")
    traced = not token and re.fullmatch(r"[a-f0-9]{12}", choice) is not None
    started = time.monotonic() if traced else 0
    if traced:
        log.info("weather_choice id=%s received", choice)
    status, health = 500, "-"
    try:
        place = _resolve(city, lat, lon, exact=exact)
        w = await get_weather(place, force=force and token)
        health = w.health.status.value
        headers = {"Cache-Control": "no-store" if token else "no-cache"}
        status = 200
        if w.health.status is Status.DOWN:
            status = 429 if isinstance(w, RateLimitedForecast) else 503
            headers.update(RETRY_HEADERS)
        response = JSONResponse(w.to_dict(detail=token), status_code=status, headers=headers)
        return response
    except HTTPException as error:
        status = error.status_code
        raise
    finally:
        if traced:
            log.info("weather_choice id=%s status=%d health=%s duration_ms=%d", choice,
                     status, health, round((time.monotonic() - started) * 1000))


@api.get("/api/day", response_model=DayDetail, responses={
    **PLACE_ERRORS,
    204: {"description": "No source detail"},
    503: {"model": QueryError, "headers": RETRY},
})
async def day_detail(date: str,
                     city: str | None = None,
                     lat: float | None = None,
                     lon: float | None = None,
                     exact: bool = False):
    """Yandex Weather details for one day. Apply them only to the Yandex forecast.

    Fetched on demand rather than shipped with the forecast, and that is a
    deliberate trade rather than an optimisation: Yandex publishes a page per
    day, so ten days is ten requests against the one this app spends per source
    per city per ten minutes. Multiplying the whole upstream footprint tenfold
    to deepen one tab is the wrong shape. So the request happens when somebody
    opens a day, is cached for the usual ten minutes, and *nothing depends on
    it* -- the day screen renders from the main payload first and takes this as
    an upgrade if it arrives. 204 when there is none, which is a real answer
    and not an error: a GPS fix has no addressable page, and neither does a
    date outside the ten.
    """
    place = _resolve(city, lat, lon, exact=exact)
    try:
        want = datetime.date.fromisoformat(date)
    except (TypeError, ValueError):
        raise HTTPException(400, "date must be yyyy-mm-dd") from None

    try:
        got = await get_day(place, want)
    except DayUnavailable as error:
        raise HTTPException(503, "Day detail unavailable", headers={
            "Retry-After": str(error.retry_after), "Cache-Control": "no-store",
        }) from None
    if got is None:
        return Response(status_code=204)
    return JSONResponse({"day": prune(asdict(got))},
                        headers={"Cache-Control": "no-cache"})


@api.get("/api/cities", response_model=Cities, responses=BAD_QUERY)
async def city_list(region: Region | None = None):
    return {"default": settings.default_city,
            "cities": [{"slug": p.slug, "name": p.name, "name_en": p.name_en}
                       for p in cities.listing()],
            "capitals": geocode.capitals(region)}


@api.get("/api/search", response_model=SearchResults, responses={
    **BAD_QUERY,
    429: {"model": SearchQuota, "headers": RETRY},
    503: {"model": SearchResults, "headers": RETRY},
})
async def search(q: str = Query(min_length=2, max_length=64)):
    async with client() as c:
        try:
            # Search shares the upstream budget and leaves capacity for the
            # forecast someone asks for after finding a city.
            # One extra unique candidate reveals a cut after ranking and deduplication.
            found = await geocode.search(c, q, limit=SEARCH_LIMIT + 1,
                                         allow_fetch=lambda: cold.take(reserve=5))
        except geocode.Unavailable as exc:
            logs.log_fallback("main.search", exc, warn=True)
            return JSONResponse({"results": []}, status_code=503, headers=RETRY_HEADERS)
    if found is None:
        # The cold-fetch budget is spent (`COLD_FETCHES_PER_HOUR`). `results`
        # stays a list, which is all the client reads.
        return JSONResponse({"results": [], "detail": "слишком часто"},
                            status_code=429, headers=RETRY_HEADERS)
    return {"results": found[:SEARCH_LIMIT], "truncated": len(found) > SEARCH_LIMIT}


@api.get("/api/health")
async def health_retired():
    """Retired 2026-10-02 (DECISIONS.md §38), and answering 410 on purpose
    rather than falling through to the static mount's 404.

    It told anyone who asked what the server tells itself -- each source's
    error text, and the route that reached Gismeteo, which names a proxy by
    host and port whenever one is configured -- and nothing outside this
    repository read it: the server's deploy check asks for the page and
    `/api/version`, the image's HEALTHCHECK asks `/healthz`. What it said
    that anyone may know is in every `/api/weather` payload.

    A 404 here is also what a wrong BASE_PATH or a proxy that never reached
    the app would answer, so anything still asking -- an old checkout's `make
    status`, a monitor set up by hand -- would take the retirement for an
    outage. Only the app can answer 410: "this is up, ask over there". It
    does no work to say so, and touches neither the cache nor an upstream.
    """
    return JSONResponse({"retired": "2026-10-02",
                         "build": f"{BASE}/api/version",
                         "sources": f"{BASE}/api/weather"},
                        status_code=410)


# --- debug (token-gated) ---------------------------------------------------

def _has_token(request: Request) -> bool:
    """Does this request carry the configured debug token?

    `hmac.compare_digest` rather than `!=`, so how long the comparison takes
    says nothing about how much of a guess was right, and the token cannot be
    recovered a character at a time from response timings. And no token
    configured means nobody holds one: without that first check, an empty
    header would match an empty setting.
    """
    expected = settings.debug_token
    if not expected:
        return False
    given = request.headers.get("X-Debug-Token", "")
    return hmac.compare_digest(given.encode(), expected.encode())


def _require_token(request: Request) -> None:
    if not settings.debug_token:
        raise HTTPException(404)
    if not _has_token(request):
        raise HTTPException(403, "bad debug token")


@api.get("/api/debug/raw")
async def debug_raw(request: Request, city: str | None = None,
                    lat: float | None = None, lon: float | None = None):
    """Dump the upstream HTML verbatim, so a fixture can be re-recorded from
    the box that actually does the fetching. This is the maintenance loop: save
    it into tests/fixtures, run pytest, and the diff says exactly which
    assumption broke."""
    _require_token(request)
    from .sources.yandex_html import fetch_html, urls_for

    place = (cities.ad_hoc(lat, lon) if lat is not None and lon is not None
             else (cities.get(city) if city else cities.default()))
    if place is None:
        raise HTTPException(404, "unknown city")
    async with client() as c:
        html_text = await fetch_html(c, urls_for(place)[0])
    # Preserve the fixture bytes without serving a provider page as our own.
    return Response(html_text, media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="current.html"'})


@api.get("/api/debug/selftest")
async def debug_selftest(request: Request, city: str | None = None):
    """Fetch, parse and validate reported separately, with the rule that
    answered for each field. You learn *where* the break is, not that there is
    one."""
    _require_token(request)
    from .extract import check_identity, parse
    from .sources.yandex_html import fetch_html, urls_for

    place = cities.get(city) if city else cities.default()
    if place is None:
        raise HTTPException(404, "unknown city")
    out: dict = {"place": place.slug, "stages": {}}
    t0 = time.time()
    async with client() as c:
        for url in urls_for(place):
            stage: dict = {"url": url}
            try:
                html_text = await fetch_html(c, url)
                stage["fetch"] = {"ok": True, "bytes": len(html_text),
                                  "ms": int((time.time() - t0) * 1000)}
            except Exception as e:
                logs.log_fallback("main.debug_selftest.fetch", e, warn=True)
                stage["fetch"] = {"ok": False, "error": transport_failure(e)}
                out["stages"][url] = stage
                continue
            try:
                got = parse(html_text)
                stage["parse"] = {
                    "ok": True,
                    "identity": got.ident.__dict__,
                    "identity_check": check_identity(got.ident),
                    "provenance": got.provenance,
                    "days": len(got.daily), "hours": len(got.hourly),
                    "current": got.current.__dict__ if got.current else None,
                    "nowcast": got.nowcast,
                }
            except Exception as e:
                logs.log_fallback("main.debug_selftest.parse", e, warn=True)
                stage["parse"] = {"ok": False, "error": str(e)}
            out["stages"][url] = stage
    out["cache"] = cache_stats()
    return out


@api.post("/api/debug/flush")
async def debug_flush(request: Request, city: str | None = None):
    _require_token(request)
    invalidate(city)
    return {"flushed": city or "all"}


# --- static ----------------------------------------------------------------

@api.get("/manifest.webmanifest")
async def manifest(lang: str | None = None):
    # The installed app's name, in the language the page chose on the device:
    # app.js points the manifest link at `?lang=en` when it is speaking
    # English. Asked for by the page, never inferred from a header.
    name = "Weather" if lang == "en" else "Погода"
    return JSONResponse({
        "name": name,
        "short_name": name,
        "start_url": f"{BASE}/",
        "scope": f"{BASE}/",
        "display": "standalone",
        # Both must equal the critical-CSS colour at the top of index.html and
        # `--sky1`'s default. iOS generates the standalone launch screen from
        # `background_color`, so any disagreement here is a visible flash
        # between the splash and the default canvas. The device's appearance
        # determines the foreground palette after launch (§47).
        "background_color": "#202633",
        "theme_color": "#202633",
        "lang": "en" if lang == "en" else "ru",
        "icons": [
            {"src": f"{BASE}/icons/icon-192.png?v=sun", "sizes": "192x192",
             "type": "image/png", "purpose": "any"},
            {"src": f"{BASE}/icons/icon-512.png?v=sun", "sizes": "512x512",
             "type": "image/png", "purpose": "any"},
            {"src": f"{BASE}/icons/icon-maskable.png?v=sun", "sizes": "512x512",
             "type": "image/png", "purpose": "maskable"},
        ],
    }, media_type="application/manifest+json")


@api.get("/sw.js")
async def service_worker():
    """Served from the app root so its scope covers the whole subsection.

    The shell hash is substituted here rather than stored in the file, so the
    cache version can never drift from the thing it is meant to version.
    """
    body = (STATIC / "sw.js").read_text(encoding="utf-8") \
        .replace("__SHELL_VERSION__", f"yw-{SHELL}") \
        .replace("__BUILD_VERSION__", json.dumps(BUILD))
    return Response(body, media_type="application/javascript",
                    headers={"Cache-Control": "no-cache",
                             "Service-Worker-Allowed": f"{BASE}/"})


@api.get("/api/version")
async def version():
    return info()


@api.get("/config.js")
async def config_js():
    body = (f'window.YW_BASE={BASE!r};'
            f'window.YW_GEO={"true" if settings.allow_geolocation else "false"};'
            f'window.YW_PRECISION={settings.coord_precision};'
            f'window.YW_SOURCES={list(ORDER)!r};'
            f'window.YW_CREDIT_NAMES={json.dumps({key: credit.name for key, credit in CREDITS.items()}, ensure_ascii=False)};'
            f'window.YW_BUILD={BUILD!r};')
    return Response(body, media_type="application/javascript",
                    headers={"Cache-Control": "no-cache"})


@api.get("/")
async def index():
    return FileResponse(STATIC / "index.html",
                        headers={"Cache-Control": "no-cache"})


# How long a browser may keep each kind of asset without asking again.
#
# The shell revalidates every time: it is unhashed, so a cached copy that never
# checks is a device pinned to an old build for ever -- the exact bug the
# derived service-worker version exists to prevent, reintroduced one layer up.
# Revalidation is cheap: an unchanged file answers 304 in a couple of hundred
# bytes, and the service worker means it usually is not asked at all.
#
# Icons are different. They are content, not code, they change roughly never,
# and nothing depends on them being current. A week costs one request a week.
_CACHE_BY_SUFFIX = {
    ".png": "public, max-age=604800",
    ".ico": "public, max-age=604800",
    ".svg": "public, max-age=604800",
    # Scene URLs include their artwork revision, independent of shell builds.
    ".webp": "public, max-age=604800, immutable",
    ".woff2": "public, max-age=604800, immutable",
}


@app.middleware("http")
async def cache_headers(request: Request, call_next):
    """Starlette's StaticFiles sends ETag and Last-Modified but no
    Cache-Control, which leaves the decision to browser heuristics. Being
    explicit is free and makes the behaviour the same everywhere."""
    response = await call_next(request)
    if "cache-control" not in response.headers:
        suffix = Path(request.url.path).suffix
        response.headers["Cache-Control"] = _CACHE_BY_SUFFIX.get(suffix, "no-cache")
    return response


app.include_router(api, prefix=BASE)


@app.get("/")
async def root_redirect():
    return RedirectResponse(f"{BASE}/" if BASE else "/index.html")


@app.get("/healthz")
async def liveness():
    """For the container runtime. Says only that the process is up, which is
    all a liveness probe should ever claim: one that asked the sources would
    restart the container whenever the weather sites have a bad hour, which no
    restart can fix."""
    return {"ok": True}


# Last: a mount at `{BASE}/` matches every path beneath it, so with an empty
# BASE_PATH anything registered after it -- /healthz included -- was a 404.
app.mount(f"{BASE}/", StaticFiles(directory=STATIC, html=True), name="static")
