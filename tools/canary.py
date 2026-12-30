#!/usr/bin/env python3
"""Check live forecasts against the contracts the app relies on.

    make canary                           # default city, fixed checks and rotating cities
    make canary CANARY_ARGS=--default-city # only the default city's sources
    make canary CANARY_ARGS=--world        # worldwide Open-Meteo checks
    make canary CANARY_ARGS=--regional     # regional providers and a boundary

The default command is also the scheduled CI check. It reads the public
forecast route with its ordinary cache and request budget. Fixtures test old
responses offline. This catches a live change in coverage, timestamps, fields
or extraction tiers, and reports the affected source and city.

Exit 0 means all checks passed, 1 means a forecast or source contract failed,
and 2 means a request failed or a city had no usable live forecast. This
script uses only the standard library.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

# What each source is expected to manage on a good day. Tier 1 is an embedded
# JSON contract, 2 is labelled/accessible markup, 3 is content-shaped DOM.
# Open-Meteo is a documented JSON API and has no lower rung to fall to, so
# anything but 1 there means something is badly wrong rather than merely drifting.
EXPECTED_TIER = {"yandex": 2, "gismeteo": 2, "openmeteo": 1}

TIER_NAME = {0: "absent", 1: "NAMED (embedded JSON)",
             2: "LABELLED (a11y/labelled markup)", 3: "SHAPE (DOM shape)"}


@dataclass(frozen=True)
class Point:
    name: str
    tz: str
    coords: tuple[float, float]
    allowed_drops: tuple[str, ...] = ()
    extra_providers: tuple[str, ...] = ()

    def query(self) -> str:
        lat, lon = self.coords
        return urlencode({"lat": lat, "lon": lon, "exact": "true"})


QUITO = Point("Quito", "America/Guayaquil", (-0.23, -78.52), ("pressure_mmhg",))
WORLD = (
    Point("Tokyo", "Asia/Tokyo", (35.69, 139.69)),
    Point("Kathmandu", "Asia/Kathmandu", (27.72, 85.32)),
    Point("Nairobi", "Africa/Nairobi", (-1.29, 36.82)),
    Point("Washington", "America/New_York", (38.90, -77.04)),
    QUITO,
    Point("Wellington", "Pacific/Auckland", (-41.29, 174.78)),
    Point("Ngerulmud", "Pacific/Palau", (7.50, 134.62)),
)


def instant(value: str | None) -> dt.datetime:
    if not isinstance(value, str):
        raise ValueError("missing timestamp")
    stamp = dt.datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("timestamp has no time zone")
    return stamp


def check_point(payload: dict, point: Point, now: dt.datetime) -> list[str]:
    place = payload.get("place") or {}
    problems = []
    if (place.get("lat"), place.get("lon")) != point.coords or not place.get("ad_hoc"):
        problems.append("identity: response coordinates differ")
    if place.get("tz") != point.tz:
        problems.append(f"identity: expected {point.tz}, got {place.get('tz')}")
    try:
        fetched = instant(payload.get("fetched_at"))
        if not dt.timedelta(minutes=-5) <= now - fetched <= dt.timedelta(minutes=30):
            problems.append("freshness: forecast fetch is outside the 30-minute window")
    except ValueError:
        problems.append("freshness: missing or invalid fetched_at")
        fetched = now
    if (payload.get("health") or {}).get("status") not in ("ok", "degraded"):
        problems.append("availability: live forecast unavailable")
    sources = payload.get("sources") or {}
    source = sources.get("openmeteo") or {}
    if not source.get("available"):
        problems.append("availability: Open-Meteo did not answer")
        return problems

    current = source.get("current") or {}
    stamp = current.get("observed_epoch")
    if type(stamp) is not int or not -300 <= fetched.timestamp() - stamp < 3600:
        problems.append("freshness: Open-Meteo reading outside the fetch window")
    temperature = current.get("temp_c")
    if type(temperature) not in (int, float) or not math.isfinite(temperature):
        problems.append("contract: current temperature missing")
    dates = [row.get("date") for row in source.get("daily") or []]
    today = fetched.astimezone(ZoneInfo(point.tz)).date()
    want = [(today + dt.timedelta(days=i)).isoformat() for i in range(10)]
    if dates != want:
        problems.append(f"contract: expected 10 local dates from {today}, got {dates}")
    hours = source.get("hourly") or []
    if sum(type(row.get("temp_c")) in (int, float) and math.isfinite(row["temp_c"])
           for row in hours) < 24:
        problems.append("contract: fewer than 24 usable hourly temperatures")
    epochs = [row.get("at") for row in hours]
    if len(epochs) < 24 or any(type(epoch) is not int for epoch in epochs):
        problems.append("contract: at least 24 timestamped hours required")
    elif epochs != sorted(set(epochs)) or abs(
            epochs[0] - fetched.timestamp()) > 2 * 3600:
        problems.append("contract: hourly times are out of order or detached from the current hour")

    tiers = source.get("provenance") or {}
    if tiers.get("temp_c") != EXPECTED_TIER["openmeteo"]:
        problems.append("contract: Open-Meteo temperature provenance changed")
    dropped = set(source.get("dropped_fields") or ()) - set(point.allowed_drops)
    if dropped:
        problems.append(f"contract: Open-Meteo dropped {', '.join(sorted(dropped))}")
    return problems


REGIONAL_ANCHORS = (
    (Point("Washington", "America/New_York", (38.90, -77.04)), "nws"),
    (Point("Anchorage", "America/Anchorage", (61.22, -149.90)), "nws"),
    (Point("San Juan", "America/Puerto_Rico", (18.47, -66.11)), "nws"),
    (Point("Ottawa", "America/Toronto", (45.40, -75.69)), "eccc"),
    (Point("Vancouver", "America/Vancouver", (49.24, -123.12)), "eccc"),
    (Point("Iqaluit", "America/Iqaluit", (63.75, -68.52)), "eccc"),
    (Point("Berlin", "Europe/Berlin", (52.52, 13.41)), "dwd"),
    (Point("Brasília", "America/Sao_Paulo", (-15.78, -47.93)), "dwd"),
    (Point("Wellington", "Pacific/Auckland", (-41.29, 174.78), extra_providers=("metno",)), "dwd"),
    (Point("Dakar", "Africa/Dakar", (14.69, -17.44)), "dwd"),
    (Point("Kathmandu", "Asia/Kathmandu", (27.72, 85.32)), "dwd"),
    (Point("Windsor", "America/Toronto", (42.31, -83.04)), None),
)
REGIONAL = (
    *REGIONAL_ANCHORS,
    (Point("Honolulu", "Pacific/Honolulu", (21.31, -157.86)), "nws"),
    (Point("Nairobi", "Africa/Nairobi", (-1.29, 36.82)), "dwd"),
    (Point("Seoul", "Asia/Seoul", (37.57, 126.98)), "dwd"),
    (Point("Ngerulmud", "Pacific/Palau", (7.50, 134.62)), "metno"),
)


@dataclass(frozen=True)
class PointCheck:
    point: Point
    provider: str | None = None
    outside_coverage: bool = False
    survey: bool = False


def point_checks(*, world: bool, regional: bool) -> tuple[PointCheck, ...]:
    checks = {}
    if world:
        checks.update((point.coords, PointCheck(point)) for point in WORLD)
    if regional:
        checks.update((point.coords, PointCheck(point, key, key is None))
                      for point, key in REGIONAL)
    return tuple(checks.values())


def scheduled_points(day: dt.date) -> tuple[PointCheck, ...]:
    checks = [PointCheck(QUITO), *(PointCheck(point, key, key is None)
                                  for point, key in REGIONAL_ANCHORS)]
    pools: dict[str, list[Point]] = {}
    used = {check.point.coords for check in checks}
    rows = json.loads(Path(__file__).with_name("canary_places.json").read_text(encoding="utf-8"))
    for region, name, timezone, lat, lon, height in rows:
        if (lat, lon) not in used:
            drops = ("pressure_mmhg",) if height >= 1800 else ()
            pools.setdefault(region, []).append(Point(name, timezone, (lat, lon), drops))
            used.add((lat, lon))
    week = (day.toordinal() - 1) // 7
    return (*checks, *(PointCheck(pool[week % len(pool)], survey=True)
                       for pool in pools.values()))


def check_regional(payload: dict, check: PointCheck, now: dt.datetime) -> list[str]:
    sources = payload["sources"]
    key = check.provider
    if check.outside_coverage:
        # Windsor checks the US forecast boundary and the verified Canadian
        # routes. A nearby station from a worldwide provider can be valid.
        unexpected = set(sources) & {"nws", "eccc"}
        if unexpected:
            return [f"unexpected regional provider outside coverage: {', '.join(sorted(unexpected))}"]
    if key is None:
        return []
    source = sources.get(key) or {}
    if not source.get("available"):
        return [f"{key} unavailable ({source.get('reason', 'missing')})"]

    issues = []
    current = source.get("current") or {}
    stamp = current.get("observed_epoch")
    if type(stamp) is not int or not -300 <= now.timestamp() - stamp <= 5400:
        issues.append(f"{key} current time is missing or stale")
    temperature = current.get("temp_c")
    if type(temperature) not in (int, float) or not math.isfinite(temperature):
        issues.append(f"{key} has no usable current temperature")
    if bool(source.get("current_forecast")) != (key in ("nws", "dwd", "metno")):
        issues.append(f"{key} has the wrong current-temperature attribution")

    epochs = [row.get("at") for row in source["hourly"]]
    if (len(epochs) < 12 or any(type(epoch) is not int for epoch in epochs)
            or epochs != sorted(set(epochs)) or abs(epochs[0] - now.timestamp()) > 7200):
        issues.append(f"{key} hourly timestamps are missing or misplaced")
    dates = [dt.date.fromisoformat(row["date"]) for row in source["daily"]]
    local_date = now.astimezone(ZoneInfo(check.point.tz)).date()
    if (len(dates) < 4 or not -1 <= (dates[0] - local_date).days <= 1
            or dates != [dates[0] + dt.timedelta(days=i) for i in range(len(dates))]):
        issues.append(f"{key} daily dates are missing or misplaced")
    if source.get("dropped_fields"):
        issues.append(f"{key} dropped {', '.join(source['dropped_fields'])}")
    return issues


def run_point_checks(site: str, timeout: float, checks: tuple[PointCheck, ...]) -> int:
    def inspect(check: PointCheck) -> tuple[int, str]:
        point = check.point
        try:
            payload = fetch(site + "/api/weather?" + point.query(), timeout)
            now = dt.datetime.now(dt.UTC)
            problems = check_point(payload, point, now) + check_regional(payload, check, now)
            for key in point.extra_providers:
                problems.extend(check_regional(payload, PointCheck(point, key), now))
            if check.survey:
                for key, source in payload["sources"].items():
                    if key not in EXPECTED_TIER and source.get("available"):
                        problems.extend(check_regional(payload, PointCheck(point, key), now))
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            return 2, f"{point.name}: request or forecast failure ({error})"
        available = ", ".join(
            key for key, source in payload["sources"].items() if source.get("available")
        )
        if check.survey:
            unavailable = ", ".join(
                f"{key} ({source.get('reason') or 'unavailable'})"
                for key, source in payload["sources"].items()
                if key not in EXPECTED_TIER and not source.get("available")
            )
            if unavailable:
                available += f"; optional routes unavailable: {unavailable}"
        if problems:
            return 1, f"{point.name} [{available or 'none'}]: " + "; ".join(problems)
        if check.outside_coverage:
            available += ", regional routes absent as expected"
        return 0, f"{point.name}: {available} · {point.tz}"

    print(f"\n  Checking {len(checks)} forecast locations")
    codes = []
    # The scheduled job has five minutes even when an upstream times out.
    # Three requests at a time fit that limit without a burst of cold fetches.
    with ThreadPoolExecutor(max_workers=3) as pool:
        for code, line in pool.map(inspect, checks):
            codes.append(code)
            print(f"  {line}")
    print(f"  {codes.count(0)}/{len(codes)} forecast locations passed")
    return max(codes, default=0)


def fetch(url: str, timeout: float) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def build_of(site: str, timeout: float) -> str:
    """Which build answered. For the log only: no verdict depends on it, so a
    failure here is a question mark rather than an exit code."""
    try:
        return str(fetch(site + "/api/version", timeout).get("build") or "?")
    except Exception:
        return "?"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--site", default="https://mureev.com/weather")
    ap.add_argument("--timeout", type=float, default=30.0)
    point_mode = ap.add_mutually_exclusive_group()
    point_mode.add_argument("--default-city", action="store_true",
                            help="check the default city's source provenance only")
    point_mode.add_argument("--regional", action="store_true",
                            help="check regional providers and a coverage boundary")
    point_mode.add_argument("--world", action="store_true",
                            help="check Open-Meteo at worldwide reference points")
    ap.add_argument("--allow-missing", default="",
                    help="comma-separated sources that may be unavailable in the default city")
    ap.add_argument("--sample-date", type=dt.date.fromisoformat,
                    help="repeat a scheduled week's selection using a UTC calendar date")
    args = ap.parse_args(argv)
    site = args.site.rstrip("/")
    print(f"Forecast canary · build {build_of(site, args.timeout)}")
    if args.default_city:
        return default_city(site, args.timeout, args.allow_missing)
    if args.world or args.regional:
        return run_point_checks(site, args.timeout,
                                point_checks(world=args.world, regional=args.regional))
    default_result = default_city(site, args.timeout, args.allow_missing)
    sample_date = args.sample_date or dt.datetime.now(dt.UTC).date()
    print(f"\n  Rotating city sample · {sample_date.isoformat()} (UTC)")
    point_result = run_point_checks(site, args.timeout, scheduled_points(sample_date))
    return max(default_result, point_result)


def default_city(site: str, timeout: float, allow_missing: str) -> int:
    url = site + "/api/weather"
    try:
        payload = fetch(url, timeout)
    except urllib.error.HTTPError as e:
        # The app's own 503 says no source answered and nothing was cached; a
        # 502 or 504 is the proxy in front failing to reach it at all.
        print(f"  {url} answered {e.code} {e.reason}")
        return 2
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        print(f"  cannot reach {url}: {e}")
        return 2

    health = payload.get("health") or {}
    if health.get("status") not in ("ok", "degraded"):
        # Stale: every source failed just now, and this is the last good
        # payload held over. It is served with 200, because a phone should
        # still see it -- but its provenance describes the last fetch that
        # worked, not today's pages, so reading it here would be a false
        # "nothing has moved". /api/health answered 503 for it, so this is
        # the exit code it had then.
        print(f"  {url}: status {health.get('status')}, "
              f"{health.get('age_s')}s old -- no source is answering now")
        return 2

    tolerated = {s.strip() for s in allow_missing.split(",") if s.strip()}
    problems: list[str] = []

    print(f"\n  {url}")
    print(f"  status: {health.get('status')}   age: {health.get('age_s')}s\n")

    for key, expected in EXPECTED_TIER.items():
        src = (payload.get("sources") or {}).get(key) or {}
        if not src.get("available"):
            line = f"  {key:<10} UNAVAILABLE  {src.get('reason') or '?'}"
            print(line)
            if key not in tolerated:
                problems.append(f"{key} is down: {src.get('reason')}")
            continue

        tiers = {k: v for k, v in (src.get("provenance") or {}).items() if v}
        worst = max(tiers.values(), default=0)
        flag = "  " if worst <= expected else "!!"
        print(f"{flag}{key:<10} worst tier {worst} "
              f"({TIER_NAME.get(worst, worst)})"
              f"{'   FALLBACK PROFILE' if src.get('fallback_profile') else ''}")

        if worst > expected:
            slipped = sorted(k for k, v in tiers.items() if v > expected)
            problems.append(
                f"{key} dropped to tier {worst} (expected <= {expected}); "
                f"fields: {', '.join(slipped)}")
        if src.get("dropped_fields"):
            problems.append(f"{key} dropped fields: {src['dropped_fields']}")

    diverge = health.get("divergence_c") or {}
    if diverge:
        print("\n  divergence °C: " +
              ", ".join(f"{k} {v:+.1f}" for k, v in sorted(diverge.items())))

    print()
    if not problems:
        print("  Nothing has moved. The fixtures still describe reality.\n")
        return 0

    print("  Something moved:\n")
    for p in problems:
        print(f"    - {p}")
    print("""
  This is the early warning, not the failure. The numbers are probably still
  correct -- a lower rung usually reads the right cell. What has changed is
  that the mechanism you were relying on is gone, and the one now answering is
  more fragile.

    make fixtures        re-record from the box that does the fetching
    make fixtures-gm
    make check           the test diff tells you exactly what moved
""")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
