# Delivery

## From review to production

1. Open a draft pull request from a topic branch. Review the diff, title,
   base and head commit. Run `make check`. Resolve independent review
   findings and check the new revision again.
2. An authorized maintainer marks it ready and checks the required approvals
   and CI results for the current head. Use the GitHub API to squash into
   `master` with that exact head SHA and the reviewed title. Confirm the
   resulting commit and tree. If authority is missing, hand the owner the
   branch, SHA, review results and remaining risks.
3. On `master`, CI runs lint, unit, browser, security and image checks.
   The release job publishes the tested Linux amd64 image to
   `ghcr.io/mureev/weather:sha-<short>`. It updates
   `ghcr.io/mureev/weather:master` only if the commit still heads `master`.
   Other branches and pull requests do not publish images.
4. The server polls the master image every two minutes. It starts the new
   image and checks it through the reverse proxy. Failure restores the
   previous image. Host configuration and rollback automation are managed
   separately. See [environment variables](.env.example).

There is no staging deployment. Verify the running build after each merge.

## What the gate checks, and what it does not

It checks that the code does what its tests say: every parser against real
captured pages, the invariants, the front end in a browser, the byte budget.
Then it checks that the image builds, starts locked down -- read-only, no Linux
capabilities, no privilege to gain -- reports this commit as its build, and
passes its own `HEALTHCHECK` (`DECISIONS.md` §42). On the server, a new image
is kept only once it answers through the reverse proxy: the page's body must
contain exactly `<title>Погода</title>`, `/api/version` must answer, and the
container must report healthy, which is the image's own `HEALTHCHECK` asking
`/healthz`. That check lives in the infrastructure repository, where nothing
here can see it, so `tests/test_api.py` pins all three answers
(`TestWhatTheServerAsks`). Above all the title: translate it, decorate it or
merely reformat it, and every deploy is rolled back while the old image quietly
goes on serving.

It does not check that the numbers are right today. The suite reads committed
fixtures, so a site that redesigned overnight is invisible to it; that is the
weekly `canary` job's question, and the canary is not part of the gate. Nor
does a deploy wait for the sources to be well: the server's check asks for the
page and for `/api/version`, never for a source's state, because Yandex having
a bad morning is no reason to roll back a good build.

Security checks compare each revision with its base for new secrets, high or
critical dependency findings and code patterns. Existing findings still need
review. The separate weekly audit covers newly disclosed vulnerabilities.
Review Docker digest changes for every stage. Run the policy tests with
`python3 -I -m unittest discover -s ci`. The Merge gate requires a complete
attempt on the checked revision. Rerun all jobs after a failure.

## Verify the running build

Wait for the release job on the merged commit. Use its full 40-character
SHA, which differs from the pull request head after a squash.

```sh
make status
make smoke EXPECTED_SHA="FULL_COMMIT_SHA"
```

Replace the placeholder before running the command. The first command shows
the deployed build, age, provider availability and differences in temperature.
Compare `build` at [the version endpoint](https://mureev.com/weather/api/version)
with the expected SHA. The retired `/api/health` returns 410.

The second command is a manual check against the public site. Install
[the development dependencies and Chromium](README.md#run-locally).
It checks the version before and after a phone-sized browser opens a city.
It compares the source, temperature, date and time with the forecast response.
Keep the JSON report with the release evidence. A nonzero exit means the
check failed. The command cannot roll back a release.

After the release job pushes the master tag, **check live forecast** runs
with read-only access. It waits up to five minutes for the exact build.
Only version probes retry during replacement. The browser checks the
forecast once. A failed check turns the workflow red after publication.
Inspect the running version before deciding whether to revert. The check
skips a superseded commit if its image never became the master tag.

## Diagnose a failed check

| Signal | Action |
| --- | --- |
| Previous build still active | Check the release job for the exact merged SHA. If master advanced, check the newer release. Allow a polling cycle and startup. If unchanged, ask the operator to check container health and the proxy response. |
| `degraded` with a usable forecast | Inspect unavailable sources in `make status`. Compare the provider and city with the [source checks](tools/README.md). Run `make canary` to investigate drift. |
| `stale`, `down` or no usable forecast | Check the age and the response status. Respect `Retry-After` on 429 and 503. Check the upstream before treating this as a release regression. |
| Forecast differs from the screen | Compare the page and API versions in a fresh browser session. Check the selected source and units. Reproduce against recorded data with `make mock`. |

For a failed city choice, an authorized operator can correlate the attempt ID
from the device diagnostic with `weather_choice` entries. Check the status
and duration. Escalate unresolved failures to the owner with UTC time, build,
stage and sanitized evidence. Follow [security reporting](SECURITY.md)
for sensitive issues.

## Rolling back

Revert the change on a new branch from current `master`. Open a pull
request and wait for review, required approvals and passing CI before
merging. After release, run `make status`. Compare `build` with the merged
commit on `master` and inspect the forecast and source health.

If `master` is unsafe, only an authorized operator may temporarily pin a
known-good `ghcr.io/mureev/weather:sha-<short>` in the infrastructure
repository. The operator verifies the pinned build, restores `:master`
when the corrected image passes checks and verifies the running build again.

### Compatibility during rollback

The server keeps forecasts in memory. A restart loses that cache. Browsers
can retain saved places, settings and old forecast responses. Keep readers
compatible with both formats during a rollout and rollback. For
[day details](README.md#browser-api-compatibility), accept a response with
or without `source`. Check a returning browser as well as a fresh session.
Do not clear a user's site data as a routine recovery step.

See [the user guide](docs/user-guide.md#f6-check-for-new-data-and-return-offline)
for installation and offline behaviour.

See the [forecast reliability goals](docs/slo.md) for what readers need beyond a successful rollout.
