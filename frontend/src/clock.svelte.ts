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
