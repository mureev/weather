import { warn } from './warn';
import { BASE } from './api';
import type { Forecast } from './api';
import { cityToday } from './forecast';
import { element as $ } from './dom';

type SceneLight = 'day' | 'dawn' | 'dusk' | 'night';
interface SceneWeather {
  icon?: string | null;
  condition?: string | null;
  temp_c?: number | null;
  wind_ms?: number | null;
}

function cityLight(d: Forecast) {
  const now = Date.now() / 1000;
  let light: SceneLight | null = null;
  for (const [since, phase] of d.sunlight || []) {
    if (since > now) break;
    if (phase === 'day' || phase === 'dawn' || phase === 'dusk' || phase === 'night') light = phase;
    else light = null;
  }
  return light || (d.night ? 'night' : 'day');
}

function weatherScene(forecast: SceneWeather, light: SceneLight, temperature = forecast.temp_c) {
  const sky = (forecast.icon || '').replace(/-night$/, '');
  const windy = (forecast.wind_ms ?? 0) >= 10.8;
  switch (sky) {
    case 'thunder':
      return 'thunderstorm';
    case 'hail':
      return 'hail';
    case 'sleet':
    case 'freezing':
      return 'sleet';
    case 'fog':
      return 'fog';
    case 'snow-light':
    case 'snow':
    case 'snow-heavy':
    case 'heavy-snow':
      return windy || /метел|поз[её]м/i.test(forecast.condition || '') ? 'blizzard' : 'snow';
    case 'drizzle':
    case 'rain-light':
      return 'drizzle';
    case 'rain-heavy':
    case 'heavy-rain':
      return light === 'night' ? 'night-rain' : 'showers';
    case 'rain':
      return light === 'night' ? 'night-rain' : 'rain';
    case 'overcast':
      // Yandex sometimes pairs its generic cloud icon with a current snowfall report.
      if (/^(небольшой снег|сильный снег|снег|снегопад)$/i.test(forecast.condition || '')) {
        return windy ? 'blizzard' : 'snow';
      }
      return windy ? 'wind' : 'overcast';
    case 'clear':
    case 'partly':
    case 'cloudy':
      if (windy) return 'wind';
      if (light === 'dawn' || light === 'dusk') return light;
      if (light === 'night') return sky === 'clear' ? 'clear-night' : 'cloudy-night';
      if ((temperature ?? 0) >= 32) return 'heat';
      if (temperature != null && temperature <= -2) return 'frost';
      return sky === 'clear' ? 'clear-day' : 'partly-cloudy';
    default:
      return windy ? 'wind' : '';
  }
}

// Coordinates are the forecast's. Language, device location and provider do not pick the landscape.
export function regionalScene(scene: string, { lat, lon }: Forecast['place']) {
  const within = (south: number, north: number, west: number, east: number) =>
    lat >= south && lat <= north && lon >= west && lon <= east;
  switch (scene) {
    case 'rain':
      if (within(4, 11, -17, 11)) return 'west-africa-rain';
      break;
    case 'heat':
      if (within(16, 32, 36, 59)) return 'arabian-heat';
      break;
    case 'fog':
      if (within(29, 46, 116, 146)) return 'east-asia-fog';
      break;
    case 'partly-cloudy':
      if (within(-3, 2, -80, -76) || within(2, 8, -77, -72) || within(-14, -8, -75, -70) || within(-23, -14, -72, -66))
        return 'andes-clouds';
      break;
    case 'showers':
      if (within(-26, -5, 155, 180) || within(-26, -5, -180, -130)) return 'south-pacific-showers';
      break;
    case 'clear-night':
      if (within(42, 53, -128, -121)) return 'pacific-northwest-night';
      break;
    case 'clear-day':
      if (within(35, 45, -6, 36)) return 'mediterranean-clear';
      break;
  }
  return scene;
}

const winterScenes = new Set([
  'clear-day',
  'partly-cloudy',
  'overcast',
  'fog',
  'wind',
  'frost',
  'clear-night',
  'cloudy-night',
  'dawn',
  'dusk',
]);

export function landscape(base: string, d: Forecast, date: string) {
  const ordinary = regionalScene(base, d.place);
  if (!winterScenes.has(base)) return ordinary;
  const om = d.sources.openmeteo;
  const current = om?.available ? om.current : null;
  const measured = current?.observed_at?.slice(0, 10) === date ? current.snow_depth_cm : null;
  const gm = d.sources.gismeteo;
  const daily = gm?.available ? gm.daily.find(day => day.date === date)?.snow_depth_cm : null;
  if ((measured ?? daily ?? 0) <= 0) return ordinary;
  return base === 'overcast' ? 'winter-overcast-meadow' : 'winter-' + base;
}

const sceneUrl = (scene: string) => BASE + (scene ? `scenes/v3/${scene}.webp` : 'clouds.avif');
const paintedNight = new Set([
  'clear-night',
  'cloudy-night',
  'night-rain',
  'thunderstorm',
  'pacific-northwest-night',
  'winter-clear-night',
  'winter-cloudy-night',
]);
let artRequest: { scene: string; dim: boolean } | undefined;

async function heroPicture(scene: string) {
  const art = new Image(1100, 1100);
  art.id = 'sky-art';
  art.className = 'sky-art';
  art.alt = '';
  art.decoding = 'async';
  art.src = sceneUrl(scene);
  await art.decode();
  return art;
}

async function paintHero(scene: string, night = false, fallback = '') {
  const dim = night && !paintedNight.has(scene);
  if (artRequest?.scene === scene && artRequest.dim === dim) return;
  const request = (artRequest = { scene, dim });
  const hero = $('hero');
  if (hero.dataset.scene !== scene) {
    // Decode the incoming illustration before changing the ink underneath it.
    // Discard an image that finishes after a different source or city won.
    let art;
    for (const candidate of new Set([scene, fallback, ''])) {
      if (artRequest !== request) return;
      try {
        art = await heroPicture(candidate);
        scene = candidate;
        break;
      } catch (error) {
        warn('scene', error); /* Try the ordinary scene, then the shell illustration. */
      }
    }
    if (!art || artRequest !== request) return;
    $('sky-art').replaceWith(art);
    hero.dataset.scene = scene;
  }
  hero.toggleAttribute('data-low-light', night && !paintedNight.has(scene));
}

function refreshHeroArt(d: Forecast | null, forecast?: SceneWeather | null) {
  if (!d || !forecast) {
    paintHero('');
    return;
  }
  const light = cityLight(d);
  const scene = weatherScene(forecast, light);
  paintHero(landscape(scene, d, cityToday()), light === 'night', scene);
}

export function retryHeroArt() {
  if (artRequest?.scene !== $('hero').dataset.scene) artRequest = undefined;
}

export function warmHeroArt() {
  if (artRequest?.scene)
    void fetch(sceneUrl(artRequest.scene), { cache: 'force-cache' }).catch(error => warn('prefetch scene', error));
}

export { weatherScene, sceneUrl, refreshHeroArt };
