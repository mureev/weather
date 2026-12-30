"""A failed version or health check must produce a safe failure report."""

import json

import pytest

from tools import smoke


def test_safe_failure(monkeypatch, capsys):
    def fail(expected, report):
        raise ValueError("private response")

    monkeypatch.setattr(smoke, "run", fail)
    monkeypatch.setenv("EXPECTED_SHA", "a" * 40)
    assert smoke.main() == 1
    output = capsys.readouterr().out
    assert "private" not in output
    assert json.loads(output)["result"] == "fail"


@pytest.mark.parametrize("value", ["", "abc", "x" * 40])
def test_bad_version_never_opens_browser(value, monkeypatch, capsys):
    monkeypatch.setattr(smoke, "run", lambda *_: pytest.fail("unexpected launch"))
    monkeypatch.setenv("EXPECTED_SHA", value)
    assert smoke.main() == 1
    assert json.loads(capsys.readouterr().out)["stage"] == "input"


@pytest.mark.parametrize("status", ["stale", "down"])
def test_failed_health(status):
    with pytest.raises(ValueError):
        smoke.reading({"health": {"status": status}}, {})


@pytest.mark.parametrize("old", ["download", "reading"])
def test_old_data_with_ok_status(old):
    import datetime as dt

    now = dt.datetime.now(dt.UTC)
    earlier = now - dt.timedelta(hours=1)
    data = {"place": {"slug": smoke.CITY}, "selected": "openmeteo",
            "health": {"status": "ok"}, "fetched_at": now.isoformat(),
            "sources": {"openmeteo": {"available": True, "daily": [{"date": "2026-01-02"}],
                                      "current": {"temp_c": 0, "observed_epoch": now.timestamp()}}}}
    assert smoke.reading(data, {})[1] == "0°"
    if old == "download":
        data["fetched_at"] = earlier.isoformat()
    else:
        data["sources"]["openmeteo"]["current"]["observed_epoch"] = earlier.timestamp()
    with pytest.raises(ValueError):
        smoke.reading(data, {})


def test_wait_for_promotion(monkeypatch):
    from types import SimpleNamespace

    replies = iter([(502, None), (200, "previous"), (200, "new")])
    delays = []

    def get(url, **options):
        assert url == smoke.SITE + "/api/version" and options["max_redirects"] == 0
        status, sha = next(replies)
        return SimpleNamespace(status=status, json=lambda: {"build": sha})

    monkeypatch.setattr(smoke.time, "sleep", delays.append)
    smoke.wait_for_build(SimpleNamespace(get=get), "new", {})
    assert delays == [10, 10]


def test_rollout_stops_after_five_minutes(monkeypatch):
    from types import SimpleNamespace

    now = [0]

    def sleep(seconds):
        now[0] += seconds

    monkeypatch.setattr(smoke.time, "sleep", sleep)
    monkeypatch.setattr(smoke.time, "monotonic", lambda: now[0])
    request = SimpleNamespace(get=lambda *args, **kwargs: SimpleNamespace(status=503))
    with pytest.raises(TimeoutError):
        smoke.wait_for_build(request, "missing", {})
    assert now == [300]
