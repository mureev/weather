# Security

## Reporting

Use **Report a vulnerability** on the repository's **Security** tab.
Include the affected build, expected behaviour and a minimal reproduction
using a fictional location. Remove tokens, real queries, coordinates and
client addresses from examples and screenshots.

## Scope

Report unexpected disclosure of device data, access to protected diagnostics,
unsafe handling of upstream responses or a way to serve one person's private
data to another. See [Location and privacy](docs/ARCHITECTURE.md#location-and-privacy)
for the data used in search and forecast requests.

For an ordinary forecast error, open an issue with the provider, approximate
area, date and timezone. Avoid sharing a precise location.

## What to expect

There is no bounty or guaranteed response time. A merged fix reaches the
public site after build and deployment checks. A failed rollout can leave
the previous version running.
