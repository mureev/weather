"""Export the browser contract from FastAPI's route declarations, offline."""

import argparse
import hashlib
import json
from pathlib import Path

from fastapi.openapi.utils import get_openapi

from app.contract import BROWSER_PATHS
from app.main import api
from app.sources import geocode


def _nullable(schema: dict, components: dict) -> None:
    """Rewrite only disjoint null pairs. Leave examples and arbitrary unions alone."""
    for child in schema.get("properties", {}).values():
        _nullable(child, components)
    if isinstance(schema.get("items"), dict):
        _nullable(schema["items"], components)
    for keyword in ("prefixItems", "allOf", "anyOf", "oneOf"):
        for child in schema.get(keyword, []):
            _nullable(child, components)

    pair = schema.get("anyOf", [])
    null = {"type": "null"}
    if len(pair) != 2 or null not in pair:
        return
    value = pair[1] if pair[0] == null else pair[0]
    if set(value) == {"$ref"}:
        prefix = "#/components/schemas/"
        ref = value["$ref"]
        target = components.get(ref.removeprefix(prefix), {}) if ref.startswith(prefix) else {}
        if isinstance(target.get("type"), str) and target["type"] != "null" and "oneOf" not in schema:
            schema["oneOf"] = schema.pop("anyOf")
        return
    kind = value.get("type")
    if (kind not in ("string", "number", "integer", "boolean")
            or value.keys() - {"type", "enum"} or value.keys() & schema.keys()):
        return
    del schema["anyOf"]
    schema["type"] = [kind, "null"]
    if "enum" in value:
        schema["enum"] = [*value["enum"], None]


def browser_schema() -> dict:
    schema = get_openapi(
        title="CM Weather API", version="2.0.0",
        description="Enumerations may grow. Clients should tolerate unfamiliar values.",
        routes=[route for route in api.routes if getattr(route, "path", None) in BROWSER_PATHS],
    )
    # FastAPI assumes its default validation handler. The app returns a
    # sanitized 400 instead, so neither the 422 nor its models are reachable.
    for path in schema["paths"].values():
        path["get"]["responses"].pop("422", None)
    for name in ("HTTPValidationError", "ValidationError"):
        schema["components"]["schemas"].pop(name, None)
    components = schema["components"]["schemas"]
    for component in components.values():
        _nullable(component, components)
    for path in schema["paths"].values():
        for parameter in path["get"].get("parameters", []):
            _nullable(parameter["schema"], components)
    _examples(schema)
    return schema


def _examples(schema: dict) -> None:
    """Small synthetic examples. Provider availability varies independently of the query."""
    city = {"slug": "yoshkar-ola", "name": "Йошкар-Ола", "name_en": "Yoshkar-Ola"}
    place = {**city, "lat": 56.6344, "lon": 47.8999}
    tokyo = {"slug": "tokio@35.69,139.69", "name": "Токио", "name_en": "Tokyo",
             "subtitle": "Япония", "subtitle_en": "Japan", "lat": 35.69, "lon": 139.69}
    date = "2026-11-18"
    bad = {"detail": "Invalid query parameters"}
    missing = {"detail": "unknown city"}

    def example(route, status, params, body=None):
        response = schema["paths"]["/api/" + route]["get"]["responses"][str(status)]
        response["x-example-query"] = params
        if body is not None:
            response["content"]["application/json"]["example"] = body
        if "Retry-After" in response.get("headers", {}):
            response["headers"]["Retry-After"]["example"] = 601 if route == "day" else 60

    # Do not let a local EXTRA_CITIES entry change the public examples.
    featured = [geocode._to_hit(geocode._BY_COUNTRY[code]) for code in geocode._FEATURED]
    example("cities", 200, {}, {"default": city["slug"], "cities": [city], "capitals": featured})
    example("cities", 400, {"region": "invalid"}, bad)
    example("search", 200, {"q": "東京"}, {"results": [tokyo], "truncated": False})
    example("search", 400, {"q": "a"}, bad)
    example("search", 429, {"q": "Example"}, {"results": [], "detail": "слишком часто"})
    example("search", 503, {"q": "Example"}, {"results": []})
    example("day", 200, {"date": date, "city": city["slug"]},
            {"day": {"date": date, "temp_max_c": 4}})
    example("day", 204, {"date": "2001-01-01"})
    example("day", 400, {}, bad)
    example("day", 404, {"date": date, "city": "unknown"}, missing)
    example("day", 503, {"date": date}, {"detail": "Day detail unavailable"})
    example("weather", 400, {"lat": "invalid"}, bad)
    example("weather", 404, {"city": "unknown"}, missing)

    for code in (200, 429, 503):
        limited = code == 429
        params = {"lat": 0, "lon": 0, "exact": True} if limited else {"city": city["slug"]}
        sources = {}
        for key, label in (("yandex", "Яндекс Погода"), ("gismeteo", "Gismeteo"), ("openmeteo", "Open-Meteo")):
            available = code == 200 and key != "gismeteo"
            sources[key] = {"key": key, "label": label, "available": available, "hourly": [], "daily": [],
                            "dropped_fields": [], "warnings": [], "provenance": {}, "fallback_profile": False}
            if available:
                sources[key]["current"] = {"temp_c": 2}
        example("weather", code, params, {
            "place": {"slug": "example", "name": "Example", "lat": 0, "lon": 0} if limited else place,
            "selected": "yandex", "fetched_at": "2026-11-15T19:00:00+00:00", "night": True,
            "health": {"status": "degraded" if code == 200 else "down", "age_s": 0,
                       "warnings": [], "divergence_c": {}},
            "sources": sources,
        })


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = json.dumps(browser_schema(), sort_keys=True, indent=2, ensure_ascii=False)
    if not (args.write or args.check):
        print(text)
        return

    directory = Path(__file__).resolve().parents[1] / "contracts"
    path = directory / "weather.openapi.json"
    lock = directory / "weather.openapi.sha256"
    schema = (text + "\n").encode()
    digest = f"{hashlib.sha256(schema).hexdigest()}  {path.name}\n".encode()
    if args.write:
        directory.mkdir(exist_ok=True)
        path.write_bytes(schema)
        lock.write_bytes(digest)
    else:
        for artifact, expected in ((path, schema), (lock, digest)):
            if not artifact.is_file() or artifact.read_bytes() != expected:
                raise SystemExit(f"{artifact.name} differs from the API. Run make contract.")


if __name__ == "__main__":
    main()
