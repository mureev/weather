import { warn } from './warn';
import { LS, WIND_UNITS, units } from './storage';

/* ---- language: Russian or English, chosen on the device ---------------------
 * The footer's switch, else the browser's first preference that is one of the
 * two, else English; `?lang=` sets it from a link. Nothing about the choice
 * goes upstream (invariant 5), so the sources' Russian reaches an English
 * screen as what it *means*, never as a translation. DECISIONS.md §36.
 */
const LANG = (() => {
  const q = new URLSearchParams(location.search).get('lang');
  if (q === 'ru' || q === 'en') {
    try {
      localStorage.setItem(LS.lang, q);
    } catch (error) {
      warn('store language', error); /* link still works */
    }
    return q;
  }
  try {
    const v = localStorage.getItem(LS.lang);
    if (v === 'ru' || v === 'en') return v;
  } catch (error) {
    warn('read language', error); /* private mode: detection still works */
  }
  for (const l of navigator.languages || [navigator.language]) {
    const p = String(l || '')
      .slice(0, 2)
      .toLowerCase();
    if (p === 'ru' || p === 'en') return p;
  }
  return 'en';
})();
const EN = LANG === 'en' ? 1 : 0;

// Every string the interface says, both languages side by side; a test reads
// it back from the running page.
const STR: Record<string, readonly [string, string]> = {
  app: ['Погода', 'Weather'],
  loading: ['Загружаем погоду…', 'Loading the weather…'],
  refresh: ['Обновить', 'Refresh'],
  checkedAt: ['Проверено · %1', 'Checked · %1'],
  dataAt: ['Данные на %1', 'Data as of %1'],
  refreshing: ['Обновляем…', 'Refreshing…'],
  refreshSeconds: ['%1 с', '%1 s'],
  refreshDone: ['Готово · %1 с', 'Done · %1 s'],
  refreshTimedOut: ['Время ожидания истекло · %1 с', 'Request timed out · %1 s'],
  refreshOffline: ['Нет связи с сервером · %1 с', 'Could not connect · %1 s'],
  refreshFailed: ['Не удалось обновить · %1 с', 'Refresh failed · %1 s'],
  close: ['Закрыть', 'Close'],
  gps: ['по геолокации', 'by location'],
  otherLang: ['English', 'Русский'],
  today: ['Сегодня', 'Today'],
  tomorrow: ['Завтра', 'Tomorrow'],
  // Capitalised: it stands where a time does, as a column's name, and in
  // lower case beside «08:00» it read as a word that had lost its sentence.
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
  noDays: ['Нет прогноза по дням у этого источника', 'No daily forecast from this source'],
  hoursTitle: ['Прогноз по часам', 'Hourly forecast'],
  fetchedMinutes: ['Получено %1 мин назад', 'Fetched %1 min ago'],
  fetchedHours: ['Получено %1 ч назад', 'Fetched %1 h ago'],
  justFetched: ['Только что получено', 'Just fetched'],
  availableCount: ['%1 из %2 источников', '%1 of %2 sources available'],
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
  geoNone: ['Геолокация недоступна. Найдите город по названию.', 'Location is unavailable. Search for a city.'],
  geoDenied: [
    'Найдите город или разрешите геолокацию в настройках браузера.',
    'Search for a city or allow location access in your browser settings.',
  ],
  geoFail: ['Не удалось определить местоположение. Найдите город.', 'Could not find your location. Search for a city.'],
  place: ['Выбор города', 'Choose a city'],
  citySearchHint: ['Можно уточнить страну: Париж, Франция', 'Add a country to narrow a search: Paris, France'],
  recentPlaces: ['Недавние', 'Recent'],
  myCities: ['Мои города', 'My cities'],
  saveCity: ['Сохранить %1', 'Save %1'],
  citySaved: ['%1 сохранён в «Моих городах»', '%1 saved to My cities'],
  cityRemoved: ['%1 удалён из «Моих городов»', '%1 removed from My cities'],
  savedFull: [
    'Список заполнен. Удалите город, чтобы добавить другой.',
    'My cities is full. Remove a city to add another.',
  ],
  worldCapitals: ['Столицы', 'Capitals'],
  region: ['Часть света', 'Region'],
  featured: ['По миру', 'Worldwide'],
  EU: ['Европа', 'Europe'],
  AS: ['Азия', 'Asia'],
  AF: ['Африка', 'Africa'],
  AM: ['Америка', 'Americas'],
  OC: ['Океания', 'Oceania'],
  loadingRegion: ['Загружаем города…', 'Loading cities…'],
  regionUnavailable: ['Список городов недоступен.', 'City list unavailable.'],
  localCities: ['Другие города', 'More cities'],
  expandSheet: ['Развернуть панель', 'Expand panel'],
  collapseSheet: ['Свернуть панель', 'Collapse panel'],
  search: ['Город или страна', 'City or country'],
  searching: ['Ищем город…', 'Searching…'],
  searchFailed: ['Поиск пока недоступен. Попробуйте ещё раз.', 'Search is unavailable. Try again.'],
  placeLoading: ['Загружаем прогноз · %1', 'Loading forecast · %1'],
  placeSlow: ['Ответ задерживается · %1', 'Taking longer than usual · %1'],
  placeFailed: ['Прогноз недоступен · %1', 'Forecast unavailable · %1'],
  placeNetwork: ['Нет связи с сервером · %1', 'Could not connect · %1'],
  placeTimedOut: ['Долгий ответ · %1', 'Request timed out · %1'],
  placeRetry: ['Повторить', 'Try again'],
  placeCancel: ['Отменить', 'Cancel'],
  sources: ['Источники прогноза', 'Forecast sources'],
  allSources: ['Все источники', 'All sources'],
  forecastSource: ['Источник', 'Source'],
  comparisonData: ['Сравнение ·', 'Comparison ·'],
  dataFrom: ['Данные', 'Data from'],
  cityData: ['Города и координаты', 'Places and coordinates'],
  sampledRange: ['Дневной диапазон по отсчётам', 'Daily range from samples'],
  locating: ['Определяем местоположение…', 'Finding your location…'],
  myLoc: ['Моё местоположение', 'My location'],
  nearby: ['Рядом', 'Nearby'],
  found: ['Найдено', 'Results'],
  foundCount: ['Результатов: %1', 'Results: %1'],
  nothing: [
    'Город не найден. Уточните название или добавьте страну.',
    'City not found. Check the name or add a country.',
  ],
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
  kmh: ['км/ч', 'km/h'],
  mph: ['ми/ч', 'mph'],
  units: ['Единицы измерения', 'Units'],
  temperature: ['Температура', 'Temperature'],
  updated: ['Обновлено %1', 'Updated %1'],
  citiesRefreshed: ['Городов обновлено %1 из %2', 'Cities updated %1 of %2'],
  hourEstimate: ['Прогноз на этот час', 'Forecast for this hour'],
  mm: ['мм', 'mm'],
  mmHg: ['мм', 'mmHg'],
  cm: ['см', 'cm'],
  dayNoData: [
    'У источника «%1» нет данных на этот день.<br>Попробуйте другой источник выше.',
    '%1 has nothing for this day.<br>Try another source above.',
  ],
  dayOnlyRange: [
    'Этот источник даёт на этот день только максимум и минимум.',
    'For this day this source gives only the high and the low.',
  ],
  a2hsTitle: ['«Погода» на экране «Домой»', 'Weather on your Home Screen'],
  a2hsApp: ['Установите «Погоду» как приложение', 'Install Weather as an app'],
  a2hsHow: ['Как добавить', 'How to add'],
  a2hsInstall: ['Установить', 'Install'],
  a2hsNo: ['Больше не предлагать', 'Don’t suggest this again'],
  a2hsSheet: ['На экран «Домой»', 'Add to Home Screen'],
  a2hsIn: ['в Safari', 'in Safari'],
  a2hsWhy: [
    'Открывается отдельно от Safari. Последний прогноз доступен офлайн.',
    'Opens outside Safari. The last forecast is available offline.',
  ],
  a2hsStep1: ['Откройте «Поделиться»', 'Open Share'],
  a2hsHint1: [
    'Кнопка есть на панели Safari или в меню страницы рядом с адресом.',
    'Find it in the Safari toolbar or in the page menu beside the address.',
  ],
  a2hsStep2: ['Выберите «На экран „Домой“»', 'Choose Add to Home Screen'],
  a2hsHint2: ['Прокрутите список действий вниз.', 'Scroll down the list of actions.'],
  a2hsStep3: ['Добавьте «Погоду»', 'Add Weather'],
  a2hsHint3: [
    'Включите «Открыть как веб-приложение», затем нажмите «Добавить».',
    'Turn on Open as Web App, then tap Add.',
  ],
  a2hsMissingTitle: ['Нет такой команды?', 'Missing the action?'],
  a2hsMissing: [
    'Откройте «Редактировать действия» внизу списка и добавьте команду.',
    'Open Edit Actions at the bottom of the list and add it.',
  ],
};
const t = (k: string) => (STR[k] || [k, k])[EN];
const tf = (k: string, ...a: (string | number)[]) => t(k).replace(/%(\d)/g, (_, i) => String(a[Number(i) - 1]));

// A condition, in English, is named from its icon key: the reading of the
// source's phrase that the server has already checked.
const COND: Record<string, string> = {
  clear: 'Clear',
  partly: 'Partly cloudy',
  cloudy: 'Cloudy',
  overcast: 'Overcast',
  fog: 'Fog',
  drizzle: 'Drizzle',
  'rain-light': 'Light rain',
  rain: 'Rain',
  'rain-heavy': 'Heavy rain',
  thunder: 'Thunderstorm',
  hail: 'Hail',
  sleet: 'Sleet',
  freezing: 'Freezing precipitation',
  'snow-light': 'Light snow',
  snow: 'Snow',
  'snow-heavy': 'Heavy snow',
};
const cond = (x?: { icon?: string | null; condition?: string | null } | null) =>
  !x ? '' : !EN ? x.condition || '' : COND[String(x.icon || '').replace('-night', '')] || '';
// The server's own words, Russian in, English out; the rest stays as said.
const RU_EN: Record<string, string> = {
  Яндекс: 'Yandex',
  утро: 'morning',
  день: 'afternoon',
  вечер: 'evening',
  ночь: 'night',
  'нет данных': 'no data',
  'неверное время': 'invalid time',
  'Не удалось проверить время данных': 'Could not verify the reading time',
  'не прочиталось': 'unreadable',
  заблокирован: 'blocked',
  'не найдено': 'not found',
  'слишком часто': 'too many requests',
  'сбой источника': 'source error',
  недоступен: 'unavailable',
  'нет ответа': 'no answer',
  'другой город': 'wrong place',
  'нет города': 'city not covered',
  'Нет сети и нет кэша': 'Offline, and nothing cached',
  'Ни один источник не отвечает, кэш пуст': 'No source is answering, and nothing is cached',
  'Слишком много запросов — попробуйте через минуту': 'Too many requests — try again in a minute',
};
const en = (v?: string | null) => (EN && v && RU_EN[v]) || v || '';
// The day's length and the magnetic field, as a source words them.
const MAG: Record<string, string> = {
  'слабая буря': 'Minor storm',
  'умеренная буря': 'Moderate storm',
  'сильная буря': 'Strong storm',
  'очень сильная буря': 'Severe storm',
};
function enValue(k: string, v: string) {
  if (!EN || !v) return v;
  if (k === 'daylight') {
    const m = /^(\d+)\s*ч\s*(\d+)\s*мин$/.exec(v);
    return m ? `${m[1]} h ${m[2]} min` : null;
  }
  // `c` is Latin in Yandex's «cлабая»: read as the letter it looks like.
  return MAG[v.toLowerCase().replace(/c/g, 'с')] || null;
}
/** A warning from the server, in English where it is one of the known ones. */
function warnText(w: string) {
  if (!EN) return w;
  const old = /^Данные устарели на (\d+) мин — ни один источник сейчас не отвечает$/.exec(w);
  if (old) return `Data is ${old[1]} min old — no source is answering right now`;
  const fb = /^(.+?): все поля получены запасным способом/.exec(w);
  if (fb)
    return (
      `${en(fb[1])}: every field came from a fallback — the page has probably ` +
      'changed. The data still agrees, but the parser needs a look.'
    );
  return en(w);
}
/** A place's name in the language on screen. */
const placeName = (p?: { name?: string; name_en?: string | null } | null) =>
  !p ? '' : (EN && p.name_en) || p.name || '';

const fmtT = (v?: number | null) => {
  if (v === null || v === undefined) return '—';
  if (units.temperature === 'F') v = (v * 9) / 5 + 32;
  const m = Math.round(Math.abs(v));
  return (m && v > 0 ? '+' : m && v < 0 ? '−' : '') + m + '°';
};

const DOW = EN ? ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'] : ['Вс', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб'];
const MON = EN
  ? ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
  : ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
// en-GB: day before month, and a 24-hour clock, like the Russian screen.
const LOCALE = EN ? 'en-GB' : 'ru-RU';

function clockTime(date: Date, options?: { seconds?: boolean; date?: boolean }) {
  const now = new Date();
  const showDate = options?.date && date.toDateString() !== now.toDateString();
  return date.toLocaleString(LOCALE, {
    day: showDate ? 'numeric' : undefined,
    month: showDate ? 'short' : undefined,
    year: showDate && date.getFullYear() !== now.getFullYear() ? 'numeric' : undefined,
    hour: '2-digit',
    minute: '2-digit',
    second: options?.seconds ? '2-digit' : undefined,
  });
}

function ago(at: number) {
  if (!Number.isFinite(at)) return '';
  const minutes = Math.floor((Date.now() - at) / 60000);
  if (minutes < 1) return t('justFetched');
  if (minutes < 60) return tf('fetchedMinutes', minutes);
  return tf('fetchedHours', Math.floor(minutes / 60));
}

const num = (v: number) => (Math.round(v * 10) / 10).toString().replace('.', EN ? '.' : ',');
const windValue = (v: number) => num(v * WIND_UNITS[units.wind]);
const windUnit = () => t(units.wind);
const shortTime = (time = '') => (time.includes('T') ? time.slice(11, 16) : time);
const WIND_DIRECTIONS: Record<string, [string, string, string]> = {
  северный: ['С', 'N', 'north'],
  'северо-восточный': ['СВ', 'NE', 'northeast'],
  восточный: ['В', 'E', 'east'],
  'юго-восточный': ['ЮВ', 'SE', 'southeast'],
  южный: ['Ю', 'S', 'south'],
  'юго-западный': ['ЮЗ', 'SW', 'southwest'],
  западный: ['З', 'W', 'west'],
  'северо-западный': ['СЗ', 'NW', 'northwest'],
};
const shortDir = (d?: string | null) => (d === 'штиль' ? (EN ? 'calm' : d) : WIND_DIRECTIONS[d || '']?.[EN] || d || '');

const A2HS_ICON = 'icons/icon-192.png?v=sun';

export {
  COND,
  A2HS_ICON,
  LANG,
  EN,
  STR,
  LOCALE,
  DOW,
  MON,
  t,
  tf,
  en,
  enValue,
  clockTime,
  cond,
  warnText,
  placeName,
  fmtT,
  ago,
  num,
  windValue,
  windUnit,
  shortTime,
  shortDir,
  WIND_DIRECTIONS,
};
