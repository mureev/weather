# 0001. Check the reading and download clocks separately

Status: Accepted

## Context and constraints

A phone can reopen a forecast long after the last request. The server
can also receive a new response containing an old Open-Meteo reading.
The current temperature matters when deciding what to wear. The forecast
still has value without a connection.

## Options

- Check only the download time. This treats an old reading in a new
  response as current.
- Expire every provider on one observation deadline. A forecast hour and
  an observation have different meanings across providers.
- Check download age for all forecasts and apply an additional test where
  the provider gives a usable reading time.

## Decision

Use the third option. At fetch time accept an Open-Meteo reading less
than an hour old and at most five minutes ahead. An hour gives the feed
room to update, and the five minutes allow for clock differences. These
are application tolerances. The provider makes no guarantee here.

Apply the same reading window to the selected Open-Meteo source and saved
readings in the browser. Keep the download timestamp when refreshing from
cache. Keep the original reading time separately. See the
[time checks](../ARCHITECTURE.md#open-meteo-reading-time).

## Consequences

The server can select another provider. A city with one source might
have only a marked cached forecast or no forecast. Old saved Open-Meteo
entries need a refresh to prove freshness. Incorrect device clocks can
trigger a warning. Revisit the window if monitored responses show normal
publication delays beyond it or the provider changes its time convention.
