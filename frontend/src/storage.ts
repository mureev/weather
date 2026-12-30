import { CLOCK_SKEW_MS, fetchedTime } from './clock.svelte';
import { warn } from './warn';
import { isSourceKey } from './api';
import type { Forecast, PlaceChoice, SourceKey } from './api';

export const LS = {
  place: 'yw.place',
  payload: 'yw.payload',
  source: 'yw.source',
  recent: 'yw.recent',
  saved: 'yw.savedPlaces',
  readings: 'yw.savedReadings',
  lang: 'yw.lang',
  units: 'yw.units',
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
  } catch (error) {
    warn('read storage', error);
    return null;
  }
}

export const WIND_UNITS = { ms: 1, kmh: 3.6, mph: 2.236936 };
export type WindUnit = keyof typeof WIND_UNITS;
export const units: { temperature: 'C' | 'F'; wind: WindUnit } = { temperature: 'C', wind: 'ms' };

export function setUnit(value: string) {
  if (value === 'C' || value === 'F') units.temperature = value;
  else if (Object.hasOwn(WIND_UNITS, value)) units.wind = value as WindUnit;
  else return;
  try {
    localStorage.setItem(LS.units, JSON.stringify(units));
  } catch (error) {
    warn('units', error); /* session only */
  }
}

export function restoreForecast() {
  const stored = cached<typeof units>(LS.units);
  if (stored?.temperature === 'F') units.temperature = 'F';
  if (stored && Object.hasOwn(WIND_UNITS, stored.wind)) units.wind = stored.wind;
  state.place = cached<PlaceChoice>(LS.place);
  state.data = cached<Forecast>(LS.payload);
  restoreSavedPlaces();
  const history = cached<PlaceChoice[]>(LS.recent);
  if (Array.isArray(history)) {
    recent = history.filter(p => p && typeof p.slug === 'string' && typeof p.name === 'string').slice(0, RECENT_LIMIT);
  }
  try {
    const source = localStorage.getItem(LS.source);
    if (isSourceKey(source)) state.source = source;
  } catch (error) {
    warn('read source', error); /* restricted storage */
  }
}

export function rememberForecast(place: PlaceChoice | null, forecast: Forecast) {
  try {
    localStorage.setItem(LS.payload, JSON.stringify(forecast));
    localStorage.setItem(LS.place, JSON.stringify(place));
  } catch (error) {
    warn('save forecast', error); /* the worker can still cache a public response */
  }
}

const RECENT_LIMIT = 5;
let recent: PlaceChoice[] = [];

export function recentPlaces(): PlaceChoice[] {
  return recent;
}

export function rememberPlace(place: PlaceChoice) {
  if (!place.name || place.gps) return;
  recent = [place, ...recent.filter(p => p.slug !== place.slug)].slice(0, RECENT_LIMIT);
  try {
    localStorage.setItem(LS.recent, JSON.stringify(recent));
  } catch (error) {
    warn('recent', error); /* restricted storage */
  }
}

const SAVED_LIMIT = 30;
let saved: PlaceChoice[] = [];
export interface SavedReading {
  temp: number;
  at: string;
  icon?: string | null;
  stale?: boolean;
  observed?: number | null;
  source?: SourceKey;
}
export let readings: Record<string, SavedReading> = {};
let readingsDirty = false;

export function rememberReading(slug: string, reading: SavedReading) {
  if (!saved.some(p => p.slug === slug)) return false;
  const old = readings[slug];
  if (old) {
    const previous = fetchedTime(old.at);
    const next = fetchedTime(reading.at);
    const now = Date.now();
    const latest = now + CLOCK_SKEW_MS;
    if (previous <= latest && !(previous <= next && next <= latest)) return false;
    if (JSON.stringify(old) === JSON.stringify(reading)) return true;
  }
  readings[slug] = reading;
  readingsDirty = true;
  return true;
}

export function saveReadings() {
  if (!readingsDirty) return;
  readingsDirty = false;
  try {
    localStorage.setItem(LS.readings, JSON.stringify(readings));
  } catch (error) {
    warn('readings', error); /* session only */
  }
}

function isNamedCity(place: PlaceChoice): boolean {
  return (
    !!place &&
    !place.gps &&
    typeof place.slug === 'string' &&
    !!place.slug &&
    typeof place.name === 'string' &&
    !!place.name &&
    (!(place.adhoc || place.ad_hoc) || (Number.isFinite(place.lat) && Number.isFinite(place.lon)))
  );
}

export function restoreSavedPlaces() {
  const stored = cached<PlaceChoice[]>(LS.saved);
  saved = Array.isArray(stored)
    ? [...new Map(stored.filter(isNamedCity).map(place => [place.slug, place])).values()].slice(0, SAVED_LIMIT)
    : [];
  const storedReadings = cached<typeof readings>(LS.readings);
  readings = Object.fromEntries(
    saved.flatMap(({ slug }) => {
      const read = storedReadings?.[slug];
      return read && Number.isFinite(read.temp)
        ? [[slug, { ...read, source: isSourceKey(read.source) ? read.source : undefined }]]
        : [];
    })
  );
}

export function savedPlaces(): PlaceChoice[] {
  return saved;
}

export function toggleSavedPlace(place: PlaceChoice): 'saved' | 'removed' | 'full' | null {
  if (!isNamedCity(place)) return null;
  const removing = saved.some(p => p.slug === place.slug);
  if (!removing && saved.length >= SAVED_LIMIT) return 'full';
  saved = removing ? saved.filter(p => p.slug !== place.slug) : [...saved, place];
  if (removing && readings[place.slug]) {
    delete readings[place.slug];
    readingsDirty = true;
    saveReadings();
  }
  try {
    localStorage.setItem(LS.saved, JSON.stringify(saved));
  } catch (error) {
    warn('places', error); /* keep the session list */
  }
  return removing ? 'removed' : 'saved';
}
