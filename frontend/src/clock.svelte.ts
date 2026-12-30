// Subscribe mounted forecast views to the existing timer. Read the actual
// time on every call so newly opened views never wait for the next tick.
let tick = $state(0);

export function forecastNow() {
  void tick;
  return Date.now();
}

export function tickForecast() {
  tick++;
}

// A server timestamp needs an explicit offset. Device-local parsing can
// shift the same saved forecast by hours after a change of time zone.
export function fetchedTime(at: unknown) {
  if (typeof at !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(at)) return NaN;
  const day = at.slice(0, 10);
  const midnight = Date.parse(day);
  if (!Number.isFinite(midnight) || new Date(midnight).toISOString().slice(0, 10) !== day || at.slice(11, 13) > '23')
    return NaN;
  return Date.parse(at);
}

export function visibleTime(at: unknown, now = forecastNow()) {
  const stamp = fetchedTime(at);
  return stamp <= now ? stamp : NaN;
}

export const CLOCK_SKEW_MS = 300000;
