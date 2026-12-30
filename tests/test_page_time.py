"""Freshness at acquisition, independent of cache age."""

import datetime as dt
from types import SimpleNamespace

import pytest
from lxml import html

from app import extract, service
from app.sources import gismeteo
from tests.test_extract import FIXTURES, HTML, _page_clock

NOW = _page_clock(HTML)
EPOCH = int(NOW.timestamp())


@pytest.mark.parametrize(("age", "status"), [
    (-301, "shifted"), (-300, "ok"), (5399, "ok"), (5400, "shifted"), (None, "unknown"),
])
def test_observation(age, status):
    stamp = EPOCH - age if age is not None else None
    page = SimpleNamespace(generated_at=None, current=SimpleNamespace(observed_epoch=stamp))
    assert service._page_time("gismeteo", page, NOW) == status


@pytest.mark.parametrize(("generation", "hour", "status"), [
    (-301, -3901, "shifted"), (-300, -3900, "ok"), (3599, 7199, "ok"),
    (3600, 7200, "shifted"), (3600, 7199, "unknown"), (3599, 7200, "unknown"),
    (-301, 7200, "unknown"), (3600, -3901, "unknown"),
    (None, 7200, "unknown"), (-301, None, "unknown"), (None, None, "unknown"),
])
def test_two_page_clocks(generation, hour, status):
    page = SimpleNamespace(generated_at=EPOCH - generation if generation is not None else None,
                           first_hour=EPOCH - hour if hour is not None else None)
    assert service._page_time("yandex", page, NOW) == status


def test_bad_first_hour_and_ambiguous_generation():
    doc = html.fromstring('<div class="AppHourlyItem_container"><time datetime="bad"/></div>'
                          '<div class="AppHourlyItem_container">'
                          '<time datetime="2026-01-02T10:00:00Z"/></div>')
    step = '"nowcastStep":{"time":10,"genTime":9}'
    assert extract._page_times(doc, step) == (9, None)
    assert extract._page_times(doc, step + "," + step) == (None, None)


def test_uncertain_page_loses_nowcast_before_rejection():
    page = extract.parse(HTML, today=NOW.date())

    def view(now):
        return service._view_from_scrape("yandex", (page, None), None, now, "Europe/Moscow")

    assert view(NOW).available
    assert view(NOW).nowcast == page.nowcast
    assert page.nowcast
    assert page.first_hour
    page.generated_at = None
    uncertain = view(NOW)
    assert uncertain.available and uncertain.nowcast is None
    assert "Не удалось проверить время данных" in uncertain.warnings
    page.generated_at = EPOCH
    old = view(NOW + dt.timedelta(hours=3))
    assert not old.available and old.reason == "неверное время"


def test_page_clock_cannot_confirm_a_reading_without_a_matching_column():
    raw = (FIXTURES / "mf-current.html").read_text(encoding="utf-8")
    page = gismeteo.parse(raw.replace("widget-row-datetime-time", "unmatched"))
    assert page.current and page.current.observed_epoch is None
    clock = dt.datetime.fromtimestamp(page.generated_at, dt.UTC)
    assert service._page_time("gismeteo", page, clock) == "unknown"
    assert service._page_time("gismeteo", page, clock + dt.timedelta(minutes=90)) == "shifted"


def test_coordinate_page_clocks():
    raw = (FIXTURES / "latlon.html").read_text(encoding="utf-8")
    now = _page_clock(raw)
    page = extract.parse(raw, today=now.date())
    assert service._page_time("yandex", page, now) == "ok"
