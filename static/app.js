/* CM Weather -- the front end.
 *
 * Design constraint that shapes everything below: **an iOS PWA cannot refresh
 * in the background. At all.** Background Sync, Periodic Background Sync and
 * Background Fetch are all unsupported, and silent push is prohibited by
 * design -- a service worker that takes a push without showing a notification
 * has its subscription revoked after three strikes.
 *
 * That is not a limitation you engineer around. It is one you design *for*.
 * So: render the cached payload instantly, fetch in the background, re-render
 * when it lands, and put the timestamp somewhere you cannot miss it. The app
 * never pretends the number on screen is newer than it is.
 */
'use strict';

const BASE = (window.YW_BASE || '') + '/';
const PRECISION = window.YW_PRECISION || 2;
const $ = (id) => document.getElementById(id);

const LS = { place: 'yw.place', payload: 'yw.payload', source: 'yw.source',
             lang: 'yw.lang' };

/* ---- language: Russian or English, chosen on the device ---------------------
 * The footer's switch, else the browser's first preference that is one of the
 * two, else English; `?lang=` sets it from a link. Nothing about the choice
 * goes upstream (invariant 5), so the sources' Russian reaches an English
 * screen as what it *means*, never as a translation. DECISIONS.md §36.
 */
const LANG = (() => {
  const q = new URLSearchParams(location.search).get('lang');
  if (q === 'ru' || q === 'en') {
    try { localStorage.setItem(LS.lang, q); } catch { /* link still works */ }
    return q;
  }
  try {
    const v = localStorage.getItem(LS.lang);
    if (v === 'ru' || v === 'en') return v;
  } catch (e) { /* private mode: detection still works */ }
  for (const l of navigator.languages || [navigator.language]) {
    const p = String(l || '').slice(0, 2).toLowerCase();
    if (p === 'ru' || p === 'en') return p;
  }
  return 'en';
})();
const EN = LANG === 'en' ? 1 : 0;

// Every string the interface says, both languages side by side; a test reads
// it back from the running page.
const STR = {
  app: ['Погода', 'Weather'],
  loading: ['Загружаем погоду…', 'Loading the weather…'],
  refresh: ['Обновить', 'Refresh'],
  close: ['Закрыть', 'Close'],
  gps: ['по геолокации', 'by location'],
  otherLang: ['English', 'Русский'],
  today: ['Сегодня', 'Today'],
  tomorrow: ['Завтра', 'Tomorrow'],
  // Capitalised: it stands where a time does, as a column's name, and in
  // lower case beside «08:00» it read as a word that had lost its sentence.
  now: ['Сейчас', 'Now'],
  updatedAt: ['обновлено в %1', 'updated at %1'],
  minAgo: ['%1 мин назад · %2', '%1 min ago · %2'],
  hAgo: ['%1 ч назад · %2', '%1 h ago · %2'],
  noData: ['нет данных', 'no data'],
  rainNow: ['Сейчас дождь', 'Raining now'],
  rainFrom: ['Дождь с %1', 'Rain from %1'],
  rainTomorrow: ['Завтра дождь с %1', 'Rain tomorrow from %1'],
  rainPossible: ['Возможен дождь с %1', 'Rain possible from %1'],
  rainPossibleNow: ['Возможен дождь', 'Rain possible'],
  rainPossibleTomorrow: ['Завтра возможен дождь с %1', 'Rain possible tomorrow from %1'],
  snowNow: ['Сейчас снег', 'Snowing now'],
  snowFrom: ['Снег с %1', 'Snow from %1'],
  snowTomorrow: ['Завтра снег с %1', 'Snow tomorrow from %1'],
  snowPossible: ['Возможен снег с %1', 'Snow possible from %1'],
  snowPossibleNow: ['Возможен снег', 'Snow possible'],
  snowPossibleTomorrow: ['Завтра возможен снег с %1', 'Possible snow tomorrow, %1'],
  mixNow: ['Сейчас мокрый снег', 'Sleet now'],
  mixFrom: ['Мокрый снег с %1', 'Sleet from %1'],
  mixTomorrow: ['Завтра мокрый снег с %1', 'Sleet tomorrow from %1'],
  hailNow: ['Сейчас град', 'Hail now'],
  hailFrom: ['Град с %1', 'Hail from %1'],
  hailTomorrow: ['Завтра град с %1', 'Hail tomorrow from %1'],
  previousHours: ['Предыдущие часы', 'Previous hours'],
  nextHours: ['Следующие часы', 'Next hours'],
  hourly: ['По часам', 'Hourly'],
  threeHourly: ['Прогноз каждые 3 часа', 'Forecast every 3 hours'],
  details: ['Подробности', 'Details'],
  parts: ['По времени суток', 'Through the day'],
  feelsLike: ['ощущается как %1', 'feels like %1'],
  feels: ['ощущается %1', 'feels %1'],
  gustsTo: ['порывы до %1', 'gusts to %1'],
  noWeather: ['Погоду сейчас получить не удалось.', 'The weather could not be fetched just now.'],
  degraded: ['неполные данные', 'incomplete data'],
  stale: ['устарело', 'out of date'],
  down: ['нет данных', 'no data'],
  whatsWrong: ['Что не так', 'What is wrong'],
  geoNone: ['Геолокация недоступна в этом браузере.', 'Location is not available in this browser.'],
  geoDenied: ['Доступ к геолокации запрещён. Разрешите его в настройках Safari.',
              'Location access is off. Allow it in Safari’s settings.'],
  geoFail: ['Не удалось определить местоположение.', 'Could not determine your location.'],
  place: ['Местоположение', 'Location'],
  expandSheet: ['Развернуть панель', 'Expand panel'],
  collapseSheet: ['Свернуть панель', 'Collapse panel'],
  search: ['Найти город…', 'Find a city…'],
  searching: ['Ищем город…', 'Searching…'],
  searchFailed: ['Поиск пока недоступен. Попробуйте ещё раз.', 'Search is unavailable. Try again.'],
  placeLoading: ['Загружаем прогноз…', 'Loading forecast…'],
  placeFailed: ['Не удалось загрузить прогноз для этого места. Попробуйте ещё раз.',
                'Could not load the forecast for this place. Try again.'],
  sources: ['Источники прогноза', 'Forecast sources'],
  myLoc: ['Моё местоположение', 'My location'],
  on: ['включено', 'on'],
  found: ['Найдено', 'Results'],
  foundCount: ['Результатов: %1', 'Results: %1'],
  nothing: ['Ничего не найдено', 'Nothing found'],
  cities: ['Города', 'Cities'],
  wind: ['Ветер', 'Wind'],
  humidity: ['Влажность', 'Humidity'],
  pressure: ['Давление', 'Pressure'],
  sunrise: ['Восход', 'Sunrise'],
  sunset: ['Закат', 'Sunset'],
  uv: ['УФ-индекс', 'UV index'],
  water: ['Вода', 'Water'],
  feelsRange: ['Ощущается как', 'Feels like'],
  avg: ['Средняя за сутки', 'Daily mean'],
  gusts: ['Порывы', 'Gusts'],
  precip: ['Осадки', 'Precipitation'],
  precipProb: ['Вероятность осадков', 'Chance of precipitation'],
  snow: ['Снег', 'Snow'],
  snowDepth: ['Высота снега', 'Snow depth'],
  kp: ['Геомагнитная активность', 'Geomagnetic activity'],
  daylight: ['Долгота дня', 'Daylight'],
  magnetic: ['Магнитное поле', 'Magnetic field'],
  ms: ['м/с', 'm/s'],
  mm: ['мм', 'mm'],
  mmHg: ['мм', 'mmHg'],
  cm: ['см', 'cm'],
  dayNoData: ['У источника «%1» нет данных на этот день.<br>Попробуйте другой источник выше.',
              '%1 has nothing for this day.<br>Try another source above.'],
  dayOnlyRange: ['Этот источник даёт на этот день только максимум и минимум.',
                 'For this day this source gives only the high and the low.'],
};
const t = (k) => (STR[k] || [k, k])[EN];
const tf = (k, ...a) => t(k).replace(/%(\d)/g, (_, i) => a[i - 1]);

// A condition, in English, is named from its icon key: the reading of the
// source's phrase that the server has already checked.
const COND = { 'clear': 'Clear', 'partly': 'Partly cloudy', 'cloudy': 'Cloudy',
  'overcast': 'Overcast', 'fog': 'Fog', 'drizzle': 'Drizzle', 'rain-light': 'Light rain',
  'rain': 'Rain', 'rain-heavy': 'Heavy rain', 'thunder': 'Thunderstorm', 'hail': 'Hail',
  'sleet': 'Sleet', 'snow-light': 'Light snow', 'snow': 'Snow', 'snow-heavy': 'Heavy snow' };
const cond = (x) => (!x ? '' : !EN ? x.condition || ''
  : COND[String(x.icon || '').replace('-night', '')] || '');
// The server's own words, Russian in, English out; the rest stays as said.
const RU_EN = { 'Яндекс': 'Yandex', 'утро': 'morning', 'день': 'afternoon',
  'вечер': 'evening', 'ночь': 'night', 'нет данных': 'no data',
  'не прочиталось': 'unreadable', 'заблокирован': 'blocked', 'не найдено': 'not found',
  'слишком часто': 'too many requests', 'сбой источника': 'source error',
  'недоступен': 'unavailable', 'нет ответа': 'no answer', 'другой город': 'wrong place',
  'нет города': 'city not covered', 'Нет сети и нет кэша': 'Offline, and nothing cached',
  'Ни один источник не отвечает, кэш пуст': 'No source is answering, and nothing is cached',
  'Слишком много запросов — попробуйте через минуту': 'Too many requests — try again in a minute' };
const en = (v) => (EN && v && RU_EN[v]) || v;
// The day's length and the magnetic field, as a source words them.
const MAG = { 'слабая буря': 'Minor storm', 'умеренная буря': 'Moderate storm',
  'сильная буря': 'Strong storm', 'очень сильная буря': 'Severe storm' };
function enValue(k, v) {
  if (!EN || !v) return v;
  if (k === 'daylight') {
    const m = /^(\d+)\s*ч\s*(\d+)\s*мин$/.exec(v);
    return m ? `${m[1]} h ${m[2]} min` : null;
  }
  // `c` is Latin in Yandex's «cлабая»: read as the letter it looks like.
  return MAG[v.toLowerCase().replace(/c/g, 'с')] || null;
}
/** A warning from the server, in English where it is one of the known ones. */
function warnText(w) {
  if (!EN) return w;
  const old = /^Данные устарели на (\d+) мин — ни один источник сейчас не отвечает$/.exec(w);
  if (old) return `Data is ${old[1]} min old — no source is answering right now`;
  const fb = /^(.+?): все поля получены запасным способом/.exec(w);
  if (fb) return `${en(fb[1])}: every field came from a fallback — the page has probably `
    + 'changed. The data still agrees, but the parser needs a look.';
  return en(w);
}
/** A place's name in the language on screen. */
const placeName = (p) => (!p ? '' : EN && p.name_en || p.name || '');

// `source` is the user's *preference*, remembered across cities and launches.
// It is not necessarily what is on screen: if the preferred source has no data
// for the city you just picked, we show one that does and leave the preference
// alone, so going back to a city it covers restores your choice.
let state = { place: null, data: null, source: null };

/* ------------------------------------------------------------------ utils */

const fmtT = (v) => {
  if (v === null || v === undefined) return '—';
  const m = Math.round(Math.abs(v));
  return (m && v > 0 ? '+' : m && v < 0 ? '−' : '') + m + '°';
};

const icon = (key, cls) =>
  `<svg class="${cls || ''}" aria-hidden="true"><use href="#i-${key || 'unknown'}"></use></svg>`;

const DOW = EN ? ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
  : ['Вс', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб'];
const MON = EN ? ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep',
                  'Oct', 'Nov', 'Dec']
  : ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
// en-GB: day before month, and a 24-hour clock, like the Russian screen.
const LOCALE = EN ? 'en-GB' : 'ru-RU';

/** Today, as the *city* reckons it: `yyyy-mm-dd`. (`en-CA` formats that way.) */
function cityToday() {
  const tz = state.data && state.data.place && state.data.place.tz;
  try {
    return new Date().toLocaleDateString('en-CA', { timeZone: tz || undefined });
  } catch {
    return new Date().toLocaleDateString('en-CA');
  }
}

/** Whole days from today to `iso`, in the city's clock. */
function daysFromToday(iso) {
  // Both ends parsed as UTC noon, so the answer is a count of calendar days
  // and no daylight-saving transition can round it to the wrong one.
  return Math.round((Date.parse(iso + 'T12:00:00Z')
                     - Date.parse(cityToday() + 'T12:00:00Z')) / 86400000);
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
function dayLabel(iso, full) {
  const d = new Date(iso + 'T12:00:00');
  const away = daysFromToday(iso);
  const f = (o) => d.toLocaleDateString(LOCALE, o);
  const w = full && f({ weekday: 'long' });
  const when = away === 0 ? t('today') : away === 1 ? t('tomorrow')
    : w ? w[0].toUpperCase() + w.slice(1) : DOW[d.getDay()];
  return { a: when, b: full ? f({ day: 'numeric', month: 'long' })
                            : `${d.getDate()} ${MON[d.getMonth()]}` };
}

function ago(iso) {
  const t = new Date(iso).getTime();
  if (!isFinite(t)) return '';
  const m = Math.max(0, Math.round((Date.now() - t) / 60000));
  const hhmm = new Date(t).toLocaleTimeString(LOCALE,
    { hour: '2-digit', minute: '2-digit' });
  if (m < 1) return tf('updatedAt', hhmm);
  if (m < 60) return tf('minAgo', m, hhmm);
  return tf('hAgo', Math.round(m / 60), hhmm);
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
}

const num = (v) => (Math.round(v * 10) / 10).toString().replace('.', EN ? '.' : ',');
const shortTime = (t) => (t || '').includes('T') ? t.slice(11, 16) : (t || '');
const WIND_DIRECTIONS = {
  'северный': ['С', 'N', 'north'],
  'северо-восточный': ['СВ', 'NE', 'northeast'],
  'восточный': ['В', 'E', 'east'],
  'юго-восточный': ['ЮВ', 'SE', 'southeast'],
  'южный': ['Ю', 'S', 'south'],
  'юго-западный': ['ЮЗ', 'SW', 'southwest'],
  'западный': ['З', 'W', 'west'],
  'северо-западный': ['СЗ', 'NW', 'northwest'],
};
const shortDir = (d) => d === 'штиль' ? (EN ? 'calm' : d)
  : WIND_DIRECTIONS[d]?.[EN] || d || '';

/* --------------------------------------------------------------- rendering */

function chooseSource(key) {
  state.source = key;
  try { localStorage.setItem(LS.source, key); } catch (e) { /* private mode */ }
}

function pickSource(d) {
  const order = window.YW_SOURCES || ['yandex', 'gismeteo', 'openmeteo'];
  const has = (k) => d.sources && d.sources[k] && d.sources[k].available;
  if (state.source && has(state.source)) return state.source;
  if (d.selected && has(d.selected)) return d.selected;
  return order.find(has) || null;
}

/** @typedef {'day' | 'dawn' | 'dusk' | 'night'} SceneLight */
/** @param {{sunlight?: [number, SceneLight | null][], night?: boolean}} d */
function cityLight(d) {
  const now = Date.now() / 1000;
  let light;
  for (const [since, phase] of d.sunlight || []) {
    if (since > now) break;
    light = phase;
  }
  return light || (d.night ? 'night' : 'day');
}

/**
 * @param {{icon?: string, condition?: string, temp_c?: number, wind_ms?: number}} forecast
 * @param {SceneLight} light
 */
function weatherScene(forecast, light, temperature = forecast.temp_c) {
  const sky = (forecast.icon || '').replace(/-night$/, '');
  const windy = forecast.wind_ms >= 10.8;
  switch (sky) {
    case 'thunder': return 'thunderstorm';
    case 'hail': return 'hail';
    case 'sleet':
    case 'freezing': return 'sleet';
    case 'fog': return 'fog';
    case 'snow-light':
    case 'snow':
    case 'snow-heavy':
    case 'heavy-snow':
      return windy || /метел|поз[её]м/i.test(forecast.condition || '') ? 'blizzard' : 'snow';
    case 'drizzle':
    case 'rain-light': return 'drizzle';
    case 'rain-heavy':
    case 'heavy-rain': return light === 'night' ? 'night-rain' : 'showers';
    case 'rain': return light === 'night' ? 'night-rain' : 'rain';
    case 'overcast': return windy ? 'wind' : 'overcast';
    case 'clear':
    case 'partly':
    case 'cloudy':
      if (windy) return 'wind';
      if (light === 'dawn' || light === 'dusk') return light;
      if (light === 'night') return sky === 'clear' ? 'clear-night' : 'cloudy-night';
      if (temperature >= 32) return 'heat';
      if (Number.isFinite(temperature) && temperature <= -2) return 'frost';
      return sky === 'clear' ? 'clear-day' : 'partly-cloudy';
    default: return windy ? 'wind' : '';
  }
}

const sceneUrl = (scene) => BASE + (scene ? `scenes/v2/${scene}.webp` : 'clouds.avif');
const paintedNight = new Set(['clear-night', 'cloudy-night', 'night-rain', 'thunderstorm']);
let artRequest;

async function heroPicture(scene) {
  const art = new Image(1100, 1100);
  art.id = 'sky-art';
  art.className = 'sky-art';
  art.alt = '';
  art.decoding = 'async';
  art.src = sceneUrl(scene);
  await art.decode();
  return art;
}

async function paintHero(scene, night = false) {
  const dim = night && !paintedNight.has(scene);
  if (artRequest?.scene === scene && artRequest.dim === dim) return;
  const request = artRequest = { scene, dim };
  const hero = $('hero');
  if (hero.dataset.scene !== scene) {
    // Decode the incoming illustration before changing the ink underneath it.
    // Discard an image that finishes after a different source or city won.
    let art;
    try {
      art = await heroPicture(scene);
    } catch {
      if (artRequest !== request || !scene) return;
      scene = '';
      if (hero.dataset.scene !== scene) {
        try { art = await heroPicture(scene); } catch { return; }
      }
    }
    if (artRequest !== request) return;
    if (art) $('sky-art').replaceWith(art);
    hero.dataset.scene = scene;
  }
  hero.toggleAttribute('data-low-light', night && !paintedNight.has(scene));
}

function refreshHeroArt(d, forecast) {
  if (!forecast) { paintHero(''); return; }
  const light = cityLight(d);
  paintHero(weatherScene(forecast, light), light === 'night');
}

function sourceStrip(d, active, date) {
  const order = window.YW_SOURCES || ['yandex', 'gismeteo', 'openmeteo'];
  const tabs = order.map((k) => {
    const s = (d.sources || {})[k];
    if (!s) return '';
    // The temperature on each tab is the whole point of having three: you see
    // the disagreement without switching, and judge it yourself. An
    // unavailable source keeps its seat, greyed, with the short reason -- a
    // tab that vanishes teaches you nothing.
    // On a day's sheet, that day's range: "+9°" now beside a sheet about
    // Thursday's +22° compared the wrong two things.
    const day = date && dayOn(s, date);
    const val = !s.available ? (en(s.reason) || t('noData'))
      : date ? (day ? `${fmtT(day.temp_max_c)} / ${fmtT(day.temp_min_c)}` : '—')
      : s.current && s.current.temp_c != null ? fmtT(s.current.temp_c) : t('noData');
    return `<button class="src ${k === active ? 'sel' : ''}" data-src="${esc(k)}"
      aria-pressed="${k === active}" ${s.available ? '' : 'disabled'}
      title="${esc(en(s.reason) || '')}">${esc(en(s.label))}<b>${esc(val)}</b></button>`;
  }).join('');
  return `<div class="srcs" role="group" aria-label="${t('sources')}">${tabs}</div>`;
}

function forecastPosition(container) {
  const focused = document.activeElement;
  const focus = container.contains(focused) ? focused : null;
  const hours = container.querySelector('.hours');
  return { focus, left: hours?.scrollLeft || 0, key: container.dataset.forecastKey };
}

function restoreForecastPosition(container, position, key) {
  container.dataset.forecastKey = key;
  if (!position) return;
  const strip = container.querySelector('.hours');
  if (strip && position.key === key) strip.scrollLeft = position.left;
  const focus = position.focus;
  if (!focus || focus.isConnected) return;
  const { src, day, hourStep } = focus.dataset;
  let target;
  if (src) target = container.querySelector(`.src[data-src="${CSS.escape(src)}"]:enabled`)
    || container.querySelector('.src.sel:enabled');
  if (day) target = container.querySelector(`[data-day="${CSS.escape(day)}"]`)
    || container.querySelector('.src.sel:enabled');
  if (hourStep) target = container.querySelector(`[data-hour-step="${CSS.escape(hourStep)}"]:enabled`) || strip;
  if (focus.classList.contains('hours')) target = strip;
  target?.focus({ preventScroll: true });
}

/* ---- the hourly curve ------------------------------------------------------
 * A row of numbers has to be read one at a time; a line is understood at a
 * glance, and "is it getting warmer or colder" is the actual question. The
 * label rides the curve rather than sitting in a fixed row, so the shape is
 * legible even before you read a single figure.
 *
 * The stroke runs through a vertical gradient -- warm at the top of the band,
 * cool at the bottom -- so colour reinforces height instead of decorating it.
 */
function hourOf(t) {
  const m = /(?:^|T)(\d{1,2}):/.exec(t || '');
  return m ? parseInt(m[1], 10) : null;
}

/** The current hour where the weather is, not where the phone is. */
function cityHour() {
  const tz = state.data && state.data.place && state.data.place.tz;
  try {
    return parseInt(new Date().toLocaleString('en-GB', {
      timeZone: tz || undefined, hour: '2-digit', hour12: false }), 10);
  } catch {
    return new Date().getHours();
  }
}

const WET = {
  drizzle: 'rain', 'rain-light': 'rain', rain: 'rain', 'rain-heavy': 'rain',
  thunder: 'rain', hail: 'hail', sleet: 'mix',
  'snow-light': 'snow', snow: 'snow', 'snow-heavy': 'snow',
};

function wetOf(hour) {
  return WET[hour.icon] || (hour.precip_mm >= 0.1 || hour.precip_prob >= 40
    ? (hour.temp_c > 0 ? 'rain' : 'snow') : '');
}

function precipitationMessage(view, data) {
  const now = Date.now();
  const fetched = Date.parse(data.fetched_at);
  const age = now - fetched;
  const fresh = age >= 0 && age < 3600000;
  // The report only contains local clock times. Anchor the interval to the
  // report's minute so both ends retain the right date across midnight.
  const tz = data.place?.tz || undefined;
  const localDate = (time) => new Date(time).toLocaleDateString('en-CA', { timeZone: tz });
  const today = localDate(now);
  const first = /^(.+?) с (\d{1,2}:\d\d) до (\d{1,2}:\d\d)$/i.exec(
    (view.nowcast || '').replace(/\u2060/g, '').trim());
  const description = first?.[1] || '';
  const rain = /дожд|морос|ливен/i.test(description);
  const snow = /снег/i.test(description);
  const reportKind = /град/i.test(description) ? 'hail'
    : snow && (rain || /мокр/i.test(description)) ? 'mix'
    : snow ? 'snow' : rain ? 'rain' : '';
  if (first && reportKind && fresh && !/(?:^|\s)(?:не|без)\s/i.test(description)) {
    const minutes = (time) => time.split(':').reduce((h, m) => +h * 60 + +m);
    const stamp = new Date(fetched).toLocaleTimeString('en-GB',
      { timeZone: tz, hour: '2-digit', minute: '2-digit' });
    const reportClock = minutes(stamp);
    const start = (minutes(first[2]) - reportClock + 2160) % 1440 - 720;
    const length = (minutes(first[3]) - minutes(first[2]) + 1440) % 1440;
    const elapsed = (now - Math.floor(fetched / 60000) * 60000) / 60000;
    if (length && elapsed < start + length) {
      if (elapsed >= start) return { kind: reportKind, text: t(reportKind + 'Now') };
      const tomorrow = reportClock + start >= 1440 && reportClock + elapsed < 1440;
      const text = tf(reportKind + (tomorrow ? 'Tomorrow' : 'From'), first[2]);
      return { kind: reportKind, text };
    }
  }
  const currentKind = WET[view.current?.icon];
  if (fresh && currentKind) return { kind: currentKind, text: t(currentKind + 'Now') };

  const hour = (view.hourly || []).find((h) => h.at != null && h.at * 1000 + 3600000 > now
    && h.at * 1000 < now + 86400000 && wetOf(h));
  if (!hour) return null;
  const kind = wetOf(hour);
  const possible = !WET[hour.icon] && !(hour.precip_mm >= 0.1);
  if (hour.at * 1000 <= now) {
    return { kind, text: t(kind + (possible ? 'PossibleNow' : 'Now')) };
  }
  const tomorrow = localDate(hour.at * 1000) !== today;
  const timing = possible ? (tomorrow ? 'PossibleTomorrow' : 'Possible')
    : (tomorrow ? 'Tomorrow' : 'From');
  return { kind, text: tf(kind + timing, shortTime(hour.time)) };
}

function hoursBetween(left, right) {
  if (left.at != null && right.at != null) return (right.at - left.at) / 3600;
  const start = hourOf(left.time), end = hourOf(right.time);
  return start == null || end == null ? null : (end - start + 24) % 24;
}

function usesThreeHourCadence(hours) {
  const gaps = hours.slice(1).map((hour, i) => hoursBetween(hours[i], hour));
  return gaps.includes(3) && gaps.every((gap) => gap > 0 && gap % 3 === 0);
}

function precipitationRail(list, step) {
  const runs = [];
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
  return runs.map(({ kind, start, end }) =>
    `<div class="wet-run" data-kind="${kind}" data-start="${start}" data-end="${end}"
      style="--wet-start:${start};--wet-hours:${end - start}" aria-hidden="true">
      <span>${icon('rail-' + kind)}</span></div>`).join('');
}

function updateHourEdges(strip) {
  const left = strip.scrollLeft;
  const right = left + strip.clientWidth;
  const grid = strip.firstElementChild;
  const width = grid.querySelector('.hour').getBoundingClientRect().width;
  const first = Math.ceil((left - 1) / width);
  const last = Math.floor((right + 1) / width);
  for (const [i, hour] of grid.querySelectorAll('.hour').entries()) {
    hour.toggleAttribute('data-partial', i < first || i >= last);
  }
  for (const run of grid.querySelectorAll('.wet-run')) {
    const visible = Math.min(right, run.offsetLeft + run.offsetWidth) - Math.max(left, run.offsetLeft);
    run.toggleAttribute('data-mark', visible >= 26);
    run.style.setProperty('--lead', Math.max(0, left - run.offsetLeft) + 'px');
  }
  const back = strip.parentElement.querySelector('[data-hour-step="-1"]');
  const next = strip.parentElement.querySelector('[data-hour-step="1"]');
  const focused = document.activeElement;
  back.disabled = left <= 1;
  next.disabled = strip.scrollWidth - right <= 1;
  if (focused === back && back.disabled && !next.disabled) next.focus({ preventScroll: true });
  if (focused === next && next.disabled && !back.disabled) back.focus({ preventScroll: true });
}

const hourObserver = new ResizeObserver((entries) => {
  for (const { target: strip } of entries) {
    if (strip.isConnected && strip.clientWidth) updateHourEdges(strip);
  }
});

function observeHours() {
  hourObserver.disconnect();
  for (const strip of document.querySelectorAll('.hourly .hours')) {
    hourObserver.observe(strip);
  }
}

function hourlyBlock(hours, opts) {
  // `markNow` is false on a day-detail screen for any day but today. Without
  // it the strip labels 14:00 next Thursday "сейчас", because the only test
  // was that the hour number matched -- the same class of mistake as comparing
  // two times without saying which day they are on, which `series.py` exists
  // to stop happening on the server.
  const o = opts || {};
  const markNow = o.markNow !== false;
  const list = (hours || []).slice(0, o.limit || 24).filter((h) => h.temp_c != null);
  if (list.length < 2) return '';

  const W = 100, TOP = 9, BOT = 43, H = 50;
  // 6° of band at least, centred: fitted, a 1° step filled all 40px and ran
  // through the next label, and a flat day lay on the floor.
  const temps = list.map((h) => h.temp_c);
  const lo = Math.min(...temps), hi = Math.max(...temps);
  const span = Math.max(hi - lo, 6), min = (hi + lo - span) / 2;
  const y = (t) => BOT - ((t - min) / span) * (BOT - TOP);
  const width = list.length * W;

  const pts = list.map((h, i) => [i * W + W / 2, y(h.temp_c)]);
  // Cover the first and last half-column. Only the dated samples get dots.
  const edgePoints = [[0, pts[0][1]], ...pts, [width, pts.at(-1)[1]]];
  const line = edgePoints.map(([x, y]) => `${x},${y.toFixed(1)}`).join(' ');
  const area = `0,${H} ${line} ${width},${H}`;
  const rail = precipitationRail(list, o.step || 1);
  const svg = `<svg class="hcurve" width="${width}" height="${H}"
      viewBox="0 0 ${width} ${H}" preserveAspectRatio="none" aria-hidden="true">
    <polygon points="${area}" fill="var(--accent)" opacity=".08"/>
    <polyline points="${line}" fill="none" stroke="var(--accent)" stroke-width="2"
      vector-effect="non-scaling-stroke" stroke-linejoin="round" stroke-linecap="round"/>
    ${pts.map(([x, y]) => `<circle cx="${x}" cy="${y.toFixed(1)}" r="2.5"
      fill="var(--bg)" stroke="var(--accent)" stroke-width="1.6" vector-effect="non-scaling-stroke"/>`).join('')}
  </svg>`;

  // "сейчас" only when it is. The first column is not automatically now: a
  // source may hand back a strip that starts at midnight, or at the next whole
  // hour, and labelling whatever comes first as the present moment is how the
  // app ended up describing 00:00 as the current conditions. Compared in the
  // *city's* clock, not the phone's -- the whole point is that you can look up
  // Moscow from anywhere.
  const nowHour = cityHour();
  // By instant where the source stamps its hours: matching the hour number
  // alone put «сейчас» on yesterday's 22:00 when the app opened offline the
  // next evening. Yandex's hours carry no date and keep the hour comparison.
  const sec = Date.now() / 1e3;
  const atNow = list.findLastIndex((h) => h.at <= sec && sec - h.at < 3600);
  const cols = list.map((h, i) => {
    const isNow = markNow && (h.at != null ? i === atNow
      : nowHour !== null && hourOf(h.time) === nowHour);
    return `<div class="hour${isNow ? ' now' : ''}" data-wet="${wetOf(h)}">
      ${icon(h.icon, 'wi')}<span class="sr">${esc(cond(h))}</span>
      <div class="hv">${fmtT(h.temp_c)}</div>
      <div class="hh">${esc(isNow ? t('now') : shortTime(h.time))}</div>
      <div class="hp">${h.precip_prob ? Math.round(h.precip_prob) + '%'
        : h.precip_mm ? esc(num(h.precip_mm)) + ' ' + t('mm') : ''}</div>
    </div>`;
  }).join('');

  return `<section class="card hourly${rail ? ' has-wet' : ''}">
    <h2 class="${o.title ? 'sheet-chart-title' : 'sr'}">${esc(o.title || t('hourly'))}</h2>
    <button class="hour-step" type="button" data-hour-step="-1"
      aria-label="${t('previousHours')}" disabled>‹</button>
    <div class="hours" tabindex="0" aria-label="${t('hourly')}">
      <div class="hstrip" style="--hours:${list.length}">
        ${svg}${cols}${rail}
      </div>
    </div>
    <button class="hour-step" type="button" data-hour-step="1"
      aria-label="${t('nextHours')}">›</button>
    </section>`;
}

function dailyBlock(days) {
  const list = (days || []).filter((d) => d.temp_max_c != null);
  if (!list.length) return '';
  const rows = list.map((d) => {
    const lab = dayLabel(d.date);
    return `<button class="day" data-day="${esc(d.date)}">
      <div class="d">${esc(lab.a)}<small>${esc(lab.b)}</small></div>
      ${icon(d.icon, 'wi')}
      <span class="day-cond">${esc(cond(d))}</span>
      <span class="range"><span class="hi">${fmtT(d.temp_max_c)}</span>
        <span class="lo">${fmtT(d.temp_min_c)}</span></span>
      <svg class="go" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7"/></svg>
    </button>`;
  }).join('');

  const n = list.length;                // 1..16: no source gives 21 days
  const head = EN ? `${n}-day forecast`
    : `Прогноз на ${n} ${n < 2 ? 'день' : n < 5 ? 'дня' : 'дней'}`;
  return `<section class="card outlook"><h2 class="sr">${head}</h2>${rows}</section>`;
}

function render(d) {
  if (!d || !d.sources) { renderError(d); return; }
  const active = pickSource(d);
  if (!active) { renderError(d); return; }

  const view = d.sources[active];
  const c = view.current;
  if (!c) { renderError(d); return; }
  refreshHeroArt(d, c);

  // The day whose date *is* today, not whichever day the source listed first.
  // The hero's high/low belongs to today even if the source starts its
  // ten-day list tomorrow.
  const today = dayOn(view, cityToday());
  const range = today && today.temp_max_c != null
    ? `<span class="hi">${fmtT(today.temp_max_c)}</span>`
      + ` / <span class="lo">${fmtT(today.temp_min_c)}</span>`
    : '';
  const feels = c.feels_like_c != null ? tf('feels', fmtT(c.feels_like_c)) : '';
  const precipitation = precipitationMessage(view, d);
  const direction = WIND_DIRECTIONS[c.wind_dir];
  const windLabel = direction
    ? `${t('wind')}<span aria-hidden="true"> · ${direction[EN]}</span>
        <span class="sr"> ${esc(EN ? direction[2] : c.wind_dir)}</span>`
    : t('wind');
  const metrics = [
    [windLabel, c.wind_ms != null ? num(c.wind_ms) + ' ' + t('ms')
      : c.wind_dir === 'штиль' ? shortDir(c.wind_dir) : '—'],
    [t('humidity'), c.humidity_pct != null ? Math.round(c.humidity_pct) + '%' : '—'],
    [t('pressure'), c.pressure_mmhg != null ? Math.round(c.pressure_mmhg) + ' ' + t('mmHg') : '—'],
  ];
  $('reading').innerHTML = `<div class="t">${fmtT(c.temp_c).replace(/^\+/, '')}</div>
    <div class="cond sr">${esc(cond(c))}</div>
    ${range ? `<div class="sub sr">${range}</div>` : ''}
    ${feels ? `<div class="feels">${feels}</div>` : ''}
    ${precipitation ? `<div class="hero-precip">${icon('rail-' + precipitation.kind)}
      <span>${esc(precipitation.text)}</span></div>` : ''}`;
  $('hero-facts').innerHTML = metrics.map(([label, value]) =>
    `<div><dt>${label}</dt><dd>${esc(value)}</dd></div>`).join('');
  $('hero-facts').hidden = false;

  const content = $('content');
  const position = forecastPosition(content);
  content.innerHTML = sourceStrip(d, active)
    + hourlyBlock(view.hourly)
    + a2hsBlock()
    + dailyBlock(view.daily);
  restoreForecastPosition(content, position, `${d.place?.slug}|${active}`);
  observeHours();
  // A search result keeps its geocoder name only when the returned forecast
  // belongs to the same coordinates. A GPS fix may resolve to a nearby city.
  const searched = state.place?.adhoc && !state.place.gps && d.place?.ad_hoc
    && state.place.lat === d.place.lat && state.place.lon === d.place.lon;
  $('city').textContent = searched && placeName(state.place) || placeName(d.place);
  fitCity();
  $('pin').style.visibility = (state.place && state.place.gps) ? '' : 'hidden';
  renderHealth(d, view);

  // A refresh landing while a detail screen is open must reach that
  // screen too. Otherwise the numbers behind it move and the ones in front of
  // you do not, which is the app quietly showing two different forecasts at
  // once -- and the one you are looking at is the stale one.
  if (current && current.name === 'place') refreshPlaceList();   // keep the field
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
    h.style.fontSize = Math.max(full * 2 / 3, Math.floor(full * (h.clientWidth - 4) / h.scrollWidth)) + 'px';
  }
}

function renderError(d) {
  refreshHeroArt(d);
  $('reading').textContent = '';
  $('hero-facts').hidden = true;
  observeHours();
  // No reason here: «Что не так» below carries it, and the card repeated it.
  $('content').innerHTML = `<div class="card err">
    <p>${t('noWeather')}</p></div>`;
  if (d && d.place) { $('city').textContent = placeName(d.place); fitCity(); }
  if (d) renderHealth(d, null);
}

function renderHealth(d, view) {
  const h = d.health || {};
  const badge = $('badge');
  badge.className = 'badge ' + (h.status || 'ok');
  badge.textContent = ['degraded', 'stale', 'down'].includes(h.status) ? t(h.status) : '';
  // Down: «обновлено в 00:25» would claim the failed attempt as an update.
  $('stamp').textContent = h.status === 'down' ? '' : ago(d.fetched_at);

  const notes = $('notes');
  // Global problems, plus anything wrong with the source you are looking at.
  // Deliberately *not* "these sources disagree" -- all three temperatures are
  // on the tabs and you can judge that yourself.
  const msgs = (h.warnings || []).concat((view && view.warnings) || []).slice(0, 4);
  if (msgs.length) {
    notes.className = 'notes show';
    // Folded, since these lines are for the maintainer; open with no forecast.
    notes.innerHTML = `<details${view ? '' : ' open'}><summary>${t('whatsWrong')} · `
      + `${msgs.length}</summary><ul>${msgs.map((m) => `<li>${esc(warnText(m))}</li>`)
        .join('')}</ul></details>`;
  } else {
    notes.className = 'notes';
    notes.innerHTML = '';
  }
}

/* ------------------------------------------------------------------ data */

function placeQuery(p) {
  if (!p) return '';
  if (p.lat != null && p.lon != null && (p.adhoc || p.ad_hoc)) {
    return `lat=${p.lat}&lon=${p.lon}${p.gps ? '' : '&exact=true'}`;
  }
  return `city=${encodeURIComponent(p.slug)}`;
}

// A place choice owns the request until it settles. A foreground refresh
// must not supersede it with the still-visible previous place.
let loading = 0, asked = null;

async function load(place) {
  if (!place && asked) return;
  if (place) asked = place;
  const want = place || state.place;
  const mine = ++loading;
  try {
    const q = placeQuery(want);
    const r = await fetch(`${BASE}api/weather?${q}`,
                          { headers: { 'Accept': 'application/json' } });
    const d = await r.json();
    if (mine !== loading) return;
    if (!r.ok || !d.sources) {
      if (!state.data || !state.data.sources) renderError(d);
      return false;
    }
    state.place = want;
    state.data = d;
    // On a cold start we ask for nothing and the server picks the default, so
    // adopt whatever it resolved -- otherwise the sheet has no idea which city
    // is current and shows no tick against any of them.
    if (!state.place && d.place) {
      state.place = { slug: d.place.slug, name: d.place.name, name_en: d.place.name_en,
                      lat: d.place.lat, lon: d.place.lon,
                      adhoc: !!d.place.ad_hoc };
    }
    try {
      localStorage.setItem(LS.payload, JSON.stringify(d));
      localStorage.setItem(LS.place, JSON.stringify(state.place));
    } catch (e) { /* private mode; the SW cache still covers us */ }
    render(d);
    return true;
  } catch (e) {
    if (mine !== loading) return;
    if (!state.data) renderError(null);
    return false;
  } finally {
    if (mine === loading) asked = null;
  }
}

/* --------------------------------------------------------------- geolocation
 *
 * A button, never automatic. Two reasons, and the second decided it:
 * home-screen web apps on iOS are reported not to persist the location
 * permission across refreshes, so an app that asks on every launch becomes an
 * app that prompts on every launch. And an app whose first screen needs a
 * permission is useless until you grant one -- Yoshkar-Ola loads instantly and
 * the button is there when you want it.
 *
 * Coordinates are rounded here, before transmission. ~1.1 km at two decimals,
 * far more precision than a forecast can use and far less than a location log
 * would want. The server rounds again.
 */
let placeRequest = 0;

async function selectPlace(place) {
  const picker = current;
  const request = ++placeRequest;
  $('place-feedback').textContent = t('placeLoading');
  const ok = await load(place);
  if (current !== picker || request !== placeRequest) return;
  if (ok) pop();
  else if (ok === false) $('place-feedback').textContent = t('placeFailed');
}

function useGeolocation() {
  if (!navigator.geolocation) { alert(t('geoNone')); return; }
  const picker = current;
  const request = ++placeRequest;
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      if (current !== picker || request !== placeRequest) return;
      const lat = +pos.coords.latitude.toFixed(PRECISION);
      const lon = +pos.coords.longitude.toFixed(PRECISION);
      selectPlace({ slug: `@${lat},${lon}`, lat, lon, adhoc: true, gps: true });
    },
    (err) => {
      if (current === picker && request === placeRequest) {
        $('place-feedback').textContent = t(err.code === 1 ? 'geoDenied' : 'geoFail');
      }
    },
    { enableHighAccuracy: false, timeout: 10000, maximumAge: 600000 }
  );
}

/* ---- the navigation stack --------------------------------------------------
 *
 * One primitive, two screens: the day detail and the place picker. Both were
 * going to need "a thing that covers the app and can be dismissed", and two
 * implementations of that is how you end up with two subtly different back
 * behaviours.
 *
 * It is built on `history.pushState`, which is the whole point rather than an
 * implementation detail. In a standalone iOS PWA the edge-swipe-back gesture
 * is wired to browser history, so pushing a history entry is what makes the
 * screen dismissable by the system gesture -- and the OS animates that itself.
 *
 * Which is why nothing here acts on a *horizontal* touch: a hand-written
 * swipe runs *in addition to* the system gesture, and the app navigates back
 * twice. The sheet's vertical drag below collides with nothing (invariant 13).
 *
 * Depth is deliberately one. Neither screen leads anywhere else, and a stack
 * that can only ever hold one thing should say so rather than carry the
 * bookkeeping for a case that does not exist.
 */
const SCREENS = {};                 // name -> (arg) => {title, sub, html}
let current = null;                 // {name, arg} or null
/** @type {HTMLElement | null} */
let sheetOpener = null;

function pushMs() {
  // Read back from CSS rather than restated -- the same rule as --hour-w, and
  // for the same reason. CSS may spell a duration either way round, so both
  // are handled here rather than assumed at the other end.
  const raw = cssVar('--push-ms');
  const n = parseFloat(raw) || 0;
  return raw.endsWith('ms') ? n : raw.endsWith('s') ? n * 1000 : n;
}

/* ---- the sheet ------------------------------------------------------------
 *
 * A resizable bottom sheet with two detents, modelled on iOS's own
 * `UISheetPresentationController`. The CSS half is documented at `.screen`;
 * this is the half a stylesheet cannot do.
 *
 * Three behaviours are what separate a sheet that feels real from a panel that
 * animates, and all three are here:
 *
 *   - **The dimming tracks the drag.** Not "dim on open, undim on close" --
 *     the scrim's opacity is a function of where the sheet currently is, so
 *     the page behind brightens under your finger. Most of the illusion that
 *     you are moving an object lives in that one coupling.
 *   - **A flick is not a drag.** Past ~0.5 px/ms the sheet goes one detent the
 *     way you threw it regardless of where you let go; below that, it snaps to
 *     whichever detent is nearest. Position-only sheets feel sticky and
 *     velocity-only ones feel twitchy.
 *   - **The drag defers to the scroll.** At the large detent a drag may only
 *     begin at the top of the content, and a gesture that turns out to be
 *     horizontal is handed back -- the hourly curve inside the sheet scrolls
 *     sideways and must keep doing so.
 *
 * On invariant 13, deliberately: it forbids hand-rolling the *horizontal*
 * swipe, because iOS runs its own edge-swipe-back in a standalone PWA and a
 * second implementation makes the app navigate back twice. A vertical drag
 * does not collide with it. Dismissal still goes through `history.back()`, so
 * there remains exactly one way out and the system gesture still works.
 */
const DETENTS = ['large', 'mid', 'closed'];
const FLICK = 0.5;                  // px/ms; above this, direction beats position
let detent = 'mid';
let sheetY = 0;
let drag = null;

/** The sheet's own height. `offsetHeight`, not the rect: the rect is measured
 *  after the transform, and every detent is expressed against the untransformed
 *  box. Reading the wrong one makes the detents drift as the sheet moves. */
function sheetH() { return $('screen').offsetHeight || 1; }

function detentY(name) {
  if (name === 'large') return 0;
  if (name === 'closed') return sheetH();
  // Read back from CSS rather than restated -- `--sheet-mid` is the one place
  // the medium detent is written down. Same rule as `--hour-w` and
  // `--push-ms`, and the same test covers it.
  return sheetH() * (parseFloat(cssVar('--sheet-mid')) || 38) / 100;
}

function setSheet(y) {
  const h = sheetH();
  sheetY = Math.max(0, Math.min(y, h));
  $('screen').style.transform = `translateY(${sheetY}px)`;
  const shown = 1 - sheetY / h;
  // .62 at the large detent is about as dark as iOS goes; the fade over the
  // bottom of the viewport comes in with the sheet so it never sits over a
  // fully lit forecast.
  const dim = (0.62 * shown).toFixed(3);
  $('scrim').style.opacity = dim;
  // The installed app's canvas darkens with it (§41).
  document.documentElement.style.setProperty('--scrim', dim);
  // Not `shown`. The fade has a job to do at *every* detent -- it is what stops
  // a card meeting the bottom of the view at a hard edge -- so it has to be
  // fully on by the time the sheet has arrived anywhere, not proportional to
  // how far up it went. It was proportional first, which left it at 62% at the
  // medium detent and put a measurable step back at the seam: (13,21,40)
  // against a canvas of (10,16,32). Ramped at twice the rate, it is complete
  // before the first detent and still fades out on the way to dismissed.
  $('sheetfade').style.opacity = Math.min(1, shown * 2).toFixed(3);
}

function goDetent(name) {
  // One way out, whichever gesture asked for it: the back button, the system
  // edge swipe, a tap on the scrim and a flick down all end up here, and here
  // it is always `history.back()`. Two dismissal paths is how a screen gets
  // left in the history stack.
  if (name === 'closed') { pop(); return; }
  detent = name;
  $('screen').dataset.detent = name;
  $('sheet-grab').setAttribute('aria-expanded', String(name === 'large'));
  $('sheet-grab').setAttribute('aria-label', t(name === 'large' ? 'collapseSheet' : 'expandSheet'));
  setSheet(detentY(name));
}

function dragging(on) {
  for (const id of ['screen', 'scrim']) $(id).classList.toggle('dragging', on);
  // <html> too, for the installed app's canvas (§41).
  document.documentElement.classList.toggle('dragging', on);
}

function onDragStart(e) {
  if (!current || e.touches.length !== 1) return;
  const body = $('screen-body');
  // At the medium detent nothing scrolls, so the whole surface is a handle. At
  // the large one a drag may only begin at the very top of the content --
  // otherwise the sheet moves when you meant to scroll the list, which is the
  // most annoying thing a hand-rolled sheet can do.
  const onBar = !!(e.target.closest && e.target.closest('.navbar'));
  if (!onBar && detent !== 'mid' && body.scrollTop > 0) return;
  const t = e.touches[0];
  drag = { x0: t.clientX, y0: t.clientY, base: sheetY,
           last: t.clientY, lastT: e.timeStamp, v: 0, moved: false };
}

/** Does this gesture belong to the sheet, or to something inside it?
 *
 *  Pulled out and named because getting it wrong is silent: the sheet simply
 *  swallows a gesture and whatever should have moved does not, with no error
 *  anywhere. Both ways of getting it wrong have shipped.
 *
 *  `dx > |dy|` — sideways is the hourly strip's, which scrolls horizontally.
 *
 *  `dy < 0 && atTop` — **upward at the largest detent is the content's.** The
 *  sheet has nowhere further to go, so claiming the gesture clamps it to 0 and
 *  `preventDefault`s the native scroll: a full-height sheet whose content is
 *  taller than it is becomes completely unscrollable. Reported as "it sticks
 *  to the top and not all of the detail is visible". This is also what iOS
 *  does — at the largest detent a sheet scrolls rather than resizes.
 *
 *  Exported on `window` for the tests, which drive it as a table rather than
 *  trying to synthesise touch sequences.
 */
function dragBelongsToSheet(dy, dx, atTop) {
  if (dx > Math.abs(dy)) return false;
  if (dy < 0 && atTop) return false;
  return true;
}
window.dragBelongsToSheet = dragBelongsToSheet;

function onDragMove(e) {
  if (!drag) return;
  const t = e.touches[0];
  const dy = t.clientY - drag.y0;
  if (!drag.moved) {
    const dx = Math.abs(t.clientX - drag.x0);
    if (Math.abs(dy) < 6 && dx < 6) return;
    if (!dragBelongsToSheet(dy, dx, drag.base <= 0)) { drag = null; return; }
    drag.moved = true;
    dragging(true);
  }
  if (e.cancelable) e.preventDefault();
  const dt = e.timeStamp - drag.lastT;
  if (dt > 0) drag.v = (t.clientY - drag.last) / dt;   // px/ms, + is downward
  drag.last = t.clientY;
  drag.lastT = e.timeStamp;
  // No overscroll upwards: the sheet's bottom is the bottom of the viewport,
  // and lifting it above the large detent would open a gap onto the canvas.
  setSheet(Math.max(0, drag.base + dy));
}

function onDragEnd() {
  if (!drag) return;
  const d = drag;
  drag = null;
  dragging(false);
  if (!d.moved) return;
  let next;
  if (Math.abs(d.v) > FLICK) {
    const i = DETENTS.indexOf(detent) + (d.v > 0 ? 1 : -1);
    next = DETENTS[Math.max(0, Math.min(DETENTS.length - 1, i))];
  } else {
    next = DETENTS.reduce((best, n) =>
      Math.abs(detentY(n) - sheetY) < Math.abs(detentY(best) - sheetY) ? n : best);
  }
  goDetent(next);
}

/** Renders `name` into the screen. Returns false when it has nothing to show,
 *  so the caller can decline to push a history entry for a blank screen. */
function openScreen(name, arg) {
  const spec = SCREENS[name](arg);
  if (!spec) return false;
  const already = current !== null;
  const body = $('screen-body');
  // Redrawing the *same* screen must not move it. `scrollTop` is kept rather
  // than zeroed, because this function also runs on every refresh and
  // on a source switch -- and a screen that jumps to the top while you are
  // reading it is worse than one showing a stale number. A different screen
  // starts at the top, as arriving somewhere new should.
  const same = already && current.name === name && current.arg === arg;
  const at = same ? body.scrollTop : 0;
  const position = same && forecastPosition(body);
  current = { name, arg };
  $('screen').dataset.screen = name;
  $('screen-title').innerHTML = spec.title
    + (spec.sub ? `<small>${spec.sub}</small>` : '');
  body.innerHTML = spec.html;
  observeHours();
  body.scrollTop = at;
  restoreForecastPosition(body, position,
    `${name}|${arg}|${state.data?.place?.slug}|${state.data && pickSource(state.data)}`);
  if (already) return true;

  sheetOpener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  $('screen').setAttribute('aria-hidden', 'false');
  $('screen').inert = false;
  for (const id of ['screen', 'scrim', 'sheetfade']) $(id).classList.add('open');
  // Parked off-screen and reflowed *before* the detent is set. Without the
  // reflow the browser coalesces both writes into one style change and the
  // sheet simply appears at its detent, having travelled nowhere.
  dragging(true);
  setSheet(sheetH());
  void $('screen').offsetHeight;
  dragging(false);
  const steps = body.querySelector('.a2steps');
  const visibleAtMid = body.clientHeight - detentY('mid') - $('sheetfade').offsetHeight;
  const needsRoom = steps && steps.getBoundingClientRect().bottom
    - body.getBoundingClientRect().top > visibleAtMid;
  goDetent(needsRoom ? 'large' : 'mid');
  /** @type {HTMLElement} */ (document.querySelector('.wrap')).inert = true;
  // Pin the page underneath -- `overflow: hidden` on the root, which changes
  // no geometry and therefore costs no reflow. It used to switch <body> to
  // `position: fixed` and juggle the scroll offset by hand, which relayouts
  // the whole document in the same task that starts the sheet's transition.
  // See the `html.locked` rule for what that did to the animation.
  document.documentElement.classList.add('locked');
  $('screen-title').focus({ preventScroll: true });
  return true;
}

function closeScreen() {
  setSheet(sheetH());
  for (const id of ['screen', 'scrim', 'sheetfade']) $(id).classList.remove('open');
  $('screen').setAttribute('aria-hidden', 'true');
  $('screen').inert = true;
  if (current?.name === 'place') resetSearch();
  /** @type {HTMLElement} */ (document.querySelector('.wrap')).inert = false;
  // Nothing to restore: the document never moved.
  document.documentElement.classList.remove('locked');
  const focus = sheetOpener?.isConnected ? sheetOpener : current?.name === 'day'
    ? document.querySelector(`#content [data-day="${CSS.escape(current.arg)}"]`)
      || document.querySelector('#content .src.sel')
    : null;
  if (focus instanceof HTMLElement) focus.focus({ preventScroll: true });
  current = null;
  // Emptied only after it has finished sliding out, or the screen goes blank
  // in front of you for the length of the animation.
  setTimeout(() => {
    if (current) return;
    $('screen-body').innerHTML = '';
    observeHours();
  }, pushMs());
}

function push(name, arg) {
  if (!SCREENS[name]) return;
  const stacking = current !== null;
  // Rendered before the history entry exists, so a screen with nothing to show
  // leaves no entry behind for the back gesture to land on.
  if (!openScreen(name, arg)) return;
  // Replace rather than stack when a screen is already up: depth stays one, so
  // the history is one entry deep whatever route got you here.
  if (stacking) history.replaceState({ yw: name, arg }, '');
  else history.pushState({ yw: name, arg }, '');
}

/** The in-app back control. Goes through history so it behaves identically to
 *  the system gesture -- one code path, one outcome. */
let dismissing = false;
function pop() {
  if (!current || dismissing) return;
  dismissing = true;
  history.back();
}

function handleDialogKeys(event, dismiss) {
  if (event.key === 'Escape') { event.preventDefault(); dismiss(); return; }
  if (event.key !== 'Tab') return;
  const controls = [...event.currentTarget.querySelectorAll(
    'button:enabled,input:enabled,a[href],summary,[tabindex="0"]')]
    .filter((element) => element.getClientRects().length && !element.closest('[inert],[hidden]'));
  if (!controls.length) return;
  const index = controls.indexOf(document.activeElement);
  const next = event.shiftKey ? (index <= 0 ? controls.length - 1 : index - 1)
    : (index + 1) % controls.length;
  event.preventDefault();
  controls[next].focus();
}

window.addEventListener('popstate', (e) => {
  dismissing = false;
  const want = e.state && e.state.yw;
  if (!want) { if (current) closeScreen(); return; }
  if (!current || current.name !== want) openScreen(want, e.state.arg);
});

/* ---- the place picker ------------------------------------------------------
 * Search, geolocation and the saved cities are all answers to one question --
 * "where" -- so they live on one screen instead of three permanent strips. It
 * costs a tap on a decision made twice a month and gives the whole top of the
 * app back to the weather.
 */
let searchTimer = null;
let savedCities = [];
let found = [];
let searchRequest = 0;
let searchMessage = '';

const GEO_ICON = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.2"/>'
  + '<circle cx="12" cy="12" r="8"/><path d="M12 1.5V4M12 20v2.5M1.5 12H4M20 12h2.5"/></svg>';
const TICK = '<svg class="tick" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12.5l5 5L20 6.5"/></svg>';

/* Read a CSS custom property back rather than restating its value here. A
 * constant written down in two languages diverges; this file has the scars.
 */
function cssVar(name) {
  return getComputedStyle(document.documentElement)
    .getPropertyValue(name).trim();
}

function setThemeColor(c) {
  const meta = $('theme-color');
  if (meta instanceof HTMLMetaElement) meta.content = c;
}

let lastQuery = '';

/* The field and the list are rendered separately, and that split is the whole
 * reason results can update while you type. Re-rendering the field along with
 * them would replace the element the keyboard is attached to -- on iOS that
 * closes the keyboard and drops the caret, once per keystroke. */
SCREENS.place = () => ({
  title: t('place'),
  html: `<label class="search-field"><svg viewBox="0 0 24 24" aria-hidden="true"
           fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round">
           <circle cx="10.5" cy="10.5" r="6.5"/><path d="m15.5 15.5 4 4"/></svg>
         <input id="q" type="search" placeholder="${t('search')}" aria-label="${t('search')}"
           autocomplete="off" autocorrect="off" spellcheck="false"
           enterkeyhint="search" value="${esc(lastQuery)}"></label>
         <span class="sr" id="place-status" role="status"></span>
         <div class="empty place-feedback" id="place-feedback" role="status"></div>
         <div id="plist">${placeList()}</div>`,
});

function placeList() {
  const cur = state.place && state.place.slug;
  const onGps = !!(state.place && state.place.gps);
  const out = [];

  // An action, not a list item -- so it gets no container. Boxed, it echoed
  // the search field sitting right above it.
  if (window.YW_GEO !== false) out.push(`<button class="geolink" data-act="geo">${GEO_ICON}
    <span>${t('myLoc')}</span>
    ${onGps ? `<span class="on">${t('on')}</span>` : ''}</button>`);

  if (lastQuery.trim().length >= 2) {
    out.push(`<h3>${t('found')}</h3>`);
    if (!found.length) {
      out.push(`<div class="empty">${t(searchMessage || 'nothing')}</div>`);
    } else {
      out.push('<ul class="group">' + found.map((p, i) => {
        const sub = EN ? p.subtitle_en : p.subtitle;
        return `<li data-find="${i}"><button class="nm"><span>${esc(placeName(p))}${
          sub ? `<small class="sub">${esc(sub)}</small>` : ''}</span></button></li>`;
      }).join('') + '</ul>');
    }
  } else {
    out.push(`<h3>${t('cities')}</h3><ul class="group">` + savedCities.map((c) =>
      `<li data-slug="${esc(c.slug)}" class="${c.slug === cur && !onGps ? 'sel' : ''}">
        <button class="nm"${c.slug === cur && !onGps ? ' aria-current="true"' : ''}>
          <span>${esc(placeName(c))}</span>${c.slug === cur && !onGps ? TICK : ''}</button>
      </li>`).join('') + '</ul>');
  }
  return out.join('');
}

function refreshPlaceList() {
  const list = $('plist');
  if (!list) return;
  const active = list.contains(document.activeElement) ? document.activeElement : null;
  const row = active?.closest('li')?.dataset;
  list.innerHTML = placeList();
  if (active) {
    const replacement = row?.slug ? list.querySelector(`[data-slug="${CSS.escape(row.slug)}"] button`)
      : row?.find !== undefined ? list.querySelector(`[data-find="${CSS.escape(row.find)}"] button`)
      : list.querySelector('.geolink');
    const target = replacement || $('q');
    if (target instanceof HTMLElement) target.focus({ preventScroll: true });
  }
  $('place-status').textContent = lastQuery.trim().length < 2 ? ''
    : found.length ? tf('foundCount', found.length) : t(searchMessage || 'nothing');
}

function resetSearch(q = '') {
  clearTimeout(searchTimer);
  lastQuery = q;
  found = [];
  searchMessage = q.trim().length >= 2 ? 'searching' : '';
  return ++searchRequest;
}

async function doSearch(q, request) {
  try {
    const r = await fetch(`${BASE}api/search?q=${encodeURIComponent(q)}`);
    if (!r.ok) throw new Error('City search failed');
    const data = await r.json();
    if (request !== searchRequest) return;
    found = data.results || [];
    searchMessage = '';
  } catch (e) {
    if (request !== searchRequest) return;
    searchMessage = 'searchFailed';
  }
  refreshPlaceList();
}

async function loadCities() {
  try {
    const r = await fetch(`${BASE}api/cities`);
    savedCities = (await r.json()).cities || [];
    if (current?.name === 'place' && lastQuery.trim().length < 2) refreshPlaceList();
  } catch (e) { /* ignore */ }
}

/* ---- the day detail --------------------------------------------------------
 *
 * Keyed by *date*, never by index. The tab strip is live on this screen, and
 * three sources do not necessarily start their ten days on the same morning --
 * so an index would quietly show you a different day when you switched source,
 * which is the wrong-cell failure this codebase spends most of its effort on,
 * committed by the front end for a change.
 */
function dayOn(view, date) {
  return ((view && view.daily) || []).find((d) => d.date === date) || null;
}

/** The hours belonging to one calendar day, for the sources that can say.
 *
 *  Open-Meteo stamps every entry with a full ISO local time, so slicing is
 *  exact. Gismeteo ships a UTC epoch, which needs the city's clock to decide
 *  which day it lands in. Yandex ships «21:00» and nothing else -- no date, no
 *  epoch -- so for Yandex this returns nothing rather than guessing, and the
 *  screen falls back to the parts of day, which is Yandex's own shape anyway.
 */
function hoursOn(hours, date, tz) {
  return (hours || []).filter((h) => {
    if (typeof h.time === 'string' && h.time.length >= 10 && h.time.includes('T')) {
      return h.time.slice(0, 10) === date;
    }
    if (h.at == null) return false;
    try {
      return new Date(h.at * 1000).toLocaleDateString('en-CA',
        { timeZone: tz || undefined }) === date;   // en-CA renders as yyyy-mm-dd
    } catch { return false; }
  });
}

/* Source order, deliberately not sorted.
 *
 * The first version sorted these into ночь → утро → день → вечер, on the
 * reasoning that a day starts at midnight. Yandex prints them утро → день →
 * вечер → ночь, and its «ночь» column is the night that *follows* the day.
 * Sorting therefore did not tidy the list, it moved a forecast twenty-four
 * hours: the row labelled «ночь» at the top of Tuesday would have been
 * Tuesday-into-Wednesday presented as Monday-into-Tuesday.
 *
 * Nothing about that is visible -- four plausible temperatures in a plausible
 * order. Reordering data asserts a fact about what the order meant, and that
 * fact had not been checked. The source knows what its own columns are.
 */
function partsBlock(day) {
  if (!day.parts || !day.parts.length) return '';
  const rows = day.parts
    .map((p) => {
      const bits = [];
      if (p.wind_ms != null) {
        // Gusts ride along with the wind rather than getting a cell of their
        // own: "3 м/с, порывы до 8" is one fact about how it will feel outside, and
        // the gust alone means nothing without the speed beside it.
        const gust = p.wind_gust_ms != null && p.wind_gust_ms > p.wind_ms
          ? ', ' + tf('gustsTo', num(p.wind_gust_ms)) : '';
        bits.push(`${num(p.wind_ms)} ${t('ms')}${gust}${p.wind_dir ? ', ' + shortDir(p.wind_dir) : ''}`);
      } else if (p.wind_dir === 'штиль') {
        // Gismeteo publishes a direction of «штиль» and *no speed at all* for
        // a calm part of the day. Gating the whole cell on the speed dropped
        // the one reading that says something -- the row simply lost its wind.
        bits.push(shortDir('штиль'));
      }
      if (p.precip_mm) bits.push(num(p.precip_mm) + ' ' + t('mm'));
      // No humidity or pressure: a bare "91%" under «Небольшой дождь» read as
      // its chance, and 744/745/745/745 says nothing about a morning.
      const feels = p.feels_like_c != null
        && Math.round(p.feels_like_c) !== Math.round(p.temp_c)
        ? tf('feels', fmtT(p.feels_like_c)) : '';
      return `<div class="part">
        <div class="n">${esc(en(p.name))}</div>
        ${icon(p.icon, 'wi')}
        <div class="tt">${fmtT(p.temp_c)}</div>
        <div class="m"><b>${esc(cond(p))}</b>
          ${esc([...bits, feels].filter(Boolean)
            .map((b) => b.replace(/ /g, '\u00a0')).join(' · '))}</div>
      </div>`;
    }).join('');
  return `<section class="sheet-section"><h2>${t('parts')}</h2>${rows}</section>`;
}

function metricsBlock(day) {
  const rows = [];
  const add = (k, v, unit) => {
    if (v === null || v === undefined || v === '') return;
    rows.push(`<div class="metric"><div class="k">${esc(k)}</div>
      <div class="v">${esc(v)}${unit ? `<small>${esc(unit)}</small>` : ''}</div></div>`);
  };
  const range = (a, b) => (a == null || b == null || a === b)
    ? (a == null ? b : a) : `${a}–${b}`;

  if (day.feels_min_c != null || day.feels_max_c != null) {
    add(t('feelsRange'), day.feels_min_c != null && day.feels_max_c != null
      ? `${fmtT(day.feels_min_c)} … ${fmtT(day.feels_max_c)}`
      : fmtT(day.feels_max_c != null ? day.feels_max_c : day.feels_min_c));
  }
  if (day.avg_temp_c != null) add(t('avg'), fmtT(day.avg_temp_c));
  // Unit immediately after the number, direction after the unit. Written the
  // other way round it reads "3 З м/с", and Cyrillic З next to a digit is a 3
  // at a glance -- the cell said "3 3 м/с" and I had to look twice.
  if (day.wind_ms != null) {
    add(t('wind'), num(day.wind_ms),
        ` ${t('ms')}${day.wind_dir ? ', ' + shortDir(day.wind_dir) : ''}`);
  } else if (day.wind_dir) {
    add(t('wind'), shortDir(day.wind_dir));
  }
  if (day.wind_gust_ms != null) add(t('gusts'), num(day.wind_gust_ms), ' ' + t('ms'));
  if (day.humidity_pct != null) add(t('humidity'), Math.round(day.humidity_pct), '%');
  const p = range(day.pressure_min_mmhg != null ? Math.round(day.pressure_min_mmhg) : null,
                  day.pressure_max_mmhg != null ? Math.round(day.pressure_max_mmhg) : null);
  if (p != null) add(t('pressure'), p, ' ' + t('mmHg'));
  if (day.precip_mm != null) add(t('precip'), num(day.precip_mm), ' ' + t('mm'));
  if (day.precip_prob != null) add(t('precipProb'), Math.round(day.precip_prob), '%');
  if (day.snow_cm) add(t('snow'), num(day.snow_cm), ' ' + t('cm'));
  if (day.snow_depth_cm) add(t('snowDepth'), num(day.snow_depth_cm), ' ' + t('cm'));
  if (day.uv_index != null) add(t('uv'), num(day.uv_index));
  if (day.kp_index != null) add(t('kp'), num(day.kp_index), ' Kp');
  if (day.water_temp_c != null) add(t('water'), fmtT(day.water_temp_c));
  if (day.sunrise) add(t('sunrise'), day.sunrise);
  if (day.sunset) add(t('sunset'), day.sunset);
  if (day.daylight) add(t('daylight'), enValue('daylight', day.daylight));
  if (day.magnetic) add(t('magnetic'), enValue('magnetic', day.magnetic));
  if (!rows.length) return '';
  return `<section class="sheet-section"><h2>${t('details')}</h2>${rows.join('')}</section>`;
}

/* ---- the deeper day, fetched when you open one -----------------------------
 *
 * Yandex publishes a page per day, so ten days would be ten requests against
 * the one this app spends per source per city per ten minutes. The trade is:
 * ask for exactly the day somebody opened, and treat the answer as an upgrade
 * rather than a dependency.
 *
 * Which is why there is no spinner. The screen renders immediately from the
 * payload already in hand -- four parts of day, the metric table -- and the
 * eight-column curve appears underneath it a moment later if the network
 * cooperates. Offline, or upstream down, the screen is exactly what it was
 * before this existed. A loading state would be advertising a thing that may
 * not arrive, in place of a thing that already has.
 */
const deeper = new Map();
const DETAIL_TTL = 10 * 60 * 1000;
const detailKey = (place, date) => `${placeQuery(place)}|${date}`;

/** The set fields of an object. Merging the deep day over the shallow one has
 *  to skip its blanks, or a page that omits a value would *erase* one the main
 *  payload had — an upgrade that takes things away is not an upgrade. */
function pickTruthy(obj) {
  const out = {};
  for (const k in obj) if (obj[k] !== null && obj[k] !== undefined) out[k] = obj[k];
  return out;
}

async function fetchDeeper(place, date, key) {
  while (deeper.size >= 24) deeper.delete(deeper.keys().next().value);
  const entry = { expires: Infinity, day: null };
  deeper.set(key, entry);
  try {
    const r = await fetch(`${BASE}api/day?date=${encodeURIComponent(date)}`
      + `&${placeQuery(place)}`);
    if (!r.ok) throw new Error('Day forecast failed');
    const got = r.status === 204 ? null : (await r.json()).day;
    if (deeper.get(key) !== entry) return;
    entry.expires = Date.now() + DETAIL_TTL;
    if (got?.date !== date || !got.hours?.length) return;
    entry.day = got;
    // Both the request and the redraw must still belong to the displayed
    // forecast, even if the separate saved city preference was corrupted.
    if (current?.name === 'day' && current.arg === date
        && detailKey(state.data?.place, date) === key && pickSource(state.data) === 'yandex') {
      openScreen('day', date);
    }
  } catch (e) {
    // Offline, or the request failed. Forget it rather than remembering a
    // failure: the screen is complete without this, and the next time you
    // open the day you may well have signal.
    if (deeper.get(key) === entry) deeper.delete(key);
  }
}

SCREENS.day = (date) => {
  const d = state.data;
  if (!d || !d.sources) return null;
  const active = pickSource(d);
  const view = d.sources[active];
  const day = dayOn(view, date);
  const i = ((view && view.daily) || []).findIndex((x) => x.date === date);
  const lab = dayLabel(date, 1);
  const tz = d.place && d.place.tz;

  const foot = () => `<p class="screenfoot">${esc(view ? en(view.label) : '')}`
    + `${d.fetched_at ? ' · ' + ago(d.fetched_at) : ''}</p>`;

  const tabs = sourceStrip(d, active, date);
  if (!day) {
    const empty = `<div class="card nodata">${tf('dayNoData', esc(view ? en(view.label) : ''))}</div>`;
    return { title: lab.a, sub: lab.b, html: tabs + empty + foot() };
  }

  const range = day.temp_max_c != null
    ? `<span class="hi">${fmtT(day.temp_max_c)}</span> <span class="range-divider">/</span> `
      + `<span class="lo">${fmtT(day.temp_min_c)}</span>` : '';
  const scene = weatherScene(day, 'day', day.temp_max_c);
  let body = `<div class="dayhero" data-scene="${scene}">
    <img src="${sceneUrl(scene)}" alt="" decoding="async">${range ? `<div class="r">${range}</div>` : ''}
    <div class="day-condition">${icon(day.icon)}<div class="c">${esc(cond(day))}</div></div>
    </div>` + tabs;

  // Each source in the shape it is actually good at, ordered by how much of
  // the day each block answers at once. Four named parts summarise a day
  // better than anything else here, so they lead when a source has them --
  // Yandex off its ten-day page, Gismeteo off /3-days/. Open-Meteo has none
  // and leads with the hour-by-hour curve, which for any date but today is
  // the only one it can draw at all. Metrics come last everywhere: they are
  // what you go looking for, not what you glance at.
  // Prefer the per-day page when it has a series. Its spacing can vary by
  // date, so both the caption and the rain intervals use the received times.
  const key = detailKey(d.place, date);
  const entry = active === 'yandex' && deeper.get(key);
  const fresh = entry && entry.expires > Date.now();
  const deep = fresh ? entry.day : null;
  if (active === 'yandex' && d.place && !fresh) {
    deeper.delete(key);
    fetchDeeper(d.place, date, key);
  }
  const hours = (deep && deep.hours) || hoursOn(view.hourly, date, tz);
  const threeHourly = usesThreeHourCadence(hours);
  const curve = hours.length >= 2
    ? hourlyBlock(hours, { title: t(threeHourly ? 'threeHourly' : 'hourly'), step: threeHourly ? 3 : 1,
                           markNow: date === cityToday() }) : '';
  const parts = partsBlock(day);
  const metrics = metricsBlock(deep ? { ...day, ...pickTruthy(deep) } : day);
  body += [parts, curve, metrics].join('');

  if (!parts && !curve && !metrics) {
    body += `<div class="card nodata">${t('dayOnlyRange')}</div>`;
  }
  return { title: lab.a, sub: lab.b, html: body + foot() };
};

/* ---- the home-screen banner (DECISIONS.md §35) -----------------------------
 * Only where an install can happen and has not: Safari outside the home screen
 * (`navigator.standalone` exists in iOS WebKit alone), or a browser that has
 * handed us `beforeinstallprompt`, whose prompt is then a one-tap install. */
Object.assign(STR, {
  a2hsTitle: ['Добавьте значок на\u00a0экран «Домой»', 'Add the icon to your Home\u00a0Screen'],
  a2hsApp: ['Установите «Погоду» как приложение', 'Install Weather as an app'],
  a2hsHow: ['Как добавить', 'Show Me How'],
  a2hsInstall: ['Установить', 'Install'],
  a2hsNo: ['Больше не предлагать', 'Don’t suggest this again'],
  a2hsSheet: ['На экран «Домой»', 'Add to Home Screen'],
  a2hsIn: ['в Safari', 'in Safari'],
  a2hsWhy: ['«Погода» откроется на\u00a0весь экран, без\u00a0панелей Safari, и\u00a0покажет'
    + ' последний прогноз даже без\u00a0интернета.',
  'It opens full screen, without Safari’s bars, and shows the last forecast even offline.'],
  a2hsStep1: ['В компактном виде Safari откройте меню страницы у адресной строки',
    'In Safari’s Compact layout, open the page menu by the address bar'],
  a2hsStep2: ['Нажмите <b>«Поделиться»</b> в меню или на панели Safari',
    'Tap <b>Share</b> in the menu or on the Safari toolbar'],
  a2hsStep3: ['Пролистайте вниз и\u00a0выберите «На\u00a0экран „Домой“»',
    'Scroll down and tap <b>Add to Home Screen</b>'],
  a2hsStep4: ['Включите <b>«Открыть как веб‑приложение»</b> и нажмите «Добавить»',
    'Turn on <b>Open as Web App</b>, then tap <b>Add</b>'],
  a2hsMissing: ['Если команды нет в списке, откройте «Редактировать действия».',
    'If the action is missing, open Edit Actions.'],
});
LS.a2hs = 'yw.a2hs';
let bip = null;                     // a held `beforeinstallprompt`: one tap installs
let a2hsOff = false;                // dismissed this visit, even if storage is not

window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  bip = e;
  if (state.data) render(state.data);
});
window.addEventListener('appinstalled', () => { a2hsOff = true; a2hsDrop(); });

function a2hsWanted() {
  try { if (localStorage.getItem(LS.a2hs) === 'no') return false; } catch (e) { /* blocked */ }
  if (a2hsOff || matchMedia('(display-mode: standalone)').matches) return false;
  return !!bip || navigator.standalone === false;
}

function a2hsBlock() {
  if (!a2hsWanted()) return '';
  return `<div class="card a2hs" role="region" aria-labelledby="a2t">
    <div class="ph" aria-hidden="true"><svg class="st" viewBox="0 0 31 9"><path d="M0
      9h2V6.5H0zm3 0h2V5H3zm3 0h2V3H6zm3 0h2V1H9zm5-5a6.4 6.4 0 0 1 9 0L18.5 8.5z"/>
      <rect x="24" y="1.5" width="7" height="6" rx="1.8"/></svg><div class="g"><i></i><i></i>
      <i></i><i></i><i></i><b></b></div></div>
    <div class="tx"><p id="a2t">${t(bip ? 'a2hsApp' : 'a2hsTitle')}</p><button class="go"
      data-act="a2hs">${t(bip ? 'a2hsInstall' : 'a2hsHow')}</button></div>
    <button class="x" data-act="a2hs-no" aria-label="${t('a2hsNo')}"><svg viewBox="0 0 12 12"
      aria-hidden="true"><path d="M1 1l10 10M11 1 1 11"/></svg></button></div>`;
}

function a2hsDrop() {
  const b = document.querySelector('.a2hs');
  if (b) b.remove();
}

function a2hsGo() {
  const e = bip;
  if (!e) { push('install'); return; }
  // One prompt per event; the browser sends another if it will ask again.
  bip = null;
  e.prompt();
  e.userChoice.then(a2hsDrop, a2hsDrop);
}

function a2hsNo() {
  a2hsOff = true;
  try { localStorage.setItem(LS.a2hs, 'no'); } catch (e) { /* blocked: this visit only */ }
  a2hsDrop();
}

// Safari's glyph for each step, so a row can be matched to its button.
const A2G = ['<circle cx="12" cy="12" r="9.5"/><path d="M7.5 12h0M12 12h0M16.5 12h0" stroke-width="2.6"/>',
  '<path d="M8.5 9.5H6v11h12v-11h-2.5M12 3.5v11M8.5 7 12 3.5 15.5 7"/>',
  '<rect x="3.5" y="3.5" width="17" height="17" rx="4.5"/><path d="M12 8v8M8 12h8"/>',
  '<rect x="1.5" y="6" width="21" height="12" rx="6"/><path d="M16.5 12h0" stroke-width="7"/>'];

SCREENS.install = () => ({
  title: t('a2hsSheet'),
  sub: t('a2hsIn'),
  html: `<div class="install-intro"><img src="icons/icon-192.png?v=sun" width="58" height="58" alt="">
    <p class="a2why">${t('a2hsWhy')}</p></div><ol class="group a2steps">${A2G.map((g, i) =>
    `<li><svg viewBox="0 0 24 24" aria-hidden="true">${g}</svg><span>${t('a2hsStep' + (i + 1))}`
    + '</span></li>').join('')}</ol><p class="screenfoot">${t('a2hsMissing')}</p>`,
});

/* ------------------------------------------------------------------- boot */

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
    } catch {
      url.searchParams.set('lang', b.lang);
    }
    location.replace(url);
  });
}

function boot() {
  applyLang();
  // Paint whatever we had last, immediately, before any network happens.
  const get = (k) => { try { return JSON.parse(localStorage.getItem(k)); } catch (e) { return null; } };
  state.place = get(LS.place);
  try { state.source = localStorage.getItem(LS.source); } catch (e) { /* blocked */ }
  try { if ((state.data = get(LS.payload))) render(state.data); } catch (e) { /* ignore */ }

  loadCities();
  load();

  // A screen open at load time is a reload *while* it was open. The payload
  // has not arrived yet and the day it referred to may not exist any more, so
  // the entry is rewritten rather than restored -- reopening it would mean
  // guessing, and guessing here shows you a different day than the one you
  // left.
  if (history.state && history.state.yw) history.replaceState(null, '');

  $('btn-place').addEventListener('click', () => push('place'));
  $('close').addEventListener('click', pop);
  $('sheet-grab').addEventListener('click', () => goDetent(detent === 'mid' ? 'large' : 'mid'));
  $('screen').addEventListener('wheel', (e) => {
    if (detent === 'mid' && e.deltaY > Math.abs(e.deltaX)) goDetent('large');
  }, { passive: true });
  // Tapping the dimmed page dismisses, the way iOS's dimming view does.
  $('scrim').addEventListener('click', pop);
  // Vertical only, and only while a sheet is up -- see the block above
  // `openScreen` for why this does not collide with the system's edge swipe.
  // Not passive: a drag that has claimed the gesture has to be able to stop
  // the page underneath from scrolling with it.
  $('screen').addEventListener('touchstart', onDragStart, { passive: true });
  $('screen').addEventListener('touchmove', onDragMove, { passive: false });
  $('screen').addEventListener('touchend', onDragEnd);
  $('screen').addEventListener('touchcancel', onDragEnd);
  // Rotating the phone changes the sheet's height, and every detent is a
  // fraction of it. Without this the sheet keeps yesterday's offset and sits
  // at no detent at all.
  const appearance = matchMedia('(prefers-color-scheme: light)');
  const syncThemeColor = () => setThemeColor(cssVar('--bg'));
  appearance.addEventListener('change', syncThemeColor);
  syncThemeColor();
  document.addEventListener('scroll', (e) => {
    if (e.target instanceof HTMLElement && e.target.classList.contains('hours')) updateHourEdges(e.target);
  }, { capture: true, passive: true });
  document.addEventListener('click', (e) => {
    if (!(e.target instanceof Element)) return;
    const button = e.target.closest('[data-hour-step]');
    if (!(button instanceof HTMLButtonElement) || button.disabled) return;
    const strip = button.parentElement.querySelector('.hours');
    const width = strip.querySelector('.hour').getBoundingClientRect().width;
    const col = Math.round(strip.scrollLeft / width) + Number(button.dataset.hourStep) * Math.round(strip.clientWidth / width);
    strip.scrollLeft = col * width;
    updateHourEdges(strip);
  });
  window.addEventListener('resize', () => { fitCity(); if (current) goDetent(detent); });
  $('btn-refresh').addEventListener('click', () => load());

  // One delegated listener on the screen shell, which never gets replaced --
  // everything inside it is rebuilt on every render.
  $('screen').addEventListener('click', (e) => {
    if (!(e.target instanceof Element)) return;
    if (e.target.closest('[data-act="geo"]')) { useGeolocation(); return; }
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
    const li = e.target.closest('li');
    if (!li) return;
    if (li.dataset.find !== undefined) {
      const p = found[+li.dataset.find];
      if (p) selectPlace({ slug: p.slug, name: p.name, name_en: p.name_en,
                           lat: p.lat, lon: p.lon, adhoc: true });
    } else if (li.dataset.slug) {
      selectPlace({ slug: li.dataset.slug, adhoc: false });
    }
  });

  $('screen').addEventListener('input', (e) => {
    if (!(e.target instanceof HTMLInputElement) || e.target.id !== 'q') return;
    const v = e.target.value;
    const request = resetSearch(v);
    refreshPlaceList();
    if (searchMessage) searchTimer = setTimeout(() => doSearch(v.trim(), request), 260);
  });
  $('screen').addEventListener('focusin', (e) => {
    if (!(e.target instanceof HTMLElement)) return;
    const body = $('screen-body');
    if (detent === 'mid' && body.contains(e.target) && (e.target.id === 'q'
        || body.scrollTop > 0 || e.target.getBoundingClientRect().bottom > innerHeight - 20)) {
      goDetent('large');
    }
  });

  // The strip is rebuilt with the hero on every render, so the listener lives
  // on a container that never gets replaced.
  $('content').addEventListener('click', (e) => {
    if (!(e.target instanceof Element)) return;
    const act = e.target.closest('[data-act]');
    if (act instanceof HTMLElement) { (act.dataset.act === 'a2hs' ? a2hsGo : a2hsNo)(); return; }
    const day = e.target.closest('[data-day]');
    if (day instanceof HTMLButtonElement) { push('day', day.dataset.day); return; }
    const b = e.target.closest('.src');
    if (!(b instanceof HTMLButtonElement) || b.disabled) return;
    chooseSource(b.dataset.src);
    render(state.data);          // already in the payload: no refetch
  });

  $('screen').addEventListener('keydown', (e) => handleDialogKeys(e, pop));

  // Fresh data enters this app when you open it. So: refetch on every return
  // to the foreground, because that is the only moment we get.
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return;
    const d = state.data;
    if (d) refreshHeroArt(d, d.sources?.[pickSource(d)]?.current);
    load();
  });

  // Keep the "обновлено N мин назад" line honest while the app sits open.
  setInterval(() => {
    const d = state.data;
    if (!d) return;
    $('stamp').textContent = ago(d.fetched_at);
    refreshHeroArt(d, d.sources?.[pickSource(d)]?.current);
  }, 30000);

  window.addEventListener('online', () => {
    if (artRequest?.scene !== $('hero').dataset.scene) artRequest = undefined;
    const d = state.data;
    if (d) refreshHeroArt(d, d.sources?.[pickSource(d)]?.current);
  });
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.addEventListener('controllerchange', () => {
      // On first launch the weather may paint before the worker can cache it.
      if (artRequest?.scene) fetch(sceneUrl(artRequest.scene), { cache: 'force-cache' }).catch(() => {});
    }, { once: true });
    navigator.serviceWorker.register(BASE + 'sw.js', { scope: BASE }).catch(() => {});
  }
  // Home-screen web apps are exempt from the 7-day ITP storage cap, so this
  // makes the cached forecast effectively permanent.
  if (navigator.storage && navigator.storage.persist) {
    navigator.storage.persist().catch(() => {});
  }
  // Quiet enough to ignore, present enough to answer "is my change live?"
  // without opening a terminal.
  if (window.YW_BUILD && window.YW_BUILD !== 'dev') {
    const b = document.createElement('button');
    b.className = 'build';
    b.textContent = window.YW_BUILD;
    // Tapping it loads the diagnostic. Deliberately the least discoverable
    // control in the app and deliberately not behind a URL: a home-screen web
    // app has one fixed `start_url` and no address bar to type into.
    //
    // Fetched rather than bundled, because it is the one feature here that is
    // allowed to need the network -- it exists to be run while someone is
    // looking at the phone. That keeps it out of the cold-load budget
    // entirely. See `static/debug.js`.
    b.addEventListener('click', () => {
      if ($('dbg') || document.getElementById('dbg-js')) return;
      const s = document.createElement('script');
      s.id = 'dbg-js';
      s.src = BASE + 'debug.js?v=' + encodeURIComponent(window.YW_BUILD);
      s.onerror = () => s.remove();
      document.head.appendChild(s);
    });
    document.querySelector('.foot').after(b);
  }
}

document.addEventListener('DOMContentLoaded', boot);
