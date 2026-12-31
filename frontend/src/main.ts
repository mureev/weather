import { warn } from './warn';
import { tickForecast, visibleTime } from './clock.svelte';
import { flushSync } from 'svelte';
import { BASE, isSourceKey, placeQuery, PRECISION, readJson, request } from './api';
import type { City, Day, Forecast, ForecastSource, Hour, PlaceChoice, Region, SearchCity } from './api';
import { refreshHeroArt, retryHeroArt, warmHeroArt, weatherScene } from './art';
import { bindHourControls, forecastPosition, observeHours, restoreForecastPosition } from './chart-dom';
import { clearView, cssVar, element as $, show } from './dom';
import {
  bindSheets,
  current,
  dragging,
  dragBelongsToSheet,
  goDetent,
  openScreen,
  pop,
  push,
  pushMs,
  setSheet,
  sheetH,
} from './sheets';
import type { ScreenName, ScreenSpec } from './sheets';
import {
  cityHour,
  dayLabel,
  dayOn,
  forecastTitle,
  hourOf,
  hoursOn,
  forecastExpired,
  pickSource,
  precipitationMessage,
} from './forecast';
import { ago, clockTime, COND, EN, fmtT, LANG, placeName, STR, t, tf } from './locale';
import { beginPlaceAttempt, placeAttempts } from './place-attempts';
import type { PlaceResult } from './place-attempts';
import { createPlaceResults } from './place-results.svelte';
import type { PlaceResultsData } from './place-results.svelte';
import {
  LS,
  readings,
  recentPlaces,
  rememberForecast,
  rememberPlace,
  rememberReading,
  restoreForecast,
  restoreSavedPlaces,
  savedPlaces,
  saveReadings,
  state,
  setUnit,
  toggleSavedPlace,
  units,
} from './storage';
import DayScreen from './components/DayScreen.svelte';
import ForecastContent from './components/ForecastContent.svelte';
import ForecastWarnings from './components/ForecastWarnings.svelte';
import HeroFacts from './components/HeroFacts.svelte';
import HeroReading from './components/HeroReading.svelte';
import HourlyForecast from './components/HourlyForecast.svelte';
import InstallGuide from './components/InstallGuide.svelte';
import PlacePicker from './components/PlacePicker.svelte';
import PlaceResults from './components/PlaceResults.svelte';
import UnitSettings from './components/UnitSettings.svelte';
import UnavailableForecast from './components/UnavailableForecast.svelte';

function chooseSource(key: unknown) {
  if (!isSourceKey(key)) return;
  state.source = key;
  try {
    localStorage.setItem(LS.source, key);
  } catch (error) {
    warn('source', error); /* private mode */
  }
}

function updateForecastTime() {
  tickForecast();
  const d = state.data;
  if (!d) return;
  if (current?.name === 'day' && current.arg) {
    const title = $('screen-title').firstChild;
    const label = dayLabel(current.arg, true).a;
    if (title?.nodeType === Node.TEXT_NODE && title.textContent !== label) title.textContent = label;
  }
  renderBadge(d, activeSource(d));
  renderStamp(d);
  refreshHeroArt(d, activeWeather(d));
}

function render(forecast: Forecast | null) {
  const active = forecast?.sources && pickSource(forecast);
  const source = active && forecast?.sources[active];
  const currentWeather = source && source.current;
  if (!forecast || !active || !source || !currentWeather) {
    renderError(forecast);
    return;
  }
  $('hero').removeAttribute('data-awaiting-place');
  refreshHeroArt(forecast, currentWeather);

  show($('reading'), HeroReading, { current: currentWeather, estimated: source.current_forecast, source, forecast });
  show($('hero-facts'), HeroFacts, { current: currentWeather });
  $('hero-facts').hidden = false;
  const content = $('content');
  const directoryFocused = document.activeElement?.matches('#content .source-directory');
  const position = forecastPosition(content);
  show(content, ForecastContent, { forecast, active, source, offer: a2hsWanted() ? (bip ? 'direct' : 'guide') : null });
  restoreForecastPosition(content, position, placeQuery(forecast.place).toString());
  if (directoryFocused) content.querySelector<HTMLElement>('.source-directory')?.focus({ preventScroll: true });
  observeHours();

  const place = state.place;
  const searched =
    place?.adhoc &&
    !place.gps &&
    forecast.place?.ad_hoc &&
    place.lat === forecast.place.lat &&
    place.lon === forecast.place.lon;
  const gpsLabel = place?.gps && forecast.place?.ad_hoc ? t('myLoc') : '';
  $('city').textContent = gpsLabel || (searched ? placeName(place) : '') || placeName(forecast.place);
  fitCity();
  $('pin').style.visibility = place?.gps ? '' : 'hidden';
  renderHealth(forecast, source);

  if (place) {
    keepReading(place, forecast);
    saveReadings();
  }
  if (current?.name === 'place') refreshPlaceList();
  else if (current) openScreen(current.name, current.arg);
}

/** A long name shrinks to fit rather than losing its end, the way a UILabel
 *  does with `adjustsFontSizeToFitWidth`. «Петропавловск-Камчатский» at the
 *  full size was «Петропавловск-Кам…», which names no place at all. Down to
 *  two thirds; a name longer than that keeps the ellipsis. */
function fitCity() {
  const h = $('city');
  h.style.fontSize = '';
  const over = h.scrollWidth / h.clientWidth;
  if (over > 1) {
    const full = parseFloat(getComputedStyle(h).fontSize);
    h.style.fontSize = Math.max((full * 2) / 3, Math.floor((full * (h.clientWidth - 4)) / h.scrollWidth)) + 'px';
  }
}

function renderError(d: Partial<Forecast> | null) {
  refreshHeroArt(null);
  clearView($('reading'));
  clearView($('hero-facts'));
  $('hero-facts').hidden = true;
  observeHours();
  // No reason here: «Что не так» below carries it, and the card repeated it.
  show($('content'), UnavailableForecast, {});
  if (d?.place && !$('hero').hasAttribute('data-awaiting-place')) {
    $('city').textContent = placeName(d.place);
    fitCity();
  }
  if (d) renderHealth(d, null);
  else {
    renderStamp(null);
    $('age').textContent = '';
  }
}

let footerCheck: { slug: string; at: Date } | undefined;

function renderStamp(d: Partial<Forecast> | null) {
  const fetched = d?.health?.status === 'down' ? NaN : visibleTime(d?.fetched_at);
  const data = Number.isFinite(fetched) ? tf('dataAt', clockTime(new Date(fetched), { date: true })) : '';
  const checked =
    data &&
    d?.place?.slug === footerCheck?.slug &&
    footerCheck?.at &&
    footerCheck.at.getTime() <= Date.now() &&
    footerCheck.at;
  $('stamp').textContent = checked ? tf('checkedAt', clockTime(checked, { date: true, seconds: true })) : data;
  $('data-stamp').textContent = checked ? data : '';
}

function renderBadge(d: Partial<Forecast>, view?: ForecastSource | null) {
  const status = d.health?.status === 'down' ? 'down' : forecastExpired(d, view) ? 'stale' : d.health?.status || 'ok';
  const badge = $('badge');
  badge.className = 'badge ' + status;
  badge.textContent = status === 'ok' ? '' : t(status);
  const age = $('age');
  const sources = Object.values(d.sources || {}).filter(s => s.supported !== false);
  const available = sources.filter(s => s.available).length;
  age.className = status === 'ok' ? '' : 'alert';
  age.textContent = [
    status === 'down' || status === 'stale' ? t(status) : '',
    status === 'down' ? '' : ago(visibleTime(d.fetched_at)),
    available && available < sources.length ? tf('availableCount', available, sources.length) : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

function renderHealth(d: Partial<Forecast>, view: ForecastSource | null) {
  const h = d.health;
  renderBadge(d, view);
  renderStamp(d);

  const notes = $('notes');
  // Global problems, plus anything wrong with the source you are looking at.
  // Deliberately *not* "these sources disagree" -- all three temperatures are
  // on the tabs and you can judge that yourself.
  const msgs = (h?.warnings || []).concat((view && view.warnings) || []).slice(0, 4);
  if (msgs.length) {
    notes.className = 'notes show';
    show(notes, ForecastWarnings, { warnings: msgs, expanded: !view });
  } else {
    notes.className = 'notes';
    clearView(notes);
  }
}

/* ------------------------------------------------------------------ data */

// A place choice owns the request until it settles. A foreground refresh
// must not supersede it with the still-visible previous place.
let loading = 0;
let asked: PlaceChoice | null = null;
let feedbackTimer: number | undefined;
let manualRefresh: AbortController | null = null;
let reconnectPending = false;
let reconnecting: AbortController | undefined;
const WEATHER_TIMEOUT = 25_000;

// A worker or a stalled response body can outlive the browser's abort.
function untilAbort<T>(response: Promise<T>, signal: AbortSignal) {
  return Promise.race([
    response,
    new Promise<never>((_, reject) => {
      signal.addEventListener('abort', () => reject(signal.reason), { once: true });
    }),
  ]);
}

// Race the complete read. A worker can return headers and then stall
// while decoding the response, even after the request was aborted.
async function timedRead<T>(read: (signal: AbortSignal) => Promise<T>, shared?: AbortSignal) {
  if (shared) return untilAbort(read(shared), shared);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), WEATHER_TIMEOUT);
  try {
    return await untilAbort(read(controller.signal), controller.signal);
  } finally {
    clearTimeout(timer);
  }
}

async function load(
  place?: PlaceChoice,
  options?: { signal: AbortSignal; headers: Record<string, string> }
): Promise<PlaceResult | undefined> {
  if (!place && (asked || (manualRefresh && !options))) return;
  if (reconnecting && options?.signal !== reconnecting.signal) {
    reconnecting.abort();
    reconnecting = undefined;
  }
  if (place) {
    clearTimeout(feedbackTimer);
    manualRefresh?.abort();
    $('refresh-status').textContent = '';
    asked = place;
  }
  const want = place || state.place;
  const mine = ++loading;
  const previous = { place: state.place, data: state.data };
  const signal = options?.signal;
  let failure: PlaceResult = 'network';
  try {
    const { r, d } = await timedRead(async active => {
      const r = await request('/api/weather', placeQuery(want), { signal: active, headers: options?.headers || {} });
      failure = r.ok ? 'invalid-response' : r.headers.has('X-Weather-Offline') ? 'network' : `http-${r.status}`;
      const forecast = r.ok || r.status === 429 || r.status === 503;
      return { r, d: forecast ? await readJson('/api/weather', r) : null };
    }, signal);
    if (mine !== loading) return;
    if (signal?.aborted) return 'timed-out';
    if (!r.ok || !d?.sources || (options && !activeWeather(d))) {
      if (!state.data?.sources) renderError(d);
      return failure;
    }
    state.place = want;
    state.data = d;
    // On a cold start we ask for nothing and the server picks the default, so
    // adopt whatever it resolved -- otherwise the sheet has no idea which city
    // is current and shows no tick against any of them.
    if (!state.place && d.place) {
      state.place = {
        slug: d.place.slug,
        name: d.place.name,
        name_en: d.place.name_en,
        lat: d.place.lat,
        lon: d.place.lon,
        adhoc: !!d.place.ad_hoc,
      };
    }
    failure = 'render-error';
    render(d);
    if (footerCheck?.slug !== d.place.slug) footerCheck = undefined;
    if (place && state.place && !state.place.gps) rememberPlace(state.place);
    rememberForecast(state.place, d);
    if (!options) $('refresh-status').textContent = '';
    return 'applied';
  } catch (error) {
    warn('forecast', error);
    if (mine !== loading) return;
    if (signal?.aborted) return 'timed-out';
    if (failure === 'render-error') {
      Object.assign(state, previous);
      try {
        render(previous.data);
      } catch (error) {
        warn('restore view', error);
        renderError(null);
      }
    } else if (!state.data) renderError(null);
    return failure;
  } finally {
    if (mine === loading) asked = null;
  }
}

async function reconnectForecast() {
  if (document.hidden || asked || (!state.place && !state.data)) return;
  if (manualRefresh) {
    reconnectPending = true;
    return;
  }
  if (reconnecting && !reconnecting.signal.aborted) return;
  const controller = (reconnecting = new AbortController());
  const timer = setTimeout(() => controller.abort(), WEATHER_TIMEOUT);
  try {
    let result = await refresh(controller);
    // The page can receive online before the worker has a usable network.
    if (result === 'network') {
      await new Promise(resolve => setTimeout(resolve, 1000));
      if (controller.signal.aborted || document.hidden) return;
      result = await refresh(controller);
    }
    if (result === 'applied') $('refresh-status').textContent = '';
  } finally {
    if (reconnecting === controller) reconnecting = undefined;
    clearTimeout(timer);
  }
}

function refresh({ signal }: AbortController) {
  return load(undefined, { signal, headers: { 'X-Weather-Refresh': '1' } });
}

async function refreshForecast() {
  if (manualRefresh || asked) return;
  if (!state.place && !state.data) {
    push('place');
    return;
  }
  const controller = (manualRefresh = new AbortController());
  const button = $('btn-refresh');
  const status = $('refresh-status');
  const elapsed = $('refresh-elapsed');
  const start = performance.now();
  const seconds = () => String(Math.floor((performance.now() - start) / 1000));
  const updateElapsed = () => {
    elapsed.textContent = tf('refreshSeconds', seconds());
  };
  button.setAttribute('aria-disabled', 'true');
  clearTimeout(feedbackTimer);
  status.textContent = t('refreshing');
  updateElapsed();
  const interval = setInterval(updateElapsed, 1000);
  const timer = setTimeout(() => controller.abort(), WEATHER_TIMEOUT);
  const result = await refresh(controller);
  clearInterval(interval);
  clearTimeout(timer);
  manualRefresh = null;
  button.removeAttribute('aria-disabled');
  elapsed.textContent = '';
  const data = state.data;
  // A working connection can deliver an old reading. Retrying the same
  // cached response would clear the failure without refreshing the data.
  const received = result === 'applied' && data && data.health.status !== 'stale';
  const refreshed = received && !forecastExpired(data, activeSource(data));
  if (refreshed) {
    footerCheck = { slug: data.place.slug, at: new Date() };
    renderStamp(data);
  }
  status.textContent = result
    ? tf(
        refreshed
          ? 'refreshDone'
          : result === 'timed-out'
            ? 'refreshTimedOut'
            : result === 'network'
              ? 'refreshOffline'
              : 'refreshFailed',
        seconds()
      )
    : '';
  if (result)
    feedbackTimer = setTimeout(() => {
      status.textContent = '';
    }, 4000);
  if (reconnectPending) {
    reconnectPending = false;
    if (result && !received) void reconnectForecast();
  }
}

/* --------------------------------------------------------------- geolocation
 *
 * A button, never automatic. Two reasons, and the second decided it:
 * home-screen web apps on iOS are reported not to persist the location
 * permission across refreshes, so an app that asks on every launch becomes an
 * app that prompts on every launch. And an app whose first screen needs a
 * permission is useless until you grant one. City search is available either way.
 *
 * Coordinates are rounded here, before transmission. ~1.1 km at two decimals,
 * far more precision than a forecast can use and far less than a location log
 * would want. The server rounds again.
 */
let placeRequest = 0;
let pendingPlace: { slug: string; cancel: () => void } | null = null;
let failedPlace: PlaceChoice | null = null;
const PLACE_SLOW = 4_000;

function showPlaceFeedback(message: string, action?: 'cancel' | 'retry') {
  $('place-feedback').textContent = message;
  const button = $('place-action');
  button.hidden = !action;
  if (action) button.textContent = t(action === 'cancel' ? 'placeCancel' : 'placeRetry');
}

function cancelPlaceChoice() {
  pendingPlace?.cancel();
  pendingPlace = null;
  failedPlace = null;
}

async function selectPlace(place: PlaceChoice) {
  if (pendingPlace?.slug === place.slug) return;
  const picker = current;
  ++placeRequest;
  cancelPlaceChoice();
  const attempt = beginPlaceAttempt();
  const controller = new AbortController();
  const name = place.gps ? t('myLoc') : placeName(place);
  const slow = setTimeout(() => showPlaceFeedback(tf('placeSlow', name), 'cancel'), PLACE_SLOW);
  const timer = setTimeout(() => controller.abort(), WEATHER_TIMEOUT);
  const clearTimers = () => {
    clearTimeout(slow);
    clearTimeout(timer);
  };
  const pending = {
    slug: place.slug,
    cancel: () => {
      clearTimers();
      controller.abort();
      attempt.finish('cancelled');
    },
  };
  pendingPlace = pending;
  if (document.activeElement === $('q')) $('q').blur();
  showPlaceFeedback(tf('placeLoading', name), 'cancel');
  const result = await load(place, { signal: controller.signal, headers: { 'X-Weather-Choice': attempt.id } });
  clearTimers();
  if (current !== picker || pendingPlace !== pending) return;
  pendingPlace = null;
  attempt.finish(result ?? 'cancelled');
  if (result === 'applied') {
    showPlaceFeedback('');
    pop();
    return;
  }
  failedPlace = place;
  const message = result === 'timed-out' ? 'placeTimedOut' : result === 'network' ? 'placeNetwork' : 'placeFailed';
  showPlaceFeedback(tf(message, name), 'retry');
}

function useGeolocation() {
  const picker = current;
  const request = ++placeRequest;
  cancelPlaceChoice();
  if (!navigator.geolocation) {
    showPlaceFeedback(t('geoNone'));
    return;
  }
  showPlaceFeedback(t('locating'));
  navigator.geolocation.getCurrentPosition(
    pos => {
      if (current !== picker || request !== placeRequest) return;
      const lat = +pos.coords.latitude.toFixed(PRECISION);
      const lon = +pos.coords.longitude.toFixed(PRECISION);
      selectPlace({ slug: `@${lat},${lon}`, lat, lon, adhoc: true, gps: true });
    },
    err => {
      if (current === picker && request === placeRequest) {
        showPlaceFeedback(t(err.code === 1 ? 'geoDenied' : 'geoFail'));
      }
    },
    { enableHighAccuracy: false, timeout: 10000, maximumAge: 600000 }
  );
}

function screenSpec(name: ScreenName, date?: string): ScreenSpec | null {
  switch (name) {
    case 'units':
      return { title: t('units'), draw: target => show(target, UnitSettings, {}) };
    case 'place':
      return {
        title: t('place'),
        draw: target => {
          void loadCities();
          show(target, PlacePicker, {
            query: lastQuery,
            gps: !!state.place?.gps,
            canLocate: window.YW_GEO !== false,
          });
          refreshPlaceList();
        },
      };
    case 'install':
      return { title: t('a2hsSheet'), sub: t('a2hsIn'), draw: target => show(target, InstallGuide, {}) };
    case 'day':
      return date ? dayScreen(date) : null;
  }
}

let searchTimer: number | undefined;
let savedCities: City[] = [];
let capitals: SearchCity[] = [];
let regionalCapitals: SearchCity[] = [];
let region: Region | '' = '';
let regionMessage = '';
let regionRequest = 0;
let found: SearchCity[] = [];
let searchRequest = 0;
let searchMessage = '';
let lastQuery = '';
let refreshingCities = false;
let placeResults: { target: HTMLElement; model: ReturnType<typeof createPlaceResults> } | null = null;

function keepReading(place: PlaceChoice, forecast: Forecast): boolean {
  const key = pickSource(forecast);
  if (!key) return false;
  const reading = forecast.sources[key].current;
  if (reading?.temp_c == null) return false;
  const stale = forecast.health.status === 'stale';
  const accepted = rememberReading(place.slug, {
    temp: reading.temp_c,
    icon: reading.icon,
    at: forecast.fetched_at,
    stale,
    source: key,
    observed: reading.observed_epoch,
  });
  return accepted && !forecastExpired(forecast, forecast.sources[key]);
}

async function refreshSavedCities() {
  if (refreshingCities) return;
  refreshingCities = true;
  const places = savedPlaces().slice();
  const picker = current;
  let updated = 0;
  refreshPlaceList();
  const controller = new AbortController();
  const { signal } = controller;
  const timer = setTimeout(() => controller.abort(), WEATHER_TIMEOUT);
  let next = 0;
  async function worker() {
    while (!signal.aborted && current === picker && next < places.length) {
      const place = places[next++];
      try {
        const forecast = await timedRead(async active => {
          const response = await request('/api/weather', placeQuery(place), { signal: active, headers: {} });
          return response.ok ? readJson('/api/weather', response) : null;
        }, signal);
        if (!signal.aborted && forecast && keepReading(place, forecast)) ++updated;
      } catch (error) {
        warn('refresh saved', error);
      }
      saveReadings();
      if (current === picker) refreshPlaceList();
    }
  }
  try {
    await Promise.all([worker(), worker()]);
  } finally {
    clearTimeout(timer);
    refreshingCities = false;
    refreshPlaceList();
    if (current === picker) $('saved-status').textContent = tf('citiesRefreshed', updated, places.length);
  }
}

function setThemeColor(color: string) {
  const meta = $('theme-color');
  if (meta instanceof HTMLMetaElement) meta.content = color;
}

function refreshPlaceList() {
  const list = document.getElementById('plist');
  if (!list) return;
  const active = list.contains(document.activeElement) ? document.activeElement : null;
  const row = active?.closest('li')?.dataset;
  const saved = savedPlaces();
  const bookmarked = new Set(saved.map(p => p.slug));
  const recent = recentPlaces().filter(p => !bookmarked.has(p.slug));
  const seen = new Set([...bookmarked, ...recent.map(p => p.slug)]);
  const data: PlaceResultsData = {
    cities: savedCities.filter(p => !seen.has(p.slug)),
    capitals: region ? regionalCapitals.filter(p => !bookmarked.has(p.slug)) : capitals.filter(p => !seen.has(p.slug)),
    recent,
    saved,
    found,
    searching: lastQuery.trim().length >= 2,
    message: searchMessage,
    readings: { ...readings },
    refreshingCities,
    chosen: state.place?.slug,
    gps: !!state.place?.gps,
    region,
    regionMessage,
  };
  const previous = placeResults;
  if (previous?.target === list) {
    // Keep the row that is under the pointer alive during a background update.
    flushSync(() => previous.model.update(data));
  } else {
    const model = createPlaceResults(data);
    placeResults = { target: list, model };
    show(list, PlaceResults, { model });
  }

  if (active && !active.isConnected) {
    const key = row && Object.keys(row)[0];
    const bookmark = (active as HTMLElement).dataset.bookmark;
    const replacement = bookmark
      ? list.querySelector(`[data-bookmark="${CSS.escape(bookmark)}"]`)
      : key
        ? list.querySelector(`[data-${key}="${CSS.escape(row[key] || '')}"] .nm`)
        : list.querySelector('#place-region');
    const target = (active.id === 'refresh-cities' ? document.getElementById(active.id) : replacement) || $('q');
    if (target instanceof HTMLElement) target.focus({ preventScroll: true });
  }
  $('place-status').textContent =
    lastQuery.trim().length < 2 ? '' : found.length ? tf('foundCount', found.length) : t(searchMessage || 'nothing');
}

function resetSearch(q = '') {
  clearTimeout(searchTimer);
  lastQuery = q;
  found = [];
  searchMessage = q.trim().length >= 2 ? 'searching' : '';
  return ++searchRequest;
}

async function doSearch(q: string, revision: number) {
  try {
    const data = await timedRead(async signal => {
      const r = await request('/api/search', new URLSearchParams({ q }), { signal, headers: {} });
      if (!r.ok) throw new Error('City lookup failed');
      return readJson('/api/search', r);
    });
    if (revision !== searchRequest) return;
    found = data.results || [];
    searchMessage = '';
  } catch (error) {
    warn('search', error);
    if (revision !== searchRequest) return;
    searchMessage = 'searchFailed';
  }
  refreshPlaceList();
}

let loadingCities = false;
let directoryReconnected = false;

async function fetchDirectory(signal: AbortSignal) {
  try {
    const response = await request('/api/cities', undefined, { signal, headers: {} });
    if (response.headers.has('X-Weather-Offline')) return 'offline' as const;
    if (!response.ok) return;
    return await readJson('/api/cities', response);
  } catch (error) {
    warn('City directory request failed', error);
    if (error instanceof TypeError) return 'offline' as const;
  }
}

async function loadCities(online = false) {
  if (savedCities.length || capitals.length) return;
  // The worker can report an offline launch after the page is already online.
  if (online) directoryReconnected = true;
  if (loadingCities) return;
  loadingCities = true;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), WEATHER_TIMEOUT);
  const { signal } = controller;
  try {
    let directory = await untilAbort(fetchDirectory(signal), signal);
    if (directoryReconnected && directory === 'offline' && !signal.aborted) {
      await untilAbort(new Promise(resolve => setTimeout(resolve, 1000)), signal);
      if (signal.aborted) return;
      directory = await untilAbort(fetchDirectory(signal), signal);
    }
    if (!directory || directory === 'offline' || signal.aborted) return;
    if (!Array.isArray(directory.cities) || !Array.isArray(directory.capitals)) return;
    savedCities = directory.cities;
    capitals = directory.capitals;
    if (current?.name === 'place' && lastQuery.trim().length < 2) refreshPlaceList();
  } catch (error) {
    warn('City directory unavailable', error);
  } finally {
    clearTimeout(timer);
    loadingCities = directoryReconnected = false;
  }
}

async function browseRegion(value: Region | '') {
  const revision = ++regionRequest;
  region = value;
  regionalCapitals = [];
  regionMessage = value ? 'loadingRegion' : '';
  refreshPlaceList();
  if (!value) return;

  try {
    const cities = await timedRead(async signal => {
      const r = await request('/api/cities', new URLSearchParams({ region: value }), { signal, headers: {} });
      if (!r.ok) throw new Error('City lookup failed');
      return readJson('/api/cities', r);
    });
    if (revision !== regionRequest) return;
    regionalCapitals = (cities.capitals || []).sort((a, b) => placeName(a).localeCompare(placeName(b), LANG));
    regionMessage = '';
  } catch (error) {
    warn('region', error);
    if (revision !== regionRequest) return;
    regionMessage = 'regionUnavailable';
  }
  refreshPlaceList();
}

interface DetailEntry {
  expires: number;
  day: Day | null;
}

const deeper = new Map<string, DetailEntry>();
const DETAIL_TTL = 10 * 60 * 1000;
const detailKey = (place: PlaceChoice | null | undefined, date: string) => `${placeQuery(place)}|${date}`;

async function fetchDeeper(place: PlaceChoice, date: string, key: string) {
  if (deeper.size >= 24) {
    const oldest = deeper.keys().next();
    if (!oldest.done) deeper.delete(oldest.value);
  }
  const entry: DetailEntry = { expires: Infinity, day: null };
  deeper.set(key, entry);
  try {
    const query = placeQuery(place);
    query.set('date', date);
    const { day, retry } = await timedRead(async signal => {
      const response = await request('/api/day', query, { signal, headers: {} });
      if (response.status === 503 && !response.headers.has('X-Weather-Offline')) {
        const seconds = Number(response.headers.get('Retry-After'));
        if (Number.isInteger(seconds) && seconds > 0 && seconds <= DETAIL_TTL / 1000 + 1) {
          return { day: null, retry: seconds };
        }
      }
      if (!response.ok) throw new Error('Day forecast failed');
      return { day: response.status === 204 ? null : (await readJson('/api/day', response)).day, retry: 0 };
    });
    if (deeper.get(key) !== entry) return;
    if (retry) {
      entry.expires = Date.now() + retry * 1000;
      return;
    }
    entry.expires = Date.now() + DETAIL_TTL;
    if (day?.date !== date || !day.hours?.length) return;
    entry.day = day;

    const forecast = state.data;
    if (
      current?.name === 'day' &&
      current.arg === date &&
      forecast &&
      detailKey(forecast.place, date) === key &&
      pickSource(forecast) === 'yandex'
    ) {
      openScreen('day', date);
    }
  } catch (error) {
    warn('day', error);
    if (deeper.get(key) === entry) deeper.delete(key);
  }
}

function dayScreen(date: string): ScreenSpec | null {
  const forecast = state.data;
  const active = forecast?.sources && pickSource(forecast);
  const source = active && forecast?.sources[active];
  if (!forecast || !active || !source) return null;

  const day = dayOn(source, date);
  const label = dayLabel(date, true);
  const key = detailKey(forecast.place, date);
  const entry = active === 'yandex' ? deeper.get(key) : undefined;
  const fresh = entry && entry.expires > Date.now();
  const deep = fresh ? entry.day : null;
  if (day && active === 'yandex' && forecast.place && !fresh) {
    deeper.delete(key);
    void fetchDeeper(forecast.place, date, key);
  }
  const hours = day ? deep?.hours || hoursOn(source.hourly || [], date, forecast.place?.tz) : [];
  const present = deep && Object.fromEntries(Object.entries(deep).filter(([, value]) => value != null));
  const details = day && present ? { ...day, ...present } : day;
  return {
    title: label.a,
    sub: label.b,
    positionKey: key,
    draw: target => show(target, DayScreen, { forecast, source, active, date, day, details, hours }),
  };
}

interface InstallPrompt extends Event {
  prompt(): Promise<unknown> | void;
  userChoice: Promise<unknown>;
}

let bip: InstallPrompt | null = null; // a held `beforeinstallprompt`: one tap installs
let a2hsOff = false; // dismissed this visit, even if storage is not

window.addEventListener('beforeinstallprompt', e => {
  e.preventDefault();
  bip = e as InstallPrompt;
  if (state.data) render(state.data);
});
window.addEventListener('appinstalled', () => {
  a2hsOff = true;
  a2hsDrop();
});

function a2hsWanted() {
  try {
    if (localStorage.getItem(LS.a2hs) === 'no') return false;
  } catch (error) {
    warn('read prompt', error); /* blocked */
  }
  if (a2hsOff || matchMedia('(display-mode: standalone)').matches) return false;
  return !!bip || navigator.standalone === false;
}

function a2hsDrop() {
  const b = document.querySelector('.a2hs');
  if (b) b.remove();
}

function a2hsGo() {
  const e = bip;
  if (!e) {
    push('install');
    return;
  }
  // One prompt per event; the browser sends another if it will ask again.
  bip = null;
  e.prompt();
  e.userChoice.then(a2hsDrop, a2hsDrop);
}

function a2hsNo() {
  a2hsOff = true;
  try {
    localStorage.setItem(LS.a2hs, 'no');
  } catch (error) {
    warn('hide prompt', error); /* blocked: this visit only */
  }
  a2hsDrop();
}

/** The words the static page carries, in the chosen language -- and the
 *  switch to the other one. A reload rather than a re-render: every string is
 *  read when it is drawn, and the shell is in the service worker, so the
 *  round trip is the cache's. */
function applyLang() {
  document.documentElement.lang = LANG;
  document.title = t('app');
  const meta = document.querySelector('meta[name="apple-mobile-web-app-title"]');
  if (meta instanceof HTMLMetaElement) meta.content = t('app');
  // The name the home screen gives the app, if it is added from here.
  const manifest = document.querySelector('link[rel="manifest"]');
  if (EN && manifest instanceof HTMLLinkElement) manifest.href = 'manifest.webmanifest?lang=en';
  $('btn-refresh').textContent = t('refresh');
  $('close').setAttribute('aria-label', t('close'));
  $('pin').setAttribute('aria-label', t('gps'));
  const sr = document.querySelector('#content .sr');
  if (sr) sr.textContent = t('loading');
  const b = $('btn-lang');
  b.textContent = t('otherLang');
  b.lang = EN ? 'ru' : 'en';
  b.addEventListener('click', () => {
    const url = new URL(location.href);
    try {
      localStorage.setItem(LS.lang, b.lang);
      url.searchParams.delete('lang');
    } catch (error) {
      warn('save language', error);
      url.searchParams.set('lang', b.lang);
    }
    location.replace(url);
  });
}

function placeFromRow(row: HTMLLIElement): PlaceChoice | undefined {
  const { find, capital, saved, recent, slug } = row.dataset;
  const hit = capital
    ? (region ? regionalCapitals : capitals).find(c => c.slug === capital)
    : find !== undefined
      ? found[Number(find)]
      : undefined;
  if (hit) return { ...hit, adhoc: !hit.registered };
  if (saved) return savedPlaces().find(p => p.slug === saved);
  if (recent) return recentPlaces().find(p => p.slug === recent);
  return savedCities.find(p => p.slug === slug);
}

function boot() {
  applyLang();
  // Paint whatever we had last, immediately, before any network happens.
  restoreForecast();
  const unitButton = $('btn-units');
  const showUnit = () => {
    unitButton.textContent = units.temperature;
    unitButton.setAttribute('aria-description', '°' + units.temperature);
  };
  showUnit();
  unitButton.setAttribute('aria-label', t('units'));
  unitButton.addEventListener('click', () => {
    unitButton.focus({ preventScroll: true });
    push('units');
  });
  try {
    if (state.data) render(state.data);
  } catch (error) {
    warn('cached view', error); /* an older cache may be incomplete */
  }

  loadCities();
  bindSheets(screenSpec, name => {
    if (name !== 'place') return;
    cancelPlaceChoice();
    placeResults = null;
    resetSearch();
  });
  if (window.YW_DIAGNOSTICS) window.YW_DIAGNOSTICS.placeAttempts = placeAttempts;
  if (state.place || state.data) {
    void load();
  } else {
    $('hero').setAttribute('data-awaiting-place', '');
    $('city').textContent = t('place');
    show($('content'), UnavailableForecast, { awaitingPlace: true });
    $('btn-place').focus({ preventScroll: true });
    push('place');
  }
  const appearance = matchMedia('(prefers-color-scheme: light)');
  const syncThemeColor = () => setThemeColor(cssVar('--bg'));
  appearance.addEventListener('change', syncThemeColor);
  syncThemeColor();
  bindHourControls();
  window.addEventListener('resize', fitCity);
  window.addEventListener('storage', event => {
    if (event.key === LS.saved || event.key === LS.readings || event.key === null) {
      restoreSavedPlaces();
      refreshPlaceList();
    }
  });
  $('btn-refresh').addEventListener('click', refreshForecast);

  // One delegated listener on the screen shell, which never gets replaced --
  // everything inside it is rebuilt on every render.
  $('screen').addEventListener('click', e => {
    if (!(e.target instanceof Element)) return;
    if (e.target.closest('#place-action')) {
      if (pendingPlace) {
        cancelPlaceChoice();
        $('screen-title').focus({ preventScroll: true });
        showPlaceFeedback('');
      } else if (failedPlace) {
        $('screen-title').focus({ preventScroll: true });
        void selectPlace(failedPlace);
      }
      return;
    }
    if (e.target.closest('[data-act="geo"]')) {
      useGeolocation();
      return;
    }
    if (e.target.closest('#refresh-cities')) {
      void refreshSavedCities();
      return;
    }
    const src = e.target.closest('.src');
    if (src instanceof HTMLButtonElement) {
      if (src.disabled) return;
      chooseSource(src.dataset.src);
      // `render`, not just a redraw of this screen: it ends by refreshing
      // whatever screen is open, so one call keeps the detail and the forecast
      // underneath it on the same source. Redrawing only the screen left the
      // page behind it showing the source you had just switched away from,
      // which you would find on the way back.
      render(state.data);
      return;
    }
    if (e.target.closest('a')) return;
    const li = e.target.closest<HTMLLIElement>('li');
    if (!li) return;
    const place = placeFromRow(li);
    if (!place) return;
    if (e.target.closest('.bookmark')) {
      const result = toggleSavedPlace(place);
      if (result === 'full' && !pendingPlace && !failedPlace) showPlaceFeedback(t('savedFull'));
      else if (result) {
        if (result === 'saved' && state.place?.slug === place.slug && state.data) {
          keepReading(place, state.data);
          saveReadings();
        }
        if (!pendingPlace && !failedPlace) showPlaceFeedback('');
        $('saved-status').textContent = tf(result === 'saved' ? 'citySaved' : 'cityRemoved', placeName(place));
        refreshPlaceList();
      }
      return;
    }
    void selectPlace(place);
  });

  const searchInput = (e: Event) => {
    if (!(e.target instanceof HTMLInputElement) || e.target.id !== 'q' || (e instanceof InputEvent && e.isComposing))
      return;
    const v = e.target.value;
    const request = resetSearch(v);
    refreshPlaceList();
    if (searchMessage) searchTimer = setTimeout(() => doSearch(v.trim(), request), 260);
  };
  $('screen').addEventListener('input', searchInput);
  $('screen').addEventListener('compositionend', searchInput);
  $('screen').addEventListener('change', e => {
    if (e.target instanceof HTMLInputElement && e.target.closest('.unit-options')) {
      const id = e.target.id;
      setUnit(e.target.value);
      showUnit();
      if (state.data) render(state.data);
      document.getElementById(id)?.focus({ preventScroll: true });
      return;
    }
    if (e.target instanceof HTMLSelectElement && e.target.id === 'place-region')
      void browseRegion(e.target.value as Region | '');
  });
  // The strip is rebuilt with the hero on every render, so the listener lives
  // on a container that never gets replaced.
  $('content').addEventListener('click', e => {
    if (!(e.target instanceof Element)) return;
    const act = e.target.closest('[data-act]');
    if (act instanceof HTMLElement) {
      (act.dataset.act === 'a2hs' ? a2hsGo : a2hsNo)();
      return;
    }
    const day = e.target.closest('[data-day]');
    if (day instanceof HTMLButtonElement) {
      push('day', day.dataset.day);
      return;
    }
    const b = e.target.closest('.src');
    if (!(b instanceof HTMLButtonElement) || b.disabled) return;
    chooseSource(b.dataset.src);
    render(state.data); // already in the payload: no refetch
  });

  // Fresh data enters this app when you open it. So: refetch on every return
  // to the foreground, because that is the only moment we get.
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return;
    updateForecastTime();
    if (state.place || state.data) void load();
  });

  setInterval(updateForecastTime, 30000);

  window.addEventListener('online', () => {
    retryHeroArt();
    void loadCities(true);
    void reconnectForecast();
    updateForecastTime();
  });
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.addEventListener(
      'controllerchange',
      () => {
        // On first launch the weather may paint before the worker can cache it.
        warmHeroArt();
      },
      { once: true }
    );
    navigator.serviceWorker.register(BASE + 'sw.js', { scope: BASE }).catch(error => warn('install worker', error));
  }
  // Home-screen web apps are exempt from the 7-day ITP storage cap, so this
  // makes the cached forecast effectively permanent.
  if (navigator.storage && navigator.storage.persist) {
    navigator.storage.persist().catch(error => warn('persist storage', error));
  }
  // Quiet enough to ignore, present enough to answer "is my change live?"
  // without opening a terminal.
  if (window.YW_BUILD && window.YW_BUILD !== 'dev') {
    const b = document.createElement('button');
    b.className = 'build';
    b.title = window.YW_BUILD;
    b.textContent = /^[0-9a-f]{40}$/i.test(window.YW_BUILD) ? window.YW_BUILD.slice(0, 7) : window.YW_BUILD;
    // Tapping it loads the diagnostic. Deliberately the least discoverable
    // control in the app and deliberately not behind a URL: a home-screen web
    // app has one fixed `start_url` and no address bar to type into.
    //
    // Fetched rather than bundled, because it is the one feature here that is
    // allowed to need the network -- it exists to be run while someone is
    // looking at the phone. That keeps it out of the cold-load budget
    // entirely. See `static/debug.js`.
    b.addEventListener('click', () => {
      if (document.getElementById('dbg') || document.getElementById('dbg-js')) return;
      const s = document.createElement('script');
      s.id = 'dbg-js';
      s.src = BASE + 'debug.js?v=' + encodeURIComponent(window.YW_BUILD || '');
      s.onerror = () => s.remove();
      document.head.appendChild(s);
    });
    document.querySelector('.foot-links')?.append(b);
  }
}

function activeSource(forecast: Forecast) {
  const key = pickSource(forecast);
  return key ? forecast.sources[key] : undefined;
}

function activeWeather(forecast: Forecast) {
  return activeSource(forecast)?.current;
}

// Only the fixture build exposes these probes. The production bundle drops
// the block, so tests can exercise the real render path without shipping a
// second public interface.
if (import.meta.env.MODE === 'test') {
  Object.assign(window, {
    state,
    render,
    EN,
    LANG,
    STR,
    t,
    fmtT,
    COND,
    hourOf,
    cityHour,
    forecastTitle,
    weatherScene,
    precipitationMessage,
    chooseSource,
    pickSource,
    hoursOn,
    load,
    push,
    pop,
    pushMs,
    dragging,
    setSheet,
    sheetH,
    goDetent,
    dragBelongsToSheet,
    drawHours(hours: Hour[]) {
      show($('content'), HourlyForecast, { hours });
      observeHours();
    },
  });
  Object.defineProperties(window, {
    current: { get: () => current },
    asked: { get: () => asked },
  });
}

document.addEventListener('DOMContentLoaded', boot);
