# Forecast reliability goals

The proposed target for each journey is **99% over a rolling 30 days**.
The server logs city selection requests. The browser does not report whether
each journey succeeded on screen. We have no measured success rate or
remaining error budget. A successful release check cannot give us either.

## What counts

Measure the outcome on the reader's screen in a browser or installed web app,
in either language. For each journey, divide successful attempts by all valid
attempts that started in the window. Report offline and online attempts and each channel separately and
combine counts across channels for the target. An empty sample means no data.

| Journey | Start | Success |
|---|---|---|
| F1 Find a city | Choose a valid city online | The forecast shows that city, a reading and the time of the data. A saved fallback is marked when stale. |
| F2 Plan a day | Select a day in a loaded forecast | The view shows that local date and its forecast. Missing optional detail leaves the forecast usable. |
| F3 Compare forecasts | Select another available source | The reading and credit both switch to that source. |
| F4 Keep a city | Save or remove a city with storage available | The list and local storage both reflect the change. |
| F5 Choose units and language | Choose a different unit or language | The displayed values or labels change and the other preference stays intact. |
| F6 Return offline | Reopen the last retained forecast offline or manually refresh the open forecast online | Offline, the correct city and saved forecast appear with their fetch time and offline status. Online, a successful check shows the check time and a usable forecast. |

Allow 25 seconds from each start. Report the window after that allowance
has elapsed. Count errors, timeouts and unresolved attempts as failures.
Exclude explicit cancellations before an outcome, invalid input, automated
checks and tests. Count a manual retry as another attempt. Record a failure
even if a late response eventually succeeds.

## When to pause changes

Each journey has a budget of one failed attempt per hundred. If failures
exceed 1% in a window, the maintainer should pause feature releases,
investigate the affected journey and prioritize recovery and security fixes.
The maintainer decides when to resume after verifying recovery and checking
that the journey is back within budget.

[Deployment checks](../DEPLOY.md) cover container liveness, readiness of
the page and version endpoint, and a separate forecast check. A provider
outage can affect a journey while the app remains ready to serve requests.
A scheduled browser check, certificate alerts and automated budget alerts
would need separate operational setup. Revisit measurement only after a
privacy review. Location and search text are unnecessary for these counts.
