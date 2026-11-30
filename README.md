# CM Weather

An illustrated, self-hosted weather app for iPhone and the web. Compare **Yandex Weather**, **Gismeteo** and **Open-Meteo** in one place.

[Open Weather](https://mureev.com/weather/) · [Design system](docs/DESIGN.md) · [Build and deploy](DEPLOY.md)

![The main forecast in dark mode and the expanded day screen in light mode over a coastal painting](docs/weather-overview.webp)

## The forecast

- **Weather in one glance.** Temperature and upcoming rain or snow up top, an hourly curve with precipitation below, then the daily outlook.
- **Three independent forecasts.** Each source keeps its own readings. Switch in place to compare temperatures or open a day for more detail.
- **Twenty illustrated scenes.** Local daylight and weather choose the scene. The interface follows the device’s light or dark appearance and supports English and Russian. The installed PWA can reopen with the last forecast and cached artwork.

![Three scenes from Weather showing morning fog, a thunderstorm and snowfall](docs/weather-scenes.webp)

## Run it locally

Use Python 3.14 and Node.js 24 LTS.

```sh
python3.14 -m venv .venv
. .venv/bin/activate
pip install --require-hashes --no-deps -r requirements.lock -r requirements-dev.lock
npm --prefix frontend ci --ignore-scripts
make mock
```

The fixture server runs offline. Try `YW_MOCK=degraded make mock` to see how the app handles a failed forecast source. Install Chromium with `python -m playwright install chromium` and run `make check` for the full suite.

**Trace a forecast.** A [Yandex timestamp](app/extract.py) enters the [FastAPI contract](app/contract.py), becomes a generated TypeScript field and drives [precipitation timing](frontend/src/forecast.ts) in the Svelte card. Vite bundles the browser code into one asset. FastAPI serves it and the forecast from the same origin. [Architecture](docs/ARCHITECTURE.md) · [CI](https://github.com/mureev/weather/actions/workflows/ci.yml)

Code is [MIT licensed](LICENSE). Weather data and third-party test fixtures belong to their respective providers.
