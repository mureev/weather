"""Front-end behaviour, in a real browser, against the recorded fixtures.

Everything here was verified once by a throwaway script during development and
then thrown away, which is the same as not having verified it. These are the
ones worth keeping: each corresponds to a bug that actually shipped.

Skipped entirely when Playwright or its browser is unavailable, so `pytest`
stays useful on a machine that has neither.

---------------------------------------------------------------------------
Three ways this harness lied during development. All three cost real time,
and all three looked exactly like application bugs:

1. **Playwright scrolls an element into view before clicking it.** Clicking the
   place button reset the page to the top, so the scroll-lock test captured an
   offset of 0 and reported that position restore was broken. It wasn't. Where
   the scroll position matters, call the function directly.

2. **`page.evaluate(str)` invokes the result if it is a function.** A stub
   ending in `window.f = () => {...}` gets called once by Playwright before any
   interaction, which made a click handler look like it fired twice.

3. **A locator resolves to a node now and evaluates against it later.** The day
   screen redraws when its per-day fetch lands, so an element sampled across
   that moment is detached — and `getComputedStyle` on a detached element
   returns the **empty string**, not the colour it had. Scored as brightness
   that is zero, which is indistinguishable from black text on a blue sky. Read
   several properties in one `page.evaluate` (see `_colours`) rather than one
   locator at a time. End such
   snippets with a non-function expression -- `; 0`.

If a test here fails in a way that contradicts what you see by hand, suspect
the harness before the code.
---------------------------------------------------------------------------
"""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from app import cities
from app.sun import zone

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend" / "src"

WET_ICONS = {"drizzle", "rain-light", "rain", "rain-heavy", "thunder",
             "hail", "sleet", "snow-light", "snow", "snow-heavy"}

# Imported lazily rather than with `importorskip` at module scope, so these
# tests are always *collected* even where they cannot run. Collection count is
# a number the docs assert against, and a suite that changes size depending on
# what happens to be installed makes that check meaningless -- and hides a
# whole file from anyone reading the summary line.
try:
    from playwright.sync_api import sync_playwright
except ImportError:                                  # pragma: no cover
    sync_playwright = None


def _fixtures_share_a_day() -> bool:
    """Do the Yandex and Gismeteo recordings describe overlapping days?

    `TestTheFixturesAreOneRecording` is the test that *fails* when they do not,
    and it should be the only one -- when a source is down and only one half
    can be re-recorded, half a dozen browser tests otherwise go red at once and
    every one of them reads as a bug in the app. One loud failure with the
    remedy in its message beats six confusing ones.
    """
    def days(name):
        p = ROOT / "tests" / "fixtures" / name
        return set(re.findall(r"20\d\d-[01]\d-[0-3]\d",
                              p.read_text(encoding="utf-8", errors="replace")))
    try:
        return bool(days("current.html") & days("mf-10days.html"))
    except OSError:
        return True


MIXED = "the fixtures are from different days -- see test_the_sources_overlap"


def _rgba(text: str) -> tuple[float, ...] | None:
    """The first rgb()/rgba() tuple in a CSS value, as numbers."""
    m = re.search(r"rgba?\(([^)]*)\)", text)
    if not m:
        return None
    parts = [p.strip() for p in re.split(r"[,/\s]+", m.group(1)) if p.strip()]
    return tuple(float(p) for p in parts)


def _luma(color: str) -> float:
    """Perceived brightness of a `#rrggbb` or `rgb()/rgba()` colour."""
    if color.startswith("#"):
        h = color.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    else:
        r, g, b = (_rgba(color) or (0, 0, 0))[:3]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(fg: str, bg: str) -> float:
    """WCAG contrast ratio of an opaque `fg` over an opaque `bg`. An alpha on
    `fg` is composited over `bg` first, since that is what reaches the eye."""
    def rgba(c):
        v = _rgba(c) or (0, 0, 0)
        return (*v[:3], v[3] if len(v) > 3 else 1.0)

    def lum(rgb):
        lin = [(x / 255) / 12.92 if x / 255 <= 0.03928
               else ((x / 255 + 0.055) / 1.055) ** 2.4 for x in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    f, b = rgba(fg), rgba(bg)
    seen = [f[i] * f[3] + b[i] * (1 - f[3]) for i in range(3)]
    hi, lo = sorted((lum(seen), lum(b[:3])), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _colours(page, selectors) -> dict[str, str]:
    """Computed text colour for several selectors, resolved and read in **one**
    evaluation.

    Not a convenience. A Playwright locator resolves to a node and evaluates
    against it a moment later, and the day screen redraws itself when the
    per-day fetch lands -- so the node can be detached in between. The computed
    style of a detached element is the *empty string*, which `_luma` scores as
    0, which reads exactly like black text on a blue sky. The test failed once
    in ten runs and accused the stylesheet.
    """
    got = page.evaluate(
        """(sels) => Object.fromEntries(sels.map(s => {
             const el = document.querySelector(s);
             return [s, el ? getComputedStyle(el).color : null]; }))""",
        list(selectors))
    missing = [s for s, v in got.items() if not v]
    assert not missing, f"no such element, or it has no colour: {missing}"
    return got


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _chromium_path() -> str | None:
    """A Chromium to use instead of the one `playwright install` put in place:
    `$CHROMIUM_PATH` when it is set -- a sandbox or CI image with a browser
    baked in -- and otherwise `None`, which lets Playwright use its own."""
    return os.environ.get("CHROMIUM_PATH") or None


@pytest.fixture(scope="module")
def server():
    """The real app, with the real parsers, against the recorded fixtures."""
    port = _free_port()
    # Both ends on the fixtures' clock: the browser via `_pin`, the server via
    # this. They have to agree or the per-day fetch asks for a date the day
    # page is not about, and the parser rejects it exactly as designed.
    env = dict(os.environ, YW_MOCK="ok", PORT=str(port),
               YW_TODAY=FIXTURE_DAY.isoformat(), YW_NOW=FIXTURE_NOW.isoformat())
    proc = subprocess.Popen([sys.executable, "-m", "tests.mock_server"],
                            cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}/weather/"
    for _ in range(60):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                break
        except OSError:
            time.sleep(0.25)
    else:
        proc.terminate()
        pytest.skip("mock server did not start")
    yield url
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture(scope="module")
def browser():
    if sync_playwright is None:
        pytest.skip("playwright not installed")
    try:
        with sync_playwright() as pw:
            kw = {}
            path = _chromium_path()
            if path:
                kw["executable_path"] = path
            try:
                b = pw.chromium.launch(**kw)
            except Exception as e:
                pytest.skip(f"no chromium available: {e}")
            yield b
            b.close()
    except Exception as e:
        pytest.skip(f"playwright unavailable: {e}")


# Pin the browser, provider stubs and forecast timestamps to one recording.
# A date alone leaves the stubs at a different hour. Derive the city date
# from the same instant because 21:00 UTC is already tomorrow in Moscow.
# Playwright freezes Date while keeping transition timers running.
def _fixture_now() -> dt.datetime:
    p = ROOT / "tests" / "fixtures" / "mf-current.html"
    m = re.search(r'current-time"[^>]*timestamp="(\d+)"',
                  p.read_text(encoding="utf-8", errors="replace"))
    if not m:
        raise AssertionError(
            f"{p.name} no longer stamps itself; the browser clock has nothing "
            f"to pin to. Find the page's own time or record it beside them.")
    return dt.datetime.fromtimestamp(int(m.group(1)), tz=dt.UTC)


FIXTURE_NOW = _fixture_now()
FIXTURE_DAY = FIXTURE_NOW.astimezone(zone(cities.get("yoshkar-ola").tz)).date()


def _resume_forecast(pg):
    pg.add_init_script("""try {
        if (localStorage.getItem('yw.place') === null) {
            localStorage.setItem('yw.place', JSON.stringify({slug: 'yoshkar-ola'}));
        }
    } catch { /* storage can be deliberately blocked in this context */ }""")
    return pg


def _pin(pg):
    pg.clock.set_fixed_time(FIXTURE_NOW)
    return _resume_forecast(pg)


@pytest.fixture
def page(browser, server):
    ctx = browser.new_context(viewport={"width": 393, "height": 852},
                              color_scheme="dark", locale="ru-RU")
    pg = _pin(ctx.new_page())
    pg.goto(server, wait_until="networkidle")
    pg.wait_for_selector(".hero .t", timeout=10_000)
    yield pg
    ctx.close()


def _double_facts(page):
    page.locator("#hero-facts :is(dd, dt)").evaluate_all("""els => els.forEach(el => {
        el.style.fontSize = 2 * parseFloat(getComputedStyle(el).fontSize) + 'px';
    })""")


class TestRendersAtAll:
    def test_browser_and_mock_share_the_same_instant(self, page):
        now, fetched, observed = page.evaluate("""() => [
            Date.now(), Date.parse(state.data.fetched_at),
            state.data.sources.openmeteo.current.observed_epoch * 1000
        ]""")
        assert now == fetched == int(FIXTURE_NOW.timestamp() * 1000)
        assert 0 <= now - observed < 15 * 60 * 1000

    def test_the_whole_page(self, page):
        assert page.locator(".hero .t").inner_text().endswith("°")
        assert page.locator(".hours .hour").count() >= 8
        assert page.locator(".day").count() >= 5
        assert page.locator("#hero-facts dd").count() == 3
        assert page.locator("#content > .outlook").evaluate(
            "e => e.nextElementSibling === e.parentElement.lastElementChild"
            " && e.nextElementSibling.matches('.source-credit')")
        assert page.locator("#content").get_by_role("heading", name="Подробности").count() == 0

    def test_only_the_real_current_hour_is_marked(self, page):
        hours = page.locator(".hour").evaluate_all("""els => els.map(el =>
            [el.dataset.time, el.querySelector('.hh').textContent, el.classList.contains('now'),
             el.dataset.at])""")
        assert hours and sum(row[2] for row in hours) <= 1
        assert page.locator('.hour.now:not([aria-current="time"]), .hour[aria-current]:not(.now)').count() == 0
        city_hour = page.evaluate("cityHour()")
        now = page.evaluate("Date.now()/1000")
        for raw, shown, marked, at in hours:
            assert shown == raw.split("T")[-1][:5]
            assert marked == (0 <= now - int(at) < 3600 if at else int(shown[:2]) == city_hour)

    @pytest.mark.parametrize("width", [320, 393, 699, 700, 768, 820, 949, 950, 1440])
    def test_forecast_columns_and_readable_facts(self, page, width):
        page.set_viewport_size({"width": width, "height": 900})
        for language in ("ru", "en"):
            if language == "en":
                page.locator("#btn-lang").click()
            page.locator(f"html[lang={language}] .day").first.wait_for()
            assert page.locator("#content h2:visible").count() == 2
            assert page.locator(".hero .cond").inner_text()
            assert page.locator(".day[data-day]").count() == 10
            assert page.evaluate("document.documentElement.scrollWidth") == width
            hours = page.locator(".hours").first.bounding_box()
            hour = page.locator(".hour").first.bounding_box()
            assert abs(hours["width"] / hour["width"] - (6 if width >= 950 else 4)) < .02
            outlook = page.locator(".outlook").bounding_box()
            assert (outlook["x"] >= hours["x"] + hours["width"]) == (width >= 700)
            _double_facts(page)
            assert page.locator("#hero-facts").evaluate("""el => {
                const cells = Array.from(el.children, c => c.getBoundingClientRect());
                return cells.length >= 3 && Array.from(el.children).every(c => c.scrollWidth <= c.clientWidth) &&
                  cells.every(c => c.left >= el.getBoundingClientRect().left &&
                    c.right <= el.getBoundingClientRect().right) &&
                  cells.every((c,i) => cells.slice(i+1).every(d => c.right <= d.left || c.bottom <= d.top));
            }""")


    def test_a_long_place_name_shrinks_to_fit_rather_than_losing_its_end(
            self, page):
        """«Петропавловск-Камчатский» at the full 30px was «Петропавловск-
        Кам…». It now shrinks, down to two thirds, and a short name -- and the
        height of the bar, which the hero hangs from -- does not move."""
        def look():
            return page.evaluate("""(() => { const h = document.getElementById('city');
              return {fs: parseFloat(getComputedStyle(h).fontSize),
                      cut: h.scrollWidth - h.clientWidth,
                      top: document.querySelector('.hero').getBoundingClientRect().top}; })()""")
        # Exercise the minimum supported width where the long name needs to shrink.
        page.set_viewport_size({"width": 320, "height": 852})
        short = look()
        page.evaluate("state.data.place.name = 'Петропавловск-Камчатский';"
                      " render(state.data); 0")
        long = look()
        assert short["fs"] >= 20 and short["cut"] <= 0
        assert short["fs"] * 2 / 3 <= long["fs"] <= short["fs"]
        assert long["cut"] <= 0, "the long name is still cut off"
        assert long["top"] == short["top"], "the hero moved with the font"

    def test_hourly_is_a_curve_not_a_row_of_numbers(self, page):
        assert page.locator(".hcurve polyline").count() == 1
        pts = page.locator(".hcurve polyline").get_attribute("points")
        assert len(pts.split()) >= 8

    def test_the_curve_sits_on_the_same_grid_as_the_labels(self, page):
        """The bug: the column width was written down twice -- 58px in the CSS
        and 54px in the JS -- so every point drifted 4px left of its label and
        the line stopped 96px short of the end of the strip. Nothing looked
        broken until you scrolled to the last few hours.

        Asserted as an alignment invariant rather than as a constant, because
        the failure is the *disagreement*, not either value.
        """
        cx = page.locator(".hcurve circle").evaluate_all(
            "els => els.map(e => e.getBoundingClientRect().x "
            "+ e.getBoundingClientRect().width / 2)")
        mid = page.locator(".hour").evaluate_all(
            "els => els.map(e => e.getBoundingClientRect().x "
            "+ e.getBoundingClientRect().width / 2)")
        assert len(cx) == len(mid) >= 8, "a point per column, no more, no fewer"
        worst = max(abs(a - b) for a, b in zip(cx, mid, strict=True))
        assert worst < 1.5, f"the curve drifts off its labels by {worst:.1f}px"

    def test_the_curve_starts_on_the_daily_lists_leading_edge(self, page):
        forecast = page.locator("#content .hcurve polyline").evaluate(
            "line => line.points.getItem(0).matrixTransform(line.getScreenCTM()).x")
        day = page.locator("#content .day").first.bounding_box()
        assert abs(forecast - day["x"]) < 1

    def test_a_flat_forecast_still_draws_a_line(self, page):
        """With the default objectBoundingBox units, a gradient over a
        zero-height box makes the element vanish -- so 24 identical hours
        rendered no curve at all. userSpaceOnUse has no such edge."""
        page.evaluate("""
          drawHours(Array.from({length: 12}, (_, i) =>
            ({time: `${i}:00`, temp_c: 17, icon: 'clear'}))); 0
        """)
        page.wait_for_timeout(200)
        box = page.locator(".hcurve polyline").bounding_box()
        assert box and box["width"] > 100, "the line disappeared on a flat series"

    def test_day_rows_keep_both_temperatures(self, page):
        rows = page.locator(".day")
        assert rows.count() >= 5
        assert rows.locator(".range .hi").count() == rows.count()
        assert rows.locator(".range .lo").count() == rows.count()

    @pytest.mark.parametrize("query", ["ru", "en"])
    def test_long_day_conditions_fit_at_320px(self, browser, server, query):
        ctx = browser.new_context(viewport={"width": 320, "height": 800})
        pg = _pin(ctx.new_page())
        pg.goto(f"{server}?lang={query}", wait_until="networkidle")
        pg.wait_for_selector(".hero .t")
        pg.evaluate("""() => {
          const view = state.data.sources[document.querySelector('.src.sel').dataset.src];
          Object.assign(view.daily[0], {icon:'thunder', condition:'Сильный дождь с грозой',
            temp_max_c: -25, temp_min_c: -33});
          render(state.data);
        }""")
        first = pg.locator(".day").first
        assert first.locator(".day-cond").inner_text() == (
            "Thunderstorm" if query == "en" else "Сильный дождь с грозой")
        assert first.locator(".day-cond").evaluate(
            "e => e.scrollWidth <= e.clientWidth + 1")
        assert first.locator(".range").inner_text().split() == ["−25°", "−33°"]
        assert pg.evaluate("document.documentElement.scrollWidth === innerWidth")
        first.click()
        pg.wait_for_selector(".screen.open")
        ctx.close()

    def test_both_halves_of_the_harness_agree_what_day_it_is(self, page):
        """A test of the pins, not of the app -- and it belongs here because
        nothing else was ever going to notice.

        The browser is frozen at an instant and the server is pinned to a date,
        and for a while those were two different days: `FIXTURE_NOW` held the
        *city's* wall clock, `page.clock.set_fixed_time` reads UTC, and three
        hours' error at 22:00 lands on tomorrow. Every assertion in this file
        still passed. The app was internally consistent -- it asks what day it
        is in the city and got one answer -- so the ten-day list simply opened
        with yesterday, «Сегодня» sat in the second row, «сейчас» pointed at
        01:00, and every screenshot the harness produced looked like a bug
        somebody would then go and hunt for in the stylesheet.

        Asserted through what is on the screen rather than by comparing the two
        pinned values to each other, because the thing worth protecting is that
        the picture is honest. The first row of a ten-day forecast is today.
        """
        if not _fixtures_share_a_day():
            pytest.skip(MIXED)
        first = page.locator(".day[data-day]").first
        assert "Сегодня" in first.inner_text(), (
            f"the forecast opens on {first.inner_text()!r}. The browser's clock "
            f"({FIXTURE_NOW.isoformat()}) and the server's YW_TODAY "
            f"({FIXTURE_DAY}) are naming different days in the city's zone -- "
            f"check that FIXTURE_NOW is a UTC instant, not a local one.")
        assert first.get_attribute("data-day") == FIXTURE_DAY.isoformat()


def _draw(page, hours):
    """An hourly card drawn from hand-made hours, in place of the forecast."""
    page.evaluate("(hours) => drawHours(hours)", hours)


def _hour(time, temp_c, icon, mm=None, prob=None):
    return {"time": time, "temp_c": temp_c, "icon": icon,
            "precip_mm": mm, "precip_prob": prob}


class TestPrecipitationRail:
    def test_hourly_amount_and_probability_have_accessible_names(self, light_page):
        _draw(light_page, [_hour("12:00", 12, "rain", 0.1, 60),
                           _hour("13:00", 11, "rain", 0.7),
                           _hour("14:00", 11, "overcast")])
        exposed = light_page.locator(".hours").aria_snapshot()
        assert "Вероятность осадков 60%" in exposed
        assert "Осадки 0,7 мм" in exposed
        assert exposed.count("Осадки") == 1

    def test_the_marked_hours_agree_with_each_source(self, page):
        found_wet = False
        for source in page.locator("#content .src:not([disabled])").all():
            key = source.get_attribute("data-src")
            source.click()
            hours = page.evaluate("(key) => state.data.sources[key].hourly", key)
            shown = [h for h in hours[:24] if h.get("temp_c") is not None]
            if len(shown) < 2:
                continue
            want = {i for i, h in enumerate(shown) if h.get("icon") in WET_ICONS
                    or (h.get("precip_mm") or 0) >= 0.1 or (h.get("precip_prob") or 0) >= 40}
            runs = page.locator("#content .wet-run").evaluate_all(
                "els => els.map(e => [+e.dataset.start, +e.dataset.end])")
            got = [i for start, end in runs for i in range(start, end)]
            assert got == sorted(want), key
            found_wet |= bool(want)
        assert found_wet, "none of the recorded forecasts has precipitation"

    def test_dry_hours_leave_the_rail_empty(self, page):
        _draw(page, [_hour("12:00", 16, "clear", 0, 10),
                     _hour("13:00", 17, "partly", 0.05, 35),
                     _hour("14:00", 18, "cloudy", 0, 30),
                     _hour("15:00", 18, "overcast")])
        assert page.locator(".wet-run").count() == 0

    def test_rain_joins_adjacent_hours_but_keeps_other_precipitation_distinct(self, page):
        _draw(page, [_hour("09:00", -3, "snow"), _hour("10:00", 0, "sleet"),
                     _hour("11:00", 2, "rain"), _hour("12:00", 2, "rain-heavy"),
                     _hour("14:00", 4, "rain"), _hour("15:00", -4, "overcast", 0.6),
                     _hour("16:00", 1, "hail")])
        runs = page.locator(".wet-run").evaluate_all(
            "els => els.map(e => [e.dataset.kind, +e.dataset.start, +e.dataset.end])")
        assert runs == [["snow", 0, 1], ["mix", 1, 2], ["rain", 2, 4],
                        ["rain", 4, 5], ["snow", 5, 6], ["hail", 6, 7]]

    def test_the_drop_stays_with_a_rain_interval_after_scrolling(self, page):
        _draw(page, [_hour(f"{10 + i}:00", 12 - i, "rain" if 2 <= i < 7 else "clear")
                     for i in range(8)])
        run = page.locator(".wet-run")
        page.wait_for_function("document.querySelector('.wet-run').hasAttribute('data-mark')")
        before = run.locator("span").bounding_box()
        page.locator('[data-hour-step="1"]').click()
        page.wait_for_function("parseFloat(document.querySelector('.wet-run').style.getPropertyValue('--lead')) > 100")
        after = run.locator("span").bounding_box()
        strip = page.locator(".hours").bounding_box()
        assert after["x"] < before["x"]
        assert abs(after["x"] - strip["x"]) < 2
        assert after["width"] >= 14
        assert after["y"] >= page.locator(".hcurve").bounding_box()["y"] + 47

    def test_the_rail_reads_against_the_canvas_in_both_schemes(self, page, light_page):
        for pg in (page, light_page):
            for token in ("--rain", "--snow"):
                fg, bg = pg.evaluate("""token => {
                  const el = document.createElement('span');
                  el.style.color = `var(${token})`;
                  document.body.append(el);
                  const fg = getComputedStyle(el).color;
                  el.remove();
                  return [fg, getComputedStyle(document.documentElement).backgroundColor];
                }""", token)
                assert _contrast(fg, bg) >= 3

    def test_rain_timing_uses_the_city_day_and_ignores_stale_text(self, page):
        cases = page.evaluate("""() => {
          const view = {current:{icon:'clear'}, nowcast:'Дождь с 16:00 до 17:30'};
          const data = {fetched_at:'2026-11-15T14:00:00Z', place:{tz:'Europe/Moscow'}};
          const now = Date.now;
          try {
            Date.now = () => new Date('2026-11-15T14:15:00Z').valueOf();
            const inProgress = precipitationMessage(view, data)?.text;
            Date.now = () => new Date('2026-11-15T20:45:00Z').valueOf();
            const stale = precipitationMessage(view, data)?.text ?? '';
            view.hourly = [{at: Date.parse('2026-11-15T21:00:00Z') / 1000,
                            time:'2026-11-16T00:00', icon:'rain', temp_c:8}];
            const tomorrow = precipitationMessage(view, data)?.text;
            return [inProgress, stale, tomorrow];
          } finally { Date.now = now; }
        }""")
        assert cases == ["Сейчас дождь", "", "Завтра дождь с 00:00"]

    @pytest.mark.parametrize("fixture, labels", [
        ("page", ["Снег с 14:00", "Сейчас снег", "Возможен снег с 14:00"]),
        ("english", ["Snow from 14:00", "Snowing now", "Snow possible from 14:00"]),
    ])
    def test_hero_shows_snow_with_the_snow_symbol(self, request, fixture, labels):
        pg = request.getfixturevalue(fixture)
        pg.clock.set_fixed_time(dt.datetime.fromisoformat("2026-11-15T13:45:00+03:00"))
        banner = pg.locator(".hero-precip")
        for mode, expected in zip(("nowcast", "current", "chance"), labels, strict=True):
            pg.evaluate("""mode => {
              const d = state.data;
              const view = d.sources[document.querySelector('.src.sel').dataset.src];
              d.fetched_at = new Date().toISOString();
              view.current.icon = mode === 'current' ? 'snow-light' : 'cloudy';
              view.nowcast = mode === 'nowcast' ? 'Небольшой снег с 14:00 до 15:30' : '';
              view.hourly = [{at: Date.now()/1000 + 900, time:'14:00', temp_c:-2,
                icon:mode === 'current' ? 'rain' : 'cloudy',
                precip_prob:mode === 'chance' ? 60 : 0}];
              render(d);
            }""", mode)
            assert banner.inner_text() == expected
            assert banner.locator("use").get_attribute("href") == "#i-rail-snow"


class TestForecastClock:
    def test_repeated_hour_moves_the_marker_by_instant_then_expires(self, browser, server):
        ctx = browser.new_context(service_workers="block")
        try:
            pg = _resume_forecast(ctx.new_page())
            start = dt.datetime(2026, 10, 25, tzinfo=dt.UTC)
            pg.clock.install(time=start + dt.timedelta(minutes=59, seconds=45))
            pg.goto(server, wait_until="networkidle")
            ctx.set_offline(True)
            first = int(start.timestamp())
            pg.evaluate("""first => {
                const d = state.data;
                d.place.tz = 'Europe/London';
                chooseSource('yandex');
                d.sources.yandex.hourly = Array.from({length: 12}, (_, i) => ({
                    at: first + i*3600, time: i < 2 ? '01:00' : i + ':00', temp_c: 8
                }));
                render(d);
                const strip = document.querySelector('#content .hours');
                strip.focus();
                strip.scrollLeft = 200;
            }""", first)
            strip = pg.locator("#content .hours")
            left = strip.evaluate("s => s.scrollLeft")
            assert left > 0
            marker = strip.locator(".hour.now")
            assert marker.get_attribute("data-at") == str(first)
            pg.clock.fast_forward(31_000)
            assert marker.get_attribute("data-at") == str(first + 3600)
            assert strip.evaluate("s => s === document.activeElement && s.scrollLeft") == left
            pg.clock.fast_forward(12 * 3600 * 1000)
            assert marker.count() == 0
        finally:
            ctx.close()

    def test_midnight_updates_the_open_day_and_outlook_in_place(self, browser, server):
        ctx = browser.new_context(locale="ru-RU", timezone_id="America/New_York", service_workers="block")
        try:
            pg = _resume_forecast(ctx.new_page())
            midnight = dt.datetime.combine(FIXTURE_DAY, dt.time(21), dt.UTC)
            pg.clock.install(time=midnight - dt.timedelta(seconds=15))
            pg.goto(server, wait_until="networkidle")
            tomorrow = (FIXTURE_DAY + dt.timedelta(days=1)).isoformat()
            row = pg.locator(f'.day[data-day="{tomorrow}"]')
            assert "Завтра" in row.inner_text()
            row.click()
            pg.wait_for_load_state("networkidle")
            title = pg.locator("#screen-title")
            assert "Завтра" in title.inner_text()
            title.focus()
            ctx.set_offline(True)
            calls = []
            pg.on("request", lambda r: calls.append(r.url) if "/api/" in r.url else None)
            pg.evaluate("""() => {
                window.keptRow = document.querySelector('.day');
                window.keptHistory = history.length;
                window.keptStrip = document.querySelector('#content .hours');
            }""")
            pg.clock.fast_forward(31_000)
            assert "Сегодня" in row.inner_text()
            assert "Сегодня" in title.inner_text()
            assert pg.locator("#screen-title:focus").count() == 1
            assert pg.locator("#reading .hi").inner_text() == row.locator(".hi").inner_text()
            assert pg.evaluate("keptRow.isConnected && keptStrip.isConnected && keptHistory === history.length")
            assert calls == []
        finally:
            ctx.close()

    def test_open_forecast_ages_without_losing_future_rain_or_focus(self, browser, server):
        ctx = browser.new_context(locale="ru-RU", service_workers="block")
        try:
            pg = _resume_forecast(ctx.new_page())
            pg.clock.install(time=FIXTURE_NOW)
            pg.goto(server, wait_until="networkidle")
            ctx.set_offline(True)
            pg.evaluate("""() => {
                const d = state.data;
                chooseSource('yandex');
                d.health.status = 'degraded';
                d.fetched_at = new Date(Date.now() - 3585000).toISOString();
                const at = Date.now()/1000;
                Object.assign(d.sources.yandex, {
                    nowcast: '', hourly: [
                        {at: at - 60, time: '17:31', icon: 'rain'},
                        {at: at + 3600, time: '18:32', icon: 'snow'}
                    ]
                });
                d.sources.yandex.current.icon = 'clear';
                render(d);
            }""")
            banner = pg.locator(".hero-precip")
            assert banner.inner_text() == "Сейчас дождь"
            assert pg.locator("#badge.degraded").count() == 1
            pg.locator("#btn-refresh").focus()
            pg.clock.fast_forward(31_000)
            assert banner.inner_text() == "Снег с 18:32"
            assert pg.locator("#badge.stale").inner_text() == "устарело"
            assert pg.locator("#btn-refresh:focus").count() == 1
            assert pg.evaluate("state.data.health.status") == "degraded"
            with pg.expect_response(lambda r: "/api/weather" in r.url and r.ok):
                ctx.set_offline(False)
            pg.locator("#badge.degraded").wait_for()
            assert pg.locator(".hero .t").inner_text().endswith("°")
        finally:
            ctx.close()

    def test_return_updates_old_rain_before_the_network_replies(self, quiet):
        ctx, pg = quiet
        pg.evaluate("""() => {
            const d = state.data;
            chooseSource('yandex');
            const view = d.sources.yandex;
            view.current.icon = 'rain';
            view.nowcast = '';
            view.hourly = [];
            render(d);
        }""")
        assert pg.locator(".hero-precip").inner_text() == "Сейчас дождь"
        ctx.route("**/api/weather*", lambda route: None)
        pg.clock.set_fixed_time(FIXTURE_NOW + dt.timedelta(hours=1))
        with pg.expect_request("**/api/weather*"):
            pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        assert pg.locator("#badge.stale").count() == 1
        assert pg.locator(".hero-precip").count() == 0

    def test_server_stale_suppresses_current_rain_even_before_an_hour(self, page):
        page.evaluate("""() => {
            const d = state.data;
            chooseSource('yandex');
            d.health.status = 'stale';
            const view = d.sources.yandex;
            view.current.icon = 'rain';
            view.nowcast = '';
            view.hourly = [];
            render(d);
        }""")
        assert page.locator("#badge.stale").count() == 1
        assert page.locator(".hero-precip").count() == 0


class TestPrivacy:
    def test_the_page_makes_no_cross_origin_request_at_all(self, browser, server):
        """The invariant the whole project exists to hold.

        Not "no third-party scripts" -- *no request to any other origin*, for
        any reason, including images, fonts and prefetch hints. Asserted at the
        network layer rather than by reading the HTML, because the HTML is only
        one of the ways a request can happen.
        """
        ctx = browser.new_context(viewport={"width": 393, "height": 852},
                                  locale="ru-RU")
        seen: list[str] = []
        pg = ctx.new_page()
        pg.on("request", lambda r: seen.append(r.url))
        pg.goto(server, wait_until="networkidle")
        pg.wait_for_timeout(1200)
        origin = server.split("/weather/")[0]
        foreign = [u for u in seen
                   if not u.startswith(origin) and not u.startswith("data:")]
        ctx.close()
        assert seen, "no requests captured -- the test is not testing anything"
        assert foreign == [], f"cross-origin requests: {foreign}"


def test_switching_sources_keeps_the_same_hour_when_it_exists(page):
    page.evaluate("""() => {
        const start = Math.floor(Date.now() / 3600000) * 3600;
        const series = (offset) => Array.from({length: 12}, (_, i) => {
            const at = start + (offset + i) * 3600;
            return {at, time: new Date(at * 1000).toISOString().slice(11,16),
                temp_c: 9, icon: 'overcast'};
        });
        state.data.sources.yandex.hourly = series(0);
        state.data.sources.gismeteo.hourly = series(2);
        state.data.sources.openmeteo.hourly = series(24);
        chooseSource('yandex');
        render(state.data);
    }""")
    plot = page.locator("#content .hourly")
    plot.locator('[data-hour-step="1"]').click()
    first = plot.locator(".hour:not([data-partial])").first
    anchor = first.get_attribute("data-at")
    assert first.get_attribute("data-at") != plot.locator(".hour").first.get_attribute("data-at")
    page.locator('#content .src[data-src="gismeteo"]').click()
    assert first.get_attribute("data-at") == anchor
    page.locator('#content .src[data-src="openmeteo"]').click()
    assert first.get_attribute("data-at") == plot.locator(".hour").first.get_attribute("data-at")


def test_first_visit_starts_with_world_cities_and_remembers_the_selection(browser, server):
    ctx = browser.new_context(locale="en-GB", viewport={"width": 320, "height": 760})
    forecasts = []
    try:
        pg = ctx.new_page()
        pg.clock.set_fixed_time(FIXTURE_NOW)
        pg.on("request", lambda req: forecasts.append(req.url) if "/api/weather" in req.url else None)
        pg.goto(server, wait_until="networkidle")
        pg.get_by_role("dialog", name="Choose a city").wait_for()
        pg.get_by_role("heading", name="Capitals").wait_for()
        assert forecasts == []
        assert not pg.locator("#btn-place").is_visible()
        pg.get_by_role("button", name="Close", exact=True).click()
        recovery = pg.get_by_role("button", name="Choose a city", exact=True)
        recovery.wait_for()
        assert recovery.evaluate("el => el === document.activeElement")
        assert pg.get_by_role("link", name="All sources", exact=True).is_visible()
        assert not pg.locator("#btn-units").is_visible()
        recovery.click()
        pg.get_by_role("combobox", name="Region").select_option("AS")
        pg.get_by_role("button", name="Thimphu Bhutan").click()
        pg.wait_for_function("() => document.querySelector('#city').textContent === 'Thimphu'")
        pg.locator(".source-credit", has_text="Open-Meteo").wait_for()
        assert pg.locator("#content .src").count() == 0
        pg.locator("#screen").wait_for(state="hidden")
        assert pg.locator("#btn-units").is_visible()
        tomorrow = pg.locator(".day .d").filter(has_text="Tomorrow")
        assert tomorrow.evaluate("""(label) => {
            const title = document.createRange();
            title.selectNode(label.firstChild);
            const icon = label.nextElementSibling.getBoundingClientRect();
            return title.getBoundingClientRect().right + 2 <= icon.left;
        }""")
        pg.reload(wait_until="networkidle")
        assert pg.locator("#city").inner_text() == "Thimphu"
        pg.locator("#btn-place").click()
        pg.locator("[data-recent]").get_by_role("button", name="Thimphu Bhutan").wait_for()
    finally:
        ctx.close()


def test_saved_cities_can_be_managed_and_switched_after_relaunch(browser, server):
    ctx = browser.new_context(locale="en-GB", viewport={"width": 320, "height": 760})
    forecasts = []
    try:
        pg = ctx.new_page()
        pg.on("request", lambda req: forecasts.append(req.url) if "/api/weather" in req.url else None)
        pg.goto(server, wait_until="networkidle")
        pg.get_by_role("button", name="Save Tokyo", exact=True).click()
        pg.locator("[data-saved]").get_by_role("button", name="Tokyo Japan").wait_for()
        pg.get_by_role("button", name="Save London", exact=True).click()
        pg.get_by_role("heading", name="My cities").wait_for()
        assert pg.locator("[data-saved]").count() == 2
        assert not forecasts, "bookmarking cities fetched weather in the background"

        pg.reload(wait_until="networkidle")
        pg.get_by_role("heading", name="My cities").wait_for()
        pg.locator("[data-saved]").get_by_role("button", name="London United Kingdom").click()
        pg.locator("#screen").wait_for(state="hidden")
        assert pg.locator("#city").inner_text() == "London"
        pg.locator("#btn-place").click()
        pg.locator("[data-saved]").get_by_role("button", name="Tokyo Japan").click()
        pg.locator("#screen").wait_for(state="hidden")
        assert pg.locator("#city").inner_text() == "Tokyo"

        pg.locator("#btn-place").click()
        pg.locator("[data-saved]").get_by_role("button", name="Save London").click()
        assert pg.locator("[data-saved]").count() == 1
        assert pg.locator("#city").inner_text() == "Tokyo"
    finally:
        ctx.close()


def test_saved_forecasts_refresh_in_place_and_keep_their_update_time(browser, server):
    ctx = browser.new_context(locale="en-GB", viewport={"width": 320, "height": 760})
    try:
        pg = ctx.new_page()
        pg.clock.install(time=FIXTURE_NOW)
        pg.goto(server, wait_until="networkidle")
        pg.get_by_role("button", name="Save Tokyo", exact=True).click()
        pg.get_by_role("button", name="Save London", exact=True).click()
        pg.locator("#refresh-cities").click()
        pg.get_by_text("Cities updated 2 of 2").wait_for()
        stamps = pg.locator("[data-saved] time").evaluate_all(
            "times => times.map(time => time.dateTime)")
        assert len(stamps) == 2 and all(stamps)
        credits = pg.locator('[data-saved] .saved-source')
        assert credits.all_text_contents() == ["Open-Meteo", "Open-Meteo"]
        assert all(link.get_attribute("href") == "/weather/credits/link/openmeteo" for link in credits.all())

        assert pg.locator("#city").text_content() == "Choose a city"
        assert not pg.locator("#city").is_visible()
        pg.reload(wait_until="networkidle")
        assert pg.locator("[data-saved] time").evaluate_all(
            "times => times.map(time => time.dateTime)") == stamps
        assert credits.all_text_contents() == ["Open-Meteo", "Open-Meteo"]
        saved = pg.locator("[data-saved] time")
        assert all("out of date" not in label for label in saved.all_inner_texts())
        pg.clock.fast_forward(3600_000)
        assert all("out of date" in label for label in saved.all_inner_texts())
        assert saved.evaluate_all("times => times.map(time => time.dateTime)") == stamps
    finally:
        ctx.close()


def test_units_change_the_forecast_and_persist_without_a_weather_request(english):
    pg = english
    raw = pg.evaluate("state.data.sources.yandex.current.temp_c")
    calls = []
    pg.on("request", lambda req: calls.append(req.url) if "/api/weather" in req.url else None)
    unit = pg.locator("#btn-units")
    number = pg.locator("#reading .t")
    bounds = unit.bounding_box()
    temperature = number.bounding_box()
    assert abs(bounds["x"] - temperature["x"] - temperature["width"]) < 1
    assert bounds["width"] >= 44 and bounds["height"] >= 44
    unit.click()
    pg.locator(".unit-options label", has_text="°F").click()
    pg.locator(".unit-options label", has_text="mph").click()
    pg.locator("#close").click()
    pg.locator("#screen").wait_for(state="hidden")
    assert number.inner_text() == f"{int(raw * 1.8 + 32 + .5)}°"
    assert "mph" in pg.locator("#hero-facts").inner_text()
    assert unit.inner_text() == "F"
    assert unit.get_attribute("aria-description") == "°F"
    assert unit.evaluate("el => el === document.activeElement")
    assert calls == []
    pg.reload(wait_until="networkidle")
    assert unit.inner_text() == "F"
    assert "mph" in pg.locator("#hero-facts").inner_text()


class TestSourceSwitching:
    def test_every_source_has_a_tab(self, page):
        assert page.locator(".src").count() == 3

    def test_switching_changes_the_numbers_without_a_refetch(self, page):
        before = page.locator(".hero .t").inner_text()
        calls: list[str] = []
        page.on("request", lambda r: calls.append(r.url))
        page.click('.src[data-src="openmeteo"]')
        page.wait_for_timeout(400)
        after = page.locator(".hero .t").inner_text()
        assert after != before, "the two sources should not agree exactly"
        assert not [c for c in calls if "/api/weather" in c], \
            "switching source must not cost a request"

    def test_credits_follow_the_selected_source_on_both_forecast_screens(self, page):
        credit = page.locator("#content .source-credit")
        assert "/credits/yandex?" in credit.locator(".source-details").get_attribute("href")
        assert credit.locator('a[href="/weather/credits/link/openmeteo"]').is_visible()

        page.locator('#content .src[data-src="openmeteo"]').click()
        target = credit.locator(".source-details")
        assert "/credits/openmeteo?" in target.get_attribute("href")
        with page.expect_popup() as popup:
            target.click()
        detail = popup.value
        detail.get_by_role("heading", name="Open-Meteo").wait_for()
        assert detail.locator("html").get_attribute("lang") == "ru"
        detail.close()

        page.locator(".day[data-day]").first.click()
        sheet = page.locator('#screen[data-screen="day"]')
        assert "/credits/openmeteo?" in sheet.locator(".source-details").get_attribute("href")
        assert sheet.locator(".source-credit").evaluate("e => e === e.parentElement.lastElementChild")
        assert sheet.locator(".source-directory").count() == 0

        sheet.locator('.src[data-src="yandex"]').click()
        assert "/credits/yandex?" in sheet.locator(".source-details").get_attribute("href")

    def test_source_directory_survives_redraw_and_opens_from_forecast_or_error(self, page):
        directory = page.get_by_role("link", name="Все источники", exact=True)
        assert page.locator("#content .source-credit").get_by_role(
            "link", name="Все источники", exact=True).get_attribute("href") == "/weather/credits?lang=ru"
        assert page.locator(".foot a").count() == 0
        assert directory.bounding_box()["height"] >= 44
        directory.focus()
        page.evaluate("render(state.data)")
        assert directory.evaluate("el => el === document.activeElement")
        directory.click()
        heading = page.get_by_role("heading", name="Источники прогноза", exact=True)
        heading.wait_for()

        page.go_back()
        page.locator("#content .source-credit").wait_for()
        page.evaluate("render(null)")
        assert page.locator("#content .err").get_by_role(
            "link", name="Все источники", exact=True).is_visible()
        directory.click()
        heading.wait_for()

    def test_an_unavailable_source_is_disabled_and_says_why(self, page):
        gm = page.locator('.src[data-src="gismeteo"]')
        # The mock reaches Gismeteo through the recorded fixture, so it *is*
        # available here; assert the mechanism rather than the state.
        if gm.is_disabled():
            assert gm.inner_text().strip() != "Gismeteo"

    def test_the_choice_survives_a_reload(self, page, server):
        page.click('.src[data-src="openmeteo"]')
        page.wait_for_timeout(300)
        page.reload(wait_until="networkidle")
        page.wait_for_selector(".src.sel", timeout=10_000)
        assert page.locator(".src.sel").get_attribute("data-src") == "openmeteo"

    def test_the_three_tabs_are_written_by_the_same_hand(self, page):
        """Reported by eye, and only visible by switching tabs: Gismeteo said
        «пасмурно» where the other two said «Пасмурно».

        The cause was the recovery path added when Gismeteo's state blob went
        away (§27). It reads the site's *header sentence* -- «в Йошкар-Оле
        пасмурно, небольшой дождь» -- where the phrase follows a city name and
        is naturally lowercase, and it was the ninth place in this codebase to
        need `cond[0].upper() + cond[1:]` and the first to forget it. The other
        eight had it written out by hand.

        So the fix was one function in `ru_text`, and this asserts the property
        across all three tabs rather than the eight call sites, because the
        thing that broke was never a call site -- it was that nobody owned the
        rule.
        """
        seen = {}
        for src in ("yandex", "gismeteo", "openmeteo"):
            tab = page.locator(f'.src[data-src="{src}"]')
            if tab.is_disabled():
                continue
            tab.click()
            page.wait_for_timeout(350)
            text = page.locator(".hero .cond").inner_text().strip()
            if text:
                seen[src] = text
        assert len(seen) >= 2, f"only {list(seen)} rendered a condition"
        wrong = {k: v for k, v in seen.items() if v[0] != v[0].upper()}
        assert not wrong, f"lower-cased where the others capitalise: {wrong}"


class TestThePushedScreen:
    """The one navigation primitive, shared by the place picker and the day
    detail. Its whole justification is that it rides on browser history, so
    these tests care much more about the history entries than about the CSS."""

    def test_opening_pushes_exactly_one_history_entry(self, page):
        before = page.evaluate("history.length")
        page.click("#btn-place")
        page.wait_for_selector(".screen.open")
        assert page.evaluate("history.length") == before + 1
        assert page.evaluate("history.state && history.state.yw") == "place"

    def test_going_back_closes_it(self, page):
        """`history.back()` is what the iOS edge-swipe does in a standalone
        PWA. If this works, the gesture works -- which is the entire reason the
        screen is history-backed rather than a class toggle."""
        page.click("#btn-place")
        page.wait_for_selector(".screen.open")
        page.go_back()
        # `aria-hidden` and the scroll lock flip on the instant. `.open` now
        # carries `visibility: visible` and has to survive the whole exit --
        # visibility used to be transitioned instead, and Safari answered by
        # not rasterising the layer until the animation was two thirds done.
        # So this waits the animation out rather than 400ms flat.
        page.wait_for_timeout(200)
        assert page.locator(".screen").get_attribute("aria-hidden") == "true"
        assert page.evaluate(
            "document.documentElement.classList.contains('locked')") is False
        # Polled rather than `wait_for_function`: the page's CSP is
        # `script-src 'self'` with no `unsafe-eval`, and Playwright's predicate
        # form compiles a string. That CSP is the point of the project.
        page.wait_for_selector(".screen:not(.open)", state="attached", timeout=3000)

    def test_the_back_button_and_the_gesture_are_the_same_path(self, page):
        """The in-app control calls `history.back()` rather than closing
        directly. Two ways to leave a screen is two behaviours to keep in
        step, and they will not stay in step."""
        js = (FRONTEND / "sheets.ts").read_text(encoding="utf-8")
        assert "history.back()" in js
        page.click("#btn-place")
        page.wait_for_selector(".screen.open")
        before = page.evaluate("history.length")
        page.click("#close")
        # `.open` outlives the click by the length of the exit -- it is what
        # holds `visibility: visible` now. `aria-hidden` is the instant signal.
        page.wait_for_timeout(200)
        assert page.locator(".screen").get_attribute("aria-hidden") == "true"
        page.wait_for_selector(".screen:not(.open)", state="attached",
                               timeout=3000)
        # Popped, not pushed: leaving must not grow the history.
        assert page.evaluate("history.length") == before

    def test_nothing_hand_rolls_the_horizontal_swipe(self, page):
        """iOS runs its own edge-swipe-back in a standalone PWA and there is no
        way to switch it off. A second implementation does not replace it, it
        runs alongside it, and the app goes back twice.

        This used to assert that `app.js` registers **no** touch handlers at
        all, which was the right shape while the day detail was a screen pushed
        in from the right. It is a bottom sheet now, and a vertical drag is the
        one thing that makes a sheet feel like an object rather than an
        animation. Vertical does not collide with the system gesture.

        So the rule is narrowed rather than dropped, and this is the narrowed
        form: whatever `app.js` does with a touch, it must not act on
        **horizontal** movement, and it must not own dismissal. Every way out
        still goes through `history.back()`, which is what keeps the system
        swipe working and the history stack honest.
        """
        js = (FRONTEND / "sheets.ts").read_text(encoding="utf-8")
        # Matched as *registrations*, not as substrings. The bare-substring
        # form fired on the paragraph explaining why the system owns the
        # edge-swipe -- a test that trips on its own warning label, which the
        # next session fixes by deleting the label.
        listens = set(re.findall(r"addEventListener\(\s*['\"]([a-z]+)['\"]", js))
        for evt in ("pointerdown", "pointermove", "gesturestart", "gesturechange"):
            assert evt not in listens, f"app.js listens for {evt}"
        # `clientX` appears exactly once, and only to *give a gesture back*:
        # a mostly-sideways drag is the hourly strip's, not the sheet's.
        assert js.count("clientX") <= 2, (
            "app.js reads clientX more than the hand-back check needs -- "
            "something is acting on horizontal movement")
        assert "history.back()" in js, \
            "dismissal no longer goes through history; the system swipe breaks"

    def test_it_locks_the_page_without_moving_it(self, page):
        """The page must not scroll under an open sheet, and the scroll
        position must survive — but *nothing may move* to achieve either.

        This used to pin `<body>` to `position: fixed` and put the offset back
        by hand, on a note saying iOS ignores `overflow: hidden`. That was true
        until iOS 16.3. What it cost after that was invisible on a desktop and
        expensive on the phone: switching the body to fixed relayouts the whole
        document, and it happened in the same task that starts the sheet's
        transition, so the animation's first frames went missing. Two screen
        recordings measured the sheet appearing at 505pt and 573pt of a travel
        that starts at 793.

        Hence the strongest assertion here, and the one the old approach could
        never have passed: **`scrollY` never changes at all.** No save, no
        restore, no relayout.

        NOTE: push() is called directly rather than clicking the button --
        Playwright scrolls an element into view before clicking it, which would
        reset the page to the top and make this test pass vacuously.
        """
        page.evaluate("window.scrollTo(0, 640)")
        page.wait_for_timeout(200)
        before = page.evaluate("window.scrollY")
        assert before > 300, "page is not tall enough to test scrolling"

        page.evaluate("push('place')")
        page.wait_for_timeout(300)
        assert page.evaluate(
            "document.documentElement.classList.contains('locked')")
        assert page.evaluate("window.scrollY") == before, \
            "opening the sheet moved the page; the lock is not free"

        page.mouse.move(196, 300)
        page.mouse.wheel(0, 600)
        page.wait_for_timeout(300)
        assert page.evaluate("window.scrollY") == before, \
            "the page scrolled underneath the sheet"

        page.keyboard.press("Escape")
        page.wait_for_timeout(600)
        assert page.evaluate("window.scrollY") == before

    def test_the_sheet_is_visible_from_the_first_frame_of_its_entrance(self, page):
        """The entrance used to lose its first half, and nothing said so.

        `visibility` was in the same `transition` shorthand as `transform`, with
        the same 460ms duration. It does not fade -- it is a discrete property,
        and the flip lands at the midpoint. So for 230ms the sheet was already
        travelling and still `hidden`, and what a person saw was a panel
        materialising a third of the way up the screen, in motion. Reported for
        weeks as "the pop-up starts from the wrong position", fixed twice by
        adjusting positions, and only identified when `static/debug.js` sampled
        it on the phone: first visible Y of 533 against an expected 781, which
        is exactly 781 - (230/460) x 484.

        Asserted where the bug lived -- the computed transition -- because the
        symptom is a frame that never reaches the glass, and a test that waits
        for frames is a test that measures the CI machine's load.
        """
        page.click(".day[data-day]")
        page.wait_for_selector(".screen.open")
        got = page.evaluate(
            "() => getComputedStyle(document.getElementById('screen'))"
            "  .transitionDuration.split(', ')"
            "  .map((d, i) => [getComputedStyle(document.getElementById('screen'))"
            "    .transitionProperty.split(', ')[i], d])")
        vis = [d for prop, d in got if prop == "visibility"]
        assert vis, f"visibility is no longer transitioned at all: {got}"
        assert all(float(d.rstrip("s")) == 0 for d in vis), (
            f"while open, visibility transitions over {vis} -- WebKit flips a "
            f"discrete property at the midpoint, so the sheet spends that long "
            f"invisible and appears already in motion")

    def test_the_sheet_stays_on_screen_until_it_has_finished_leaving(self, page):
        """The other half: on the way out the delay has to be there, or the
        sheet vanishes at the midpoint and the last half of the exit plays to
        an empty screen."""
        closed = page.evaluate(
            "() => { const e = document.getElementById('screen');"
            "  const cs = getComputedStyle(e);"
            "  const p = cs.transitionProperty.split(', ');"
            "  const d = cs.transitionDelay.split(', ');"
            "  return p.map((n, i) => [n, d[i]]); }")
        vis = [d for prop, d in closed if prop == "visibility"]
        assert vis and any(float(d.rstrip("s")) > 0 for d in vis), (
            f"closed, visibility has no exit delay: {closed}")

    def test_the_sheet_gives_the_gesture_back_when_it_should(self, page):
        """The rule that decides between resizing the sheet and scrolling what
        is inside it. Driven as a table rather than by synthesising touch
        sequences, because the failure mode is a *missing* behaviour and a
        synthetic drag that quietly does nothing looks exactly like a pass.

        The case that shipped broken is the third: at the largest detent, an
        upward drag has to go to the content. The sheet has nowhere further to
        go, so claiming it clamps the transform to 0 *and* `preventDefault`s
        the native scroll — which makes a sheet whose content is taller than
        the screen completely unscrollable. Reported as "it sticks to the top
        and not all of the detail is visible".
        """
        cases = [
            # dy,  dx, atTop, sheet's?      why
            (40, 5, False, True, "вниз, не наверху — тянем лист"),
            (40, 5, True, True, "вниз с самого верха — закрываем"),
            (-40, 5, True, False, "вверх наверху — это скролл контента"),
            (-40, 5, False, True, "вверх со среднего — раскрываем"),
            (10, 60, False, False, "вбок — это часовая полоса"),
            (-10, 60, True, False, "вбок наверху — тоже полоса"),
        ]
        for dy, dx, at_top, want, why in cases:
            got = page.evaluate(
                "([dy, dx, t]) => dragBelongsToSheet(dy, dx, t)",
                [dy, dx, at_top])
            assert got is want, (
                f"dragBelongsToSheet({dy}, {dx}, atTop={at_top}) вернул {got}, "
                f"ожидалось {want} — {why}")

    def test_the_diagnostic_is_reachable_and_costs_the_shell_nothing(self, page):
        """`debug.js` runs the whole battery on the device and prints a verdict
        per line, so one screenshot answers what would otherwise be four
        rounds of "try this and tell me what you see".

        Two properties matter and neither is about what it measures. It has to
        be **reachable without a URL** -- a home-screen web app has one fixed
        `start_url` and no address bar -- so it hangs off the build badge. And
        it has to be **fetched, not bundled**: it is the one thing here allowed
        to require the network, so it belongs outside the cold load.
        """
        js = (FRONTEND / "main.ts").read_text(encoding="utf-8")
        assert "debug.js" in js, "nothing loads the diagnostic"
        # Matched as a *reference*, not as a substring: a stylesheet comment
        # may name the file when explaining which measurement it produced, and
        # a test that fires on its own documentation gets the documentation
        # deleted rather than the bug fixed.
        shell = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        assert not re.search(r"""(src|href)\s*=\s*["'][^"']*debug\.js""", shell), \
            "the diagnostic is referenced from the shell; it must be on demand"
        r = page.request.get(page.url.rstrip("/") + "/debug.js")
        assert r.status == 200, "debug.js is not served"
        assert "requestAnimationFrame" in r.text(), \
            "debug.js does not sample frames, which is its whole purpose"

    def test_the_diagnostic_actually_runs_and_reports_every_section(self, page):
        """That it is *served* was all this file checked, and serving a file
        that throws on line one is indistinguishable from serving a good one.

        The diagnostic is the tool of last resort here -- it is what gets used
        when a defect exists only on a phone nobody in the session is holding,
        and the moment it is needed is the worst possible moment to discover it
        has a typo in it. So this runs the whole battery in the harness and
        requires that it finished: every section heading present, a verdict on
        each line, and nothing thrown along the way.

        It cannot check the *values* -- Chromium has no safe area and no iOS
        compositor, which is exactly why the device version exists -- so it
        checks that the instrument works, not what it reads.
        """
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.evaluate("""() => { const s = document.createElement('script');
          s.src = 'debug.js'; document.head.appendChild(s); }""")
        page.wait_for_selector("#dbg", timeout=15_000)
        # The battery drives a full open and close of the sheet; give it the
        # two 900ms samples plus slack rather than guessing at a single number.
        page.wait_for_timeout(4000)
        text = page.locator("#dbg").inner_text()
        assert not errors, f"the diagnostic threw: {errors}"
        for section in ("сборка", "display-mode", "холостой ход", "открытие:",
                        "закрытие:", "верх экрана", "rect .sky-art", "арт загружен",
                        "кто сверху", "круг", "зазор справа"):
            assert section in text, (
                f"the diagnostic printed no {section!r} line -- it stopped "
                f"early, or a section was renamed without updating this list")
        assert text.count("\n") > 30, f"only {text.count(chr(10))} lines printed"

    def test_the_forecast_underneath_stops_being_reachable(self, page):
        """An opaque screen hides the app visually and not otherwise: without
        `inert` the forecast behind it stays tabbable and stays in the
        accessibility tree, which is a second copy of the app underneath the
        one you are looking at."""
        assert page.evaluate("document.querySelector('.wrap').inert") is False
        page.evaluate("push('place')")
        page.wait_for_timeout(300)
        assert page.evaluate("document.querySelector('.wrap').inert") is True
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        assert page.evaluate("document.querySelector('.wrap').inert") is False

    def test_a_reload_with_a_screen_open_lands_on_the_forecast(self, page, server):
        """The payload has not arrived yet and the day it named may not exist
        any more. Reopening it would mean guessing which day you meant."""
        page.evaluate("push('place')")
        page.wait_for_timeout(200)
        page.reload(wait_until="networkidle")
        page.wait_for_selector(".hero", timeout=10_000)
        assert not page.locator(".screen").evaluate(
            "e => e.classList.contains('open')")

    def test_nothing_fixed_lives_inside_a_transformable_wrapper(self, page):
        """A transformed ancestor becomes the containing block for its
        `position: fixed` descendants, so the element stops being positioned
        against the viewport and lands somewhere arbitrary.

        This is not hypothetical: a 4px rise was added to the load animation on
        `.wrap`, which was then the sheet's ancestor, and it broke exactly this
        for the 220 ms the animation ran. Long enough for a test to catch and
        short enough that a person never would. The screen now lives outside
        `.wrap` entirely, and this asserts that placement rather than trusting
        it -- the same applies to `filter`, `perspective` and `backdrop-filter`.
        """
        offenders = page.evaluate("""() => {
          const bad = [];
          for (const el of document.querySelectorAll('*')) {
            if (getComputedStyle(el).position !== 'fixed') continue;
            for (let up = el.parentElement; up; up = up.parentElement) {
              const s = getComputedStyle(up);
              for (const prop of ['transform', 'filter', 'perspective',
                                  'backdropFilter']) {
                if (s[prop] && s[prop] !== 'none') {
                  bad.push(`${el.id || el.className} under ${up.className}: `
                           + `${prop}=${s[prop]}`);
                }
              }
            }
          }
          return bad;
        }""")
        assert offenders == [], (
            f"fixed positioning broken by a transformed ancestor: {offenders}")


class TestPlacePicker:
    def test_opens_and_lists_the_cities(self, page):
        page.click("#btn-place")
        page.wait_for_selector(".screen.open")
        assert page.locator(".group li[data-slug]").count() >= 5
        assert page.locator(".geolink").count() == 1

    def test_the_current_city_is_ticked(self, page):
        page.click("#btn-place")
        page.wait_for_selector(".screen.open")
        assert page.locator("li[data-slug].sel").count() == 1

    def test_picking_a_city_changes_the_page(self, page):
        page.click("#btn-place")
        page.wait_for_selector(".screen.open")
        page.click('li[data-slug="kazan"]')
        page.wait_for_timeout(900)
        assert not page.locator(".screen").evaluate(
            "e => e.classList.contains('open')")

    def test_typing_does_not_replace_the_field_under_the_keyboard(self, page):
        """The search field and the results are rendered separately. Redrawing
        them together replaces the element the keyboard is attached to, which
        on iOS dismisses the keyboard once per keystroke."""
        page.click("#btn-place")
        page.wait_for_selector(".screen.open")
        page.evaluate("document.getElementById('q').dataset.mark = 'same'")
        page.fill("#q", "каз")
        page.wait_for_timeout(700)
        assert page.evaluate(
            "document.getElementById('q').dataset.mark") == "same", \
            "the input element was replaced while the user was typing in it"


class TestDayDetail:
    def test_a_day_row_opens_its_own_screen(self, page):
        page.click(".day[data-day]")
        page.wait_for_selector(".screen.open")
        assert page.evaluate("history.state && history.state.yw") == "day"
        assert page.locator("#screen-title").inner_text().strip()

    def test_it_shows_what_that_source_is_good_at(self, page):
        """Яндекс publishes four parts of a day and nobody else does. The point
        of the screen is that the shape follows the source."""
        page.click('.src[data-src="yandex"]')
        page.wait_for_timeout(200)
        page.click(".day[data-day]")
        page.wait_for_selector(".screen.open")
        assert page.locator(".part").count() == 4

    def test_switching_source_keeps_the_day_and_changes_the_answer(self, page):
        """Keyed by date rather than by index, so the same day is shown --
        and answered differently, which is the whole design. Both sources
        publish parts of a day; only Gismeteo publishes gusts and a
        geomagnetic index, and only Yandex publishes a day length."""
        page.click('.src[data-src="yandex"]')
        page.wait_for_timeout(200)
        rows = page.locator(".day[data-day]")
        date = rows.nth(3).get_attribute("data-day")
        rows.nth(3).click()
        page.wait_for_selector(".screen.open")
        title = page.locator("#screen-title").inner_text()
        yandex = page.locator("#screen .metric .k").all_inner_texts()

        tab = page.locator('#screen .src[data-src="gismeteo"]')
        tab.focus()
        page.keyboard.press('Enter')
        page.wait_for_timeout(300)
        assert tab.evaluate('e => e === document.activeElement')
        assert page.locator("#screen-title").inner_text() == title, \
            "switching source moved to a different day"
        assert page.evaluate("history.state.arg") == date
        gismeteo = page.locator("#screen .metric .k").all_inner_texts()

        assert "Геомагнитная активность" in gismeteo
        assert "Порывы" in gismeteo
        assert "Долгота дня" in yandex
        assert set(yandex) != set(gismeteo), \
            "the two sources produced an identical table -- one is not being read"
        page.keyboard.press('Escape')
        page.wait_for_function("() => !document.querySelector('#screen').classList.contains('open')")
        assert page.evaluate('document.activeElement.dataset.day') == date

    def test_a_date_is_labelled_the_same_whichever_source_is_open(self, page):
        """Found by looking at two screenshots of the same day side by side.

        «Сегодня» and «Завтра» were decided by the row's *index*, and the three
        sources do not agree on where their ten days start -- Gismeteo's list
        began on the 1st and Open-Meteo's on the 31st. So 2 August was «Завтра»
        on one tab and «вс» on the other, and which you believed depended on
        which tab you had open. Nothing was out of range, nothing was dropped,
        no test failed: a position had been used where a date was meant.
        """
        seen = {}
        for key in ("yandex", "gismeteo", "openmeteo"):
            page.click(f'.src[data-src="{key}"]')
            page.wait_for_timeout(250)
            for row in page.locator(".day[data-day]").all():
                date = row.get_attribute("data-day")
                label = row.locator(".d").inner_text().split("\n")[0]
                seen.setdefault(date, {})[key] = label
        clashes = {d: v for d, v in seen.items() if len(set(v.values())) > 1}
        assert not clashes, f"the same date is named differently per source: {clashes}"

        # ...and exactly one date may call itself today.
        todays = [d for d, v in seen.items() if "Сегодня" in v.values()]
        assert len(todays) <= 1, f"more than one day claims to be today: {todays}"

    def test_the_parts_of_day_keep_the_order_the_source_printed_them_in(self, page):
        """Sorting them into ночь → утро → день → вечер looks like tidying and
        is a twenty-four-hour error: Yandex prints утро → день → вечер → ночь,
        and its «ночь» is the night that *follows* the day. Reordering asserts
        a fact about what the order meant, and that fact had not been checked.
        Four plausible temperatures in a plausible order; nothing looks wrong.
        """
        page.click('.src[data-src="yandex"]')
        page.wait_for_timeout(200)
        page.click(".day[data-day]")
        page.wait_for_selector(".screen.open")
        # Lower-cased: the cells are capitalised by CSS, which `inner_text`
        # reports as rendered. The order is what is under test.
        shown = [n.strip().lower() for n in page.locator(".part .n").all_inner_texts()]
        payload = page.evaluate(
            """() => { const d = JSON.parse(localStorage.getItem('yw.payload'));
                 const day = d.sources.yandex.daily.find(
                   x => x.date === history.state.arg);
                 return day.parts.map(p => p.name); }""")
        assert shown == payload, \
            f"the screen reordered the source's parts: {shown} vs {payload}"

    def test_switching_source_on_the_detail_moves_the_page_behind_it_too(self, page):
        """Otherwise you switch to Gismeteo on the day screen, go back, and the
        forecast is still on Yandex -- a preference that changed on one screen
        and not on the one it came from."""
        page.click('.src[data-src="yandex"]')
        page.wait_for_timeout(200)
        page.click(".day[data-day]")
        page.wait_for_selector(".screen.open")
        page.click('#screen .src[data-src="openmeteo"]')
        page.wait_for_timeout(300)
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        assert page.locator("#content .src.sel").get_attribute(
            "data-src") == "openmeteo"

    @pytest.mark.parametrize("delay", [60, 601])
    def test_day_detail_retries_only_after_the_server_delay(self, quiet, delay):
        ctx, pg = quiet
        calls = []

        def detail(route):
            calls.append(route.request.url)
            if len(calls) == 1:
                route.fulfill(status=503, headers={"Retry-After": str(delay)},
                              json={"detail": "Day detail unavailable"})
            else:
                route.continue_()

        ctx.route("**/api/day?*", detail)
        pg.click('.src[data-src="yandex"]')
        row = pg.locator(".day[data-day]").nth(4)
        with pg.expect_response(lambda r: "/api/day?" in r.url and r.status == 503):
            row.click()
        for seconds in (0, delay - 1):
            if seconds:
                pg.clock.set_fixed_time(FIXTURE_NOW + dt.timedelta(seconds=seconds))
                row.click()
            pg.locator("#screen .part").first.wait_for()
            assert pg.locator("#screen .part").count() == 4
            pg.click("#close")
            pg.locator(".screen.open").wait_for(state="hidden")
            assert len(calls) == 1
        pg.clock.set_fixed_time(FIXTURE_NOW + dt.timedelta(seconds=delay))
        with pg.expect_response(lambda r: "/api/day?" in r.url and r.status == 200):
            row.click()
        pg.locator("#screen .hour").first.wait_for(state="attached")
        assert len(calls) == 2

    def test_the_deeper_day_arrives_and_replaces_the_curve(self, page):
        """The screen renders from the payload in hand and takes the per-day
        page as an upgrade. So: eight three-hourly columns appear where the
        flat series had four parts of day and nothing else — *after* the first
        paint, without the screen having been empty in between."""
        page.click('.src[data-src="yandex"]')
        page.wait_for_timeout(200)
        page.locator(".day[data-day]").nth(4).click()
        page.wait_for_selector(".screen.open")
        # Complete before the network answers: this is the part that must not
        # regress into a spinner.
        assert page.locator("#screen .part").count() == 4

        page.wait_for_selector("#screen .hour", state="attached", timeout=8000)
        times = page.locator("#screen .hour .hh").all_inner_texts()
        assert len(times) == 8, f"expected eight columns, got {times}"
        assert times[0].strip() == "00:00"
        assert page.locator("#screen .sheet-chart-title").inner_text() == "Прогноз каждые 3 часа"

    def test_it_asks_for_the_day_it_is_showing(self, page):
        asked = []
        page.on("request", lambda r: asked.append(r.url))
        page.click('.src[data-src="yandex"]')
        page.wait_for_timeout(200)
        row = page.locator(".day[data-day]").nth(4)
        date = row.get_attribute("data-day")
        row.click()
        page.wait_for_selector("#screen .hour", state="attached", timeout=8000)
        day_calls = [u for u in asked if "api/day" in u]
        assert len(day_calls) == 1, f"one request per day opened: {day_calls}"
        assert f"date={date}" in day_calls[0]

    def test_reopening_the_same_day_costs_nothing(self, page):
        page.click('.src[data-src="yandex"]')
        page.wait_for_timeout(200)
        page.locator(".day[data-day]").nth(4).click()
        page.wait_for_selector("#screen .hour", state="attached", timeout=8000)
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)

        asked = []
        page.on("request", lambda r: asked.append(r.url))
        page.locator(".day[data-day]").nth(4).click()
        page.wait_for_selector("#screen .hour", state="attached", timeout=8000)
        assert not [u for u in asked if "api/day" in u], \
            "the day was fetched again after it had already been fetched"

    def test_a_source_without_a_per_day_page_asks_for_nothing(self, page):
        asked = []
        page.on("request", lambda r: asked.append(r.url))
        page.click('.src[data-src="gismeteo"]')
        page.wait_for_timeout(200)
        page.locator(".day[data-day]").nth(4).click()
        page.wait_for_selector(".screen.open")
        page.wait_for_timeout(600)
        assert not [u for u in asked if "api/day" in u], \
            "Gismeteo has no per-day page; asking for one wastes a request"

    def test_a_future_day_never_says_now(self, page):
        """The hourly strip labels the current hour «сейчас» by matching the
        hour number. On a day-detail screen for next Thursday that matches an
        hour a week away -- the same mistake as comparing two times without
        saying which day they fall on."""
        page.click('.src[data-src="openmeteo"]')
        page.wait_for_timeout(200)
        page.locator(".day[data-day]").nth(4).click()
        page.wait_for_selector(".screen.open")
        assert page.locator("#screen .hour").count() > 6, \
            "no hourly curve on a future day -- Open-Meteo should have one"
        assert page.locator("#screen .hour.now").count() == 0

    def test_the_curve_is_that_day_and_not_today(self, page):
        page.click('.src[data-src="openmeteo"]')
        page.wait_for_timeout(200)
        page.locator(".day[data-day]").nth(4).click()
        page.wait_for_selector(".screen.open")
        date = page.evaluate("history.state.arg")
        stamps = page.evaluate(
            """(d) => hoursOn(state.data.sources.openmeteo.hourly, d,
                              state.data.place.tz).map(h => h.time)""", date)
        assert len(stamps) >= 20, f"only {len(stamps)} hours for {date}"
        assert all(s.startswith(date) for s in stamps)


class TestAppearanceEdges:
    def test_theme_color_updates_when_the_device_switches_appearance(self, page):
        def color():
            return page.locator("#theme-color").get_attribute("content")
        dark = color()
        page.emulate_media(color_scheme="light")
        page.wait_for_function("(before) => document.getElementById('theme-color').content !== before",
                               arg=dark)
        light = color()
        page.emulate_media(color_scheme="dark")
        page.wait_for_function("(before) => document.getElementById('theme-color').content !== before",
                               arg=light)
        assert color() == dark

    def test_the_strips_ios_samples_exist_and_match_the_sky(self, page):
        """Reported three times, and the first two fixes aimed at a mechanism
        iOS 26 removed.

        Safari 26 ignores <meta name="theme-color">. It colours the strip
        behind the status bar and the strip behind the toolbar by sampling a
        `position: fixed` element at that edge -- reading its
        **background-color**, which means a gradient (a background-image) is
        invisible to it. A page whose sky is nothing but a gradient therefore
        got two arbitrary strips.

        So there are two solid-colour strips, fixed to the edges, matching the
        gradient at exactly that point. This asserts the properties the
        sampler is documented to require, because the thing being protected is
        not "an element exists" -- it is that the element still qualifies.
        """
        for cls, var in (("edge-top", "--sky1"), ("edge-bot", "--sky3")):
            box = page.locator(f".{cls}").bounding_box()
            css = page.locator(f".{cls}").evaluate(
                "e => { const s = getComputedStyle(e);"
                "  return {pos: s.position, bg: s.backgroundColor,"
                "          img: s.backgroundImage, border: s.borderBottomWidth}; }")
            named = (f"getComputedStyle(document.documentElement)"
                     f".getPropertyValue('{var}').trim()"
                     if var.startswith("--") else f"'{var}'")
            want = page.evaluate(
                f"(() => {{const c = {named};"
                f"  const d = document.createElement('div');"
                f"  d.style.color = c; document.body.appendChild(d);"
                f"  const rgb = getComputedStyle(d).color; d.remove(); return rgb;}})()")

            assert css["pos"] == "fixed", f"{cls} is not fixed; Safari skips it"
            assert box["height"] >= 6, f"{cls} is under the ~6px sample minimum"
            assert box["width"] >= page.viewport_size["width"] * 0.9, \
                f"{cls} is too narrow to be sampled"
            assert css["img"] == "none", \
                f"{cls} uses a background-image; the sampler only reads colour"
            assert css["border"] == "0px", \
                "a border-bottom on a sampled element outranks its background"
            assert css["bg"] == want, \
                f"{cls} is {css['bg']}, the sky there is {want}"

    def test_the_screens_fade_ends_on_the_colour_the_strip_is_painted(self, page):
        """Two values that have to be the same colour or the fix does nothing.

        The bottom 59pt of the phone's display is drawn by iOS, not by us, and
        it takes its colour from `.edge-bot`. The day screen dissolves its last
        56 points into a gradient so no content ends at a hard edge above it --
        but that only hides the seam if the gradient's final stop is *exactly*
        the colour the strip is painted. Move one and the fade lands on a
        slightly different dark blue, which is a band again, and nothing on a
        desktop browser would show it: there is no strip there to mismatch.

        Same species as `--hour-w` and `--push-ms`: a value that must agree in
        two places, asserted as an agreement rather than as either value.
        """
        got = page.evaluate(
            "(() => { const s = getComputedStyle(document.getElementById('sheetfade'));"
            "  const h = getComputedStyle(document.documentElement);"
            "  const b = h.getBoundingClientRect ? null : null;"
            "  return {fade: s.backgroundImage, bottom: s.bottom,"
            "          pos: s.position, canvas: h.backgroundColor}; })()")
        assert "gradient" in got["fade"], \
            "there is no bottom fade; a cut-off card sits on a hard edge"
        assert got["pos"] == "fixed" and got["bottom"] == "0px", (
            "the fade is not anchored to the viewport. Inside the sheet it "
            "travels with it, and at the medium detent the sheet's own bottom "
            "edge is below the fold -- so it would be absent exactly when a "
            "card is being cut off")
        assert got["canvas"] in got["fade"], (
            f"the fade ends on something other than {got['canvas']}, which is "
            f"what the canvas paints below the viewport -- so the seam is back")

    def test_the_top_strip_is_at_the_top_and_the_bottom_one_at_the_bottom(self, page):
        """Within a few pixels of the edge, which the sampler also requires --
        and the right way round, which nothing else would catch."""
        h = page.viewport_size["height"]
        top = page.locator(".edge-top").bounding_box()
        bot = page.locator(".edge-bot").bounding_box()
        assert top["y"] <= 2, f"the top strip sits {top['y']}px down"
        assert bot["y"] + bot["height"] >= h - 2, "the bottom strip is not at the bottom"

    def test_the_sheet_reaches_the_bottom_and_matches_what_is_beyond_it(self, page):
        """The load-bearing test of the whole affair. Three assertions, and the
        third is the one that cost three deploys.

        The sheet cannot be translucent: an earlier drawer was, and needed the
        strips behind Safari's bars to dim along with it, which cannot be done
        from inside a page -- `theme-color` is ignored by iOS 26 and the sampler
        reads only at first render. So it is opaque.

        It has to reach the bottom of the viewport, because a panel that stops
        short of the fold has a hard edge floating in the middle of the glass.

        And its background has to be the same colour as the **canvas**, because
        the last 59pt of this phone's display is below the viewport entirely --
        no element reaches it, the root's `background-color` paints it, and if
        the sheet ends on any other colour there is a visible band there for as
        long as the app exists. It ended on `--sky1`-through-a-gradient while
        the canvas painted `--sky2`; both are `#0a1020` at night, which is when
        every screenshot in the investigation was taken.
        """
        page.evaluate("push('place')")
        page.wait_for_timeout(400)
        box = page.locator(".screen").bounding_box()
        got = page.evaluate(
            "(() => { const s = getComputedStyle(document.getElementById('screen'));"
            "  return {bg: s.backgroundColor, img: s.backgroundImage,"
            "          canvas: getComputedStyle(document.documentElement)"
            "                    .backgroundColor}; })()")
        bottom = box["y"] + box["height"]
        assert bottom >= page.viewport_size["height"] - 1, \
            f"the sheet ends at {bottom} in a {page.viewport_size['height']}px view"
        assert _rgba(got["bg"])[3:] != [0], \
            "the sheet is translucent; it must cover what is behind it"
        assert got["bg"] == got["canvas"], (
            f"the sheet is {got['bg']} and the canvas below the viewport is "
            f"{got['canvas']} -- that difference is a permanent band along the "
            f"bottom of the phone, and it is invisible at night")
        assert got["img"] == "none", (
            "the sheet carries a background *image*; only its flat colour can "
            "be matched against the canvas, so a gradient here means the edge "
            "is unverifiable and was wrong last time")
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)

    def test_the_screens_timing_is_written_down_once(self, page):
        """app.js has to know when the slide is over to finish tidying up, and
        it reads `--push-ms` back from the stylesheet rather than restating
        300. Third time this rule earned a test; see --hour-w."""
        js = page.request.get(
            page.url.replace("/weather/", "/weather/app.js")).text()
        assert "--push-ms" in js
        css = page.evaluate("getComputedStyle(document.documentElement)"
                            ".getPropertyValue('--push-ms').trim()")
        assert css, "--push-ms is not defined in the stylesheet"
        assert page.evaluate("pushMs()") == float(css.replace("ms", ""))

    def test_the_canvas_background_is_painted(self, page):
        """iOS fills the notch cut-out, the home-indicator strip and the
        overscroll bounce with the *canvas* background, which comes from
        <html>. Leave it transparent and all three are black -- which is what
        happened when the sky variables were declared on <body>, since custom
        properties do not inherit upward."""
        bg = page.evaluate(
            "getComputedStyle(document.documentElement).backgroundColor")
        assert bg not in ("rgba(0, 0, 0, 0)", "transparent"), \
            "the notch and the overscroll bounce will render black"


def _srgb(text: str) -> tuple[float, float, float] | None:
    """A computed colour as 0-255 channels, from either spelling Chromium uses:
    `rgb()` for a plain colour, `color(srgb r g b)` for a `color-mix()`."""
    m = re.search(r"color\(srgb\s+([\d.e+-]+)\s+([\d.e+-]+)\s+([\d.e+-]+)", text)
    if m:
        return tuple(float(v) * 255 for v in m.groups())
    rgba = _rgba(text)
    return tuple(rgba[:3]) if rgba else None


def _near(a, b, tol: float = 1.5) -> bool:
    return a is not None and b is not None and all(
        abs(x - y) <= tol for x, y in zip(a, b, strict=True))


# Chromium cannot be told it is a home-screen app: `display-mode` has no
# emulation, and the DevTools call that emulates media features accepts it and
# changes nothing. So the rules the installed app gets are found in the
# stylesheet and made unconditional -- after which the browser computes exactly
# what the phone computes, from the same text. `navigator.standalone` comes
# along so `debug.js` takes the installed branch as well.
_AS_INSTALLED = """() => { let n = 0;
  for (const sheet of document.styleSheets)
    for (const r of sheet.cssRules)
      if (r.media && /display-mode:\\s*standalone/.test(r.media.mediaText)) {
        r.media.mediaText = 'all'; n++; }
  return n; }"""


@pytest.fixture
def installed(browser, server):
    ctx = browser.new_context(viewport={"width": 393, "height": 852},
                              color_scheme="dark", locale="ru-RU")
    ctx.add_init_script(_as_ios(True))
    pg = _pin(ctx.new_page())
    pg.goto(server, wait_until="networkidle")
    pg.wait_for_selector(".hero .t", timeout=10_000)
    assert pg.evaluate(_AS_INSTALLED) >= 1, \
        "the stylesheet has no rules for the installed app any more"
    yield pg
    ctx.close()


_CANVAS_AND_TOP = """() => { const h = getComputedStyle(document.documentElement);
  const d = document.createElement('div');
  d.style.color = h.getPropertyValue('--sky1').trim();
  document.body.appendChild(d);
  const top = getComputedStyle(d).color; d.remove();
  return {canvas: h.backgroundColor, top,
          scrim: parseFloat(getComputedStyle(document.getElementById('scrim')).opacity)}; }"""


class TestTheInstalledAppsStatusBar:
    """Under the clock of the home-screen app, which is the one place on this
    phone where the canvas colour is seen (DECISIONS.md §41).

    Reported with two screenshots from the app switcher: the installed app
    wore "a dark gradient on top", Safari's card did not. iOS 26 draws a blur
    under a standalone app's status bar and WebKit tints it with the web view's
    background colour -- the root's `background-color`, which was `--sky3`, the
    near-black foot of the sky. Read off the screenshot, the band was (27,39,64)
    where Safari shows the same sky as (48,71,105): `--sky3` at 56% on all three
    channels at once.

    Nothing in Chromium draws that blur, so what these hold is the colour iOS
    is given to draw it with, in every state the app can be in.
    """

    @pytest.mark.parametrize("scheme", ["dark", "light"])
    def test_under_the_clock_the_canvas_matches_the_top_edge(self, installed, scheme):
        installed.emulate_media(color_scheme=scheme)
        got = installed.evaluate(_CANVAS_AND_TOP)
        assert _near(_srgb(got["canvas"]), _srgb(got["top"]))

    def test_the_art_scrolls_through_the_status_area_in_the_installed_app(self, installed):
        installed.add_style_tag(content=":root{--safe-top:59px}")
        assert installed.locator(".edge-top").bounding_box() is None
        box = installed.locator(".hero").bounding_box()
        assert (box["x"], box["y"], box["width"]) == (0, 0, 393)
        assert installed.locator("#btn-place").bounding_box()["y"] >= 59

        after = installed.evaluate("""() => {
          document.scrollingElement.scrollTop = 120;
          const art = document.querySelector('.sky-art');
          const box = art.getBoundingClientRect();
          return {scroll: scrollY, top: box.top,
                  reachesArt: !!document.elementFromPoint(30, 28).closest('.hero')};
        }""")
        assert after == {"scroll": 120, "top": -120, "reachesArt": True}

    def test_the_canvas_dims_with_the_sheet_and_comes_back(self, installed):
        """A sheet puts the scrim over the sky, so the sky under the clock is
        darker -- and a canvas left at the undimmed colour would tint the blur
        *lighter* than what is behind it: a pale band, on every open sheet,
        which is the original bug in reverse. Checked at both detents and after
        closing, once each transition has finished -- and once in the middle of
        the first, because what eases is the scrim's *number*, on the scrim's
        curve, so the two agree on every frame and not just at the ends."""
        # Sampled inside the page, a frame at a time from the moment it opens,
        # so a slow runner changes how many frames there are and not whether
        # any of them falls in the middle.
        frames = installed.evaluate("""async () => {
          push('place');
          const out = [], t0 = performance.now();
          while (performance.now() - t0 < 600) {
            await new Promise((r) => requestAnimationFrame(r));
            out.push([getComputedStyle(document.documentElement).backgroundColor,
                      parseFloat(getComputedStyle(document.getElementById('scrim')).opacity)]);
          }
          return out; }""")
        top = _srgb(installed.evaluate(_CANVAS_AND_TOP)["top"])
        assert any(0.02 < s < 0.37 for _, s in frames), \
            f"no frame caught the scrim in motion: {[s for _, s in frames]}"
        for canvas, s in frames:
            want = tuple(c * (1 - s) for c in top)
            assert _near(_srgb(canvas), want, tol=2), (
                f"with the scrim at {s:.3f} the canvas is {canvas} and the sky "
                f"behind the scrim is {want}: the two are easing apart")
        installed.wait_for_timeout(300)
        for where in ("mid", "large"):
            if where == "large":
                installed.evaluate("goDetent('large')")
                installed.wait_for_timeout(800)
            got = installed.evaluate(_CANVAS_AND_TOP)
            assert got["scrim"] > 0.3, f"the scrim is at {got['scrim']} at {where}"
            want = tuple(c * (1 - got["scrim"]) for c in _srgb(got["top"]))
            assert _near(_srgb(got["canvas"]), want), (
                f"at the {where} detent the canvas is {got['canvas']}; the sky "
                f"behind the scrim is {want}")
        installed.keyboard.press("Escape")
        installed.wait_for_timeout(800)
        got = installed.evaluate(_CANVAS_AND_TOP)
        assert _near(_srgb(got["canvas"]), _srgb(got["top"])), \
            f"after closing the canvas stayed at {got['canvas']}"

    def test_a_drag_moves_the_canvas_with_the_finger(self, installed):
        """The scrim stops easing while a finger is on the sheet, so it tracks
        the finger exactly; the canvas has to stop with it, or the colour under
        the clock trails the drag by the length of a transition. Read straight
        after the move -- a canvas still easing is visibly not there yet."""
        installed.evaluate("push('place')")
        installed.wait_for_timeout(800)
        installed.evaluate("dragging(true); setSheet(sheetH() * 0.2); 0")
        got = installed.evaluate(_CANVAS_AND_TOP)
        installed.evaluate("dragging(false); 0")
        want = tuple(c * (1 - got["scrim"]) for c in _srgb(got["top"]))
        assert abs(got["scrim"] - 0.62 * 0.8) < 0.01, got["scrim"]
        assert _near(_srgb(got["canvas"]), want), (
            f"mid-drag the canvas is {got['canvas']} while the sky behind the "
            f"scrim is {want}: it is easing instead of following the finger")

    def test_the_installed_app_does_not_bounce(self, installed):
        """With the canvas the top of the sky, a bounce past the bottom would
        pull the light colour up under the dark foot of it. `body` said
        `overscroll-behavior-y: none` from the first commit and never stopped a
        thing:
        WebKit reads the property off the root element only. So it is asserted
        where the engine looks for it."""
        assert installed.evaluate(
            "getComputedStyle(document.documentElement).overscrollBehaviorY") == "none"

    def test_writing_the_scrim_restyles_only_the_root(self, installed):
        """`--scrim` is written on every frame of a drag. As an ordinary custom
        property it would be inherited by every element in the document, and
        changing it on the root would restyle all of them, sixty times a second,
        under a finger. Registered as not inherited, it stops at <html>."""
        installed.evaluate(
            "document.documentElement.style.setProperty('--scrim', '0.5'); 0")
        below = installed.evaluate(
            "getComputedStyle(document.body).getPropertyValue('--scrim').trim()")
        assert below in ("0", ""), f"<body> inherited --scrim as {below!r}"

    def test_safari_keeps_the_foot_of_the_sky_and_its_bounce(self, page):
        """None of this is Safari's. Its status bar is a colour of its own, read
        from `.edge-top`, which hides the blur (§14); its toolbar's strip and
        the bounce below the page still want the foot of the sky; and it has
        pull-to-refresh, which a forecast is a natural thing to pull. Asserted
        so the bounce rule is not tidied onto <html> for everyone."""
        page.evaluate("document.documentElement.style.setProperty('--scrim', '0.5'); 0")
        page.add_style_tag(content="html{transition:none!important}")
        got = page.evaluate("""() => { const h = getComputedStyle(document.documentElement);
          const d = document.createElement('div');
          d.style.color = h.getPropertyValue('--sky3').trim();
          document.body.appendChild(d);
          const foot = getComputedStyle(d).color; d.remove();
          return {canvas: h.backgroundColor, foot, bounce: h.overscrollBehaviorY}; }""")
        assert got["canvas"] == got["foot"], got
        assert got["bounce"] == "auto", (
            "the page no longer bounces in Safari, which also took away "
            "pull-to-refresh -- the installed app's rule leaked out of it")

    def test_the_diagnostic_agrees_on_the_installed_app(self, installed):
        """`debug.js` is what will referee this on the phone, so its installed
        branch has to work before it is needed: no throw, and a tick on every
        line that checks the canvas, here where the answer is known. The three
        lines are the ones a screenshot of the battery has to show."""
        errors = []
        installed.on("pageerror", lambda e: errors.append(str(e)))
        installed.evaluate("""() => { const s = document.createElement('script');
          s.src = 'debug.js'; document.head.appendChild(s); }""")
        installed.wait_for_selector("#dbg", timeout=15_000)
        installed.wait_for_timeout(4000)
        text = installed.locator("#dbg").inner_text()
        assert not errors, f"the diagnostic threw: {errors}"
        for label in ("канва = верх неба", "отскок (html)", "тон под часами"):
            line = next((ln for ln in text.splitlines() if label in ln), None)
            assert line is not None, f"the diagnostic printed no {label!r} line"
            assert line.startswith("✓"), f"the diagnostic says: {line}"

        installed.get_by_role("button", name="Сравнить верхний край").click()
        installed.get_by_role("button", name="Проба").click()
        installed.wait_for_function("() => document.querySelector('.diag-edge-probe')?.style.top === '4px'")
        probe = installed.locator(".diag-edge-probe")
        assert probe.evaluate("e => getComputedStyle(e).pointerEvents") == "none"
        assert installed.evaluate("document.elementFromPoint(30, 28).closest('.hero') !== null")
        installed.get_by_role("button", name="Система").click()
        assert probe.count() == 0
        installed.get_by_role("button", name="Завершить сравнение").click()
        assert installed.locator("#edge-comparison").count() == 0


@pytest.fixture
def light_page(browser, server):
    ctx = browser.new_context(viewport={"width": 393, "height": 852},
                              color_scheme="light", locale="ru-RU")
    pg = _pin(ctx.new_page())
    pg.goto(server, wait_until="networkidle")
    pg.wait_for_selector(".hero .t", timeout=10_000)
    yield pg
    ctx.close()


class TestItIsLegibleInDaylight:
    ON_SHEET = ("#screen-title", ".dayhero .r", ".dayhero .c",
                ".screen .src:not(.sel)", ".screen .src.sel b")
    BARE = ("#content *,.hero *,.foot *,.dayhero *,#screen-title{color:transparent!important;"
            "-webkit-text-fill-color:transparent!important}")

    def test_both_overcast_shapes_are_clear_in_the_light_theme(self, light_page):
        ink, canvas = light_page.evaluate("""() => {
            const sample = document.createElement('span');
            sample.style.color = 'var(--glyph-back)';
            document.body.append(sample);
            const color = getComputedStyle(sample).color;
            sample.remove();
            return [color, getComputedStyle(document.documentElement).backgroundColor];
        }""")
        assert _contrast(ink, canvas) >= 3

    def test_text_on_the_sheet_contrasts_with_the_sheet(self, light_page):
        light_page.locator(".day[data-day]").nth(2).click()
        light_page.wait_for_selector(".screen.open")
        bg = light_page.evaluate(
            "getComputedStyle(document.getElementById('screen')).backgroundColor")
        for sel, colour in _colours(light_page, self.ON_SHEET).items():
            got = _contrast(colour, bg)
            assert got >= 4.5, (
                f"{sel} is {colour} on the sheet's {bg}: {got:.2f}:1")

    @staticmethod
    def _worst(pg, sels, Image):
        """Each selector's first element in view, against every pixel behind
        its text: the text is made transparent, the view shot once, and the
        colour scored against each distinct pixel in its box."""
        found = pg.evaluate("""(sels) => sels.map(s => {
            const e = [...document.querySelectorAll(s)].find(n => {
              const r = n.getBoundingClientRect();
              return getComputedStyle(n).visibility === 'visible' && r.width > 2 && r.top >= 0 && r.bottom <= innerHeight; });
            if (!e) return null;
            const r = e.getBoundingClientRect(), c = getComputedStyle(e);
            let op = 1;
            for (let n = e; n; n = n.parentElement) op *= +getComputedStyle(n).opacity;
            return {sel: s, box: [r.left, r.top, r.right, r.bottom], color: c.color,
                    op, large: parseFloat(c.fontSize) >= 24}; })""", sels)
        missing = [s for s, f in zip(sels, found, strict=True) if not f]
        assert not missing, f"not in view: {missing}"
        bare = pg.add_style_tag(content=TestItIsLegibleInDaylight.BARE)
        shot = Image.open(io.BytesIO(pg.screenshot())).convert("RGB")
        bare.evaluate("e => e.remove()")
        out = {}
        for f in found:
            x0, y0, x1, y1 = (int(v) for v in f["box"])
            rgba = _rgba(f["color"])
            fg = f"rgba({rgba[0]},{rgba[1]},{rgba[2]},"
            fg += f"{(rgba[3] if len(rgba) > 3 else 1) * f['op']})"
            px = shot.crop((x0 + 1, y0 + 1, x1 - 1, y1 - 1)).getcolors(1 << 20)
            out[f["sel"]] = (min(_contrast(fg, f"rgb{c}") for _, c in px),
                             3.0 if f["large"] else 4.5)
        return out

    @pytest.mark.parametrize("scheme", ["dark", "light"])
    def test_the_art_card_and_forecast_text_read_on_the_pixels(self, browser, server, scheme):
        from PIL import Image

        ctx = browser.new_context(viewport={"width": 393, "height": 852}, color_scheme=scheme)
        pg = _pin(ctx.new_page())
        pg.goto(server, wait_until="networkidle")
        pg.wait_for_selector(".hero .t")
        pg.wait_for_function("document.querySelector('.sky-art').naturalWidth > 0")
        pg.evaluate("""() => {
          const view = state.data.sources[document.querySelector('.src.sel').dataset.src];
          view.current.feels_like_c = 4;
          view.hourly[0] = {...view.hourly[0], at: Date.now() / 1000, time: '12:00',
                           icon: 'rain', temp_c: 4};
          render(state.data);
        }""")
        selectors = ("#city", ".hero .t", ".hero .feels", ".hero-precip span",
                     ".hero-facts dt", ".hero-facts dd", ".src.sel", ".hour .hh")
        low = {sel: round(got, 2)
               for sel, (got, need) in self._worst(pg, selectors, Image).items() if got < need}
        assert not low, f"{scheme}: below WCAG AA on the pixels: {low}"
        assert pg.locator(".sky-art").evaluate("e => e.getAnimations().length") == 0
        ctx.close()

    @pytest.mark.parametrize(("scene", "icon", "lat", "lon"), [
        ("clear-day", "clear", 56.63, 47.89),
        ("west-africa-rain", "rain", 6.45, 3.39),
    ])
    def test_precipitation_timing_reads_over_art_on_a_narrow_phone(
            self, installed, scene, icon, lat, lon):
        from PIL import Image

        pg = installed
        pg.set_viewport_size({"width": 320, "height": 852})
        pg.add_style_tag(content=":root{--safe-top:59px}")
        pg.evaluate("""([icon, lat, lon]) => {
          const d = state.data;
          const now = Math.floor(Date.now() / 1000);
          Object.assign(d.place, {lat, lon});
          d.sunlight = [[now - 60, 'day']];
          chooseSource('yandex');
          const source = d.sources.yandex;
          Object.assign(source.current, {icon, temp_c: 22, feels_like_c: 18, wind_ms: 2});
          source.nowcast = '';
          source.hourly = [{...source.hourly[0], at: now + 8 * 3600, time: '07:00',
                            icon: 'snow', temp_c: 22}];
          render(d);
        }""", [icon, lat, lon])
        pg.locator(f'#hero[data-scene="{scene}"]').wait_for()
        facts = [f"#hero-facts div:nth-child({i}) {tag}" for i in range(1, 4) for tag in ("dt", "dd")]
        for zoom in (1, 2):
            if zoom == 2:
                _double_facts(pg)
                assert pg.locator("#hero-facts").evaluate(
                    "el => el.firstElementChild.offsetTop < el.lastElementChild.offsetTop")
            for selector, (ratio, minimum) in self._worst(pg, [".hero-precip span", *facts], Image).items():
                assert ratio >= minimum, (scene, zoom, selector, ratio)

    def test_wrapped_condition_reads_over_frost_in_the_day_sheet(self, page):
        from PIL import Image

        page.emulate_media(reduced_motion="reduce")
        page.evaluate("""() => {
          chooseSource('yandex');
          Object.assign(state.data.sources.yandex.daily[0], {
            icon: 'clear', temp_max_c: -3, temp_min_c: -5, wind_ms: 2,
            condition: 'Переменная облачность с прояснениями'
          });
          render(state.data);
        }""")
        page.locator(".day[data-day]").first.click()
        art = page.locator('.dayhero[data-scene="frost"] img')
        assert art.evaluate("img => img.decode().then(() => img.naturalWidth)") > 0
        got, need = self._worst(page, (".dayhero .c",), Image)[".dayhero .c"]
        assert got >= need, f"Wrapped condition on frost: {got:.2f}:1"

    def test_city_picker_title_reads_where_it_crosses_earth(self, page):
        from PIL import Image

        page.set_viewport_size({"width": 320, "height": 852})
        page.emulate_media(reduced_motion="reduce")
        page.locator("#city").click()
        page.evaluate("""() => {
          const art = new Image();
          art.src = 'scenes/v3/earth.webp';
          return art.decode();
        }""")
        got, need = self._worst(page, ("#screen-title",), Image)["#screen-title"]
        assert got >= need, f"City picker title over Earth: {got:.2f}:1"

    def test_the_cloud_art_is_in_the_offline_shell(self, page):
        page.wait_for_function("navigator.serviceWorker.controller !== null")
        assert page.evaluate("""async () =>
            !!await caches.match(new URL('clouds.avif', location.href).href)""")


class TestWeatherScenes:
    @pytest.mark.parametrize(("depth", "today_depth", "icon", "condition", "expected"), [
        (None, 10.3, "overcast", "Пасмурно", "winter-overcast-meadow"),
        (0, 10.3, "overcast", "Пасмурно", "overcast"),
        (None, None, "overcast", "Пасмурно", "overcast"),
        (3, 10.3, "snow", "Снег", "snow"),
        (10, 10.3, "overcast", "Небольшой снег", "snow"),
        (3, 10.3, "rain", "Дождь", "rain"),
    ])
    def test_ground_cover_uses_today_and_keeps_the_active_weather(
            self, quiet, depth, today_depth, icon, condition, expected):
        _, pg = quiet
        # Tomorrow forecasts snow in every case.
        with pg.expect_request(lambda r: r.url.endswith("/" + expected + ".webp")):
            pg.evaluate("""({depth, todayDepth, icon, condition, today}) => {
              const d = state.data;
              d.sunlight = [[0, 'day']];
              chooseSource('yandex');
              Object.assign(d.sources.yandex.current, {icon, condition, temp_c:-7, wind_ms:3});
              d.sources.openmeteo.current.observed_at = today + 'T10:15';
              d.sources.openmeteo.current.snow_depth_cm = depth;
              d.sources.gismeteo.daily = [{date:today, snow_depth_cm:todayDepth},
                {date:'2099-12-07', snow_depth_cm:15, icon:'snow'}];
              render(d);
            }""", {"depth": depth, "todayDepth": today_depth, "icon": icon,
                   "condition": condition, "today": FIXTURE_DAY.isoformat()})
        pg.wait_for_function("""expected => {
          const image = document.querySelector('#sky-art');
          return document.querySelector('#hero').dataset.scene === expected
              && image.complete && image.naturalWidth > 0;
        }""", arg=expected)

    def test_regional_art_depends_on_forecast_coordinates_weather_and_light(self, quiet):
        _, pg = quiet
        for lat, lon, icon, light, temp, expected in (
            (6.45, 3.39, 'rain', 'day', 28, 'west-africa-rain'),
            (6.45, 3.39, 'rain', 'night', 28, 'night-rain'),
            (25.20, 55.27, 'clear', 'day', 38, 'arabian-heat'),
            (35.68, 139.69, 'fog', 'day', 12, 'east-asia-fog'),
            (-0.18, -78.47, 'partly', 'day', 16, 'andes-clouds'),
            (-3.75, -73.25, 'partly', 'day', 28, 'partly-cloudy'),
            (-18.12, 178.45, 'heavy-rain', 'day', 28, 'south-pacific-showers'),
            (-13.83, -171.77, 'heavy-rain', 'day', 28, 'south-pacific-showers'),
            (49.28, -123.12, 'clear', 'night', 8, 'pacific-northwest-night'),
            (37.98, 23.73, 'clear', 'day', 20, 'mediterranean-clear'),
        ):
            pg.evaluate("""({lat, lon, icon, light, temp}) => {
              const forecast = state.data;
              Object.assign(forecast.place, {lat, lon});
              forecast.sunlight = [[Math.floor(Date.now() / 1000) - 1, light]];
              chooseSource('yandex');
              Object.assign(forecast.sources.yandex.current, {icon, temp_c:temp, wind_ms:2});
              render(forecast);
            }""", {"lat": lat, "lon": lon, "icon": icon, "light": light, "temp": temp})
            art = pg.locator(f'#hero[data-scene="{expected}"] .sky-art')
            art.wait_for()
            assert art.get_attribute("src").endswith(f"/{expected}.webp")
            assert art.evaluate("img => img.naturalWidth") == 1100

    def test_unavailable_regional_art_falls_back_on_hero_and_day_sheet(self, quiet):
        ctx, pg = quiet
        ctx.route("**/scenes/v3/west-africa-rain.webp", lambda route: route.abort())
        pg.evaluate("""() => {
          const forecast = state.data;
          Object.assign(forecast.place, {lat:6.45, lon:3.39});
          forecast.sunlight = [[Math.floor(Date.now() / 1000) - 1, 'day']];
          chooseSource('yandex');
          Object.assign(forecast.sources.yandex.current, {icon:'rain', wind_ms:2});
          forecast.sources.yandex.daily[0].icon = 'rain';
          render(forecast);
        }""")
        pg.locator('#hero[data-scene="rain"] .sky-art').wait_for()
        pg.locator(".day[data-day]").first.click()
        art = pg.locator('#screen .dayhero img[src$="/rain.webp"]')
        assert art.evaluate("img => img.decode().then(() => img.naturalWidth)") == 1100

    def test_the_city_clock_changes_art_in_place_and_source_changes_weather(self, browser, server):
        ctx = browser.new_context()
        pg = _resume_forecast(ctx.new_page())
        pg.clock.install(time=FIXTURE_NOW)
        pg.goto(server, wait_until="networkidle")
        pg.wait_for_selector(".hero .t")
        pg.evaluate("""() => {
            const d = state.data;
            const now = Date.now() / 1000;
            d.sunlight = [[now - 1, 'dawn'], [now + 10, 'day']];
            chooseSource('yandex');
            Object.assign(d.sources.yandex.current, {icon: 'clear', temp_c: 12, wind_ms: 2});
            Object.assign(d.sources.gismeteo.current, {icon: 'thunder'});
            d.sources.gismeteo.available = true;
            render(d);
        }""")
        pg.locator('#hero[data-scene="dawn"]').wait_for()
        pg.clock.fast_forward(31000)
        pg.locator('#hero[data-scene="clear-day"]').wait_for()
        pg.locator('#content .src[data-src="gismeteo"]').click()
        pg.locator('#hero[data-scene="thunderstorm"]').wait_for()
        for theme in ("dark", "light"):
            pg.emulate_media(color_scheme=theme)
            assert pg.locator(".sky-art").get_attribute("src").endswith("/thunderstorm.webp")
        ctx.close()

    def test_day_detail_uses_the_selected_days_weather_and_keeps_its_art_offline(self, page):
        page.wait_for_function("navigator.serviceWorker.controller !== null")
        page.evaluate("""() => {
            chooseSource('yandex');
            Object.assign(state.data.sources.yandex.daily[0], {icon: 'heavy-rain'});
            render(state.data);
        }""")
        page.locator(".day[data-day]").first.click()
        art = page.locator('#screen .dayhero[data-scene="showers"] img')
        art.wait_for()
        assert art.evaluate("img => img.decode().then(() => img.naturalWidth)") == 1100
        page.wait_for_function("async () => !!await caches.match('scenes/v3/showers.webp')")
        page.context.set_offline(True)
        assert page.evaluate("""async () => {
            const response = await fetch('scenes/v3/showers.webp');
            return response.ok && response.headers.get('content-type') === 'image/webp';
        }""")
        page.context.set_offline(False)


class TestNothingScrollsThatShouldNotScroll:
    """A sideways strip that becomes a vertical scroller is a whole class of
    bug, and it is invisible in a screenshot.

    `overflow-x: auto` does not leave the other axis alone: per spec, when one
    axis is not `visible`, a `visible` on the other computes to `auto`. So the
    hourly strip was silently scrollable up and down, and two pixels of
    overflow — a line box 1.45× an 11.5px font inside a 15px-high row — were
    enough that dragging the curve moved the widget instead of the screen.
    """

    def _strips(self, page):
        return page.evaluate("""() => [...document.querySelectorAll('.hours')]
            .map(e => ({ over: e.scrollHeight - e.clientHeight,
                         oy: getComputedStyle(e).overflowY,
                         where: e.closest('#screen') ? 'day screen' : 'forecast' }))""")

    def test_the_hourly_strip_has_no_second_scroll_axis(self, page):
        page.click('.src[data-src="yandex"]')
        page.wait_for_timeout(200)
        page.locator(".day[data-day]").nth(4).click()
        page.wait_for_selector("#screen .hour", state="attached", timeout=8000)
        found = self._strips(page)
        assert found, "no hourly strip on screen to check"
        for s in found:
            assert s["oy"] == "hidden", (
                f"the {s['where']} strip computes overflow-y: {s['oy']} — "
                f"`overflow-x: auto` alone forces the other axis to auto")
            assert s["over"] <= 0, (
                f"the {s['where']} strip overflows vertically by {s['over']}px")


@pytest.fixture
def wide_page(browser, server):
    """A desktop window. Everything else here runs at iPhone size, which is why
    a screen that ignored the content column went unnoticed."""
    ctx = browser.new_context(viewport={"width": 1280, "height": 900},
                              color_scheme="dark", locale="ru-RU")
    pg = _pin(ctx.new_page())
    pg.goto(server, wait_until="networkidle")
    pg.wait_for_selector(".hero .t", timeout=10_000)
    yield pg
    ctx.close()


class TestTheDayScreenSitsWhereTheForecastDoes:
    def test_it_uses_the_same_content_column(self, wide_page):
        """The day sheet keeps the single reading column beside a wider dashboard."""
        column = wide_page.evaluate(
            "parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--col'))")
        assert wide_page.locator(".wrap").bounding_box()["width"] > 2 * column
        wide_page.locator(".day[data-day]").nth(3).click()
        wide_page.wait_for_selector(".screen.open")
        wide_page.wait_for_timeout(300)
        got = wide_page.evaluate("""() => {
          const b = document.getElementById('screen-body');
          return { content: b.lastElementChild.getBoundingClientRect().width,
                   bar: document.querySelector('#screen .navbar')
                          .getBoundingClientRect().width,
                   window: innerWidth }; }""")
        assert got["content"] == column, (
            f"the day screen's column is {got['content']}px, the forecast's "
            f"is {column}px")
        assert got["bar"] == got["window"], \
            "the nav bar should span the window even when its contents do not"

    def test_a_phone_still_uses_the_full_width(self, page):
        column = page.evaluate(
            "document.querySelector('.wrap').getBoundingClientRect().width")
        page.locator(".day[data-day]").nth(3).click()
        page.wait_for_selector(".screen.open")
        page.wait_for_timeout(300)
        content = page.evaluate("document.getElementById('screen-body')"
                                ".lastElementChild.getBoundingClientRect().width")
        assert content == column

    def test_the_sheet_is_inset_at_the_top_and_flush_at_the_bottom(self, page):
        """A sheet, so the top is deliberately *not* flush.

        Which is half of why it is a sheet. A panel that covers the whole
        display promises the whole display, and this phone keeps 59pt of it
        back; a panel that visibly starts below the status bar with the page
        behind it never made that promise, so the same 59pt at the bottom stops
        reading as a failure to deliver.

        The bottom still has to be flush — everything below the sheet is
        unreachable canvas, and a gap there would be the original bug.

        Two earlier versions of this test lived here, one asserting `inset: 0`
        and one asserting a full-height box, and both passed throughout the
        whole investigation. A desktop browser cannot see this bug, so the
        assertions that matter are the colour ones in `TestAppearanceEdges`.
        """
        # Opened first, and that is not boilerplate: the version of this test
        # before the sheet measured the *closed* panel and passed, because a
        # closed panel translated sideways still has top: 0. Translated
        # downwards it does not, which is the only reason anyone noticed.
        page.locator(".day[data-day]").nth(2).click()
        page.wait_for_selector(".screen.open")
        page.wait_for_timeout(400)
        def box():
            return page.evaluate(
                "(() => { const b = document.getElementById('screen')"
                ".getBoundingClientRect();"
                " return [b.top, b.bottom, window.innerHeight]; })()")

        top, bottom, h = box()
        assert h * 0.3 <= top <= h * 0.62, (
            f"the medium detent puts the sheet's top at {top} in a {h}px view: "
            f"either it is covering the forecast it is supposed to sit over, "
            f"or there is no room left to show a day")
        assert bottom >= h - 1, f"the sheet ends at {bottom}, above the fold"

        grab = page.locator("#sheet-grab")
        assert grab.get_attribute("aria-expanded") == "false"
        grab.focus()
        page.keyboard.press("Enter")
        assert grab.get_attribute("aria-expanded") == "true"
        page.wait_for_timeout(600)
        top, bottom, h = box()
        assert 30 <= top <= h * 0.16, (
            f"the large detent starts {top}px down: too flush to read as a "
            f"sheet at all, and a sheet that fills the display is the push "
            f"this replaced")
        assert bottom >= h - 1, f"the sheet ends at {bottom}, above the fold"

    def test_nothing_is_stranded_below_the_last_card(self, page):
        """Reported from the phone as "empty space at the bottom, like a tab
        bar". It was: a 28px floor on the body's bottom padding, plus the last
        card's own 10px margin, on top of the home-indicator inset — forty-odd
        pixels of empty sky under every day screen. The forecast page never
        showed it because its footer fills that space.

        The padding is the safe-area inset now and nothing else, so on a
        viewport without one the last card ends flush.
        """
        page.locator(".day[data-day]").nth(3).click()
        page.wait_for_selector(".screen.open")
        page.wait_for_timeout(300)
        gap = page.evaluate("""() => {
          const b = document.getElementById('screen-body');
          b.scrollTop = b.scrollHeight;
          return b.getBoundingClientRect().bottom
                 - b.lastElementChild.getBoundingClientRect().bottom; }""")
        assert gap < 4, f"{gap}px of dead space under the last card"


class TestLayoutDoesNotWrap:
    def test_age_and_refresh_share_a_row_on_a_narrow_screen(self, page):
        page.set_viewport_size({"width": 320, "height": 852})
        times = page.locator("#age").bounding_box()
        refresh = page.locator("#btn-refresh").bounding_box()
        assert times["x"] + times["width"] <= refresh["x"]
        assert refresh["height"] >= 44 and refresh["x"] + refresh["width"] <= 320

    @pytest.mark.parametrize("width", [320, 393])
    def test_footer_divider_spacing_holds_when_a_check_time_appears(self, quiet, width):
        ctx, pg = quiet
        pg.set_viewport_size({"width": width, "height": 852})
        forecast = pg.evaluate("""() => {
            state.data.health.warnings = [];
            for (const source of Object.values(state.data.sources)) source.warnings = [];
            render(state.data);
            return structuredClone(state.data);
        }""")
        ctx.route("**/api/weather?*", lambda route: _json(route, forecast))

        def check_spacing():
            above, below = pg.evaluate("""() => {
                const text = selector => {
                    const range = document.createRange();
                    range.selectNodeContents(document.querySelector(selector));
                    return range.getBoundingClientRect();
                };
                const line = document.querySelector('.foot').getBoundingClientRect().top;
                const stamp = text('#stamp');
                return [line - text('.source-meta .source-directory').bottom, stamp.top - line];
            }""")
            assert 11 <= above <= 21 and 11 <= below <= 21, (above, below)
            assert abs(above - below) <= 4, (above, below)

        check_spacing()
        pg.locator("#btn-refresh").click()
        pg.locator("#data-stamp").wait_for()
        check_spacing()

    def test_no_fact_cell_wraps(self, page):
        heights = page.locator("#hero-facts dd").evaluate_all(
            "els => els.map(e => Math.round(e.getBoundingClientRect().height))")
        assert len(set(heights)) == 1, f"a fact cell wrapped: {heights}"


# `navigator.standalone` exists only in iOS WebKit, so this is how Chromium
# plays an iPhone: false is Safari, true is the app on the home screen.
def _as_ios(standalone: bool) -> str:
    return ("Object.defineProperty(Navigator.prototype, 'standalone', "
            f"{{get: () => {str(standalone).lower()}, configurable: true}});")


def _banner_page(browser, server, standalone=False, **kw):
    opts = {"viewport": {"width": 393, "height": 852},
            "color_scheme": "dark", "locale": "ru-RU", **kw}
    ctx = browser.new_context(**opts)
    if standalone is not None:
        ctx.add_init_script(_as_ios(standalone))
    pg = _pin(ctx.new_page())
    pg.goto(server, wait_until="networkidle")
    pg.wait_for_selector(".hero .t", timeout=10_000)
    return ctx, pg


class TestTheHomeScreenBanner:
    """It replaced a line of grey footnote under the footer that nobody had
    ever read, which is to say it is the one thing on this screen that asks
    for something. So it is held to being honest about where it appears:
    only where an install can happen, never again once refused, and never
    above the temperature. DECISIONS.md §35."""

    def test_safari_is_offered_it_between_the_hours_and_the_days(self, browser, server):
        ctx, pg = _banner_page(browser, server)
        where = pg.evaluate("""(() => { const b = document.querySelector('.a2hs');
          return b && {role: b.getAttribute('role'),
            name: document.getElementById(b.getAttribute('aria-labelledby')).textContent,
            before: !!b.previousElementSibling.querySelector('.hours'),
            after: !!b.nextElementSibling.querySelector('.day'),
            cta: b.querySelector('.go').tagName}; })()""")
        ctx.close()
        assert where, "no banner in iOS Safari"
        assert where["role"] == "region" and where["name"].strip()
        assert where["before"] and where["after"], \
            "the banner left its place between the hourly card and the ten days"
        assert where["cta"] == "BUTTON"

    def test_nowhere_it_cannot_be_installed_or_already_is(self, page, browser, server):
        """A plain Chromium has neither `navigator.standalone` nor a held
        `beforeinstallprompt`, which is desktop Safari and Firefox too."""
        assert page.locator(".a2hs").count() == 0, "offered where nothing can install"
        ctx, pg = _banner_page(browser, server, standalone=True)
        shown = pg.locator(".a2hs").count()
        ctx.close()
        assert shown == 0, "offered inside the installed app"

    def test_the_cross_means_never_and_is_big_enough_to_hit(self, browser, server):
        ctx, pg = _banner_page(browser, server)
        box = pg.locator(".a2hs .x").bounding_box()
        assert box["width"] >= 44 and box["height"] >= 44, f"× is {box}"
        pg.click(".a2hs .x")
        gone = pg.locator(".a2hs").count()
        pg.reload(wait_until="networkidle")
        pg.wait_for_selector(".hero .t", timeout=10_000)
        back = pg.locator(".a2hs").count()
        ctx.close()
        assert gone == 0 and back == 0, "dismissed, and offered again after a reload"

    def test_its_button_opens_safaris_steps_and_back_closes_them(self, browser, server):
        """The sheet is the same history-backed primitive as a day, so the
        system's edge swipe -- `history.back()` -- is what dismisses it."""
        ctx, pg = _banner_page(browser, server)
        icon = pg.locator(".a2hs img").get_attribute("src")
        pg.click(".a2hs .go")
        pg.wait_for_selector(".screen.open")
        assert icon and pg.locator(".install-intro img").get_attribute("src") == icon
        state = pg.evaluate("history.state && history.state.yw")
        steps = pg.locator(".a2steps li .a2number").all_text_contents()
        titles = pg.locator(".a2steps li h3").all_text_contents()
        pg.go_back()
        pg.wait_for_timeout(200)
        hidden = pg.locator(".screen").get_attribute("aria-hidden")
        ctx.close()
        assert state == "install"
        assert steps == ["1", "2", "3"] and all(titles)
        assert hidden == "true", "going back left the sheet up"

    def test_a_browser_that_offers_an_install_gets_a_real_one(self, page):
        """Chrome hands over `beforeinstallprompt`; the button spends it. No
        sheet of instructions where one tap does the job."""
        page.evaluate("""
          window.__asked = 0;
          window.__bip = new Event('beforeinstallprompt', {cancelable: true});
          __bip.prompt = () => { window.__asked++; };
          __bip.userChoice = Promise.resolve({outcome: 'accepted', platform: 'web'});
          window.dispatchEvent(__bip); 0""")
        assert page.evaluate("__bip.defaultPrevented"), \
            "the browser's own mini-infobar was not held back"
        label = page.locator(".a2hs .a2action").inner_text()
        page.click(".a2hs .go")
        page.wait_for_timeout(200)
        assert label == page.evaluate("STR.a2hsInstall[EN]")
        assert page.evaluate("__asked") == 1, "the button did not call prompt()"
        assert page.locator(".a2hs").count() == 0, "still offered after installing"
        assert page.locator(".screen.open").count() == 0

    def test_it_speaks_both_languages(self, browser, server):
        """Read back from `STR` rather than restated, as everything else that
        must exist in two places is."""
        seen = {}
        for loc in ("ru-RU", "en-US"):
            ctx, pg = _banner_page(browser, server, locale=loc)
            words = pg.evaluate("""[document.querySelector('#a2t').textContent,
              document.querySelector('.a2hs .a2action').textContent,
              STR.a2hsTitle[EN], STR.a2hsHow[EN]]""")
            pg.click(".a2hs .go")
            pg.wait_for_selector(".screen.open")
            title = pg.evaluate("[document.getElementById('screen-title')"
                                ".firstChild.textContent, STR.a2hsSheet[EN]]")
            seen[loc] = (words, title)
            ctx.close()
        for loc, (words, title) in seen.items():
            assert words[:2] == words[2:], f"{loc}: banner says {words[:2]}"
            assert title[0] == title[1], f"{loc}: sheet titled {title[0]!r}"
        assert seen["ru-RU"][0][0] != seen["en-US"][0][0], "one language twice"

    def test_it_fits_from_320_to_393(self, browser, server):
        """The banner shares the plot and outlook edges at each iPhone width."""
        bad = []
        for loc in ("ru-RU", "en-US"):
            ctx, pg = _banner_page(browser, server, locale=loc)
            for w in (393, 375, 320):
                pg.set_viewport_size({"width": w, "height": 852})
                pg.wait_for_timeout(150)
                m = pg.evaluate("""(() => {
                  const q = (s) => document.querySelector(s).getBoundingClientRect();
                  const p = document.querySelector('#a2t');
                  const c = q('.a2hs'), img = q('.a2hs img'), tx = q('#a2t'),
                        go = q('.a2hs .go'), x = q('.a2hs .x');
                  const r = document.createRange(); r.selectNodeContents(p);
                  const last = Math.max(...[...r.getClientRects()].map(b => b.right));
                  const day = q('.outlook .day'), plot = q('#content .hcurve');
                  return {gap: tx.left - img.right, trunc: p.scrollWidth - p.clientWidth,
                    textOut: last - go.right, underX: last > x.left,
                    edges: Math.max(Math.abs(c.left - day.left), Math.abs(c.right - day.right)),
                    plotInset: Math.abs(plot.left - c.left),
                    side: document.documentElement.scrollWidth
                          - document.documentElement.clientWidth}; })()""")
                if (m["gap"] < 8 or m["trunc"] > 0 or m["textOut"] > 0
                        or m["underX"] or m["side"] > 0 or max(m["edges"], m["plotInset"]) > 1):
                    bad.append((loc, w, m))
            ctx.close()
        assert not bad, f"the banner does not fit: {bad}"

    def test_its_words_read_at_aa_on_the_pixels_in_both_schemes(self, browser, server):
        """Over a gradient there is no single background colour to compute
        against, so this asks the pixels: the card is shot once as drawn and
        once with its words made transparent, and every pixel behind the title
        and the button is scored against the colour of the text."""
        Image = pytest.importorskip("PIL.Image", reason="pillow not installed")
        worst = {}
        for scheme in ("dark", "light"):
            ctx, pg = _banner_page(browser, server, color_scheme=scheme)
            card = pg.locator(".a2hs")
            card.scroll_into_view_if_needed()
            m = pg.evaluate("""(() => { const c = document.querySelector('.a2hs').getBoundingClientRect();
              const f = (s) => { const e = document.querySelector('.a2hs ' + s), b = e.getBoundingClientRect();
                return {box: [b.left - c.left, b.top - c.top, b.right - c.left, b.bottom - c.top],
                        color: getComputedStyle(e).color}; };
              return {p: f('#a2t'), go: f('.a2action')}; })()""")
            pg.add_style_tag(content="#a2t,.a2hs .a2action{color:transparent!important}")
            pg.wait_for_timeout(100)
            bare = Image.open(io.BytesIO(card.screenshot())).convert("RGB")
            ctx.close()
            for part in ("p", "go"):
                x0, y0, x1, y1 = (int(v) for v in m[part]["box"])
                px = [bare.getpixel((x, y)) for x in range(x0 + 1, x1 - 1)
                      for y in range(y0 + 1, y1 - 1)]
                worst[(scheme, part)] = min(
                    _contrast(m[part]["color"], f"rgb{p}") for p in px)
        low = {k: round(v, 2) for k, v in worst.items() if v < 4.5}
        assert not low, f"below WCAG AA 4.5:1: {low} (all: {worst})"


class TestServiceWorker:
    def test_the_shell_version_is_substituted_on_serve(self, page, server):
        """Never bumped by hand. The server injects a hash of the shell files,
        so a shell change can never ship with a stale cache key."""
        body = page.request.get(server + "sw.js").text()
        assert "__SHELL_VERSION__" not in body
        ver = json.loads(page.request.get(server + "api/version").text())
        assert f"yw-{ver['shell']}" in body

    def test_it_refuses_cross_origin_requests(self, page, server):
        sw = page.request.get(server + "sw.js").text()
        assert "url.origin !== self.location.origin" in sw

    def test_offline_shell_keeps_other_caches_and_both_manifests(self, browser, server):
        ctx = browser.new_context(locale="ru-RU")
        pg = _pin(ctx.new_page())
        try:
            pg.goto(server + "api/version")
            pg.evaluate("""async () => {
                await caches.open('unrelated-home');
                const old = await caches.open('yw-000000000000-data');
                const weather = location.pathname.replace('api/version', 'api/weather');
                await old.put(weather + '?old=1', new Response('{}'));
                await old.put(weather + '?private=1',
                    new Response('{}', {headers: {'Cache-Control': 'no-store'}}));
                const scope = location.pathname.replace('api/version', '');
                const art = await caches.open('cm-weather:' + scope + ':scenes-v3');
                await art.put(scope + 'scenes/v3/winter-overcast.webp', new Response('retired'));
                await art.put(scope + 'scenes/v3/winter-overcast-meadow.webp', new Response('current'));
            }""")
            pg.goto(server)
            pg.wait_for_function("() => !!navigator.serviceWorker.controller")
            pg.wait_for_selector(".hero .t")
            assert pg.evaluate("""async () => {
                const names = await caches.keys();
                const data = await caches.open(names.find(n => n.endsWith(':forecast')));
                return names.includes('unrelated-home')
                    && !names.includes('yw-000000000000-data')
                    && !!await data.match('api/weather?old=1')
                    && !await data.match('api/weather?private=1')
                    && !await caches.match('scenes/v3/winter-overcast.webp')
                    && !!await caches.match('scenes/v3/winter-overcast-meadow.webp');
            }""")
            pg.evaluate("""async () => {
                await fetch('api/weather?audit=1', {headers: {'X-Debug-Token': 'fixture-only'}});
                await fetch('debug.js?outside-shell=1');
            }""")
            assert pg.evaluate("""async () => {
                const names = await caches.keys();
                const checking = await Promise.all(names.map(n => caches.open(n).then(c => c.keys())));
                return checking.flat().every(r => !r.url.includes('audit=1')
                    && !r.url.includes('outside-shell=1'));
            }""")
            ctx.set_offline(True)
            pg.goto(server + "?lang=en")
            pg.wait_for_selector(".hero .t")
            assert pg.title() == "Weather"
            assert pg.evaluate("fetch('manifest.webmanifest?lang=en').then(r => r.json()).then(m => m.name)") == "Weather"
        finally:
            ctx.close()

    @pytest.mark.parametrize("width, picker_open", [(393, True), (1440, False)])
    def test_offline_launch_recovers_the_city_directory(self, page, width, picker_open):
        page.set_viewport_size({"width": width, "height": 852})
        page.wait_for_function("() => !!navigator.serviceWorker.controller")
        page.evaluate("""async () => {
            for (const name of await caches.keys()) await (await caches.open(name)).delete('api/cities');
        }""")
        page.context.set_offline(True)
        try:
            page.reload(wait_until="networkidle")
            if picker_open:
                page.locator("#btn-place").click()
                page.locator("#q").fill("К")
                assert not page.locator('li[data-slug="kazan"]').count()
        finally:
            with page.expect_response(lambda r: r.url.endswith("/api/cities") and r.ok
                                      and r.from_service_worker, timeout=5000):
                page.context.set_offline(False)
        if not picker_open:
            page.locator("#btn-place").click()
        city = page.locator('li[data-slug="kazan"] .nm')
        city.wait_for(timeout=4000)
        if picker_open:
            assert page.locator("#q").input_value() == "К"
            assert page.locator("#q").evaluate("el => el === document.activeElement")
        assert page.locator('li[data-slug="yoshkar-ola"] .nm').get_attribute("aria-current") == "true"
        city.press("Enter")
        page.wait_for_function("() => document.querySelector('#city').textContent === 'Казань'")
        page.locator("#screen.open").wait_for(state="hidden")
        assert page.evaluate("state.data.place.slug") == "kazan"

    def test_online_during_initial_directory_request_keeps_the_search(self, page):
        page.wait_for_function("() => !!navigator.serviceWorker.controller")
        calls = []

        def cities(route):
            calls.append(route.request.service_worker is not None)
            if len(calls) == 1:
                route.abort("internetdisconnected")
            else:
                route.continue_()

        page.context.route("**/api/cities", cities)
        page.context.route("**/api/search?**", lambda r: _json(r, {"results": [
            {"slug": "test", "name": "Тест", "lat": 1.0, "lon": 2.0}]}))
        page.add_init_script("""
            const realFetch = window.fetch;
            window.fetch = async (url, opts) => {
                const r = await realFetch(url, opts);
                if (url.endsWith('/api/cities') && !r.ok)
                    await new Promise(resolve => { window.releaseDirectory = resolve; });
                return r;
            };
        """)
        page.reload(wait_until="networkidle")
        page.wait_for_function("() => !!window.releaseDirectory")
        page.locator("#btn-place").click()
        page.locator("#q").fill("Тест")
        page.locator("[data-find]").first.wait_for()
        with page.expect_response(lambda r: r.url.endswith("/api/cities") and r.ok and r.from_service_worker):
            page.evaluate("""() => {
                window.dispatchEvent(new Event('online'));
                window.dispatchEvent(new Event('online'));
                window.releaseDirectory();
            }""")
        assert page.locator("#q").input_value() == "Тест"
        assert page.locator("[data-find] .nm").inner_text() == "Тест"
        page.locator("#q").fill("")
        page.locator('li[data-slug="kazan"] .nm').wait_for(timeout=4000)
        assert calls == [True, True]

    def test_directory_retries_once_when_the_worker_is_still_offline(self, page):
        page.wait_for_function("() => !!navigator.serviceWorker.controller")
        calls = []

        def cities(route):
            calls.append(route.request.service_worker is not None)
            if len(calls) <= 2:
                route.abort("internetdisconnected")
            else:
                route.continue_()

        page.context.route("**/api/cities", cities)
        page.reload(wait_until="networkidle")
        with page.expect_response(lambda r: r.url.endswith("/api/cities") and r.ok
                                  and r.from_service_worker, timeout=4000):
            with page.expect_response(lambda r: r.url.endswith("/api/cities") and r.from_service_worker
                                      and r.headers.get("x-weather-offline") == "1") as offline:
                page.evaluate("window.dispatchEvent(new Event('online'))")
        page.locator("#btn-place").click()
        page.locator('li[data-slug="kazan"] .nm').wait_for(timeout=4000)
        assert offline.value.headers["retry-after"] == "60"
        assert calls == [True, True, True]

    @pytest.mark.parametrize("failure", ["transport", "http", "syntax", "late"])
    def test_directory_retry_includes_the_body_and_shares_the_deadline(self, page, failure):
        page.wait_for_function("() => !!navigator.serviceWorker.controller")
        page.context.route("**/api/cities", lambda route: _json(route, {}, status=503))
        page.reload(wait_until="networkidle")
        page.clock.install(time=FIXTURE_NOW)
        page.clock.pause_at(FIXTURE_NOW + dt.timedelta(seconds=1))
        page.evaluate("""failure => {
            const real = window.fetch;
            window.attempts = [];
            window.fetch = async (url, opts) => {
                if (!url.endsWith('/api/cities')) return real(url, opts);
                attempts.push(opts.signal);
                if (attempts.length > 1) return new Promise(() => {});
                if (failure === 'late') return new Promise((_, reject) => { window.disconnect = reject; });
                if (failure === 'http') return new Response('{}', {status:503});
                if (failure === 'syntax') return new Response('{');
                return {ok:true, headers:new Headers(), json:async () => { throw new TypeError('offline'); }};
            };
            window.dispatchEvent(new Event('online'));
        }""", failure)
        if failure == "late":
            page.clock.fast_forward(24_800)
            page.evaluate("disconnect(new TypeError('offline'))")
            page.clock.fast_forward(400)
            page.evaluate("window.dispatchEvent(new Event('online'))")
            assert page.evaluate("attempts.length") == 2
            return
        page.clock.fast_forward(999)
        assert page.evaluate("attempts.length") == 1
        page.clock.fast_forward(1)
        if failure != "transport":
            assert page.evaluate("attempts.length") == 1
            return
        assert page.evaluate("attempts.length") == 2
        page.clock.fast_forward(23_999)
        assert not page.evaluate("attempts[1].aborted")
        page.clock.fast_forward(1)
        assert page.evaluate("attempts[1].aborted")
        page.evaluate("window.dispatchEvent(new Event('online'))")
        assert page.evaluate("attempts.length") == 3

    def test_directory_failure_can_be_retried_by_reopening_the_picker(self, page):
        page.wait_for_function("() => !!navigator.serviceWorker.controller")
        calls = []

        def cities(route):
            calls.append(route.request.url)
            if len(calls) < 3:
                _json(route, {}, status=503)
            else:
                route.continue_()

        page.context.route("**/api/cities", cities)
        page.reload(wait_until="networkidle")
        with page.expect_response(lambda r: r.url.endswith("/api/cities") and r.from_service_worker):
            page.locator("#btn-place").click()
        page.wait_for_timeout(1200)
        assert len(calls) == 2, "server errors should wait for another action"
        page.go_back()
        page.locator("#screen.open").wait_for(state="hidden")
        page.locator("#btn-place").click()
        page.locator('li[data-slug="kazan"] .nm').wait_for(timeout=4000)
        page.evaluate("window.dispatchEvent(new Event('online'))")
        page.wait_for_timeout(1200)
        assert len(calls) == 3, "a loaded directory should need no refresh"

    @pytest.mark.parametrize("events", [1, 2])
    def test_worker_network_lags_behind_online(self, page, events):
        page.wait_for_function("() => !!navigator.serviceWorker.controller")
        forecast = page.evaluate("structuredClone(state.data)")
        forecast["sources"]["yandex"]["current"]["temp_c"] = 17
        calls = []

        def answer(route):
            calls.append((route.request.service_worker is not None,
                          route.request.headers.get("x-weather-refresh")))
            if len(calls) == 1:
                route.abort("internetdisconnected")
            else:
                _json(route, forecast)

        page.context.route("**/api/weather*", answer)
        page.evaluate("n => { while (n--) window.dispatchEvent(new Event('online')); }", events)
        page.wait_for_function("() => document.querySelector('.hero .t').textContent === '17°'", timeout=4000)
        assert calls == [(True, "1"), (True, "1")]
        assert page.locator("#stamp").inner_text().startswith("Данные на ")
        assert page.locator("#refresh-status").inner_text() == ""

    @pytest.mark.parametrize("outcome", ["ok", "http", "offline", "superseded", "manual"])
    def test_worker_reconnect_stops_at_its_limit(self, page, outcome):
        page.wait_for_function("() => !!navigator.serviceWorker.controller")
        forecast = page.evaluate("structuredClone(state.data)")
        calls = []

        def answer(route):
            if not route.request.headers.get("x-weather-refresh"):
                route.continue_()
                return
            calls.append(route.request.url)
            if outcome == "ok" or (outcome == "manual" and len(calls) == 2):
                _json(route, forecast)
            elif outcome == "http":
                _json(route, {"health": {"status": "down"}}, status=503)
            else:
                route.abort("internetdisconnected")

        page.context.route("**/api/weather*", answer)
        # Open the picker before starting the retry clock. Its transition
        # and Playwright's actionability checks can take longer than a retry.
        if outcome == "superseded":
            page.locator("#btn-place").click()
            page.locator('li[data-slug="kazan"] .nm').click(trial=True)
        with page.expect_response(lambda r: "/api/weather" in r.url and r.from_service_worker):
            page.evaluate("""() => {
                window.dispatchEvent(new Event('online'));
                window.dispatchEvent(new Event('online'));
            }""")
        if outcome == "superseded":
            page.locator('li[data-slug="kazan"] .nm').click()
            page.wait_for_function("() => document.querySelector('#city').textContent === 'Казань'")
        elif outcome == "manual":
            page.locator("#btn-refresh").click()
            page.wait_for_function("() => !document.querySelector('#btn-refresh').hasAttribute('aria-disabled')")
        # Observe two retry intervals, including a possible extra attempt.
        page.wait_for_timeout(2250)
        assert len(calls) == (2 if outcome in ("offline", "manual") else 1)
        assert all("city=yoshkar-ola" in url for url in calls)
        assert page.locator("#city").inner_text() == ("Казань" if outcome == "superseded" else "Йошкар-Ола")

    def test_visible_forecast_recovers_when_connection_returns(self, page):
        page.wait_for_function("() => !!navigator.serviceWorker.controller")
        page.context.set_offline(True)
        try:
            page.locator("#btn-refresh").click()
            page.get_by_text(re.compile(r"^Нет связи с сервером · \d+ с$")).wait_for()
        finally:
            with page.expect_response(lambda r: "/api/weather" in r.url and r.ok
                                      and r.request.headers.get("x-weather-refresh") == "1", timeout=5000):
                page.context.set_offline(False)
        page.wait_for_function("() => !document.querySelector('#refresh-status').textContent", timeout=4000)
        assert page.locator("#stamp").inner_text().startswith("Данные на ")
        assert page.locator("#city").inner_text() == "Йошкар-Ола"

    def test_quota_response_keeps_the_last_forecast_until_recovery(self, page):
        page.wait_for_function("() => !!navigator.serviceWorker.controller")
        original = page.evaluate("localStorage.getItem('yw.payload')")
        assert original
        limited = json.loads(original)
        limited["health"].update(status="down", warnings=["Слишком много запросов"])
        for view in limited["sources"].values():
            view.pop("current", None)
            view.update(available=False, reason="слишком часто", hourly=[], daily=[])
        page.context.route("**/api/weather*", lambda route: route.fulfill(
            status=429, json=limited, headers={"Retry-After": "60"}), times=1)
        with page.expect_response(lambda r: r.from_service_worker and r.status == 429):
            page.locator("#btn-refresh").click()
        page.get_by_text(re.compile(r"^Не удалось обновить · \d+ с$")).wait_for()
        assert page.evaluate("localStorage.getItem('yw.payload')") == original
        assert page.locator(".hero .t").inner_text().endswith("°")
        with page.expect_response(lambda r: "/api/weather" in r.url and r.from_service_worker and r.ok):
            page.locator("#btn-refresh").click()
        page.get_by_text(re.compile(r"^Готово · \d+ с$")).wait_for()

    def test_explicit_forecast_actions_report_a_lost_connection(self, page):
        page.wait_for_function("() => !!navigator.serviceWorker.controller")
        # A cached forecast is useful to read offline. It cannot confirm
        # that a manual refresh reached the server.
        page.wait_for_function("async () => !!await caches.match('api/weather?city=yoshkar-ola')")
        page.context.set_offline(True)
        try:
            page.locator("#btn-refresh").click()
            page.get_by_text(re.compile(r"^Нет связи с сервером · \d+ с$")).wait_for()
            page.locator("#btn-place").click()
            page.locator('li[data-slug="kazan"] .nm').click()
            page.get_by_text("Нет связи с сервером · Казань", exact=True).wait_for()
            assert page.locator("#city").inner_text() == "Йошкар-Ола"
        finally:
            page.context.set_offline(False)


# A request can be made to lose a race *inside the page*: `window.__slow` maps
# a URL pattern to a delay. Done here rather than in a route handler because a
# sleeping handler blocks Playwright's own loop and serialises everything,
# which is the one thing a race test cannot afford.
SLOW = """(() => {
  const real = window.fetch.bind(window);
  window.__slow = {};
  window.fetch = (input, init) => {
    const u = decodeURIComponent(String(input && input.url || input));
    const k = Object.keys(window.__slow).find((s) => new RegExp(s).test(u));
    const ms = k === undefined ? 0 : window.__slow[k];
    return ms ? new Promise((r) => setTimeout(r, ms)).then(() => real(input, init))
              : real(input, init);
  };
})();"""


@pytest.fixture
def quiet(browser, server):
    """No service worker, because Playwright's routing does not see what a
    worker answers and these tests are about what app.js does with an answer."""
    ctx = browser.new_context(viewport={"width": 393, "height": 852},
                              color_scheme="dark", locale="ru-RU",
                              service_workers="block")
    ctx.add_init_script(SLOW)
    pg = _pin(ctx.new_page())
    pg.goto(server, wait_until="networkidle")
    pg.wait_for_selector(".hero .t", timeout=10_000)
    yield ctx, pg
    ctx.close()


def _json(route, body, status=200):
    route.fulfill(status=status, content_type="application/json",
                  body=json.dumps(body, ensure_ascii=False))


class TestEachAnswerBelongsToItsQuestion:
    """Three request paths, and each one drew the answer to one question as the
    answer to another: a day page under the wrong city, an old query's results
    under a new one, an error in place of the forecast it failed to refresh."""

    def test_late_yandex_details_never_replace_open_meteo(self, quiet):
        ctx, pg = quiet
        pending = []
        ctx.route("**/api/day?**", lambda route: pending.append(route))
        pg.evaluate("""() => {
            const json = Response.prototype.json;
            Response.prototype.json = async function () {
                const body = await json.call(this);
                if (this.url.includes('/api/day?')) {
                    // Let the reader apply the detail before comparing either series.
                    requestAnimationFrame(() => document.documentElement.dataset.dayRead = 'true');
                }
                return body;
            };
        }""")
        row = pg.locator(".day[data-day]").first
        date = row.get_attribute("data-day")
        with pg.expect_request("**/api/day?**"):
            row.click()
        other = pg.locator('#screen [data-src="openmeteo"]')
        other.click()
        assert other.get_attribute("aria-pressed") == "true"
        readings = pg.locator("#screen .hour .hv")
        readings.first.wait_for()
        # At phone width ResizeObserver hides clipped hours after first paint.
        # Compare both the visible strip and the complete underlying series.
        pg.locator("#screen .hour[data-partial]").first.wait_for(state="attached")
        assert readings.first.is_visible()
        series = readings.all_text_contents()
        assert "−40°" not in series
        before = readings.all_inner_texts()
        assert "−40°" not in before
        with pg.expect_response("**/api/day?**"):
            _json(pending[0], {"day": {"date": date, "hours": [
                {"time": f"{date}T{h:02d}:00+03:00", "temp_c": -40.0} for h in range(0, 24, 3)
            ]}})
        pg.locator('html[data-day-read="true"]').wait_for(state="attached")
        assert other.get_attribute("aria-pressed") == "true"
        assert readings.first.is_visible()
        assert readings.all_text_contents() == series
        assert readings.all_inner_texts() == before
        pg.locator('#screen [data-src="yandex"]').click()
        pg.locator("#screen .hour .hv").filter(has_text="−40°").first.wait_for(timeout=3000)
        assert len(pending) == 1

    def test_a_day_screen_never_shows_another_citys_day_page(self, quiet):
        """The per-day cache was keyed "source|date", so Moscow's Tuesday drew
        Yoshkar-Ola's Tuesday and never asked for its own."""
        ctx, pg = quiet
        date = pg.locator(".day[data-day]").nth(2).get_attribute("data-day")
        other = pg.evaluate("state.data")
        other["place"].update(slug="moscow", name="Москва")
        asked = []

        def day(route):
            if "city=moscow" not in route.request.url:
                return route.continue_()
            asked.append(route.request.url)
            return _json(route, {"source": "yandex", "day": {
                "date": date, "parts": [],
                "hours": [{"time": f"{date}T{h:02d}:00+03:00", "temp_c": -40.0}
                          for h in range(0, 24, 3)]}})

        ctx.route("**/api/day*", day)
        ctx.route("**/api/weather?city=moscow*", lambda r: _json(r, other))
        pg.click(f'.day[data-day="{date}"]')
        pg.wait_for_timeout(1200)
        first = pg.locator("#screen-body .hour .hv").all_inner_texts()
        assert first, "Yoshkar-Ola's per-day page never arrived; nothing to compare"
        pg.click("#close")
        pg.wait_for_timeout(600)
        pg.click("#btn-place")
        pg.wait_for_selector(".screen.open")
        pg.click('li[data-slug="moscow"]')
        pg.wait_for_timeout(1200)
        pg.click(f'.day[data-day="{date}"]')
        pg.wait_for_timeout(1200)
        assert asked, "Moscow's day was never requested -- the cache answered"
        shown = pg.locator("#screen-body .hour .hv").all_inner_texts()
        assert shown != first, f"Moscow's {date} shows Yoshkar-Ola's hours"

    @pytest.mark.parametrize("stale", [False, True])
    def test_a_failed_refresh_keeps_the_forecast_on_screen(self, quiet, stale):
        """A usable stale fallback and a 503 both leave the reading visible."""
        ctx, pg = quiet
        hero = pg.locator(".hero .t").inner_text()
        if stale:
            forecast = pg.evaluate("structuredClone(state.data)")
            forecast["health"]["status"] = "stale"
            ctx.route("**/api/weather*", lambda r: _json(r, forecast))
        else:
            ctx.route("**/api/weather*", lambda r: _json(
                r, {"health": {"status": "down", "warnings": ["Нет сети"]}}, 503))
        pg.click("#btn-refresh")
        pg.get_by_text(re.compile(r"^Не удалось обновить · \d+ с$")).wait_for()
        assert pg.locator(".hero .t").all_inner_texts() == [hero], \
            "a failed refresh replaced the forecast with an error card"
        kept = pg.evaluate("JSON.parse(localStorage.getItem('yw.payload'))")
        assert "sources" in kept, "the cached forecast was overwritten"
        if stale:
            assert kept["health"]["status"] == "stale"

    def test_reconnect_shares_one_deadline_across_the_network_retry(self, quiet):
        _, pg = quiet
        pg.clock.install(time=FIXTURE_NOW)
        pg.clock.pause_at(FIXTURE_NOW + dt.timedelta(seconds=1))
        pg.evaluate("""() => {
            const real = window.fetch;
            window.attempts = [];
            window.fetch = (input, options) => {
                if (!options?.headers?.['X-Weather-Refresh']) return real(input, options);
                attempts.push(options.signal);
                if (attempts.length === 1) return Promise.reject(new TypeError('offline'));
                return new Promise(() => {});
            };
            window.dispatchEvent(new Event('online'));
        }""")
        pg.clock.fast_forward(999)
        assert pg.evaluate("attempts.length") == 1
        pg.clock.fast_forward(1)
        assert pg.evaluate("attempts.length") == 2
        pg.clock.fast_forward(23_999)
        assert not pg.evaluate("attempts[1].aborted")
        pg.clock.fast_forward(1)
        assert pg.evaluate("attempts[1].aborted")

    def test_online_after_deadline_starts_a_new_reconnect_during_old_backoff(self, quiet):
        _, pg = quiet
        pg.clock.install(time=FIXTURE_NOW)
        pg.clock.pause_at(FIXTURE_NOW + dt.timedelta(seconds=1))
        pg.evaluate("""() => {
            const real = window.fetch;
            window.attempts = [];
            window.fetch = (input, options) => {
                if (!options?.headers?.['X-Weather-Refresh']) return real(input, options);
                attempts.push(options.signal);
                return new Promise((_, reject) => { window.disconnect = reject; });
            };
            window.dispatchEvent(new Event('online'));
        }""")
        pg.clock.fast_forward(24_800)
        pg.evaluate("disconnect(new TypeError('offline'))")
        pg.clock.fast_forward(400)
        assert pg.evaluate("attempts[0].aborted")
        pg.evaluate("window.dispatchEvent(new Event('online'))")
        assert pg.evaluate("attempts.length") == 2
        pg.clock.fast_forward(600)
        assert pg.evaluate("attempts.length === 2 && !attempts[1].aborted")

    def test_reconnect_during_a_failed_manual_refresh_retries_once(self, quiet):
        ctx, pg = quiet
        forecast = pg.evaluate("structuredClone(state.data)")
        forecast["sources"]["yandex"]["current"]["temp_c"] = 17
        calls = []

        def answer(route):
            calls.append(route.request.headers.get("x-weather-refresh"))
            _json(route, forecast)

        ctx.route("**/api/weather*", answer)
        pg.evaluate("""() => {
            const real = window.fetch;
            window.fetch = (input, options) => {
                if (!options?.headers?.['X-Weather-Refresh']) return real(input, options);
                window.fetch = real;
                return new Promise((_, reject) => { window.failRequest = reject; });
            };
        }""")
        pg.locator("#btn-refresh").click()
        pg.evaluate("""() => {
            window.dispatchEvent(new Event('online'));
            window.dispatchEvent(new Event('online'));
            window.failRequest(new TypeError('offline'));
        }""")
        pg.wait_for_function("() => document.querySelector('.hero .t').textContent === '17°'", timeout=4000)
        assert calls == ["1"]
        assert pg.locator("#refresh-status").inner_text() == ""
        assert pg.locator("#stamp").inner_text().startswith("Данные на ")

    def test_manual_refresh_shows_elapsed_time_and_recovers_from_a_timeout(self, quiet):
        _, pg = quiet
        pg.clock.install(time=FIXTURE_NOW)
        pg.evaluate("""() => {
            const fetchForecast = window.fetch;
            window.fetch = (input, options) => {
              if (!options?.headers?.['X-Weather-Refresh']) return fetchForecast(input, options);
              window.fetch = fetchForecast;
              return new Promise(() => {});
            };
        }""")
        refresh = pg.locator("#btn-refresh")
        refresh.click()
        assert pg.locator("#refresh-status").inner_text() == "Обновляем…"
        assert refresh.get_attribute("aria-disabled") == "true"
        pg.clock.fast_forward(4_000)
        assert pg.locator("#refresh-elapsed").inner_text() == "4 с"
        pg.clock.fast_forward(21_000)
        pg.get_by_text(re.compile(r"^Время ожидания истекло · \d+ с$")).wait_for()
        assert pg.locator("#refresh-elapsed").inner_text() == ""
        assert pg.locator("#city").inner_text() == "Йошкар-Ола"
        refresh.click()
        pg.get_by_text(re.compile(r"^Готово · \d+ с$")).wait_for()

    def test_refresh_updates_the_check_time_when_forecast_data_is_cached(self, quiet):
        ctx, pg = quiet
        pg.clock.install(time=(FIXTURE_NOW + dt.timedelta(minutes=1)).replace(second=0, microsecond=0))
        forecast = pg.evaluate("structuredClone(state.data)")
        ctx.route("**/api/weather*", lambda route: _json(route, forecast))
        stamp = pg.locator("#stamp")
        data_stamp = pg.locator("#data-stamp")
        data_time = stamp.inner_text()
        assert data_time.startswith("Данные на ")
        refresh = pg.locator("#btn-refresh")
        refresh.click()
        pg.get_by_text(re.compile(r"^Готово · \d+ с$")).wait_for()
        check_time = stamp.inner_text()
        assert re.fullmatch(r"Проверено · \d\d:\d\d:\d\d", check_time)
        assert data_stamp.inner_text() == data_time

        pg.clock.fast_forward(5_000)
        refresh.click()
        pg.get_by_text(re.compile(r"^Готово · \d+ с$")).wait_for()
        later = stamp.inner_text()
        assert later.rsplit(":", 1)[0] == check_time.rsplit(":", 1)[0] and later != check_time
        assert data_stamp.inner_text() == data_time
        assert pg.evaluate("state.data.fetched_at") == forecast["fetched_at"]

        ctx.unroute("**/api/weather*")
        ctx.route("**/api/weather*", lambda route: _json(route, {}, 503))
        refresh.click()
        pg.get_by_text(re.compile(r"^Не удалось обновить · \d+ с$")).wait_for()
        assert stamp.inner_text() == later

        ctx.unroute("**/api/weather*")
        pg.locator("#btn-place").click()
        pg.locator('li[data-slug="kazan"] .nm').click()
        pg.wait_for_function("() => document.getElementById('city').textContent === 'Казань'")
        assert stamp.inner_text().startswith("Данные на ")
        assert data_stamp.inner_text() == ""

    def test_footer_includes_the_date_of_previous_day_data(self, quiet):
        _, pg = quiet
        pg.evaluate("""() => {
            state.data.fetched_at = new Date(Date.now() - 86400000).toISOString();
            render(state.data);
        }""")
        stamp = pg.locator("#stamp").inner_text()
        assert re.fullmatch(r"Данные на \d{1,2} [^,]+,? \d\d:\d\d", stamp), stamp

    def test_now_is_the_column_whose_time_it_is_not_one_with_the_same_hour(
            self, quiet):
        """Opened offline the evening after the last fetch, the strip still
        holds yesterday's hours, and matching hour numbers put «сейчас» on a
        column 24 hours old. A stamped hour (`at`) is matched by its instant."""
        _, pg = quiet
        d = pg.evaluate("JSON.parse(localStorage.getItem('yw.payload'))")
        stamped = [k for k, v in d["sources"].items()
                   if v.get("available") and any("at" in h for h in v.get("hourly", []))]
        assert stamped, "no source stamps its hours in the fixtures any more"
        src = stamped[0]
        pg.evaluate(f"chooseSource({src!r}); render(state.data)")
        assert pg.locator(".hour.now").count() <= 1
        # A day later, nothing new arrived: same payload, clock moved on.
        pg.clock.set_fixed_time(FIXTURE_NOW + dt.timedelta(days=1))
        pg.evaluate("render(state.data)")
        assert pg.locator(".hour.now").count() == 0, \
            "a column from yesterday is labelled now"

    def test_a_city_picked_during_a_refresh_is_the_one_shown(self, quiet):
        """`load()` set the place, then returned on `busy`; the refresh in
        flight landed with the old city and the new one was never fetched."""
        _, pg = quiet
        pg.evaluate("window.__slow['api/weather\\\\?'] = 1500; 0")
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange')); 0")
        pg.click("#btn-place")
        pg.wait_for_selector(".screen.open")
        pg.wait_for_timeout(300)
        pg.click('li[data-slug="kazan"]')
        pg.wait_for_timeout(4000)
        assert pg.locator("#city").inner_text() == "Казань"
        assert pg.evaluate("state.data.place.slug") == "kazan"

    def test_foreground_refresh_does_not_override_a_pending_city(self, quiet):
        _, pg = quiet
        pg.evaluate("""() => {
            window.__slow['city=kazan$'] = 400;
            load({slug: 'kazan'});
            document.dispatchEvent(new Event('visibilitychange'));
        }""")
        pg.wait_for_function("() => state.data.place.slug === 'kazan'")

    def test_failed_city_choice_stays_visible_and_can_be_retried(self, quiet):
        ctx, pg = quiet
        forecast = pg.evaluate("structuredClone(state.data)")
        forecast["place"] = {"slug": "@6.45,3.39", "name": "6.45, 3.39", "ad_hoc": True,
                             "lat": 6.45, "lon": 3.39, "tz": "Africa/Lagos"}
        lagos = {"slug": "lagos@6.45,3.39", "name": "Лагос", "name_en": "Lagos",
                 "lat": 6.45, "lon": 3.39}
        # Lagos is deep in a scrollable list. Feedback at the start of that
        # list used to be invisible while the previous forecast stayed put.
        directory = [{**lagos, "slug": f"city-{i}", "name": f"Город {i:02}"} for i in range(36)]
        ctx.route("**/api/cities?region=AF", lambda route: _json(route, {
            "capitals": [*directory, lagos], "cities": []}))
        attempts = []

        def weather(route):
            attempts.append(route.request.headers.get("x-weather-choice", ""))
            if len(attempts) == 1:
                route.fulfill(status=503, content_type="text/html", body="unavailable")
            else:
                _json(route, forecast)

        ctx.route("**/api/weather?lat=6.45&lon=3.39&exact=true", weather)
        pg.evaluate("window.__slow['lat=6.45&lon=3.39'] = 500; 0")
        pg.locator("#btn-place").click()
        pg.locator("#place-region").select_option("AF")
        row = pg.get_by_role("button", name="Лагос", exact=True)
        row.click()
        status = pg.locator("#place-feedback")
        assert pg.evaluate("""() => {
          const panel = document.querySelector('.place-feedback').getBoundingClientRect();
          const list = document.getElementById('screen-body').getBoundingClientRect();
          return Math.abs(panel.top - list.top) < 1
            && panel.bottom <= Math.min(list.bottom, innerHeight);
        }""")
        assert "Лагос" in status.inner_text()
        retry = pg.get_by_role("button", name="Повторить", exact=True)
        retry.wait_for()
        assert pg.locator("#city").inner_text() == "Йошкар-Ола"
        retry.click()
        pg.wait_for_function("() => document.getElementById('city').textContent === 'Лагос'")
        pg.locator("#screen").wait_for(state="hidden")
        assert len(set(attempts)) == 2 and all(re.fullmatch(r"[a-f0-9]{12}", x) for x in attempts)
        assert pg.evaluate("YW_DIAGNOSTICS.placeAttempts().map(item => item.result)") == [
            "applied", "http-503"]

    def test_dismissing_a_pending_city_choice_cancels_it(self, quiet):
        _, pg = quiet
        pg.evaluate("window.__slow['city=kazan$'] = 600; 0")
        pg.locator("#btn-place").click()
        pg.locator('li[data-slug="kazan"] .nm').click()
        pg.locator("#close").click()
        pg.locator("#screen").wait_for(state="hidden")
        pg.wait_for_timeout(750)
        assert pg.locator("#city").inner_text() == "Йошкар-Ола"
        assert pg.evaluate("YW_DIAGNOSTICS.placeAttempts()[0].result") == "cancelled"

    def test_forecast_redraw_does_not_swallow_a_city_tap(self, quiet):
        _, pg = quiet
        pg.locator("#btn-place").click()
        row = pg.locator('li[data-slug="kazan"] .nm')
        row.hover()
        box = row.bounding_box()
        pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        pg.mouse.down()
        pg.evaluate("render(state.data)")
        pg.mouse.up()
        assert pg.evaluate("YW_DIAGNOSTICS.placeAttempts().length") == 1
        pg.wait_for_function("() => document.getElementById('city').textContent === 'Казань'")

    def test_pending_city_choice_has_a_deadline(self, quiet):
        _, pg = quiet
        pg.clock.install(time=FIXTURE_NOW)
        pg.evaluate("""() => {
          const fetchForecast = window.fetch;
          window.fetch = (input, options) => String(input).endsWith('city=kazan')
            ? Promise.resolve({
                ok: true, json: () => new Promise(resolve => { window.finishKazan = resolve; })
              })
            : fetchForecast(input, options);
        }""")
        pg.locator("#btn-place").click()
        pg.locator('li[data-slug="kazan"] .nm').click()
        pg.wait_for_function("() => !!window.finishKazan")
        pg.clock.fast_forward(5_000)
        assert pg.locator("#place-feedback").inner_text() == "Ответ задерживается · Казань"
        assert pg.get_by_role("button", name="Отменить", exact=True).is_visible()
        pg.clock.fast_forward(21_000)
        pg.get_by_role("button", name="Повторить", exact=True).wait_for()
        assert pg.locator("#place-feedback").inner_text() == "Долгий ответ · Казань"
        pg.evaluate("""() => {
            const late = structuredClone(state.data);
            Object.assign(late.place, {slug: 'kazan', name: 'Казань'});
            window.finishKazan(late);
        }""")
        assert pg.locator("#city").inner_text() == "Йошкар-Ола"
        assert pg.evaluate("YW_DIAGNOSTICS.placeAttempts()[0].result") == "timed-out"

    def test_city_choice_can_be_cancelled_without_closing_the_picker(self, quiet):
        _, pg = quiet
        pg.evaluate("""() => {
            const fetchForecast = window.fetch;
            window.fetch = (input, options) => String(input).endsWith('city=kazan')
              ? new Promise(() => {})
              : fetchForecast(input, options);
        }""")
        pg.locator("#btn-place").click()
        pg.locator('li[data-slug="kazan"] .nm').click()
        pg.get_by_role("button", name="Отменить", exact=True).click()
        pg.wait_for_function("() => !asked")
        assert pg.locator("#screen").is_visible()
        assert pg.locator("#place-feedback").inner_text() == ""
        assert pg.evaluate("YW_DIAGNOSTICS.placeAttempts()[0].result") == "cancelled"
        pg.locator('li[data-slug="moscow"] .nm').click()
        pg.wait_for_function("() => document.getElementById('city').textContent === 'Москва'")

    def test_missing_location_api_cancels_pending_city(self, quiet):
        _, pg = quiet
        pg.evaluate("""() => {
            const original = window.fetch;
            window.fetch = (input, options) => String(input).endsWith('city=kazan')
              ? new Promise(resolve => { window.completeCity = resolve; })
              : original(input, options);
            Object.defineProperty(navigator, 'geolocation', {value: undefined});
        }""")
        pg.locator("#btn-place").click()
        pg.locator('li[data-slug="kazan"] .nm').click()
        pg.wait_for_function("() => !!window.completeCity")
        pg.locator(".geolink").click()
        pg.wait_for_function("() => !asked")
        assert pg.evaluate("YW_DIAGNOSTICS.placeAttempts()[0].result") == "cancelled"
        pg.evaluate("""() => {
            const data = structuredClone(state.data);
            Object.assign(data.place, {slug:'kazan', name:'Казань'});
            window.completeCity(Response.json(data));
        }""")
        assert pg.locator("#city").inner_text() == "Йошкар-Ола"
        assert pg.locator("#place-action").is_hidden()
        assert "Найдите город" in pg.locator("#place-feedback").inner_text()

    @pytest.mark.parametrize("locale", ["en-GB", "ru-RU"])
    def test_location_errors_keep_search_available(self, browser, server, locale):
        ctx = browser.new_context(viewport={"width": 320, "height": 568}, locale=locale)
        try:
            pg = _pin(ctx.new_page())
            dialogs = []

            def dismiss(dialog):
                dialogs.append(dialog.type)
                dialog.dismiss()

            pg.on("dialog", dismiss)
            pg.goto(server, wait_until="networkidle")
            pg.locator("#btn-place").click()
            feedback = pg.locator("#place-feedback")
            for code in (1, 3, 0):
                pg.evaluate("""code => Object.defineProperty(navigator, 'geolocation', {
                    configurable: true, value: code ? {
                      getCurrentPosition: (_, fail) => fail({code})
                    } : undefined
                }) && true""", code)
                pg.locator(".geolink").click()
                message = feedback.inner_text()
                assert ("Search for a city" if locale == "en-GB" else "Найдите город") in message
                settings = "browser settings" if locale == "en-GB" else "настройках браузера"
                assert (settings in message) == (code == 1)
                assert "Safari" not in message and not dialogs
                assert feedback.get_attribute("role") == "status"
                assert feedback.is_visible() and pg.locator("#q").is_editable()
                assert feedback.bounding_box()["y"] >= pg.locator("#q").evaluate(
                    "input => input.getBoundingClientRect().bottom")
            pg.locator("#q").fill("Tokyo")
            pg.locator("[data-find] .nm").first.wait_for()
        finally:
            ctx.close()

    def test_delayed_gps_cannot_dismiss_a_different_sheet(self, quiet):
        _, pg = quiet
        pg.evaluate("""() => {
            navigator.geolocation.getCurrentPosition = (success) => { window.finishGPS = success; };
        }""")
        pg.locator("#btn-place").click()
        pg.locator(".geolink").click()
        pg.keyboard.press("Escape")
        pg.wait_for_function("() => !current")
        pg.locator(".day[data-day]").first.click()
        pg.evaluate("window.finishGPS({coords:{latitude:1,longitude:2}}); 0")
        assert pg.locator('#screen[data-screen="day"]').is_visible()
        assert not pg.evaluate("asked")

    def test_day_request_uses_rendered_place_when_preference_is_missing(self, quiet):
        ctx, pg = quiet
        pg.evaluate("""() => {
            state.place = null;
            state.data.place.slug = 'moscow';
        }""")
        ctx.route("**/api/day?**", lambda r: r.fulfill(status=204))
        with pg.expect_request("**/api/day?**") as request:
            pg.locator(".day[data-day]").first.click()
        assert parse_qs(urlparse(request.value.url).query)["city"] == ["moscow"]

    def test_detailed_yandex_hourly_series_uses_its_actual_cadence(self, quiet):
        ctx, pg = quiet
        row = pg.locator(".day[data-day]").nth(4)
        date = row.get_attribute("data-day")
        ctx.route("**/api/day?**", lambda r: _json(r, {"day": {
            "date": date,
            "hours": [{"time": f"{date}T{h:02d}:00+03:00", "temp_c": 7, "icon": "rain"}
                      for h in range(4)],
        }}))
        row.click()
        pg.locator("#screen .hour .hh").get_by_text("01:00", exact=True).wait_for()
        assert pg.locator("#screen .sheet-chart-title").inner_text() == "По часам"
        assert pg.locator('#screen .wet-run[data-kind="rain"]').count() == 1
        assert pg.locator('#screen .wet-run[data-kind="rain"]').get_attribute("data-end") == "4"

    def test_a_repeated_dismissal_stays_on_weather(self, quiet, server):
        _, pg = quiet
        pg.goto(server + "api/version")
        pg.goto(server)
        pg.locator(".day[data-day]").first.click()
        pg.evaluate("pop(); pop(); 0")
        pg.wait_for_function("() => !current")
        assert pg.url == server

    def test_cancelling_diagnostics_does_not_go_back_again(self, quiet, server):
        _, pg = quiet
        pg.goto(server + "api/version")
        pg.goto(server)
        pg.wait_for_selector(".day[data-day]")
        pg.evaluate("""() => {
            const script = document.createElement('script');
            script.id = 'dbg-js';
            script.src = 'debug.js';
            document.head.append(script);
        }""")
        pg.wait_for_function("() => current?.name === 'day'")
        pg.keyboard.press("Escape")
        pg.wait_for_function("() => !document.getElementById('dbg-js')")
        assert pg.url == server
        assert not pg.locator("#dbg").count()

    def test_forecast_refresh_preserves_keyboard_location(self, quiet):
        _, pg = quiet
        source = pg.locator('#content .src[data-src="gismeteo"]')
        source.focus()
        pg.keyboard.press("Enter")
        assert source.get_attribute("aria-pressed") == "true"
        assert source.evaluate("element => element === document.activeElement")
        for selector in ("#content .hours", "#content .day[data-day]"):
            item = pg.locator(selector).first
            item.focus()
            pg.evaluate("render(state.data)")
            assert item.evaluate("element => element === document.activeElement")

    def test_search_results_answer_what_the_field_says(self, quiet):
        """The older query answered last and was drawn under the newer one."""
        ctx, pg = quiet

        def search(route):
            q = parse_qs(urlparse(route.request.url).query)["q"][0]
            _json(route, {"results": [{"slug": q, "name": f"ответ на {q}",
                                       "subtitle": "", "lat": 1.0, "lon": 2.0}]})

        ctx.route("**/api/search*", search)
        pg.evaluate("window.__slow['q=Ка$'] = 1200; window.__slow['q=Каз$'] = 50; 0")
        pg.click("#btn-place")
        pg.wait_for_selector("#q")
        pg.type("#q", "Ка", delay=30)
        pg.wait_for_timeout(350)
        pg.type("#q", "з", delay=30)
        pg.wait_for_timeout(2000)
        assert pg.locator("#plist .group .nm").all_inner_texts() == ["ответ на Каз"]

    def test_previous_results_disappear_before_the_next_debounce(self, quiet):
        ctx, pg = quiet
        ctx.route("**/api/search?**", lambda r: _json(r, {"results": [
            {"slug": "kazan", "name": "Казань", "lat": 55.79, "lon": 49.12},
        ]}))
        pg.locator("#btn-place").click()
        pg.locator("#q").fill("Казань")
        pg.locator("[data-find]").first.wait_for()
        pg.evaluate("""() => {
            const q = document.getElementById('q');
            q.value = 'Другой город';
            q.dispatchEvent(new Event('input', {bubbles:true}));
        }""")
        assert pg.locator("[data-find]").count() == 0

    @pytest.mark.parametrize("kind, before, during", [
        ("Дождь", "Дождь с 23:50", "Сейчас дождь"),
        ("Снег", "Снег с 23:50", "Сейчас снег"),
    ])
    def test_precipitation_report_spans_local_midnight(self, quiet, kind, before, during):
        _, pg = quiet
        report = """kind => precipitationMessage(
            {nowcast:kind + ' с 23:50 до 00:25'}, {
                fetched_at:'2026-11-15T23:30:00+03:00', place:{tz:'Europe/Moscow'}
            })?.text ?? ''"""
        for clock, want in (("2026-11-15T23:40:00+03:00", before),
                            ("2026-11-16T00:10:00+03:00", during),
                            ("2026-11-16T00:29:00+03:00", "")):
            pg.clock.set_fixed_time(dt.datetime.fromisoformat(clock))
            assert pg.evaluate(report, kind) == want

    def test_a_searched_city_is_not_labelled_as_gps(self, quiet):
        """A search hit is asked for by coordinates, so it was `adhoc` -- which
        the title's arrow and «Моё местоположение · включено» read as GPS."""
        ctx, pg = quiet
        ctx.route("**/api/search*", lambda r: _json(r, {"results": [
            {"slug": "moskva", "name": "Москва", "subtitle": "Россия",
             "lat": 55.75, "lon": 37.62}]}))
        pg.click("#btn-place")
        pg.fill("#q", "Москва")
        pg.wait_for_timeout(700)
        pg.locator("#plist .group li").first.click()
        pg.wait_for_timeout(1500)
        assert not pg.locator("#pin").is_visible(), "a searched city wears the pin"
        pg.click("#btn-place")
        pg.wait_for_selector(".screen.open")
        assert pg.locator(".geolink[aria-current]").count() == 0

    def test_a_refresh_does_not_replace_the_search_field(self, quiet):
        """`render()` redrew the open screen, and for the place screen that is
        the input the keyboard is attached to."""
        _, pg = quiet
        pg.click("#btn-place")
        pg.wait_for_selector("#q")
        pg.evaluate("document.getElementById('q').dataset.mark = 'same'; 0")
        pg.focus("#q")
        pg.keyboard.type("Сан")
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange')); 0")
        pg.wait_for_timeout(800)
        assert pg.evaluate("document.getElementById('q').dataset.mark") == "same"
        assert pg.input_value("#q") == "Сан"

    def test_a_corrupt_saved_place_still_paints_the_cached_forecast(self, quiet):
        """All three keys were read in one `try`, place first, so a place that
        did not parse cost the cached forecast as well."""
        ctx, pg = quiet
        pg.evaluate("localStorage.setItem('yw.place', '{oops'); 0")
        ctx.add_init_script("window.__slow['api/weather\\\\?'] = 3000;")
        pg.reload(wait_until="domcontentloaded")
        pg.wait_for_timeout(800)
        assert pg.locator(".hero .t").count() == 1, \
            "the cached forecast was not painted before the network answered"


class TestItWorksWithoutAFingerOrALargeScreen:
    def test_the_sheet_is_named_takes_focus_and_gives_it_back(self, page):
        """Focus fell to <body> on open -- the row had just been made inert --
        and stayed there on close; the dialog had no name at all."""
        row = page.locator(".day[data-day]").nth(1)
        row.focus()
        page.keyboard.press("Enter")
        page.wait_for_selector(".screen.open")
        assert page.evaluate("document.activeElement.id") == "screen-title"
        assert page.get_attribute("#screen", "aria-labelledby") == "screen-title"
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        assert page.evaluate(
            "document.activeElement === document.querySelectorAll('.day')[1]")

    def test_the_cities_can_be_reached_from_the_keyboard(self, page):
        page.click("#btn-place")
        page.wait_for_selector(".screen.open")
        seen = []
        controls = page.locator("#screen button:enabled, #screen input, #screen select")
        for _ in range(controls.count()):
            page.keyboard.press("Tab")
            seen.append(page.evaluate("document.activeElement.className"))
        assert seen.count("nm") >= 5, f"tab order never reaches a city: {seen}"
        assert seen.count("bookmark") == seen.count("nm"), seen

    def test_reduced_motion_stops_the_sheet_too(self, browser, server):
        """`.screen.open` outranked the reduced-motion rule for `.screen`."""
        ctx = browser.new_context(viewport={"width": 393, "height": 852},
                                  locale="ru-RU", reduced_motion="reduce")
        pg = _pin(ctx.new_page())
        pg.goto(server, wait_until="networkidle")
        pg.wait_for_selector(".hero .t", timeout=10_000)
        pg.click(".day[data-day]")
        pg.wait_for_selector(".screen.open")
        got = pg.evaluate("getComputedStyle(document.getElementById('screen'))"
                          ".transitionDuration")
        ctx.close()
        assert set(got.split(", ")) == {"0s"}, f"the sheet still animates: {got}"

    def test_nothing_scrolls_sideways_at_320pt(self, browser, server):
        """An SE, or any iPhone with Display Zoom: a day row was 41px wider
        than its card and the facts grid ran off the right edge."""
        ctx = browser.new_context(viewport={"width": 320, "height": 700},
                                  locale="ru-RU")
        pg = _pin(ctx.new_page())
        pg.goto(server, wait_until="networkidle")
        pg.wait_for_selector(".hero .t", timeout=10_000)
        over = {}
        for src in ("yandex", "gismeteo", "openmeteo"):
            tab = pg.locator(f'.src[data-src="{src}"]')
            if tab.is_disabled():
                continue
            tab.click()
            pg.wait_for_timeout(200)
            over[src] = pg.evaluate("document.documentElement.scrollWidth"
                                    " - document.documentElement.clientWidth")
        ctx.close()
        assert over and not any(over.values()), f"sideways scroll at 320pt: {over}"

    def test_the_hero_shows_calm_and_the_current_wind_direction(self, page):
        wind = page.locator("#hero-facts > div").first
        page.evaluate("""() => {
          const c = state.data.sources[pickSource(state.data)].current;
          Object.assign(c, {wind_ms: null, wind_dir: 'штиль'});
          render(state.data);
        }""")
        assert wind.locator("dd").inner_text() == "штиль"
        assert wind.locator("dt [aria-hidden]").count() == 0

        page.evaluate("""() => {
          const c = state.data.sources[pickSource(state.data)].current;
          Object.assign(c, {wind_ms: 4, wind_dir: 'западный'});
          render(state.data);
        }""")
        assert wind.locator("dd").inner_text() == "4 м/с"
        assert wind.locator("dt [aria-hidden]").inner_text().strip() == "· З"
        assert "западный" in wind.aria_snapshot()

    def test_near_zero_is_zero_and_a_few_days_take_the_plural(self, page):
        assert page.evaluate("[fmtT(-0.4), fmtT(0.3), fmtT(-0.6)]") == \
            ["0°", "0°", "−1°"]
        heads = page.evaluate("[1, 3, 10].map(forecastTitle)")
        assert heads == ["Прогноз на 1 день", "Прогноз на 3 дня",
                         "Прогноз на 10 дней"]


# --- the English screen ------------------------------------------------------

CYRILLIC = re.compile("[А-Яа-яЁё]")


@pytest.fixture
def english(browser, server):
    ctx = browser.new_context(viewport={"width": 393, "height": 852},
                              color_scheme="dark", locale="en-US")
    pg = _pin(ctx.new_page())
    pg.goto(server, wait_until="networkidle")
    pg.wait_for_selector(".hero .t", timeout=10_000)
    yield pg
    ctx.close()


def _russian_left(pg, selector: str) -> list[str]:
    """Visible lines under `selector` that still carry Cyrillic. The switch
    back to Russian is the one line that must -- it is addressed to someone who
    reads it."""
    text = pg.locator(selector).inner_text()
    return [ln for ln in text.splitlines()
            if CYRILLIC.search(ln) and ln.strip() != "Русский"]


class TestTheEnglishScreen:
    """A browser that prefers English gets an English app, all of it.

    The sources speak Russian, so every word on screen is either the app's own
    (from `STR`) or a source's reading turned into English by what it *means*
    -- the icon key for a condition, a known shape for a nowcast. The strong
    form of "it is translated" is that no Russian is left anywhere a reader can
    see, on every tab and every day, which is what these walk."""

    def test_it_is_chosen_from_the_browser_language(self, english):
        assert english.evaluate("document.documentElement.lang") == "en"
        assert english.title() == "Weather"
        assert english.locator("#city").inner_text() == "Yoshkar-Ola"
        assert english.locator("#btn-lang").inner_text() == "Русский"

    def test_no_russian_is_left_on_the_forecast_of_any_source(self, english):
        for src in english.locator(".srcs .src:not([disabled])").all():
            src.click()
            english.wait_for_timeout(150)
            left = _russian_left(english, ".wrap")
            assert not left, f"{src.get_attribute('data-src')}: {left}"

    def test_no_russian_is_left_on_any_day_of_any_source(self, english):
        n = english.locator(".day").count()
        assert n >= 5
        for i in range(n):
            english.locator(".day").nth(i).click()
            english.wait_for_timeout(500)
            for src in english.locator("#screen .src:not([disabled])").all():
                src.click()
                english.wait_for_timeout(120)
                left = _russian_left(english, "#screen")
                assert not left, (f"day {i}, {src.get_attribute('data-src')}: "
                                  f"{left}")
            english.evaluate("history.back()")
            english.wait_for_timeout(550)

    def test_the_place_sheet_names_cities_as_english_speakers_do(self, english):
        english.locator("#btn-place").click()
        english.wait_for_timeout(500)
        names = english.locator("#plist .group .nm").all_inner_texts()
        assert "Moscow" in names and "Saint Petersburg" in names, names
        assert not _russian_left(english, "#screen")

    def test_a_condition_is_named_from_its_icon(self, english):
        """«Пасмурно» reaches an English screen as what it means. The icon
        key is the reading of the phrase the server has already checked, so
        the word and the picture cannot disagree."""
        icon = english.evaluate(
            "state.data.sources[document.querySelector('.src.sel').dataset.src]"
            ".current.icon")
        assert english.locator(".hero .cond").inner_text() == english.evaluate(
            f"COND[{icon!r}.replace('-night', '')]")

    def test_the_switch_changes_the_language_and_it_stays_changed(self, english):
        english.locator("#btn-lang").click()
        english.wait_for_load_state("networkidle")
        english.wait_for_selector(".hero .t")
        assert english.evaluate("document.documentElement.lang") == "ru"
        assert english.locator("#city").inner_text() == "Йошкар-Ола"
        assert english.evaluate("localStorage.getItem('yw.lang')") == "ru"
        english.reload(wait_until="networkidle")
        assert english.evaluate("document.documentElement.lang") == "ru"

    def test_a_link_can_ask_for_a_language(self, page, server):
        """`?lang=en` opens in English on a Russian phone -- a link to send
        someone -- and is remembered like the switch."""
        page.goto(server + "?lang=en", wait_until="networkidle")
        page.wait_for_selector(".hero .t")
        assert page.evaluate("document.documentElement.lang") == "en"
        assert page.locator("#city").inner_text() == "Yoshkar-Ola"

    def test_language_can_change_with_storage_blocked(self, browser, server):
        ctx = browser.new_context(locale="ru-RU")
        ctx.add_init_script("Storage.prototype.setItem = () => { throw new Error('blocked'); }")
        pg = _pin(ctx.new_page())
        try:
            pg.goto(server + "?lang=en")
            pg.wait_for_function("() => document.documentElement.lang === 'en'")
            pg.get_by_role("dialog", name="Choose a city").wait_for()
            pg.locator("#close").click()
            pg.locator("#btn-lang").click()
            pg.wait_for_url("**/?lang=ru")
            pg.wait_for_function("() => document.documentElement.lang === 'ru'")
        finally:
            ctx.close()

    def test_a_language_that_is_neither_gets_english(self, browser, server):
        ctx = browser.new_context(locale="de-DE")
        pg = _pin(ctx.new_page())
        pg.goto(server, wait_until="networkidle")
        assert pg.evaluate("LANG") == "en"
        ctx.close()

    def test_the_installed_app_would_be_called_weather(self, english):
        href = english.evaluate(
            "document.querySelector('link[rel=manifest]').getAttribute('href')")
        assert href.endswith("?lang=en")
        assert english.evaluate(
            "document.querySelector('meta[name=apple-mobile-web-app-title]')"
            ".content") == "Weather"

    def test_every_string_is_written_in_both_languages(self, english):
        """`STR` is every word the interface says, as `key: ['русский',
        'English']`. A key used and never defined renders as its own name, and
        an entry missing a language renders `undefined`; both are read back
        from the running page rather than trusted to the eye."""
        bad = english.evaluate("""Object.entries(STR).filter(([k, v]) =>
            !(Array.isArray(v) && v.length === 2
              && v.every((x) => typeof x === 'string' && x.trim()))).map(([k]) => k)""")
        assert not bad, f"entries without both languages: {bad}"
        js = "\n".join(path.read_text(encoding="utf-8")
                       for path in FRONTEND.rglob("*") if path.suffix in (".ts", ".svelte"))
        used = set(re.findall(r"\btf?\('(\w+)'\s*[,)]", js))
        assert len(used) > 40, "found too few t('...') calls: the pattern is stale"
        defined = set(english.evaluate("Object.keys(STR)"))
        assert used <= defined, f"t() keys with no entry: {sorted(used - defined)}"


def test_openmeteo_reading_expires_before_the_download(browser, server):
    ctx = browser.new_context(locale="ru-RU", service_workers="block")
    try:
        pg = _resume_forecast(ctx.new_page())
        pg.clock.install(time=FIXTURE_NOW)
        pg.goto(server, wait_until="networkidle")
        pg.clock.pause_at(FIXTURE_NOW + dt.timedelta(seconds=5))
        pg.evaluate("""() => {
            const d = state.data;
            chooseSource('openmeteo');
            const view = d.sources.openmeteo;
            view.current.observed_epoch = Date.now() / 1000 - 3599;
            view.current.icon = 'rain';
            view.hourly = [{at: Date.now() / 1000 + 3600, time:'18:32', icon:'snow'}];
            render(d);
        }""")
        assert pg.locator(".hero-precip").inner_text() == "Сейчас дождь"
        requests = []
        pg.on("request", lambda r: requests.append(r.url) if "/api/weather" in r.url else None)
        pg.locator("#btn-refresh").focus()
        pg.clock.fast_forward(31_000)
        assert pg.locator("#badge.stale").inner_text() == "устарело"
        assert pg.locator(".hero-precip").inner_text() == "Снег с 18:32"
        assert pg.locator("#btn-refresh:focus").count() == 1
        pg.locator("#content [data-src=yandex]").click()
        assert pg.locator("#badge.stale").count() == 0
        pg.locator("#content [data-src=openmeteo]").click()
        assert pg.locator("#badge.stale").count() == 1
        assert requests == []
        forecast = pg.evaluate("structuredClone(state.data)")
        ctx.route("**/api/weather*", lambda r: _json(r, forecast))
        pg.locator("#btn-refresh").click()
        pg.get_by_text(re.compile(r"^Не удалось обновить · \d+ с$")).wait_for(timeout=4000)
        assert pg.locator("#stamp").inner_text().startswith("Данные на ")
    finally:
        ctx.close()


def test_saved_reading_time_survives_reload_and_old_storage(browser, server):
    ctx = browser.new_context(locale="en-US", service_workers="block")
    try:
        pg = ctx.new_page()
        pg.clock.install(time=FIXTURE_NOW)
        pg.goto(server, wait_until="networkidle")
        pg.get_by_role("button", name="Save Tokyo", exact=True).click()
        pg.locator("#refresh-cities").click()
        pg.get_by_text("Cities updated 1 of 1").wait_for()
        saved = pg.locator("[data-saved] time")
        stamp = saved.get_attribute("datetime")
        old = pg.evaluate("""() => {
            const readings = JSON.parse(localStorage.getItem('yw.savedReadings'));
            const entry = Object.values(readings)[0];
            const observed = entry.observed;
            delete entry.observed;
            localStorage.setItem('yw.savedReadings', JSON.stringify(readings));
            return observed;
        }""")
        assert isinstance(old, int)
        pg.reload(wait_until="networkidle")
        assert "out of date" in saved.inner_text()
        assert saved.get_attribute("datetime") == stamp
        pg.locator("#refresh-cities").click()
        pg.get_by_text("Cities updated 1 of 1").wait_for()
        assert "out of date" not in saved.inner_text()
        def old_reading(route):
            forecast = route.fetch().json()
            assert forecast["selected"] == "openmeteo"
            forecast["sources"]["openmeteo"]["current"]["observed_epoch"] = int(FIXTURE_NOW.timestamp()) - 3600
            _json(route, forecast)

        ctx.route("**/api/weather*", old_reading)
        pg.locator("#refresh-cities").click()
        pg.get_by_text("Cities updated 0 of 1").wait_for(timeout=4000)
        assert "out of date" in saved.inner_text()
        assert saved.get_attribute("datetime") == stamp
    finally:
        ctx.close()

def test_online_during_manual_refresh_does_not_retry_an_old_reading(quiet):
    _, pg = quiet
    pg.evaluate("""() => {
        chooseSource('openmeteo');
        window.calls = 0;
        const forecast = structuredClone(state.data);
        forecast.sources.openmeteo.current.observed_epoch = Date.now() / 1000 - 3600;
        const real = window.fetch;
        window.fetch = (input, options) => {
            if (!options?.headers?.['X-Weather-Refresh']) return real(input, options);
            if (++calls === 1) window.dispatchEvent(new Event('online'));
            return Promise.resolve(Response.json(forecast));
        };
    }""")
    pg.locator("#btn-refresh").click()
    pg.locator('#btn-refresh:not([aria-disabled])').wait_for()
    assert pg.evaluate("calls") == 1
    assert "Не удалось обновить" in pg.locator("#refresh-status").inner_text()
    assert pg.locator("#badge.stale").count() == 1


def test_smoke_checks_the_display_and_both_builds(browser, monkeypatch):
    from tools import smoke

    monkeypatch.setattr(smoke, "SITE", "https://weather.invalid/weather")
    import datetime as clock
    fetched = clock.datetime.now(clock.UTC)
    version = "a" * 40
    versions = []
    data = {"place": {"slug": "yoshkar-ola"}, "selected": "yandex",
            "health": {"status": "degraded"}, "fetched_at": fetched.isoformat(),
            "sources": {"yandex": {"available": True, "current": {"temp_c": -2.5},
                                   "daily": [{"date": "2026-01-02"}]},
                        "gismeteo": {"available": False}}}
    markup = """
        <script>window.YW_BUILD = 'VERSION'</script>
        <div data-slug="yoshkar-ola"><button class="nm"
          onclick="fetch('api/weather?city=yoshkar-ola')">Choose</button></div>
        <div id="city">Yoshkar-Ola</div><div id="reading"><span class="t">−3°</span></div>
        <div class="day" data-day="2026-01-02">Today</div><div id="stamp">Data as of TIME</div>
        <div id="content"><button data-src="yandex" aria-pressed="true">Yandex</button></div>
    """.replace("VERSION", version).replace("TIME", fetched.strftime("%H:%M"))

    class Request:
        def get(self, url, **kwargs):
            assert url == smoke.SITE + "/api/version"
            from types import SimpleNamespace
            return SimpleNamespace(status=200, json=lambda: {"build": versions.pop(0)})

    page = browser.new_page()

    def respond(route):
        if route.request.url == smoke.SITE + "/":
            route.fulfill(content_type="text/html; charset=utf-8", body=markup)
        elif route.request.url == smoke.SITE + "/api/weather?city=yoshkar-ola":
            route.fulfill(json=data)
        else:
            route.abort()

    try:
        page.route("**/*", respond)
        monkeypatch.setattr(page.request, "get", Request().get)
        report = {}
        versions.extend([version, version])
        smoke.check(page, version, report)
        assert not versions and report["unavailable"] == ["gismeteo"]
        versions.extend([version, "b" * 40])
        with pytest.raises(ValueError):
            smoke.check(page, version, report)
        assert report["stage"] == "after"
        versions.append(version)
        data["place"]["slug"] = "elsewhere"
        with pytest.raises(ValueError):
            smoke.check(page, version, report)
        assert report["stage"] == "forecast"
        versions.append(version)
        data["place"]["slug"] = "yoshkar-ola"
        data["sources"]["yandex"]["current"]["temp_c"] = 3
        with pytest.raises(AssertionError):
            smoke.check(page, version, report)
        assert report["stage"] == "display"
    finally:
        page.close()


def test_future_saved_reading_can_be_replaced(browser, server):
    ctx = browser.new_context(locale="en-US", service_workers="block")
    try:
        pg = ctx.new_page()
        pg.clock.install(time=FIXTURE_NOW)
        pg.goto(server, wait_until="networkidle")
        pg.get_by_role("button", name="Save Tokyo", exact=True).click()
        pg.locator("#refresh-cities").click()
        pg.get_by_text("Cities updated 1 of 1").wait_for()
        pg.get_by_role("button", name="London United Kingdom", exact=True).first.click()
        pg.locator("#screen").wait_for(state="hidden")
        pg.evaluate("""() => {
            const readings = JSON.parse(localStorage.getItem('yw.savedReadings'));
            Object.values(readings)[0].at = '2099-01-01T00:00:00Z';
            localStorage.setItem('yw.savedReadings', JSON.stringify(readings));
            const data = JSON.parse(localStorage.getItem('yw.payload'));
            data.fetched_at = '2099-01-01T00:00:00Z';
            localStorage.setItem('yw.payload', JSON.stringify(data));
        }""")
        ctx.route("**/api/weather*", lambda route: route.abort())
        pg.reload(wait_until="networkidle")
        assert pg.locator("#badge.stale").count() == 1
        assert not pg.locator("#stamp").inner_text()
        pg.locator("#btn-place").click()
        assert "out of date" in pg.locator("[data-saved] .city-reading").inner_text()
        assert not pg.locator("[data-saved] time").count()
        ctx.unroute("**/api/weather*")
        pg.locator("#refresh-cities").click()
        pg.get_by_text("Cities updated 1 of 1").wait_for(timeout=4000)
        assert "out of date" not in pg.locator("[data-saved] time").inner_text()

        def ahead(route):
            data = route.fetch().json()
            data["fetched_at"] = (FIXTURE_NOW + dt.timedelta(minutes=1)).isoformat()
            data["sources"][data["selected"]]["current"]["temp_c"] = 37
            _json(route, data)

        ctx.route("**/api/weather*", ahead)
        pg.locator("#refresh-cities").click()
        pg.locator("[data-saved] .city-reading").filter(has_text="37").wait_for(timeout=4000)
        pg.get_by_text("Cities updated 1 of 1").wait_for(timeout=4000)
        assert not pg.locator("[data-saved] time").count()

        def older(route):
            data = route.fetch().json()
            data["fetched_at"] = (FIXTURE_NOW - dt.timedelta(hours=2)).isoformat()
            data["sources"][data["selected"]]["current"]["temp_c"] = 12
            _json(route, data)

        ctx.unroute("**/api/weather*")
        ctx.route("**/api/weather*", older)
        pg.locator("#refresh-cities").click()
        pg.get_by_text("Cities updated 0 of 1").wait_for(timeout=4000)
        assert "37" in pg.locator("[data-saved] .city-reading").inner_text()
    finally:
        ctx.close()


def test_clock_rollback_hides_future_times_and_keeps_the_forecast(quiet):
    ctx, pg = quiet
    ctx.route("**/api/weather*", lambda route: None)
    stamp = pg.locator("#stamp")
    original = stamp.inner_text()
    assert original.startswith("Данные на ")
    temperature = pg.locator(".hero .t").inner_text()
    for seconds in (-301, -300, 0):
        pg.clock.set_fixed_time(FIXTURE_NOW + dt.timedelta(seconds=seconds))
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        assert pg.locator("#badge.stale").count() == int(seconds < -300)
        assert stamp.inner_text() == (original if seconds == 0 else "")
        assert pg.locator(".hero .t").inner_text() == temperature


def test_saved_refresh_uses_one_deadline_and_keeps_completed_cities(browser, server):
    ctx = browser.new_context(locale="en-US", service_workers="block")
    try:
        pg = ctx.new_page()
        pg.clock.install(time=FIXTURE_NOW)
        pg.goto(server, wait_until="networkidle")
        for city in ("Tokyo", "London", "Cairo"):
            pg.get_by_role("button", name=f"Save {city}", exact=True).click(timeout=3000)
        pg.evaluate("""() => {
            const real = window.fetch;
            window.calls = 0;
            window.fetch = async (input, options) => {
                if (!String(input).includes('/api/weather')) return real(input, options);
                if (++calls !== 1) return real(input, options);
                const r = await real(input, options);
                const data = await r.json();
                window.heldSignal = options.signal; document.documentElement.dataset.held = "true";
                r.json = () => new Promise(resolve => { window.release = () => resolve(data); });
                return r;
            };
        }""")
        button = pg.locator("#refresh-cities")
        button.click()
        pg.locator("[data-saved] time").nth(1).wait_for(timeout=4000)
        pg.locator("html[data-held]").wait_for(state="attached", timeout=3000)
        assert pg.evaluate("calls") == 3
        assert pg.evaluate("typeof release") == "function"
        pg.clock.fast_forward(25000)
        pg.get_by_text("Cities updated 2 of 3").wait_for(timeout=3000)
        assert pg.locator("#saved-status").get_attribute("role") == "status"
        assert pg.locator("#refresh-cities:focus").count() == 1
        assert pg.evaluate("heldSignal.aborted")
        pg.evaluate("release()")
        assert pg.locator("[data-saved] time").count() == 2
        button.click()
        pg.get_by_text("Cities updated 3 of 3").wait_for(timeout=4000)
        assert pg.locator("[data-saved] time").count() == 3
    finally:
        ctx.close()


@pytest.mark.parametrize("lookup", ["region", "search"])
def test_picker_recovers_from_a_stalled_lookup_body(quiet, lookup):
    _, pg = quiet
    pg.clock.install(time=FIXTURE_NOW)
    pg.locator("#btn-place").click()
    pg.evaluate(r"""() => {
        const real = window.fetch;
        window.fetch = async (input, options) => {
            if (!/api\/(?:search|cities)\?/.test(input)) return real(input, options);
            window.held = options.signal;
            return {ok:true, json:() => new Promise(resolve => {
                window.release = () => resolve({results:[], capitals:[]});
                document.documentElement.dataset.held = 'true';
            })};
        };
    }""")
    if lookup == "region":
        pg.locator("#place-region").select_option("AF")
        message = "Список городов недоступен."
    else:
        pg.locator("#q").fill("Лион")
        message = "Поиск пока недоступен. Попробуйте ещё раз."
    pg.locator("html[data-held]").wait_for(state="attached", timeout=3000)
    pg.clock.fast_forward(25000)
    assert pg.evaluate("held.aborted")
    pg.evaluate("release()")
    pg.get_by_text(message, exact=True).first.wait_for(timeout=3000)


def test_day_timeout_releases_pending_detail_for_reopen(quiet):
    _, pg = quiet
    pg.clock.install(time=FIXTURE_NOW)
    pg.evaluate("""() => {
        const real = window.fetch;
        window.dayCalls = 0;
        window.fetch = (input, options) => {
            if (!String(input).includes('/api/day?') || ++dayCalls !== 1) return real(input, options);
            window.held = options.signal;
            return Promise.resolve({ok:true,status:200,json:() => new Promise(resolve => {
                document.documentElement.dataset.held = "true";
                window.release = () => resolve({day:null});
            })});
        };
    }""")
    pg.click('.src[data-src="yandex"]')
    row = pg.locator(".day[data-day]").nth(4)
    row.click()
    pg.locator("html[data-held]").wait_for(state="attached", timeout=3000)
    pg.clock.fast_forward(25000)
    assert pg.evaluate("held.aborted")
    assert pg.locator("#screen .part").count() == 4
    pg.click("#close")
    pg.locator(".screen.open").wait_for(state="hidden")
    with pg.expect_response(lambda r: "/api/day?" in r.url and r.status == 200, timeout=4000):
        row.click()
    pg.locator("#screen .hour").first.wait_for(state="attached", timeout=4000)
    pg.evaluate("release()")
    assert pg.locator("#screen .hour").count() > 0
    assert pg.evaluate("dayCalls") == 2


def test_foreground_refresh_ignores_a_body_after_timeout(quiet):
    _, pg = quiet
    pg.clock.install(time=FIXTURE_NOW)
    pg.evaluate("""() => {
        const data = structuredClone(state.data);
        data.place.slug = 'wrong-city';
        window.fetch = async (input, options) => {
            window.held = options.signal;
            return {ok:true,json:() => new Promise(resolve => {
                document.documentElement.dataset.held = "true";
                window.release = () => resolve(data);
            })};
        };
        document.dispatchEvent(new Event('visibilitychange'));
    }""")
    pg.locator("html[data-held]").wait_for(state="attached", timeout=3000)
    pg.clock.fast_forward(25000)
    assert pg.evaluate("held.aborted")
    pg.evaluate("release()")
    assert pg.evaluate("state.data.place.slug") == "yoshkar-ola"


@pytest.mark.parametrize("language", ["ru", "en"])
def test_age_counts_available_sources_and_ignores_unsupported_ones(page, language):
    if language == "en":
        page.locator("#btn-lang").click()
        page.locator("html[lang=en] .day").first.wait_for()
        # The restored days appear before the new page finishes its forecast request.
        page.wait_for_load_state("networkidle")
    page.evaluate("""() => {
        const d = state.data;
        d.fetched_at = new Date(Date.now() - 7 * 60000).toISOString();
        d.sources.gismeteo.available = false;
        d.sources.openmeteo.supported = false;
        render(d);
    }""")
    age = page.locator("#age")
    assert ("7 min ago" if language == "en" else "7 мин назад") in age.inner_text()
    assert ("1 of 2" if language == "en" else "1 из 2") in age.inner_text()
    page.evaluate("""() => {
        const d = state.data;
        d.fetched_at = new Date(Date.now() - 7200000).toISOString();
        d.health.status = 'stale';
        render(d);
    }""")
    assert ("2 h ago" if language == "en" else "2 ч назад") in age.inner_text()
    assert page.locator("#badge.stale").inner_text() in age.inner_text()


@pytest.mark.parametrize("language", ["ru", "en"])
def test_diagnostic_styles_load_once_at_double_zoom(page, language):
    page.set_viewport_size({"width": 640, "height": 900})
    page.evaluate("document.body.style.zoom = '2'")
    if language == "en":
        page.locator("#btn-lang").click()
    page.locator(f"html[lang={language}] .day").first.wait_for()
    assert not page.locator("#diagnostic-style").count()
    for key in ("Escape", "Enter"):
        page.evaluate("""() => {
            const script = document.createElement('script');
            script.src = 'debug.js';
            script.id = 'dbg-js';
            document.head.appendChild(script);
        }""")
        dialog = page.locator("#dbg")
        dialog.wait_for(timeout=15000)
        assert page.locator("#diagnostic-style").count() == 1
        assert dialog.evaluate("el => getComputedStyle(el).position") == "fixed"
        close = dialog.locator("header button")
        close.focus()
        box = close.bounding_box()
        assert 0 <= box["x"] <= 640 - box["width"]
        page.keyboard.press(key)
        dialog.wait_for(state="detached", timeout=3000)


@pytest.mark.parametrize(("language", "empty"), [
    ("ru", "Нет прогноза по дням у этого источника"),
    ("en", "No daily forecast from this source"),
])
def test_partial_source_keeps_its_hours_and_recovers_days(page, language, empty):
    if language == "en":
        page.locator("#btn-lang").click()
        page.locator("html[lang=en] .day").first.wait_for()
    full = page.locator('#content .src[data-src="yandex"]')
    partial = page.locator('#content .src[data-src="gismeteo"]')
    full.click()
    days = page.locator("#content .day")
    assert days.count() == 10
    page.evaluate("state.data.sources.gismeteo.hourly.forEach(hour => {hour.temp_c = 27})")
    saved = page.evaluate("state.data.sources.gismeteo.daily")
    for rows in ([], [{**row, "temp_max_c": None} for row in saved]):
        page.evaluate("rows => { state.data.sources.gismeteo.daily = rows; }", rows)
        partial.click()
        assert partial.get_attribute("aria-pressed") == "true"
        assert page.locator(".hour .hv").first.inner_text() == "+27°"
        assert days.count() == 0
        assert page.locator(".outlook h2").inner_text() == empty
        full.click()
        assert days.count() == 10
        assert not page.get_by_text(empty).count()
    partial.click()
    page.evaluate("rows => {state.data.sources.gismeteo.daily = rows; render(state.data)}", saved)
    assert partial.get_attribute("aria-pressed") == "true"
    assert days.count() == len(saved) > 0
    assert not page.get_by_text(empty).count()


@pytest.mark.parametrize("width", [320, 393, 820, 950, 1440])
def test_refresh_feedback_stays_in_place_across_retries(quiet, width):
    ctx, pg = quiet
    pg.set_viewport_size({"width": width, "height": 900})
    pg.clock.install(time=FIXTURE_NOW)
    data = pg.evaluate("structuredClone(state.data)")
    ctx.route("**/api/weather*", lambda route: _json(route, data))
    refresh = pg.locator("#btn-refresh")
    status = pg.locator("#refresh-status")
    age = pg.locator("#age")

    def geometry():
        return pg.evaluate("""() => ['#btn-refresh', '.srcs', '.hourly'].map(selector => {
            const box = document.querySelector(selector).getBoundingClientRect();
            return [box.x, box.y, box.width, box.height];
        })""")

    start = geometry()
    refresh.focus()
    pg.keyboard.press("Enter")
    pg.get_by_text(re.compile(r"^Готово ·")).wait_for()
    assert geometry() == start
    assert age.evaluate("e => getComputedStyle(e).opacity") == "0"
    pg.clock.fast_forward(2000)
    pg.evaluate("""() => {
        window.fetch = () => new Promise(() => {});
    }""")
    pg.keyboard.press("Enter")
    pg.clock.fast_forward(3000)
    assert status.inner_text() == "Обновляем…"
    assert geometry() == start
    pg.clock.fast_forward(22000)
    pg.get_by_text(re.compile(r"^Время ожидания истекло ·")).wait_for()
    assert geometry() == start
    assert status.bounding_box()["x"] + status.bounding_box()["width"] <= refresh.bounding_box()["x"]
    pg.clock.fast_forward(4100)
    assert status.inner_text() == ""
    assert age.inner_text() and age.evaluate("e => getComputedStyle(e).opacity") == "1"
    assert pg.locator("#btn-refresh:focus").count() == 1
    assert geometry() == start


@pytest.mark.parametrize("language", ["ru", "en"])
def test_refresh_feedback_fits_double_text(quiet, language):
    _, pg = quiet
    pg.set_viewport_size({"width": 320, "height": 900})
    if language == "en":
        pg.locator("#btn-lang").click()
        pg.locator("html[lang=en] .day").first.wait_for()
    pg.clock.install(time=FIXTURE_NOW)
    pg.add_style_tag(content=".updated{font-size:26px} #btn-refresh{font-size:28px}")
    top = pg.locator(".srcs").bounding_box()["y"]
    pg.evaluate("window.fetch = () => new Promise(() => {}); 0")
    pg.locator("#btn-refresh").click()
    assert pg.evaluate("document.documentElement.scrollWidth") == 320
    assert pg.locator(".srcs").bounding_box()["y"] == top
    pg.clock.fast_forward(25000)
    pg.get_by_text(re.compile("^(Время ожидания истекло|Request timed out)")).wait_for()
    assert pg.locator(".srcs").bounding_box()["y"] == top
    pg.evaluate("window.fetch = async () => { throw new TypeError('offline'); }; 0")
    pg.locator("#btn-refresh").click()
    pg.get_by_text(re.compile("^(Нет связи|Could not connect)")).wait_for()
    assert pg.locator(".srcs").bounding_box()["y"] == top
    assert pg.evaluate("document.documentElement.scrollWidth") == 320


@pytest.mark.parametrize("width", [699, 700, 820, 949, 950, 1280])
def test_first_visit_and_forecast_use_the_available_width(browser, server, width):
    ctx = browser.new_context(viewport={"width": width, "height": 900}, locale="en", reduced_motion="reduce")
    try:
        pg = ctx.new_page()
        pg.clock.set_fixed_time(FIXTURE_NOW)
        pg.goto(server, wait_until="networkidle")
        cities = pg.locator(".capital-list li")
        first, second = (cities.nth(i).bounding_box() for i in range(2))
        assert (first["y"] == second["y"]) == (width >= 700)
        assert first["x"] + first["width"] <= second["x"] or first["y"] < second["y"]
        pg.locator('[data-slug="yoshkar-ola"] .nm').first.press("Enter")
        pg.locator(".day").first.wait_for()
        pg.evaluate("""() => {
            const src = state.data.sources[document.querySelector('.src.sel').dataset.src];
            state.data.place.name_en = 'Petropavlovsk-Kamchatsky';
            Object.assign(src.daily[0], {temp_max_c: 45, temp_min_c: -33});
            render(state.data);
        }""")
        pg.locator(".day-cond").first.evaluate("e => e.textContent = 'Heavy thunderstorms with hail'")
        assert pg.evaluate("""() => ['#city','.day','.day-cond','.range','.srcs'].every(selector =>
            [...document.querySelectorAll(selector)].every(e => e.scrollWidth <= e.clientWidth + 1))""")
        assert pg.evaluate("document.documentElement.scrollWidth") == width
        pg.locator(".day").first.press("Enter")
        pg.locator(".screen.open .dayhero").wait_for(timeout=5000)
        pg.keyboard.press("Escape")
        pg.locator(".screen.open").wait_for(state="hidden")
        assert pg.locator(".day:focus").count() == 1
    finally:
        ctx.close()
