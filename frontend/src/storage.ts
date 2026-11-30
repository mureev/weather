import { isSourceKey } from './api';
import type { Forecast, PlaceChoice, SourceKey } from './api';

export const LS = {
  place: 'yw.place',
  payload: 'yw.payload',
  source: 'yw.source',
  recent: 'yw.recent',
  saved: 'yw.savedPlaces',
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
  restoreSavedPlaces();
  const history = cached<PlaceChoice[]>(LS.recent);
  if (Array.isArray(history)) {
    recent = history.filter(p => p && typeof p.slug === 'string' && typeof p.name === 'string')
      .slice(0, RECENT_LIMIT);
  }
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


const RECENT_LIMIT = 5;
let recent: PlaceChoice[] = [];

export function recentPlaces(): PlaceChoice[] {
  return recent;
}

export function rememberPlace(place: PlaceChoice) {
  if (!place.name || place.gps) return;
  recent = [place, ...recent.filter(p => p.slug !== place.slug)].slice(0, RECENT_LIMIT);
  try { localStorage.setItem(LS.recent, JSON.stringify(recent)); } catch { /* restricted storage */ }
}

const SAVED_LIMIT = 30;
let saved: PlaceChoice[] = [];

function isNamedCity(place: PlaceChoice): boolean {
  return !!place && !place.gps && typeof place.slug === 'string' && !!place.slug
    && typeof place.name === 'string' && !!place.name
    && (!(place.adhoc || place.ad_hoc)
      || (Number.isFinite(place.lat) && Number.isFinite(place.lon)));
}

export function restoreSavedPlaces() {
  const stored = cached<PlaceChoice[]>(LS.saved);
  saved = Array.isArray(stored)
    ? [...new Map(stored.filter(isNamedCity).map(place => [place.slug, place])).values()]
      .slice(0, SAVED_LIMIT)
    : [];
}

export function savedPlaces(): PlaceChoice[] {
  return saved;
}

export function toggleSavedPlace(place: PlaceChoice): 'saved' | 'removed' | 'full' | null {
  if (!isNamedCity(place)) return null;
  const removing = saved.some(p => p.slug === place.slug);
  if (!removing && saved.length >= SAVED_LIMIT) return 'full';
  saved = removing ? saved.filter(p => p.slug !== place.slug) : [...saved, place];
  try { localStorage.setItem(LS.saved, JSON.stringify(saved)); } catch { /* keep the session list */ }
  return removing ? 'removed' : 'saved';
}
