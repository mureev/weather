"""Verify what actually reaches Uvicorn's handlers on a loopback socket."""

import logging
import os
import subprocess
import sys

import pytest

from app import logs


@pytest.mark.parametrize("args", [(), ("private",), ("ip", "GET", "path", "1.1", "private")])
def test_unknown_access_format_is_dropped(args):
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 1, "private", args, None)
    assert not logs._access(record)


@pytest.mark.parametrize("level", ["INFO", "DEBUG"])
def test_server_logs_exclude_location_and_credentials(level):
    result = subprocess.run([sys.executable, "-c", """
import asyncio
import logging
import os
import socket
import httpx2
import uvicorn

async def run():
    config = uvicorn.Config("app.main:app", log_level=os.environ["LOG_LEVEL"].lower(), use_colors=False, lifespan="off")
    config.load()
    from app.main import app
    from app import service

    @app.get("/private-path")
    def fail():
        raise ValueError("private-exception")

    for name in ("httpx2", "httpcore2.connection", "hpack.hpack", "h2"):
        logging.getLogger(name).warning("private-transport")
    def broken():
        raise RuntimeError("private-assembly")
    service._safely("yandex", broken)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("server stopped")
                await asyncio.sleep(.01)
            base = "http://127.0.0.1:" + str(sock.getsockname()[1])
            async with httpx2.AsyncClient(base_url=base, trust_env=False) as client:
                headers = {"X-Forwarded-For": "192.0.2.19", "X-Debug-Token": "private-token"}
                for path, code in [("/weather/api/version?q=private-search", 200),
                                   ("/weather/api/weather?lat=51.234567", 400),
                                   ("/private-path", 500)]:
                    response = await client.get(path, headers=headers)
                    assert response.status_code == code, response.status_code
        finally:
            server.should_exit = True
            await task

asyncio.run(run())
"""], env={**os.environ, "LOG_LEVEL": level, "EXTRA_CITIES": "private-config",
           "GISMETEO_IDS": "private-id"}, capture_output=True, text=True, timeout=20)
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "private-" not in output
    assert "192.0.2.19" not in output
    assert "51.234567" not in output
    assert "Server exception: ValueError" in output
    assert "assembling yandex failed: RuntimeError" in output
    for status in (200, 400, 500):
        assert f'GET - HTTP/-" {status}' in output


@pytest.mark.parametrize("level", [logging.INFO, logging.DEBUG])
def test_fallback_logs_only_operation_and_type(level, caplog, monkeypatch):
    from app import config
    from app.sources import metno

    caplog.set_level(level, logger="yw")
    marker = "https://private.invalid/?lat=13.42"
    monkeypatch.setenv("TEST_INTEGER", marker)
    assert config._i("TEST_INTEGER", 7) == 7
    for _ in range(10):
        assert metno._http_time(marker, 3.5) == 3.5
    assert marker not in caplog.text
    records = [r for r in caplog.records if r.name == "yw"]
    assert all(r.exc_info is None for r in records)
    assert [r.getMessage() for r in records if r.levelno >= logging.WARNING] == [
        "fallback config.integer cause=ValueError"
    ]
    assert len(records) == (11 if level == logging.DEBUG else 1)
