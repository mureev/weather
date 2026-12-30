# tools/

Diagnostic and development commands. CI calls the contract exporter to check
the browser types. The upstream canary runs on its own weekly schedule.

| file | the question it answers |
|---|---|
| `smoke.py` | Run `make smoke EXPECTED_SHA=<full-sha>` after deployment. Checks the production build and the forecast in a fresh phone-sized Chromium window. Prints JSON and fails on a version change, stale data or a display mismatch. Container health remains a separate check. |
| `nws_probe.py` | Checks candidate NWS coverage and contracts at five US points and across the Detroit–Windsor border. Reports station observation gaps separately from forecast coverage. Run `python -m tools.nws_probe`. |
| `route_probe.py` | **Start here for a dead Gismeteo tab.** Walks every (host, egress) route the app would try, in the same order, with the same parser, and prints what each one actually returns — status, city, temperature, provenance tier. Pass candidate proxies as arguments to test them before committing one. `make routes` |
| `canary.py` | **The one that runs unattended.** The suite tests committed fixtures and so cannot notice that the live pages have moved; this reads the live forecast — `/api/weather`, the payload every phone gets — and fails when any source slips to a lower extraction tier or drops a field. Exit 1 = something drifted, 2 = nothing to measure (the site is unreachable, or no source is answering). Stdlib only. `make canary` |
| `coverage.py` | Counts configured provider choices by region and capital using the same routes as Weather. Add `--json` for city-level details. Run `python -m tools.coverage` with the app dependencies installed. |
| `import_dwd_stations.py` | Rebuilds the station index from DWD's published catalogue and MOSMIX_L directory. Run `python -m tools.import_dwd_stations`. |
| `import_canary_places.py` | Rebuilds the rotating reference cities and timezones from the [GeoNames cities15000 export](https://download.geonames.org/export/dump/) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Run `python -m tools.import_canary_places cities15000.zip`. |
| `gm-probe.sh` | A source returns 403 to us and 200 to curl — is it the headers, the HTTP version, the TLS fingerprint, or the IP? Bisects all four. No dependencies. |
| `probe403.py` | The same matrix from inside the built image, using the app's own headers. `make probe` |
| `flight_probe.py` | Dumps Yandex's RSC flight stream and pulls out any JSON value by key. This is how the `fact` object was found in the first place. |
| `export_openapi.py` | Exports the browser response schema from FastAPI's route declarations. Run `python -m tools.export_openapi` from the repo root, or regenerate the types with `make contract`. |
| `shoot.py` | Screenshots at iPhone size, light and dark, against the mock server. `make shots` |
| `trim_fixtures.py` | Not a diagnostic: what every recorded page goes through before it is committed. Cuts a capture down to what the parsers and tests read — the rest is somebody else's site, which a public repository must not redistribute — and writes nothing if the parsers would read the trimmed page any differently. The `make fixtures*` targets run it; `--check` says whether a page still needs it. |
| `phone.py` | Renders the installed layout at 393×852 with simulated safe-area insets and the fixture clock. It can check geometry that fits the screen. Native status-area compositing still needs a device. `PHONE_LANG=en` renders in English. The `--readme` flag also writes the [design guide's reference captures](../docs/DESIGN.md). Run `python -m tools.phone`. |

## Forecast sources

Run `make canary` to check the default city, worldwide points and regional providers
together. The existing weekly job runs this command. The printed summary names
providers, control cities and failed checks. Thirteen fixed coordinate points
and one different city each week from each of five regions fit within the
same eighteen-request limit. For these extra cities, also check whichever
regional forecasts are available and report any advertised secondary outages.
Use `--sample-date YYYY-MM-DD` to replay a week's selection. Use
`make canary CANARY_ARGS=--default-city` for the default city's extraction tiers
and dropped fields alone.
Run `make canary CANARY_ARGS=--world` to check current conditions, freshness,
coordinates, local dates and hourly timestamps at seven public locations.
The worldwide check reports request failures separately from contract failures.
It exercises the published API through its normal cache and request budget.

Maintain provider coverage using coordinate lookups or published station
metadata. Treat its geographic matches as candidates until a live forecast
passes the same validation. For DWD, a catalogue refresh is one import
command regardless of the cities added or removed by the publisher.

1. Identify a documented endpoint, usage terms, attribution, field coverage
   and update cadence. Record the expected contribution of the candidate.
2. Probe public places in its coverage, at a boundary and outside it. Include
   missing observations, dated intervals and the response when access fails.
   Use `python -m tools.nws_probe` for NWS forecast acceptance. Add
   `--require-station` when observation coverage is part of the acceptance check.
3. Give each adapter deterministic fixtures for normal data, missing fields,
   mismatched identity and invalid times. Add an acceptance case for the
   production city forecast before exposing the provider in the picker.
4. Diagnose live failures in order. Verify identity and transport first. For a
   format change, capture the smallest fixture that reproduces it, repair the
   adapter, run `make check`, then rerun the live checks after deployment.

In the installed app, tap the build identifier below the forecast to run the
on-device report. **Compare the status area** takes you back to the same point
in the illustration with a switch for the system and trial modes. Check the
clarity of the art behind the clock and the status indicators before and after
switching. Closing the comparison drops the trial surface.

`gm-probe.sh` earned its keep: it proved Gismeteo blocks by **IP**, not by
request shape, after two rounds of header and transport theorising. Every row
flipped together when the egress IP changed — which is what "the variable you didn't
put in the test is the one that matters" looks like.

It also shows the limit of a well-built probe. It answered its question
correctly and completely, and the answer was still not the solution: the block
was real and unfixable *for that hostname*, and the fix was another hostname
serving the same data (`DECISIONS.md` §7). `route_probe.py` exists because that
is the shape of the question worth asking — not "why is this door shut" but
"which doors are open" — and it is the one to reach for first.

After changing a regional adapter, run `python -m tools.canary --regional` against the running app. The check exercises NWS, ECCC and DWD alongside the Open-Meteo fallback and includes a point outside regional coverage.
