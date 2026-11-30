import type { components, paths } from './api.generated';

type Schemas = components['schemas'];
export type Forecast = Schemas['Forecast'];
export type ForecastSource = Schemas['ForecastSource'];
export type Hour = Schemas['Hour'];
export type Day = Schemas['Day'];
export type Current = Schemas['Current'];
export type City = Schemas['City'];
export type SearchCity = Schemas['SearchCity'];
type CityQuery = NonNullable<paths['/api/cities']['get']['parameters']['query']>;
export type Region = NonNullable<CityQuery['region']>;
export type SourceKey = ForecastSource['key'];

export interface PlaceChoice {
  slug: string;
  name?: string;
  name_en?: string | null;
  subtitle?: string | null;
  subtitle_en?: string | null;
  lat?: number;
  lon?: number;
  adhoc?: boolean;
  ad_hoc?: boolean;
  gps?: boolean;
}

export const BASE = (window.YW_BASE || '') + '/';
export const PRECISION = window.YW_PRECISION || 2;
const SUPPORTED: readonly SourceKey[] = ['yandex', 'gismeteo', 'nws', 'eccc', 'dwd', 'openmeteo', 'metno'];
export const SOURCES: readonly SourceKey[] = window.YW_SOURCES?.filter(isSourceKey) || SUPPORTED;

export function isSourceKey(value: unknown): value is SourceKey {
  return SUPPORTED.includes(value as SourceKey);
}

export function placeQuery(place: PlaceChoice | null | undefined): URLSearchParams {
  if (!place) return new URLSearchParams();
  if (place.lat != null && place.lon != null && (place.adhoc || place.ad_hoc)) {
    const query = new URLSearchParams({ lat: String(place.lat), lon: String(place.lon) });
    if (!place.gps) query.set('exact', 'true');
    return query;
  }
  return new URLSearchParams({ city: place.slug });
}

type Endpoint = keyof paths;
type ResponseBody<Path extends Endpoint> = paths[Path]['get']['responses'][200]['content']['application/json'];

export function request(path: Endpoint, query?: URLSearchParams,
                        options?: { signal: AbortSignal; headers: Record<string, string> }): Promise<Response> {
  const suffix = query ? '?' + query.toString() : '';
  return fetch(BASE + path.slice(1) + suffix, {
    ...options, headers: { Accept: 'application/json', ...options?.headers },
  });
}

// This is the only fetch JSON boundary. The generated type follows the
// server's OpenAPI schema and CI checks the schema against real responses.
export async function readJson<Path extends Endpoint>(_path: Path, response: Response): Promise<ResponseBody<Path>> {
  return await response.json();
}
