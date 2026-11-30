import { isSourceKey } from './api';
import type { Forecast, PlaceChoice, SourceKey } from './api';

export const LS = {
  place: 'yw.place',
  payload: 'yw.payload',
  source: 'yw.source',
  lang: 'yw.lang',
  a2hs: 'yw.a2hs',
};

export const state: { place: PlaceChoice | null; data: Forecast | null; source: SourceKey | null } = {
  place: null,
  data: null,
  source: null,
};

function cached<T>(key: string): T | null {
  try {
    const value = localStorage.getItem(key);
    return value ? JSON.parse(value) : null;
  } catch {
    return null;
  }
}

export function restoreForecast() {
  state.place = cached<PlaceChoice>(LS.place);
  state.data = cached<Forecast>(LS.payload);
  try {
    const source = localStorage.getItem(LS.source);
    if (isSourceKey(source)) state.source = source;
  } catch { /* restricted storage */ }
}

export function rememberForecast(place: PlaceChoice | null, forecast: Forecast) {
  try {
    localStorage.setItem(LS.payload, JSON.stringify(forecast));
    localStorage.setItem(LS.place, JSON.stringify(place));
  } catch { /* the worker can still cache a public response */ }
}
