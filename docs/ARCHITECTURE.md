# Weather architecture and development

[Weather](../README.md) · [Design system](DESIGN.md) · [Decisions](../DECISIONS.md)

## Start here

Start with [the six user journeys](../README.md#main-flows) and
[design decisions](../DECISIONS.md). Run `make check` with the locked
tools and Chromium installed. Tests use captured responses and loopback
servers. Use `make status` for a separate check of the live build, source
availability and temperature differences. Keep diagnostic tokens private.

---

## Invariants

The numbers below match the references to `AGENTS.md` in [Decisions](../DECISIONS.md).
Ask the owner before changing any of them. Update the corresponding tests
in `tests/test_invariants.py` and record the reason in the same change.

1. Drop rejected values (`None`). Clamping can turn a pressure reading in a
   temperature cell into a believable forecast.
2. Check page identity before trusting values. Keep `check_identity` in
   `extract.py` and `sources/gismeteo.py`. Agreement with another source
   cannot establish that the city is right.
3. Address Yandex by slug or coordinates. Never use `?geoid=`, which it ignores.
4. Serve every subresource locally, including fonts, scripts and tiles.
   Keep the self-only CSP and the worker's cross-origin refusal.
5. Keep phone headers and timezone off upstream requests. Send only rounded
   coordinates on demand.
6. Retry another route on `Blocked` or `httpx2` errors. Stop on `ParseError`
   so a parser failure stays visible.
7. Ask before adding a build step. The original build restriction (§21)
   predates the approved Svelte build (§55), which emits one shell asset.
8. Bound every cache and queue. City queries and GPS fixes have no fixed key set.
9. Read shared values from their owner. For example, `cssVar` reads
   `--push-ms` from CSS. Test agreement across languages.
10. Check that related fields describe the same instant. Extend
    `validation.check_coherence` when adding a field with a sibling.
11. Keep parsers deterministic. Pass `today=` explicitly, read the clock
    only as an argument default and prefer the page's stated date.
12. Identify cells by content and container (`ru_text.classify`) and days by
    date. Row and column offsets can put the right number on the wrong day.
13. Leave horizontal swipes to iOS. Push a history entry for each screen
    and dismiss via `history.back()` even on vertical drags. Use `clientX`
    only to yield sideways gestures. Avoid competing pointer or gesture handlers.

## Architecture

The browser owns the selected place, preferences, bookmarks and last
forecast. The service owns short-lived in-memory caches and coordinates
requests. Providers own their underlying data. Follow the
[API contract](../contracts/weather.openapi.json) and
[configuration example](../.env.example) when changing a boundary.

```mermaid
flowchart TD
    Browser[Browser and service worker] --> API[Same-origin API]
    API --> Search[Directory and search]
    Search --> Geo[Local entries and Open-Meteo geocoding]
    API --> Forecast[Forecast service and cache]
    Forecast -->|Registered place| Pages[Yandex and Gismeteo]
    Forecast -->|All places| Grid[Open-Meteo forecast]
    Forecast -->|Other coordinates| Regional[Eligible regional adapters]
    Regional --> Feeds[NWS, ECCC, DWD and MET Norway]
    API --> Day[Day detail cache]
    Day -->|Eligible place and date| Yandex[Yandex day page]
```

### Trace a journey

| Journey | Path and recovery |
| --- | --- |
| F1 Find | The picker uses `/api/cities`, `/api/search` or browser location. The selected place goes to `/api/weather`. A failed choice leaves the picker available. |
| F2 Plan | A day opens from the forecast. The browser can request `/api/day` for Yandex. Late detail cannot replace a different day, city or provider. |
| F3 Compare | The source switch reads the current payload. Credit links lead to provider information. Missing sources leave the available forecasts usable. |
| F4 Save | Bookmarks live in browser storage. A saved-city refresh checks each requested forecast and reports how many readings it updated. Storage failure can limit changes to the session. |
| F5 Customize | Locale and unit controls format the values in the browser. The next visit can restore preferences if storage is available. |
| F6 Return | The service worker caches the shell. The page restores the last forecast from local storage, checks age and requests new data. A failed refresh can leave old data visible. |

The app fetches the connected providers concurrently and returns them together.
Switching sources uses that payload. Registered slugs can carry verified
Yandex and Gismeteo routes. For coordinates outside that registry, the same
request runs Open-Meteo and the applicable regional adapters. NWS confirms
its own grid, ECCC uses known Citypage IDs, and DWD searches its published
MOSMIX station catalogue. Weather offers discovered DWD forecasts once the
archive and a nearby grid agree on location, elevation, local time and
forecast continuity. The choice works for city search and coordinates,
including places outside the capital directory. Verified sites and recent
local timezone matches let DWD serve during an Open-Meteo outage.
In Oceania, Weather also requests MET Norway's Locationforecast by
coordinates. It uses the publisher's hourly rows for the hourly strip and
derives local daily ranges from the available samples. The provider's
later six-hour samples are used only for those daily ranges.

| source | current | hourly | 10-day | per-day detail | nowcast | any city? |
|---|---|---|---|---|---|---|
| Яндекс | RSC flight JSON | a11y prose, 24 h | a11y prose | 4 parts of day | ✓ | configured city routes |
| Gismeteo | header prose + grid | typed attrs, own page, ~25 h | typed attrs | 4 parts × 13 metrics | — | only known ids |
| Open-Meteo | JSON API | JSON API, ~240 h | JSON API | hourly, any day | — | ✓ by lat/lon |

These rows describe the three base sources. Regional adapters expose
available fields through the same forecast model. A provider with fewer
days or missing hours can still contribute a useful current reading.

### City discovery

Send `lat` and `lon` together to `/api/weather`, `/api/day` and
`/credits/{provider}`. A single coordinate returns HTTP 400 even with a
`city` parameter. A full pair takes precedence over the slug. GPS can
resolve to a nearby registered city. A search result uses `exact=true`
to keep the selected coordinates. Without coordinates the forecast uses
the requested city or the configured default. A provider page without a
location shows general credits.

The picker opens before the first forecast request. `/api/cities` returns the
configured city shortcuts and eight featured capitals, or a regional list
when a continent is selected. Exact capital names
and country names resolve through the bundled GeoNames directory. For other
queries, `/api/search` uses Open-Meteo's geocoder in both languages. It merges
the answers by GeoNames ID, ranks matches ahead of prefixes, and accepts a
country or region qualifier after a comma. City search preserves a reserve in
the shared cold-fetch budget for forecast requests.

Successful searches return up to eight suggestions. A ninth distinct
candidate sets `truncated` to true. A false value covers only the candidates
available to this search. The app requests up to 20 results per language.
Errors omit the flag. The configured city registry is returned in full.

The city picker keeps its rows mounted during forecast refreshes so a refresh
between pointer down and up cannot swallow a selection. An explicit choice
gets a visible loading state and a 25-second deadline. On failure the current
forecast stays in place and the picker offers to retry the requested city.
Closing the picker or choosing a different city cancels the pending choice.

Requesting a nearby forecast also cancels a pending city choice. If the
browser cannot supply a location, report the failure in the picker and
leave manual selection available.

For an incident on a device, tap the build hash in the footer. The diagnostic
shows up to five city attempts from the past day with an ID, result and
elapsed time. The same ID travels in `X-Weather-Choice` on the forecast
request. Server logs under `weather_choice` record when the request arrived,
its status, forecast health and elapsed time. The new records contain no
city names, searches, coordinates or persistent identifiers. The browser
result, including a failure before any request arrived, stays on the device.

Uvicorn access records keep the method and status. The app removes the
address and request target before formatting. It reports provider failures
by stage and exception class and stops HTTP transport logs from propagating.
Recheck the formatter and logger names on server and HTTP client upgrades.
Reverse proxies and upstream providers have their own logging policies.

Expected fallback paths such as skipping a truncated fragment log a fixed
operation and exception type at debug level. Invalid numeric settings warn
when the application substitutes a default. Never log the supplied value.
Treat token-protected diagnostics as sensitive. Debug responses use
`no-store`. The raw recording downloads as a plain-text attachment.
Use the fixture command to save it without rendering provider HTML.

For transport failures, report the response status or exception class.
A number in the request URL cannot identify an HTTP failure. Parser
diagnostics and captured pages can still contain provider data.

The bundled [directory](../app/capitals.json) is adapted from the
[GeoNames cities15000 and alternate names exports](https://download.geonames.org/export/dump/)
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). It includes the
PPLC records and a selection of other government seats. Country labels use the
region code and names from the Russian and English locale data. The data is
read at startup and requires no additional runtime service.

### Extraction: three tiers, three mechanisms

Not three flavours of CSS selector. Three things that fail *independently*:

| tier | mechanism | breaks when |
|---|---|---|
| 1 `NAMED` | embedded state JSON | the site changes its internal data contract |
| 2 `LABELLED` | accessibility prose, labelled neighbourhoods | the information architecture changes |
| 3 `SHAPE` | content-classified DOM cells | the CSS class names change |

Every field records which rung answered. If yesterday everything came from tier
1 and today it all comes from tier 3, the numbers may still be perfectly
correct, and the ground has moved, and the parser is one edit from confidently
reading the wrong cell. `sources.<x>.fallback_profile`, in every payload, says
so on a calm day rather than on the day you needed the forecast.

**Yandex** is a Next.js App Router app; its RSC flight stream carries a `fact`
object whose keys mirror the official API. Each day card also carries a
visually-hidden screen-reader paragraph that is *more precise than the screen*
(`1,7 м/с` where the visible cell rounds to `2`) and self-labelling, so the
whole "right shape, wrong cell" failure class cannot occur there.

**Gismeteo** is easier, contrary to both sites' reputations: `window.M.state` is
plain JSON carrying the city's own coordinates, so its identity check is
arithmetic rather than an argument about Russian declension, and its forecast
temperatures are `<temperature-value value="21">` — a typed, already-signed
attribute. It costs four requests rather than one: the landing page's hourly
strip is *three*-hourly, eight columns wide, so `/hourly/` is fetched as well
and whichever page yields more hours wins; `/10-days/` carries fifteen labelled
metric rows; and `/3-days/` — which is misnamed, and is really a ten-day grid at
four columns a day — carries those same rows per part of day. The last two of
those are optional by construction: if either redesigns, the forecast gets
coarser instead of disappearing.

Gismeteo is also the one source that has to be *reached* rather than merely
parsed: it returns 403 to this server's address and no header, transport or TLS
change touches it. The fix was not a proxy. `meteofor.lv` is the same service
under its export brand — same numeric city ids, same page, same values to the
minute — and it serves the addresses `gismeteo.ru` refuses. So `GISMETEO_HOSTS`
is a list, `GISMETEO_PROXY` is a list, the fetch walks the product of the two
until one answers, and it remembers which one did. `make routes` shows you that
walk from whatever machine you run it on. The full story, including why the
proxy instinct was backwards, is `DECISIONS.md` §7.

### Regional page times

At fetch time, exclude a Gismeteo observation at least 90 minutes old or
more than five minutes ahead. If the strip is broken, a page
clock outside this window still excludes the page. A missing observation
time otherwise raises a warning.

Yandex does not date the temperature itself. Compare the nowcast generation
time and the first forecast hour with the fetch time. Reject the page if
both are late (at least 60 and 120 minutes old respectively) or both are
early (more than 5 and 65 minutes ahead). The extra hour allows for rounding
and a forecast starting next hour. If either signal is missing or only one
confirms a shift, show a warning and omit the nowcast. These thresholds
are local policy. Recheck them when the providers change their schedules.

### Open-Meteo reading time

At fetch time, accept a current reading less than one hour old and at most
five minutes ahead. This is the app's tolerance for delays and clock skew.
Resolve local timestamps with the response offset. When a named zone is
present, check that the instant maps back to the same wall time. An explicit
offset in the timestamp already identifies the instant.

If this check fails, keep the timezone for regional providers and exclude
the reading from source selection. A previous forecast remains available
under the ordinary stale-cache rules. The age of a cached download and the
age of the reading can differ.

An Open-Meteo response that is not an object counts as a missing source.
A response with a damaged current reading can still benefit from a retry
to correct the local date window. Other providers can supply the forecast
using the known timezone.

The browser checks the selected Open-Meteo reading against the same
window as time passes. It also checks the age of the download for every
source. A saved city keeps the download time and the reading time when
available. A legacy Open-Meteo entry without a reading time needs a
refresh before it can count as current.

A missing or invalid download timestamp or one more than five minutes
ahead of the device clock makes the forecast stale. Hide future times
until the clock catches up. Count a saved city as updated only if the
reading is current and the browser accepted it. Older responses cannot
replace a newer reading within the clock tolerance.

### How it knows a parser broke

The failure that hurts is not the loud one. A parser returning nothing is caught
by the first `if not data`. A parser returning **743** because a redesign moved
the pressure cell will tell you it is +743 degrees — or a plausible +55 after
some well-meaning clamp — and you will believe it.

**Values are dropped, never clamped.** Every rejection path sets the field to
`None`. Five layers, each catching what the others cannot:

1. **Range contracts** — Oymyakon's −67.7 °C clears them; 743 in a temperature
   field does not.
2. **Unit signatures** — a range check says *impossible*, a signature says
   *why*. The interesting case is humidity `0.81`, which passes 0–100 cleanly
   and only the signature sees is a fraction.
3. **Series structure** — 24 identical hourly values means a selector matched
   one node and the loop read it 24 times. An 8 °C hour-to-hour step is a row
   misalignment, not meteorology.
4. **Continuity** — the temperature did not move 20° since the fetch twenty
   minutes ago. The allowance grows with the gap, so a long outage never trips
   it; its job is the parser that broke *between* two fetches.
5. **Internal coherence** — does the source agree with *itself*? The four above
   are vertical: one value, one series. None of them can see a headline
   condition describing midnight beside an hourly column describing now, which
   is a real bug that shipped here. Every field was in range, in the right
   unit, in a well-formed series and continuous; they were individually perfect
   and jointly nonsense. Only holding two of them against each other shows it.

For Yandex day detail, require a single canonical link with the exact
city path and a known day suffix. The provider can use `today`, `tomorrow`
or a numbered day. Check the date from the columns independently. A page
for the right date in another city must never enter the day cache. A
missing or conflicting identity follows the same 503 and retry policy as
other detail failures. The main forecast stays usable.

Plus **page identity**, which is separate and the most important of all: a page
that parses perfectly but describes the wrong city is rejected before a single
number is believed. See `DECISIONS.md` §2.

### Forecast responses

A forecast request has one 20-second deadline for waiting on another
request for the same place and for asynchronous provider work. Each
provider can finish independently. Shorter provider limits still apply.
Open-Meteo starts its date correction as soon as the grid arrives and
keeps the first response if the correction times out. A waiter that
times out checks the cache again and leaves the original request running.
It returns 503 if no usable forecast remains. A timeout after queueing
does not block a later attempt with a full budget. The short failure
cache cannot extend the grace period of the previous forecast.

The browser allows 25 seconds for an explicit place selection. The five
seconds of headroom cover other work such as transfer and rendering.
Synchronous parsing and cancellation cleanup can still take time.

Search allows the same 20 seconds for both languages in parallel. Keep
local matches and the successful language if the other times out. Cache
only complete results. Day detail shares its 20 seconds between waiting
for another request and fetching the page. A timeout while queued allows
a retry after one second unless a cached result or failure is available.
A failed original fetch retains the ten-minute failure cache.

Browser requests for search, regional lists, day detail and automatic
forecast updates allow 25 seconds including the response body. A manual
saved-city refresh has one shared 25-second window. Two workers take the
next city as each finishes. Completed readings survive a timeout, and
unreached cities keep their previous values. The reported count covers
only current readings accepted by the browser.

On a cache miss the service checks the request budget for ad hoc places.
It validates each source independently. A rejected field can be dropped
while the rest of the source remains usable.

```mermaid
flowchart TD
    Budget{Fetch allowed?} -->|Yes| Valid{Any usable source?}
    Valid -->|Yes| Current[200 ok or degraded]
    Valid -->|No| Previous{Previous forecast within grace?}
    Budget -->|No| Previous
    Previous -->|Yes| Stale[200 stale with original time]
    Previous -->|No| Reason{Quota refused?}
    Reason -->|Yes| Limited[429 down]
    Reason -->|No| Down[503 down]
```

Forecast and search errors with status 429 or 503 include `Retry-After: 60`.
Invalid query parameters return 400 without echoing input. Unknown cities return 404.

---

## The front end

The current-weather card combines an illustration with temperature, wind,
humidity and pressure. The illustration follows the selected source and solar
light at the forecast location. The day sheet uses the selected day's summary.
The canvas and sheets follow the device's light or dark appearance. The
interface uses the browser's preferred Russian or English and keeps an explicit
language choice locally. See `DECISIONS.md` §51.

The card shows **current or upcoming precipitation** beside the temperature
using the selected source's fresh nowcast, current condition or dated hourly
forecast. Rain, snow, sleet and hail use their corresponding marks.
The landing page's Yandex hours retain the timestamp published in each time
element. A bare hour cannot identify a day after midnight. The chart shows adjacent wet
hours as a single line with a drop at its visible start. Snow, mixed
precipitation and hail have separate marks. The hourly strip scrolls
horizontally with a temperature curve, four complete columns in view, and
keyboard-accessible page controls. The daily list below shows the condition and
both temperatures. See `DECISIONS.md` §47.

Forecast symbols share a flat cloud silhouette and follow the app's appearance.
The icons with a day and night form use the place's solar position
(`DECISIONS.md` §13). The home screen retains its separate install icon.

**Tapping a day opens a sheet**, and so does tapping the city name. One
navigation primitive, built on `history.pushState` — which is the point rather
than an implementation detail: in a standalone iOS PWA the edge-swipe-back
gesture is wired to browser history, so a sheet that is a history entry can be
dismissed by the system gesture with the system's own animation. A sheet that
is a CSS class cannot, and hand-rolling the sideways swipe makes it worse
rather than better, because the platform gesture cannot be switched off and the
app then navigates back twice (`DECISIONS.md` §22). The vertical drag between
the sheet's two heights is ours, since nothing in the system competes for it
(§26).

**The day screen changes shape with the source**, deliberately. Яндекс publishes
four named parts of a day; Gismeteo publishes parts too, plus fifteen metric
rows; Open-Meteo publishes an hour at a time for ten days and no summary at
all. One table with a row per field would be mostly blank on any tab, and a
blank cell reads as *missing data* rather than as "this source does not work
that way". So each tab leads with what its source fills — parts of day where
there are parts, then the hourly curve, then the metrics — and the screen is
keyed by **date**, never by row index, since the three do not agree on which
morning their ten days begin (`DECISIONS.md` §23).

**One request is spent when you open a day, and nothing depends on it.** Yandex
publishes a page per day — eight three-hourly columns with feels-like, gusts and
precipitation probability, richer than anything on the ten-day page — but ten
days would be ten requests against the one this app spends per source per city
per ten minutes. So `/api/day` fetches exactly the day you opened, caches it for
the usual ten minutes, and the screen renders from the payload it already has
before the answer arrives. There is deliberately no spinner: offline, or with
the fetch refused, the screen is exactly what it was without it. A date or
location without a detail page returns 204. A failed fetch returns 503 with
the remaining wait in `Retry-After`. Reopening the day respects this delay.

**Everything about *where* lives on one sheet**, opened by tapping the city
name. Search, geolocation and saved cities are all answers to the same question,
so they belong in one place rather than three permanent strips.

The browser chooses Russian or English from its preferences or the
footer switch. It uses condition icons to name weather in English where
the original prose is Russian. See [decision 36](../DECISIONS.md).

**Installing is offered once, and only where it can happen**: in Safari outside
the home screen, or in a browser that has handed over `beforeinstallprompt`. A
card between the hourly curve and the ten days draws a phone with this app's
icon on it and has one button — Safari's four steps on a sheet, or the
browser's own one-tap install — and a × that means never (`DECISIONS.md` §35).

### The iOS constraint that shapes all of it

Weather relies on foreground updates. Restore the cached forecast, show
its timestamp and refresh on return to the foreground or reconnection
while visible. If the network is still unavailable when
the page receives `online`, retry once after one second within the same
deadline. A newer load supersedes the retry. Only a manual refresh records
a separate check time. See [decision 73](../DECISIONS.md).

---

## Location and privacy

The browser loads the app, illustrations and forecasts from one origin.
The content security policy limits connections. The service worker rejects
cross-origin subrequests. Browser tests check actual network destinations.
Following an external credit link opens a separate site.

- **Location.** Nearby requests browser permission on demand. The browser
  and server both round coordinates, by default to two decimals. A rounded
  location can still identify a neighbourhood. A registered city may be
  selected for a nearby point.
- **Lookup.** The server can send search text to the geocoder. It makes
  the same English and Russian queries regardless of browser language.
  It can send city identifiers or coordinates to forecast providers.
  It sets its own request headers.
- **Network.** The site and reverse proxy can see the client's address.
  Providers see the server or its configured egress address. Review proxy
  retention separately. The [application log policy](#city-discovery)
  covers the app process only.
- **Storage.** Local preferences, recent searches that became selected
  places, saved cities and cached forecasts can reveal places of interest
  to another person using the same browser profile. Clearing site data
  also removes offline access until the next successful load.

---

## Working on it

Use Python 3.14 and Node.js 26 LTS. Install the same locked dependencies used
by the release workflow.

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install --require-hashes --no-deps -r requirements.lock -r requirements-dev.lock
npm --prefix frontend ci --ignore-scripts
python -m playwright install chromium   # the browser suite and tools.phone
```

`requirements*.txt` say what is needed and why; the `.lock` files are what is
installed, and `make lock` writes them (it needs [uv](https://docs.astral.sh/uv/)).
A version changes only in a diff to a lock.

Without Chromium the browser tests skip themselves: fine on a laptop, and the
reason CI refuses to accept a skip. To use a browser that is already installed,
point `CHROMIUM_PATH` at it.

```bash
make check                              # lint + everything
make run                                # Docker: live upstreams, native arch, fast start
make mock                               # offline, against the fixtures
YW_MOCK=winter   make mock              # negative temperatures, U+2212
YW_MOCK=degraded make mock              # a source down, tabs disabled
make shots                              # screenshots, light + dark
```

### Frontend and backend tooling

Svelte 5 components take typed props for the hero, source selection, hourly
curve, daily rows and three sheets. `forecast.ts` computes readings in the
city's clock and produces the chart geometry. `clock.svelte.ts` updates mounted
views on the existing timer and on return. `sheets.ts` owns browser history,
focus and vertical gestures. `warn.ts` limits local error reports to an operation and
a known error class. State and local storage live in `storage.ts`,
and `api.ts` is the boundary for network data.

FastAPI declares the browser responses using `app/contract.py`. The exporter
writes the four browser routes to `contracts/weather.openapi.json` and pins the
bytes in `contracts/weather.openapi.sha256`. The local openapi-typescript
generator reads this snapshot to produce `frontend/src/api.generated.ts`.
CI checks all three files offline without rewriting them. The existing serializers keep forecast
envelopes and cached snapshots compatible.

```sh
make contract        # regenerate browser types after an API change
make contract-check  # compare schema and checked-in types
make typecheck       # strict application types, worker and diagnostics
make build           # emit static/app.js
```

The image runs CPython 3.14 with FastAPI, Uvicorn and httptools. It uses
httpx2 for concurrent upstream requests and lxml for HTML extraction. Node
compiles the frontend in a Docker build stage. The Python image serves one
relative `app.js` alongside the existing CSS and icons. The service worker
includes that exact bundle in the shell hash. An installed tab can finish with
its old shell while the replacement worker waits to take control.

Use captured pages to profile cold forecast assembly and cached requests
separately. The cold fixture profile points to HTML extraction. The warm
profile surfaced repeated solar calculations and response serialization.
Reusing the same place and minute reduced the median warm assembly and JSON
render time from 1.94 ms to 1.61 ms on the local fixture run. The clock and
cache age were pinned for the 1,600-response equality check. These figures
exclude network latency. [fast-anything profiling and verification approach](https://github.com/EL4CTEO/fast-anything)

The `degraded` scenario is worth looking at with your eyes. If it does not look
obviously wrong at a glance, the design has failed.

### The maintenance loop

It will break, because you are parsing someone's HTML. The goal is not to
prevent that; it is that you find out immediately instead of believing a wrong
number.

```bash
export DEBUG_TOKEN=...                  # the one the server runs with
make fixtures                           # re-record from the VPS, then run tests
```

Run `make check` after recording. A test may require things of the page,
never of the weather (§45). Distinguish changed markup from changed conditions
before touching the parser or test. Keep `latlon.html` as the older Yandex
`AppFact` example alongside `FactWithoutCharacter` (§46).

Fix the highest available [extraction tier](#extraction-three-tiers-three-mechanisms).
`tests/test_ladder.py` removes tiers from captured pages and checks that the
next tier returns the same numbers. After deployment, run `make canary` and
inspect `sources.<source>.fallback_profile` in `/api/weather`. All tier 3
means only shape matching remains. The weekly canary checks live sources
independently of the release tests.

```bash
make routes                             # which way in to Gismeteo works from here
make routes ARGS='http://1.2.3.4:8080'  # ...and would this proxy help?
make fixtures-ya                        # re-record Yandex from this machine (no DEBUG_TOKEN needed)
make fixtures-gm                        # re-record Gismeteo from whichever host answers
make fixtures-day                       # re-record the one-day page /api/day reads
make selftest                           # per-source fetch/parse/identity breakdown
make probe                              # why is a source returning 403?
```

`make fixtures-day` records Yandex's `…/details/auto/10-day-weather/day-N`: one
day per URL, eight three-hourly columns, feels-like, gusts, visibility and road
state. It was recorded before anything parsed it, deliberately, because a parser
written against markup nobody has looked at is how this project produced its
worst bugs. `sources/yandex_day.py` reads it now, fetched only when you open a
day. Gismeteo's equivalent, `/3-days/`, comes with `make fixtures-gm`.

`make routes` answers for the machine it runs on, and that is the catch: a
route verified — or a fixture recorded — on a machine that is not blocked
proves nothing about the machine that is, and your laptop is not blocked. The
server's own answer is in the forecast it serves, `/api/weather`, per source,
with the reason when there is one; `make status` prints it.

`tools/README.md` explains what each diagnostic answers.

### Two things that used to need remembering, and no longer do

**The service-worker cache version** is a hash of the shell files, substituted
when `/sw.js` is served. It was bumped by hand eight times in one afternoon;
the ninth is the one you forget, and the symptom — a redesign invisible to every
installed device but perfect in a fresh browser — is horrible to diagnose.

**The build SHA** is baked into the image and shown in `/api/version` and,
quietly, in the footer; `make status` asks for it. "Is my change actually
deployed?" should not require squinting.

---

## Layout

[Boundary tests](../tests/test_boundaries.py) classify every Python module
in the application. Imports point from the HTTP entry point through
orchestration and adapters to the shared modules they use. Each cache
belongs to the module that creates it. The shared HTTP factory creates
clients and provider adapters issue requests.

When adding a module, place it above its dependencies. Check any request
or cache access that crosses a boundary. These tests inspect static
imports, named stores and the request patterns in this codebase. Review
dynamic dispatch and new transport libraries separately.

Only `main.py` imports FastAPI and only `http.py` builds an outbound client.
Keep source adapters independent of `service`, `routing` and `main`.
Keep `extract`, `ru_text`, `validation` and `sun` free of I/O.
`tests/test_invariants.py` checks these boundaries.

```
app/
  main.py            FastAPI routes, CSP, static mount, BASE_PATH
  config.py          env-driven settings (frozen dataclass)
  contract.py        browser response contracts for OpenAPI
  version.py         build stamp + shell hash for the service worker
  cities.py          registry + EXTRA_CITIES — lat/lon, never geoid
  models.py          the wire format: SourceView, Health, the envelope
  logs.py            request privacy and safe transport logging
  http.py            the only place an outbound client is built
  routing.py         which door to knock on, and from where (Gismeteo)
  service.py         orchestration, per-source assembly, divergence
  source_credits.py  bilingual provenance, original data links and terms per provider
  validation.py      the five layers; decides what is servable
  extract.py         Yandex: flight stream, a11y prose, DOM shape, identity
  cache.py           TTL cache with stale-serving grace
  ru_text.py         Russian vocabulary, content-shaped extraction, icons
  sun.py             solar position: is it night here, at this hour?
  series.py          which hourly entry describes a given instant — one answer
  sources/
    yandex_html.py   fetcher; request hygiene, host fallback
    yandex_day.py    one day, deeper — fetched only when you open one
    gismeteo.py      id registry, M.state, typed attrs
    openmeteo.py     the JSON API; no key
    regional.py       shared values and contract helpers for regional feeds
    nws.py            US point routing and hourly forecasts
    dwd.py            station forecasts from bounded MOSMIX archives
    metno.py          MET Norway point forecasts with HTTP cache revalidation
    eccc.py           Canadian City Page Weather by verified city ID
    geocode.py       text city search
frontend/src/        Svelte components, TypeScript controllers and generated API types
static/              shell, service worker, artwork, icons and compiled app.js
docs/                design contract, architecture and reference artwork
tests/               parsers, degradation, invariants, docs, API, transport, browser
tools/               diagnostics (see tools/README.md)
```

Read the [deployment guide](../DEPLOY.md), [decision history](../DECISIONS.md)
and [project instructions](../AGENTS.md).

## Traps that have already cost real time

One line each; the story is behind the reference — a § of `DECISIONS.md`,
*Traps* for the list that closes it, or the file named.

- Yandex's minus is **U+2212**, not a hyphen; invisible in summer. *Traps*
- `(\d{1,2})\s*°` reads `743°` as `+43`; every numeric pattern has a `(?<![\d.,])` guard. *Traps*
- The forecast block renders **twice**; a naive walk finds 20 days. *Traps*
- `"безоблачно"` contains `"облачно"`; substring order is load-bearing. *Traps*
- An `<svg>` with no width or height is 300×150 and wrecks the layout. *Traps*
- **`position: fixed` on `<body>` shrinks a standalone iOS app to the small viewport**; lock with `html.locked`. §26
- **Re-date a workaround before you inherit it**: a comment about a browser bug says *when*. §26
- **A symptom in the stylesheet can have its cause in the JavaScript.** §26
- **`overflow-x: auto` turns the other axis's `visible` into `auto`**; state both. `tests/test_ui.py`
- **A line box is taller than its font size**: 11.5px text, a 16.7px line, a 15px row. `static/index.html`
- **A test that hardcodes fixture values tests the weather**; cross-check another way. `_row_pairs`, `tests/test_gismeteo.py`
- **A test that needs the recording's weather tests the weather too**; forge the case, or ask the page's clock. §45
- **A missing icon does not look missing**: the wrong one is drawn instead. `tests/test_invariants.py`
- **Look at it**: two tabs named one date differently, with 400-odd tests green. §23
- **A stub whose signature drifts fails like a broken upstream.** *Traps*
- **Fixtures from two recordings are not a smaller reality.** *Traps*
- **An outage answers 200**, and a recorder must never overwrite its own evidence. §32
- **A periodic animation has a divisibility constraint**; express it in the code. §30
- **A pinned clock is an instant, not a time of day.** §28
- **When a source drops a data blob, only one symptom looks broken.** §27
- **iOS tints the blur under an installed app's clock with `html`'s background colour.** §41
- **`overscroll-behavior` on `<body>` does nothing in WebKit**; it is read off `<html>`. §41
- **The curve's points are the only `<circle>`s in the chart, and a test counts them**; draw any other dot as a path. §43

---

## Project maintenance

A session arrives knowing nothing and is gone within the hour, so nothing
important is allowed to live in anyone's memory. That is not a theory: this
project's predecessor lost its entire codebase and was rebuilt in an afternoon
from what had been written down. `AGENTS.md` is the contract every session
reads first; `DECISIONS.md` holds the why, and for each decision, what would
reverse it.

Whatever a machine can check is a test rather than a request: the import graph,
the rule that no parser reads the clock, the inventory in this guide. A rule kept
only in prose is one a well-meaning stranger will undo.

The builder never holds the phone, so the world is brought to it: real pages
recorded as fixtures, and an on-device diagnostic that turns "it looks wrong"
into numbers in one screenshot.

And a green push to `master` ships, behind a health-checked deploy that rolls
itself back — so a green tick had better mean what it says
(`DECISIONS.md` §33).
