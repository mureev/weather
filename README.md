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

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install --require-hashes --no-deps -r requirements.lock -r requirements-dev.lock
make mock
```

Open the address printed by the fixture server. For tests, install Chromium with `python -m playwright install chromium` and run `make check`. For a live instance, see the [deployment guide](DEPLOY.md).

The PWA uses browser-native HTML, CSS, SVG and JavaScript with TypeScript checks. The server runs on Python and FastAPI, fetching forecasts concurrently and validating each source before serving it. [Architecture and development](docs/ARCHITECTURE.md) · [CI](https://github.com/mureev/weather/actions/workflows/ci.yml)

Code is [MIT licensed](LICENSE). Weather data and third-party test fixtures belong to their respective providers.
