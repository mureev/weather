#!/usr/bin/env python3
"""Has an upstream quietly changed under us?

    make canary                       # against the live site
    make canary SITE=http://localhost:8080/weather
    make canary CANARY_ARGS=--world   # worldwide location and time checks

    make canary CANARY_ARGS=--regional   # local providers and a coverage boundary

The test suite runs against committed fixtures, which is what makes it fast and
offline -- and also means it is, by construction, incapable of noticing that
the real pages have moved. A green suite proves the parser still reads *July's*
HTML. This reads today's.

It is not a second test suite. It asks one question the suite cannot:

    is every source still answering from the rung it answered from before?

A source that drops from tier 1 to tier 3 usually keeps working. The numbers
stay right, nothing errors, and the parser is now one small redesign away from
confidently reading the wrong cell. That is the state worth hearing about on a
calm Tuesday rather than on the morning you actually wanted the forecast --
which is the entire argument for recording provenance in the first place.

What it reads is the forecast itself: `/api/weather` for the default city, the
payload every phone gets, which carries each source's provenance. It used to
read `/api/health`, which reshaped that same envelope under names of its own --
and asked it for `dropped_fields`, which that endpoint called `dropped`, so a
dropped field could never fail this. Read from what the app actually serves,
the names cannot drift apart. The build comes from `/api/version`, for the log.

Exit codes, so a scheduler can act on it:

    0  everything as expected
    1  something degraded -- read the output, then `make fixtures`
    2  nothing to measure: the site is unreachable, or no source is answering
       right now (a different problem; not a parser one)

Deliberately dependency-free: stdlib only, so it runs from a cron line, a CI
job, or a laptop with nothing installed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import urllib.error
import urllib.request
from dataclasses import dataclass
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

    def query(self) -> str:
        lat, lon = self.coords
        return urlencode({"lat": lat, "lon": lon, "exact": "true"})


WORLD = (
    Point("Tokyo", "Asia/Tokyo", (35.69, 139.69)),
    Point("Kathmandu", "Asia/Kathmandu", (27.72, 85.32)),
    Point("Nairobi", "Africa/Nairobi", (-1.29, 36.82)),
    Point("Washington", "America/New_York", (38.90, -77.04)),
    Point("Quito", "America/Guayaquil", (-0.23, -78.52), ("pressure_mmhg",)),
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

    temperature = (source.get("current") or {}).get("temp_c")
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


def world(site: str, timeout: float) -> int:
    print(f"Worldwide forecast · build {build_of(site, timeout)}")
    exit_code = 0
    for point in WORLD:
        try:
            payload = fetch(site + "/api/weather?" + point.query(), timeout)
            problems = check_point(payload, point, dt.datetime.now(dt.UTC))
        except (OSError, ValueError, TypeError, AttributeError) as e:
            print(f"{point.name}: request or JSON failure ({e})")
            exit_code = 2
            continue
        if problems:
            print(f"{point.name}: " + "; ".join(problems))
            exit_code = max(exit_code, 1)
        else:
            print(f"{point.name}: {point.tz}, current conditions and 10 local days")
    return exit_code



REGIONAL = (
    (Point("Washington", "America/New_York", (38.90, -77.04)), "nws"),
    (Point("Anchorage", "America/Anchorage", (61.22, -149.90)), "nws"),
    (Point("Honolulu", "Pacific/Honolulu", (21.31, -157.86)), "nws"),
    (Point("San Juan", "America/Puerto_Rico", (18.47, -66.11)), "nws"),
    (Point("Ottawa", "America/Toronto", (45.40, -75.69)), "eccc"),
    (Point("Vancouver", "America/Vancouver", (49.24, -123.12)), "eccc"),
    (Point("Iqaluit", "America/Iqaluit", (63.75, -68.52)), "eccc"),
    (Point("Berlin", "Europe/Berlin", (52.52, 13.41)), "dwd"),
    (Point("Munich", "Europe/Berlin", (48.14, 11.58)), "dwd"),
    (Point("Dakar", "Africa/Dakar", (14.69, -17.44)), "dwd"),
    (Point("Nairobi", "Africa/Nairobi", (-1.29, 36.82)), "dwd"),
    (Point("Seoul", "Asia/Seoul", (37.57, 126.98)), "dwd"),
    (Point("Kathmandu", "Asia/Kathmandu", (27.72, 85.32)), "dwd"),
    (Point("Windsor", "America/Toronto", (42.31, -83.04)), None),
)


def regional(site: str, timeout: float) -> int:
    print(f"Regional providers · build {build_of(site, timeout)}")
    exit_code = 0
    for point, key in REGIONAL:
        try:
            payload = fetch(site + "/api/weather?" + point.query(), timeout)
            now = dt.datetime.now(dt.UTC)
            problems = check_point(payload, point, now)
            sources = payload["sources"]
            if key is None:
                if any(name in sources for name in ("nws", "eccc", "dwd")):
                    problems.append("unexpected regional provider outside coverage")
            else:
                source = sources.get(key) or {}
                if not source.get("available"):
                    problems.append(f"{key} unavailable ({source.get('reason', 'missing')})")
                else:
                    current = source.get("current") or {}
                    hours, days = source["hourly"], source["daily"]
                    stamp = current.get("observed_epoch")
                    if (type(stamp) is not int
                            or not -300 <= now.timestamp() - stamp <= 5400):
                        problems.append(f"{key} current time is missing or stale")
                    if type(current.get("temp_c")) not in (int, float) or len(hours) < 12 or len(days) < 4:
                        problems.append(f"{key} has no current reading or enough forecast periods")
                    if bool(source.get("current_forecast")) != (key in ("nws", "dwd")):
                        problems.append(f"{key} has the wrong current-temperature attribution")
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            print(f"{point.name}: request or forecast failure ({error})")
            exit_code = 2
            continue
        if problems:
            print(f"{point.name}: " + "; ".join(problems))
            exit_code = max(exit_code, 1)
        else:
            print(f"{point.name}: {key + ' and ' if key else ''}Open-Meteo, {point.tz}")
    return exit_code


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
    point_mode.add_argument("--regional", action="store_true",
                            help="check regional provider forecasts, fallback and a coverage boundary")
    point_mode.add_argument("--world", action="store_true",
                    help="check Open-Meteo at seven fixed public coordinates")
    ap.add_argument("--allow-missing", default="",
                    help="comma-separated sources that may be unavailable "
                         "without failing, e.g. gismeteo on a blocked box")
    args = ap.parse_args(argv)

    site = args.site.rstrip("/")
    if args.regional:
        return regional(site, args.timeout)
    if args.world:
        return world(site, args.timeout)
    url = site + "/api/weather"
    try:
        payload = fetch(url, args.timeout)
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

    tolerated = {s.strip() for s in args.allow_missing.split(",") if s.strip()}
    problems: list[str] = []

    print(f"\n  {url}")
    print(f"  status: {health.get('status')}   build: {build_of(site, args.timeout)}"
          f"   age: {health.get('age_s')}s\n")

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
