import { warn } from './warn';
import { CLOCK_SKEW_MS, forecastNow, fetchedTime } from './clock.svelte';
import { SOURCES } from './api';
import type { Forecast, ForecastSource, Hour, SourceKey } from './api';
import { DOW, EN, LOCALE, MON, shortTime, t, tf } from './locale';
import { state } from './storage';

/** Today, as the *city* reckons it: `yyyy-mm-dd`. (`en-CA` formats that way.) */
function cityToday() {
  const tz = state.data && state.data.place && state.data.place.tz;
  try {
    return new Date(forecastNow()).toLocaleDateString('en-CA', { timeZone: tz || undefined });
  } catch (error) {
    warn('local day', error);
    return new Date(forecastNow()).toLocaleDateString('en-CA');
  }
}

/** Whole days from today to `iso`, in the city's clock. */
function daysFromToday(iso: string) {
  // Both ends parsed as UTC noon, so the answer is a count of calendar days
  // and no daylight-saving transition can round it to the wrong one.
  return Math.round((Date.parse(iso + 'T12:00:00Z') - Date.parse(cityToday() + 'T12:00:00Z')) / 86400000);
}

/* This used to take the row's *index* -- 0 was "Сегодня", 1 was "Завтра" --
 * and it was wrong in a way that only shows when you put two sources side by
 * side. The three do not agree on where their ten days start: Gismeteo's list
 * began on the 1st and Open-Meteo's on the 31st, so one screen called the 2nd
 * of August «Завтра» and the other called the same date «вс». Which of them
 * you believed depended on which tab you had open.
 *
 * The date is a fact and the position in an array is not. Same species as the
 * bug where the headline read the strip's first column and called it now. */
// `full`, for a sheet's title: a two-letter «пн» is a list cell, not a title.
function dayLabel(iso: string, full = false) {
  const d = new Date(iso + 'T12:00:00');
  const away = daysFromToday(iso);
  const f = (o: Intl.DateTimeFormatOptions) => d.toLocaleDateString(LOCALE, o);
  const w = full && f({ weekday: 'long' });
  const when =
    away === 0 ? t('today') : away === 1 ? t('tomorrow') : w ? w[0].toUpperCase() + w.slice(1) : DOW[d.getDay()];
  return { a: when, b: full ? f({ day: 'numeric', month: 'long' }) : `${d.getDate()} ${MON[d.getMonth()]}` };
}

function pickSource(d: Forecast) {
  const has = (k: SourceKey) => d.sources && d.sources[k] && d.sources[k].available;
  if (state.source && has(state.source)) return state.source;
  if (d.selected && has(d.selected)) return d.selected;
  return SOURCES.find(has) || null;
}

function hourOf(t?: string | null) {
  const m = /(?:^|T)(\d{1,2}):/.exec(t || '');
  return m ? parseInt(m[1], 10) : null;
}

/** The current hour where the weather is, not where the phone is. */
function cityHour() {
  const tz = state.data && state.data.place && state.data.place.tz;
  try {
    return parseInt(
      new Date().toLocaleString('en-GB', {
        timeZone: tz || undefined,
        hour: '2-digit',
        hour12: false,
      }),
      10
    );
  } catch (error) {
    warn('local hour', error);
    return new Date().getHours();
  }
}

type WetKind = 'rain' | 'snow' | 'mix' | 'hail';

const WET: Record<string, WetKind> = {
  drizzle: 'rain',
  'rain-light': 'rain',
  rain: 'rain',
  'rain-heavy': 'rain',
  thunder: 'rain',
  hail: 'hail',
  sleet: 'mix',
  'snow-light': 'snow',
  snow: 'snow',
  'snow-heavy': 'snow',
};

function wetOf(hour: Hour): WetKind | '' {
  return (
    WET[hour.icon || ''] ||
    ((hour.precip_mm ?? 0) >= 0.1 || (hour.precip_prob ?? 0) >= 40 ? ((hour.temp_c ?? 0) > 0 ? 'rain' : 'snow') : '')
  );
}

export interface Precipitation {
  kind: WetKind;
  text: string;
}

// A saved response retains the server status it had when downloaded.
export function outOfDate(at: string | undefined, stale = false, now = forecastNow()) {
  const age = now - fetchedTime(at);
  return stale || !Number.isFinite(age) || age < -CLOCK_SKEW_MS || age >= 3600000;
}

// Only Open-Meteo uses this window. Other providers may report an
// earlier forecast hour or an observation with a different validity period.
export function readingExpired(source?: SourceKey, epoch?: number | null, now = forecastNow()) {
  if (source !== 'openmeteo') return false;
  if (typeof epoch !== 'number' || !Number.isInteger(epoch)) return true;
  const age = now - epoch * 1000;
  return age < -CLOCK_SKEW_MS || age >= 3600000;
}

export function forecastExpired(data: Partial<Forecast>, view?: ForecastSource | null, now = forecastNow()) {
  return (
    outOfDate(data.fetched_at, data.health?.status === 'stale', now) ||
    readingExpired(view?.key, view?.current?.observed_epoch, now)
  );
}

function precipitationMessage(view: ForecastSource, data: Forecast): Precipitation | null {
  const now = forecastNow();
  const fetched = fetchedTime(data.fetched_at);
  const fresh = now >= fetched && !forecastExpired(data, view, now);
  // The report only contains local clock times. Anchor the interval to the
  // report's minute so both ends retain the right date across midnight.
  const tz = data.place?.tz || undefined;
  const localDate = (time: number) => new Date(time).toLocaleDateString('en-CA', { timeZone: tz });
  const today = localDate(now);
  const first = /^(.+?) с (\d{1,2}:\d\d) до (\d{1,2}:\d\d)$/i.exec((view.nowcast || '').replace(/\u2060/g, '').trim());
  const description = first?.[1] || '';
  const rain = /дожд|морос|ливен/i.test(description);
  const snow = /снег/i.test(description);
  const reportKind = /град/i.test(description)
    ? 'hail'
    : snow && (rain || /мокр/i.test(description))
      ? 'mix'
      : snow
        ? 'snow'
        : rain
          ? 'rain'
          : '';
  if (first && reportKind && fresh && !/(?:^|\s)(?:не|без)\s/i.test(description)) {
    const minutes = (time: string) => {
      const [hour, minute] = time.split(':').map(Number);
      return hour * 60 + minute;
    };
    const stamp = new Date(fetched).toLocaleTimeString('en-GB', { timeZone: tz, hour: '2-digit', minute: '2-digit' });
    const reportClock = minutes(stamp);
    const start = ((minutes(first[2]) - reportClock + 2160) % 1440) - 720;
    const length = (minutes(first[3]) - minutes(first[2]) + 1440) % 1440;
    const elapsed = (now - Math.floor(fetched / 60000) * 60000) / 60000;
    if (length && elapsed < start + length) {
      if (elapsed >= start) return { kind: reportKind, text: t(reportKind + 'Now') };
      const tomorrow = reportClock + start >= 1440 && reportClock + elapsed < 1440;
      const text = tf(reportKind + (tomorrow ? 'Tomorrow' : 'From'), first[2]);
      return { kind: reportKind, text };
    }
  }
  const currentKind = WET[view.current?.icon || ''];
  if (fresh && currentKind) return { kind: currentKind, text: t(currentKind + 'Now') };

  const hour = (view.hourly || []).find(
    h =>
      h.at != null &&
      h.at * 1000 + 3600000 > now &&
      (fresh || h.at * 1000 > now) &&
      h.at * 1000 < now + 86400000 &&
      wetOf(h)
  );
  if (hour?.at == null) return null;
  const kind = wetOf(hour);
  if (!kind) return null;
  const possible = !WET[hour.icon || ''] && !((hour.precip_mm ?? 0) >= 0.1);
  if (hour.at * 1000 <= now) {
    return { kind, text: t(kind + (possible ? 'PossibleNow' : 'Now')) };
  }
  const tomorrow = localDate(hour.at * 1000) !== today;
  const timing = possible ? (tomorrow ? 'PossibleTomorrow' : 'Possible') : tomorrow ? 'Tomorrow' : 'From';
  return { kind, text: tf(kind + timing, shortTime(hour.time)) };
}

function hoursBetween(left: Hour, right: Hour) {
  if (left.at != null && right.at != null) return (right.at - left.at) / 3600;
  const start = hourOf(left.time),
    end = hourOf(right.time);
  return start == null || end == null ? null : (end - start + 24) % 24;
}

function usesThreeHourCadence(hours: Hour[]) {
  const gaps = hours.slice(1).map((hour, i) => hoursBetween(hours[i], hour));
  return gaps.includes(3) && gaps.every(gap => gap != null && gap > 0 && gap % 3 === 0);
}

function precipitationRail(list: Hour[], step: number) {
  const runs: { kind: WetKind; start: number; end: number }[] = [];
  for (const [i, hour] of list.entries()) {
    const kind = wetOf(hour);
    if (!kind) continue;
    const previous = list[i - 1];
    const last = runs.at(-1);
    const adjacent = previous && hoursBetween(previous, hour) === step;
    if (adjacent && last?.kind === kind && last.end === i) {
      last.end++;
    } else {
      runs.push({ kind, start: i, end: i + 1 });
    }
  }
  return runs;
}

function dayOn(view: ForecastSource | undefined, date: string) {
  return ((view && view.daily) || []).find(d => d.date === date) || null;
}

/** The hours belonging to one calendar day, for the sources that can say.
 *
 *  Open-Meteo includes the date in its display label. For a UTC timestamp,
 *  resolve the date in the city's zone. Older cached hours can carry only a
 *  bare wall-clock label, so they stay out of a specific day's chart.
 */
function hoursOn(hours: Hour[], date: string, tz?: string) {
  let formatter: Intl.DateTimeFormat | null | undefined;
  return (hours || []).filter(h => {
    if (typeof h.time === 'string' && h.time.length >= 10 && h.time.includes('T')) {
      return h.time.slice(0, 10) === date;
    }
    if (h.at == null || !Number.isFinite(h.at)) return false;
    if (formatter === null) return false;
    try {
      formatter ??= new Intl.DateTimeFormat('en-CA', { timeZone: tz || undefined });
    } catch (error) {
      warn('filter hours', error);
      formatter = null;
      return false;
    }
    const instant = new Date(h.at * 1000);
    return Number.isFinite(instant.getTime()) && formatter.format(instant) === date;
  });
}

export interface HourlyOptions {
  markNow?: boolean;
  limit?: number;
  step?: number;
  title?: string;
}

export function chart(hours: Hour[], options: HourlyOptions = {}) {
  const list = hours
    .slice(0, options.limit || 24)
    .filter((hour): hour is Hour & { temp_c: number } => hour.temp_c != null);
  if (list.length < 2) return null;

  const column = 100,
    top = 9,
    bottom = 43,
    height = 50;
  const temps = list.map(hour => hour.temp_c);
  const lo = Math.min(...temps),
    hi = Math.max(...temps);
  // Keep a one-degree change from filling the vertical band.
  const span = Math.max(hi - lo, 6);
  const minimum = (hi + lo - span) / 2;
  const width = list.length * column;
  const points = list.map((hour, index) => [
    index * column + column / 2,
    bottom - ((hour.temp_c - minimum) / span) * (bottom - top),
  ]);
  const edges = [[0, points[0][1]], ...points, [width, points[points.length - 1][1]]];
  const line = edges.map(([x, y]) => `${x},${y.toFixed(1)}`).join(' ');
  const nowHour = cityHour();
  const sec = forecastNow() / 1000;
  const atNow = list.findLastIndex(hour => hour.at != null && hour.at <= sec && sec - hour.at < 3600);
  const columns = list.map((hour, index) => ({
    hour,
    wet: wetOf(hour),
    // A cached timestamp is authoritative across days. Only undated series
    // can use the clock label as a fallback.
    now:
      options.markNow !== false &&
      (hour.at != null ? index === atNow : nowHour !== null && hourOf(hour.time) === nowHour),
  }));
  return {
    width,
    height,
    points,
    line,
    columns,
    area: `0,${height} ${line} ${width},${height}`,
    runs: precipitationRail(list, options.step || 1),
  };
}

export function forecastTitle(days: number) {
  return EN ? `${days}-day forecast` : `Прогноз на ${days} ${days < 2 ? 'день' : days < 5 ? 'дня' : 'дней'}`;
}

export {
  cityHour,
  hourOf,
  cityToday,
  dayLabel,
  pickSource,
  precipitationMessage,
  usesThreeHourCadence,
  dayOn,
  hoursOn,
};
