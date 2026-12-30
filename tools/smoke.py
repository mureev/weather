"""Read-only production smoke test for one expected version."""

import datetime as dt
import json
import math
import os
import re
import sys
import time

SITE = "https://mureev.com/weather"
CITY = "yoshkar-ola"


def require(condition):
    if not condition:
        raise ValueError("Unexpected deployment or forecast")


def reading(data, report):
    status = data["health"]["status"]
    require(status in ("ok", "degraded"))
    report["health"] = status
    sources = data["sources"]
    report["unavailable"] = [key for key, source in sources.items()
                             if source.get("supported", True) and not source["available"]
                             and key in ("yandex", "gismeteo", "openmeteo")]
    require(data["place"]["slug"] == CITY)
    key = data["selected"]
    require(key in ("yandex", "gismeteo", "openmeteo"))
    source = sources[key]
    require(source["available"])
    value = source["current"]["temp_c"]
    require(type(value) in (float, int) and math.isfinite(value))
    magnitude = math.floor(abs(value) + 0.5)
    degrees = ("−" if value < 0 and magnitude else "") + str(magnitude) + "°"
    fetched = dt.datetime.fromisoformat(data["fetched_at"])
    require(fetched.tzinfo is not None)
    now = dt.datetime.now(dt.UTC).timestamp()
    require(-300 <= now - fetched.timestamp() < 3600)
    if key == "openmeteo":
        require(-300 <= now - source["current"]["observed_epoch"] < 3600)
    return key, degrees, source["daily"][0]["date"], fetched.astimezone(dt.UTC).strftime("%H:%M")


def check(page, expected, report):
    from playwright.sync_api import expect

    def version(stage):
        report["stage"] = stage
        response = page.request.get(SITE + "/api/version", max_redirects=0, timeout=10000)
        require(response.status == 200 and response.json()["build"] == expected)

    version("before")
    report["stage"] = "page"
    response = page.goto(SITE + "/")
    require(response.status == 200 and page.url == SITE + "/")
    require(page.evaluate("window.YW_BUILD") == expected)
    report["stage"] = "forecast"
    with page.expect_response(SITE + "/api/weather?city=" + CITY) as pending:
        page.locator(f"[data-slug={CITY}] .nm").first.click()
    require(pending.value.status == 200)
    key, temp, date, time = reading(pending.value.json(), report)
    report["stage"] = "display"
    expect(page.locator("#city")).to_have_text("Yoshkar-Ola")
    expect(page.locator("#reading .t")).to_have_text(temp)
    expect(page.locator(".day").first).to_have_attribute("data-day", date)
    expect(page.locator("#stamp")).to_contain_text(time)
    expect(page.locator(f'#content [data-src="{key}"]')).to_have_attribute("aria-pressed", "true")
    for selector in ("#city", "#reading .t", ".day", "#stamp"):
        expect(page.locator(selector).first).to_be_visible()
    expect(page.locator("#badge.stale")).to_have_count(0)
    version("after")


def wait_for_build(request, expected, report):
    from playwright.sync_api import Error

    report["stage"] = "rollout"
    deadline = time.monotonic() + 300
    while (remaining := deadline - time.monotonic()) > 0.001:
        try:
            response = request.get(SITE + "/api/version", max_redirects=0,
                                   timeout=min(10000, int(remaining * 1000)))
        except Error:
            # A connection can close while the container is replaced.
            report["last_probe"] = "connection"
        else:
            report["last_probe"] = response.status
            if response.status == 200:
                if response.json()["build"] == expected:
                    return
            else:
                require(response.status in (502, 503, 504))
        time.sleep(max(0, min(10, deadline - time.monotonic())))
    raise TimeoutError("Build did not arrive")


def run(expected, report):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(locale="en-GB", timezone_id="UTC", viewport={"width": 393, "height": 852})
            page.set_default_timeout(15000)
            if report.get("wait"):
                wait_for_build(page.request, expected, report)
            check(page, expected, report)
        finally:
            browser.close()


def main(*, wait=False):
    report = {"test": "smoke", "environment": SITE, "at": dt.datetime.now(dt.UTC).isoformat(),
              "result": "fail", "stage": "input", "health_check": "forecast", "stubs": False}
    try:
        expected = os.environ.get("EXPECTED_SHA", "")
        require(re.fullmatch("[a-f0-9]{40}", expected))
        report.update(version=expected, stage="browser", wait=wait)
        run(expected, report)
    except Exception as error:
        report["error"] = type(error).__name__
        return 1
    else:
        report.update(result="pass", stage="complete")
        return 0
    finally:
        print(json.dumps(report))


if __name__ == "__main__":
    raise SystemExit(main(wait=sys.argv[1:] == ["--wait"]))
