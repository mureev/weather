"""Generate browser test data from the same recordings as the journey suite."""
import json
import os

from fastapi.testclient import TestClient

from tests.test_ui import FIXTURE_DAY, FIXTURE_NOW


def main():
    os.environ.update(YW_MOCK="ok", YW_NOW=FIXTURE_NOW.isoformat(), YW_TODAY=str(FIXTURE_DAY))
    from app.main import app
    from tests import mock_server  # noqa: F401

    client = TestClient(app)
    routes = {"forecast": "weather?city=yoshkar-ola", "cities": "cities", "search": "search?q=Tokyo"}
    payload = {}
    for key, route in routes.items():
        response = client.get("/weather/api/" + route)
        response.raise_for_status()
        payload[key] = response.json()
    print(json.dumps(payload))


if __name__ == "__main__":
    main()
