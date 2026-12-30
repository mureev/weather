"""City search with a local capital directory and the Open-Meteo geocoder.

Every upstream query asks in Russian and English and merges by GeoNames ID.
The language of the phone never decides which requests go upstream.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
from pathlib import Path
from typing import Any

import httpx2

from .. import cities
from ..cache import TTLCache
from ..config import FORECAST_BUDGET_S, settings
from ..contract import Region, SearchCity
from ..models import Place
from ..ru_text import latin

log = logging.getLogger(__name__)

Row = dict[str, Any]
_cache: TTLCache[list[Row]] = TTLCache(ttl_s=7 * 86400, grace_s=30 * 86400)
_CAPITALS: list[Row] = json.loads(
    Path(__file__).resolve().parents[1].joinpath("capitals.json").read_text(encoding="utf-8")
)
_FEATURED = ("GB", "EG", "JP", "MX", "KE", "BR", "AU", "NZ")
_BY_COUNTRY = {r["country_code"]: r for r in _CAPITALS if r.get("capital", True)}


class Unavailable(Exception):
    """Neither language of the upstream geocoder answered."""


def _fold(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value.casefold())
    letters = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return " ".join(re.findall(r"[^\W_]+", letters, re.UNICODE))


def _names(row: Row) -> set[str]:
    return {_fold(n) for n in (row.get("name"), row.get("name_en"), *row.get("aliases", ())) if n}


_LOCAL = [(r, _names(r)) for r in _CAPITALS]


def _registry_row(p: Place) -> Row:
    return {
        "name": p.name, "name_en": p.name_en, "latitude": p.lat, "longitude": p.lon,
        "registry": p.slug, "id": p.slug,
    }


def _match(names: set[str], name: str) -> int:
    if name in names:
        return 0
    if any(n.startswith(name) for n in names):
        return 1
    return 2


def _countries(row: Row) -> set[str]:
    names = {_fold(row.get(k) or "") for k in ("country", "country_en", "country_code")}
    return names | {"GB": {"uk"}, "US": {"usa"}}.get(row.get("country_code"), set())


def _registered(row: Row) -> str | None:
    candidate = cities.nearest(row["latitude"], row["longitude"], max_km=5.0)
    if candidate and _names(row) & _names(_registry_row(candidate)):
        return candidate.slug
    return None


async def search(client: httpx2.AsyncClient, q: str, limit: int = 8,
                 allow_fetch=lambda: True) -> list[SearchCity] | None:
    """Return None when an uncached search is refused by the fetch budget."""
    q = q.strip()
    name, _, qualifier = q.partition(",")
    name, qualifier = _fold(name), _fold(qualifier)
    full_name = _fold(q)
    if len(name) < 2:
        return []

    local = [r for r, names in _LOCAL if full_name in names
             or (_match(names, name) < 2 and (not qualifier or qualifier in _countries(r)))]
    if not qualifier:
        registry = map(_registry_row, cities.listing())
        local.extend(r for r in registry if _match(_names(r), name) < 2)
        if not local:
            local = [r for r in _BY_COUNTRY.values() if name in _countries(r)]
            if local:
                return _results(local, name, limit)

    key = q.casefold()
    hit = _cache.get_fresh(key) or _cache.get_stale(key)
    if hit is not None:
        return _results(local + hit.value, name, limit)

    # Exact local city names already resolve to coordinates. The qualifier
    # still lets someone find Paris, Texas via the full upstream catalogue.
    if any(name in _names(r) or full_name in _names(r) for r in local):
        return _results(local, name, limit)
    if not allow_fetch():
        return _results(local, name, limit) if local else None

    deadline = asyncio.get_running_loop().time() + FORECAST_BUDGET_S

    complete = True

    async def lookup(lang):
        nonlocal complete
        try:
            async with asyncio.timeout_at(deadline):
                raw = await _ask(client, q, lang)
                if raw is None:
                    return None
                clean = [row for item in raw if (row := _candidate(item)) is not None]
                if len(clean) != len(raw):
                    complete = False
                    log.warning("geocode (%s) skipped invalid results", lang)
                    return clean or None
                return clean
        except TimeoutError:
            log.warning("geocode (%s) timed out", lang)
            return None

    ru, en = await asyncio.gather(lookup("ru"), lookup("en"))
    if ru is None and en is None:
        if local:
            return _results(local, name, limit)
        raise Unavailable

    by_id = {r["id"]: r for r in en or []}
    rows = [{**r, **{k + "_en": twin[k] for k in ("name", "admin1", "country") if twin.get(k)}}
            for r in ru or [] for twin in [by_id.pop(r["id"], {})]]
    rows.extend({**r, **{k + "_en": r[k] for k in ("name", "admin1", "country") if r.get(k)}}
                for r in by_id.values())
    if complete and ru is not None and en is not None:
        _cache.put(key, rows)
    return _results(local + rows, name, limit)


async def _ask(client: httpx2.AsyncClient, q: str, lang: str) -> list[Row] | None:
    params = {"name": q, "count": 20, "language": lang, "format": "json"}
    try:
        r = await client.get(settings.geocode_url, params=params,
                             timeout=settings.upstream_timeout_s)
        r.raise_for_status()
        rows = r.json().get("results", [])
        if not isinstance(rows, list):
            raise ValueError("invalid results")
        return rows
    except Exception as e:
        log.warning("geocode (%s) failed: %s", lang, type(e).__name__)
        return None


def _candidate(item: object) -> Row | None:
    """Only local data can supply registry keys, aliases and capital status."""
    if not isinstance(item, dict):
        return None
    key, name = item.get("id"), item.get("name")
    if type(key) is not int or key <= 0 or not isinstance(name, str) or not name.strip():
        return None
    row = {"id": key, "name": name}
    for field, bound in (("latitude", 90), ("longitude", 180)):
        value = item.get(field)
        if type(value) not in (int, float) or not -bound <= value <= bound:
            return None
        row[field] = value
    for field in ("admin1", "country"):
        value = item.get(field)
        if value is not None:
            if not isinstance(value, str):
                return None
            row[field] = value
    population = item.get("population")
    if type(population) is int and 0 <= population < 2**63:
        row["population"] = population
    return row


def _rank(row: Row, name: str) -> tuple[int, int, float]:
    return (_match(_names(row), name), not row.get("capital"), -float(row.get("population") or 0))


def _results(rows: list[Row], name: str, limit: int) -> list[SearchCity]:
    hits: dict[int | str, SearchCity] = {}
    for row in sorted(rows, key=lambda r: _rank(r, name)):
        registry = row.get("registry") or _registered(row)
        if (key := registry or row["id"]) not in hits:
            hits[key] = _to_hit(row, registry)
        if len(hits) == limit:
            break
    return list(hits.values())


def _to_hit(row: Row, registry: str | None = None) -> SearchCity:
    name = row.get("name") or "?"
    name_en = row.get("name_en") or latin(name)
    admin, country = row.get("admin1") or "", row.get("country") or ""
    admin_en = row.get("admin1_en") or latin(admin)
    country_en = row.get("country_en") or latin(country)
    p = cities.ad_hoc(row["latitude"], row["longitude"], name=name)

    def subtitle(parts: tuple[str, str], label: str) -> str:
        return ", ".join(dict.fromkeys(v for v in parts if v and v != label))

    hit: SearchCity = {
        "slug": registry or f"{cities.slugify_ru(name)}@{p.lat:.2f},{p.lon:.2f}",
        "name": name, "name_en": name_en,
        "subtitle": subtitle((admin, country), name),
        "subtitle_en": subtitle((admin_en, country_en), name_en),
        "lat": p.lat, "lon": p.lon,
    }
    if registry:
        hit["registered"] = True
    return hit


def capitals(region: Region | None) -> list[SearchCity]:
    rows = ([_BY_COUNTRY[code] for code in _FEATURED] if region is None else
            [r for r in _CAPITALS if r.get("region") == region])
    return [_to_hit(r, _registered(r)) for r in rows]
