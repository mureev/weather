import { BASE } from './api';
import type { Forecast } from './api';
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
      if ((temperature ?? 0) >= 32) return 'heat';
      if (temperature != null && temperature <= -2) return 'frost';
      return sky === 'clear' ? 'clear-day' : 'partly-cloudy';
    default: return windy ? 'wind' : '';
  }
}

const sceneUrl = (scene: string) => BASE + (scene ? `scenes/v2/${scene}.webp` : 'clouds.avif');
const paintedNight = new Set(['clear-night', 'cloudy-night', 'night-rain', 'thunderstorm']);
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

async function paintHero(scene: string, night = false) {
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

function refreshHeroArt(d: Forecast | null, forecast?: SceneWeather | null) {
  if (!d || !forecast) { paintHero(''); return; }
  const light = cityLight(d);
  paintHero(weatherScene(forecast, light), light === 'night');
}

export function retryHeroArt() {
  if (artRequest?.scene !== $('hero').dataset.scene) artRequest = undefined;
}

export function warmHeroArt() {
  if (artRequest?.scene) void fetch(sceneUrl(artRequest.scene), { cache: 'force-cache' }).catch(() => {});
}

export { weatherScene, sceneUrl, refreshHeroArt };
