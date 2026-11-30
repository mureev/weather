import { BASE, placeQuery } from './api';
import type { PlaceChoice, SourceKey } from './api';
import { en, LANG } from './locale';

export const OPEN_METEO = BASE + 'credits/link/openmeteo';
export const GEONAMES = BASE + 'credits/link/geonames';

export function sourceName(source: SourceKey, fallback: string): string {
  const name = window.YW_CREDIT_NAMES?.[source];
  return name ? name[LANG === 'en' ? 1 : 0] : en(fallback);
}

export function creditsUrl(source?: SourceKey, place?: PlaceChoice): string {
  const query = placeQuery(place);
  query.set('lang', LANG);
  return BASE + 'credits' + (source ? '/' + source : '') + '?' + query;
}
