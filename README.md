# CM Weather

An illustrated, self-hosted weather app for iPhone and the web. Find a city worldwide and compare the forecast sources available there.

[Open Weather](https://mureev.com/weather/) · [Design system](docs/DESIGN.md) · [Build and deploy](DEPLOY.md)

![The main forecast in dark mode and the expanded day screen in light mode over a coastal painting](docs/weather-overview.webp)

## The forecast

- **Weather in one glance.** Temperature and upcoming rain or snow up top, an hourly curve with precipitation below, then the daily outlook.
- **Worldwide city search.** Search by city or country, use your location, or return to a recent city. The capital directory also works when the external geocoder is unreachable.
- **Sources by city.** Weather checks published forecast coverage when you choose a location. NWS checks its grid, and DWD looks for a suitable nearby station. Open-Meteo supports worldwide coordinates. Yandex Weather, Gismeteo and ECCC appear where their city routes are connected.
- **Twenty illustrated scenes.** Local daylight and weather choose the scene. The interface follows the device’s light or dark appearance and supports English and Russian. The installed PWA can reopen with the last forecast and cached artwork.

In Oceania Weather also offers data from MET Norway. Weather groups the
available temperature samples into local daily ranges and uses its own
icons. [Locationforecast](https://docs.api.met.no/doc/locationforecast/HowTO) ·
[Licensing](https://docs.api.met.no/doc/License.html) ·
[API terms](https://docs.api.met.no/doc/TermsOfService)

![Three scenes from Weather showing morning fog, a thunderstorm and snowfall](docs/weather-scenes.webp)

Bookmark cities in the picker to keep them in **My cities**. The list stays on the device.

## Browser API compatibility

[Contract v2](contracts/weather.openapi.json) removes the required `source`
field from `GET /api/day`. It always identified Yandex Weather. Read `day`
directly and apply it only to the Yandex forecast for the requested city and
date. During rollout, accept responses with or without the old field. Clients
that require `source` must update their validators. The URL stays the same.

## Main flows

| Journey | What you do | What to expect |
| --- | --- | --- |
| F1 | Find a city | Choose a result or use the directory when location or search fails. Check the place and the time of the reading. |
| F2 | Open a day | Read the local date and forecast, then return to the same row. The main forecast stays usable if extra detail fails. |
| F3 | Compare sources | Switch providers and follow the credit to see where the reading came from. |
| F4 | Save a city | Open it again after restarting, or remove it from the saved list. |
| F5 | Change units and language | See the converted temperature and keep your units when the language changes. |
| F6 | Return offline | Read the last forecast with its timestamp and reconnect to refresh it. |

[Forecast rules](docs/ARCHITECTURE.md) · [Browser journeys](frontend/journeys/weather.spec.ts)

## Run it locally

Use Python 3.14 and Node.js 26 LTS.

```sh
python3.14 -m venv .venv
. .venv/bin/activate
pip install --require-hashes --no-deps -r requirements.lock -r requirements-dev.lock
npm --prefix frontend ci --ignore-scripts
make mock
```

The fixture server runs offline at the time of the recording. Your browser may flag the saved readings as old. Choose a city in the picker. Try `YW_MOCK=degraded make mock` and choose a city under More cities to see how the app handles a failed forecast source.

For the full checks, install Chromium with `python -m playwright install chromium`
and run `make check`. The journey tests use local ports 18140–18142 and run axe
on the production bundle before the browser tests with fixture probes.
Run `npm --prefix frontend test` with the Python environment active to check
browser coverage alone. Vitest requires 70% line coverage across the frontend,
service worker and diagnostics. Run `make test-fast` for the separate 70%
Python line minimum across `app/`.

**Trace a forecast.** A [Yandex timestamp](app/extract.py) enters the [FastAPI contract](app/contract.py), becomes a generated TypeScript field and drives [precipitation timing](frontend/src/forecast.ts) in the Svelte card. Vite bundles the browser code into one asset. FastAPI serves it and the forecast from the same origin. [Architecture](docs/ARCHITECTURE.md) · [CI](https://github.com/mureev/weather/actions/workflows/ci.yml)

Code is [MIT licensed](LICENSE). Weather data and third-party test fixtures belong to their respective providers. [Forecast sources](https://mureev.com/weather/credits?lang=en) documents the upstream products, licences, and how CM Weather adapts their data. The bundled city directory adapts [GeoNames](https://www.geonames.org/) data under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
