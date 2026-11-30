"""Export the browser contract from FastAPI's route declarations, offline."""

import json

from fastapi.openapi.utils import get_openapi

from app.contract import BROWSER_PATHS
from app.main import api


def browser_schema() -> dict:
    return get_openapi(title="CM Weather API", version="1.0.0",
                       routes=[route for route in api.routes
                               if getattr(route, "path", None) in BROWSER_PATHS])


if __name__ == "__main__":
    print(json.dumps(browser_schema(), sort_keys=True, indent=2, ensure_ascii=False))
